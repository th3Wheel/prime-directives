"""Runs gcp/setup.sh and gcp/undo.sh against a fake gcloud that records every call."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

GCP = Path(__file__).resolve().parents[1] / "gcp"
PROJECT = "my-test-proj"

FAKE_GCLOUD = r"""
import json, os, sys
args = sys.argv[1:]
state_path = os.environ["FAKE_STATE"]
with open(state_path) as fh:
    state = json.load(fh)
with open(os.environ["FAKE_LOG"], "a") as fh:
    fh.write(json.dumps(args) + "\n")

def save():
    with open(state_path, "w") as fh:
        json.dump(state, fh)

def key():
    if args[:2] == ["iam", "roles"]:
        return "role:" + args[3]
    if args[:2] == ["iam", "service-accounts"]:
        return "sa:" + args[3].split("@")[0]
    if args[:3] == ["iam", "workload-identity-pools", "providers"]:
        return "provider:" + args[4]
    if args[:2] == ["iam", "workload-identity-pools"]:
        return "pool:" + args[3]
    raise SystemExit("unexpected call: " + " ".join(args))

if args[:2] == ["projects", "describe"]:
    print("123456789012")
elif args[:3] == ["services", "list", "--enabled"]:
    print("\n".join(state["apis"]))
elif args[:2] == ["services", "enable"]:
    state["apis"].append(args[2]); save()
elif args[:2] == ["services", "disable"]:
    if args[2] in state.get("stuck_apis", []):
        sys.exit(1)
    state["apis"].remove(args[2]); save()
elif args[0] == "projects" and args[1].endswith("-iam-policy-binding"):
    state["bindings"].append([args[1], "project"]); save()
elif args[:2] == ["iam", "service-accounts"] and args[2].endswith("-iam-policy-binding"):
    state["bindings"].append([args[2], "sa"]); save()
else:
    verb = args[3] if args[2] == "providers" else args[2]
    k = key()
    if verb == "describe":
        sys.exit(0 if k in state["resources"] else 1)
    if verb in ("create", "create-oidc"):
        state["resources"].append(k); save()
    elif verb == "update-oidc":
        state["updated"].append(k); save()
    elif verb == "delete":
        if k not in state["resources"]:
            sys.exit(1)
        state["resources"].remove(k); save()
    else:
        raise SystemExit("unexpected verb " + verb)
"""


class Env:
    def __init__(self, tmp: Path, apis: list[str], resources: list[str]) -> None:
        self.tmp = tmp
        self.bin = tmp / "bin"
        self.bin.mkdir()
        fake = self.bin / "gcloud"
        fake.write_text(f"#!{sys.executable} -I\n{FAKE_GCLOUD}")
        fake.chmod(0o755)
        self.state = tmp / "state.json"
        self.state.write_text(
            json.dumps({"apis": apis, "resources": resources, "bindings": [], "updated": []})
        )
        self.log = tmp / "calls.jsonl"
        self.home = tmp / "home"
        self.home.mkdir()

    def run(self, script: str, *args: str) -> subprocess.CompletedProcess[str]:
        bash = shutil.which("bash")
        assert bash is not None
        env = {
            "PATH": f"{self.bin}{os.pathsep}/usr/bin:/bin",
            "HOME": str(self.home),
            "FAKE_STATE": str(self.state),
            "FAKE_LOG": str(self.log),
        }
        return subprocess.run(  # noqa: S603
            [bash, str(GCP / script), *args], env=env, capture_output=True, text=True, check=False
        )

    def data(self) -> dict[str, list]:
        return json.loads(self.state.read_text())

    def calls(self) -> list[list[str]]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def state_file(self) -> Path:
        return self.home / f".antigravity-review-gcp-{PROJECT}.state"


@pytest.fixture
def fresh(tmp_path: Path) -> Env:
    return Env(tmp_path, apis=["compute.googleapis.com"], resources=[])


def test_setup_creates_everything_with_the_narrow_condition(fresh: Env) -> None:
    result = fresh.run("setup.sh", "--project", PROJECT)
    assert result.returncode == 0, result.stderr
    data = fresh.data()
    assert sorted(data["resources"]) == [
        "pool:github-actions",
        "provider:antigravity-review",
        "role:antigravityReviewer",
        "sa:antigravity-review",
    ]
    assert set(data["apis"]) >= {"aiplatform.googleapis.com", "sts.googleapis.com"}
    create = next(c for c in fresh.calls() if "create-oidc" in c)
    condition = create[create.index("--attribute-condition") + 1]
    assert "assertion.repository_owner_id == '2407198'" in condition
    assert (
        "th3Wheel/prime-directives/.github/workflows/antigravity-review.yml@refs/heads/main"
        in condition
    )
    role = next(c for c in fresh.calls() if c[:3] == ["iam", "roles", "create"])
    assert role[role.index("--permissions") + 1] == "aiplatform.endpoints.predict"
    assert not any("keys" in c for c in fresh.calls())
    out = result.stdout
    assert f"ANTIGRAVITY_GCP_PROJECT      {PROJECT}" in out
    assert (
        "projects/123456789012/locations/global/workloadIdentityPools/github-actions/"
        "providers/antigravity-review" in out
    )
    assert f"antigravity-review@{PROJECT}.iam.gserviceaccount.com" in out
    assert oct(fresh.state_file().stat().st_mode & 0o777) == "0o600"


def test_undo_removes_exactly_what_setup_made(fresh: Env) -> None:
    assert fresh.run("setup.sh", "--project", PROJECT).returncode == 0
    result = fresh.run("undo.sh", "--project", PROJECT)
    assert result.returncode == 0, result.stderr
    data = fresh.data()
    assert data["resources"] == []
    assert data["apis"] == ["compute.googleapis.com"]
    assert not fresh.state_file().exists()
    removed = [c[1] if c[0] == "projects" else c[2] for c in fresh.calls() if "remove" in str(c)]
    assert removed == ["remove-iam-policy-binding", "remove-iam-policy-binding"]


def test_existing_resources_and_apis_are_left_alone(tmp_path: Path) -> None:
    env = Env(
        tmp_path,
        apis=["aiplatform.googleapis.com", "iam.googleapis.com"],
        resources=["pool:github-actions", "provider:antigravity-review"],
    )
    assert env.run("setup.sh", "--project", PROJECT).returncode == 0
    assert env.data()["updated"] == ["provider:antigravity-review"]
    assert env.run("undo.sh", "--project", PROJECT).returncode == 0
    data = env.data()
    assert sorted(data["resources"]) == ["pool:github-actions", "provider:antigravity-review"]
    assert set(data["apis"]) == {"aiplatform.googleapis.com", "iam.googleapis.com"}


def test_setup_twice_is_harmless(fresh: Env) -> None:
    assert fresh.run("setup.sh", "--project", PROJECT).returncode == 0
    assert fresh.run("setup.sh", "--project", PROJECT).returncode == 0
    assert fresh.data()["resources"].count("role:antigravityReviewer") == 1
    lines = fresh.state_file().read_text().splitlines()
    assert len(lines) == len(set(lines))
    assert fresh.run("undo.sh", "--project", PROJECT).returncode == 0
    assert fresh.data()["resources"] == []


def test_dry_runs_change_nothing(fresh: Env) -> None:
    result = fresh.run("setup.sh", "--project", PROJECT, "--dry-run")
    assert result.returncode == 0, result.stderr
    assert "would run: gcloud iam roles create" in result.stdout
    assert fresh.data()["resources"] == []
    assert not fresh.state_file().exists()
    assert fresh.run("setup.sh", "--project", PROJECT).returncode == 0
    undo = fresh.run("undo.sh", "--project", PROJECT, "--dry-run")
    assert "would run: gcloud iam roles delete" in undo.stdout
    assert len(fresh.data()["resources"]) == 4
    assert fresh.state_file().exists()


def test_undo_keeps_an_api_it_cannot_turn_off(fresh: Env) -> None:
    assert fresh.run("setup.sh", "--project", PROJECT).returncode == 0
    data = fresh.data()
    data["stuck_apis"] = ["iam.googleapis.com"]
    fresh.state.write_text(json.dumps(data))
    result = fresh.run("undo.sh", "--project", PROJECT)
    assert result.returncode == 0, result.stderr
    assert "could not turn off iam.googleapis.com" in result.stdout
    assert fresh.state_file().read_text().strip() == "api iam.googleapis.com"


@pytest.mark.parametrize("project", ["", "Bad_Project", "abc", "x" * 31])
def test_bad_project_ids_are_rejected(fresh: Env, project: str) -> None:
    for script in ("setup.sh", "undo.sh"):
        result = fresh.run(script, "--project", project)
        assert result.returncode == 2
    assert fresh.calls() == []


def test_undo_without_state_file_does_nothing(fresh: Env) -> None:
    result = fresh.run("undo.sh", "--project", PROJECT)
    assert result.returncode == 1
    assert "nothing to undo" in result.stderr
    assert fresh.calls() == []

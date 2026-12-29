from __future__ import annotations

import os
from pathlib import Path

import pytest

from antigravity_review.guard import READ_ONLY_TOOLS, decide


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    root = tmp_path / "review"
    (root / "src" / "pkg").mkdir(parents=True)
    (root / "src" / "pkg" / "mod.py").write_text("x = 1\n")
    (root / "pr.diff").write_text("diff\n")
    return root


@pytest.mark.parametrize(
    "tool",
    [
        "run_command",
        "create_file",
        "edit_file",
        "search_web",
        "read_url_content",
        "invoke_subagent",
        "generate_image",
        "schedule",
        "made_up",
    ],
)
def test_denies_every_tool_that_is_not_read_only(workspace: Path, tool: str) -> None:
    verdict = decide(tool, {}, workspace)
    assert not verdict.allow
    assert tool in verdict.message


def test_read_only_set_is_exactly_the_expected_tools() -> None:
    assert {"view_file", "list_directory", "search_directory", "find_file", "finish"} == set(
        READ_ONLY_TOOLS
    )


def test_allows_reading_inside_workspace(workspace: Path) -> None:
    target = workspace / "src" / "pkg" / "mod.py"
    assert decide("view_file", {"AbsolutePath": str(target)}, workspace).allow
    assert decide("view_file", {"path": f"file://{target}"}, workspace).allow
    assert decide("list_directory", {"DirectoryPath": "src/pkg"}, workspace).allow
    assert decide("search_directory", {"Query": "import os", "SearchPath": "."}, workspace).allow


def test_finish_is_always_allowed(workspace: Path) -> None:
    assert decide("finish", {"summary": "/etc/passwd"}, workspace).allow


@pytest.mark.parametrize(
    "args",
    [
        {"AbsolutePath": "/etc/passwd"},
        {"path": "file:///home/runner/work/repo/gha-creds-abc.json"},
        {"DirectoryPath": "../.."},
        {"SearchPath": "~/.config"},
        {"Query": "x", "Includes": ["/etc/shadow"]},
        {"target": "../outside.txt"},
    ],
)
def test_denies_paths_outside_workspace(workspace: Path, args: dict[str, object]) -> None:
    verdict = decide("view_file", args, workspace)
    assert not verdict.allow
    assert "outside the review workspace" in verdict.message


def test_denies_canonical_path_outside_workspace(workspace: Path) -> None:
    assert not decide("view_file", {}, workspace, canonical_path="/proc/self/environ").allow


def test_denies_symlink_that_escapes(workspace: Path, tmp_path: Path) -> None:
    secret = tmp_path / "secret.json"
    secret.write_text("{}")
    link = workspace / "src" / "innocent.txt"
    os.symlink(secret, link)
    assert not decide("view_file", {"AbsolutePath": str(link)}, workspace).allow


def test_search_query_text_is_not_treated_as_a_path(workspace: Path) -> None:
    assert decide("search_directory", {"Query": "secret", "SearchPath": "src"}, workspace).allow

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from google.antigravity import types

from antigravity_review import agent, cli
from antigravity_review.agent import ReviewError, VertexSettings, build_config, make_tool_guard
from antigravity_review.models import Finding, ReviewResult, Severity

SHA = "f" * 40


@pytest.fixture
def ws(tmp_path: Path) -> Path:
    root = tmp_path / "review"
    (root / "src").mkdir(parents=True)
    (root / "pr.diff").write_text("+x = 1\n")
    return root


def argv(ws: Path, out: Path, *extra: str) -> list[str]:
    return [
        "--workspace", str(ws), "--diff", str(ws / "pr.diff"), "--repo", "o/r", "--pr", "3",
        "--head-sha", SHA, "--base-ref", "main", "--title", "t", "--out", str(out),
        "--run-url", "https://example.invalid/run", *extra,
    ]  # fmt: skip


def test_dry_run_needs_no_project(
    ws: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)
    out = tmp_path / "out" / "review.md"
    assert cli.main(argv(ws, out, "--dry-run")) == cli.EXIT_OK
    assert "model was not called" in capsys.readouterr().out
    assert not out.exists()


def test_missing_project_is_a_usage_error(
    ws: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)
    assert cli.main(argv(ws, tmp_path / "r.md")) == cli.EXIT_USAGE


def test_diff_outside_workspace_is_rejected(ws: Path, tmp_path: Path) -> None:
    outside = tmp_path / "other.diff"
    outside.write_text("")
    args = argv(ws, tmp_path / "r.md")
    args[args.index("--diff") + 1] = str(outside)
    assert cli.main(args) == cli.EXIT_USAGE


def test_missing_workspace_and_bad_budget(ws: Path, tmp_path: Path) -> None:
    args = argv(ws, tmp_path / "r.md")
    args[args.index("--workspace") + 1] = str(tmp_path / "nope")
    assert cli.main(args) == cli.EXIT_USAGE
    assert cli.main(argv(ws, tmp_path / "r.md", "--max-model-calls", "0")) == cli.EXIT_USAGE


def test_real_run_writes_review(ws: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "proj")
    monkeypatch.delenv("GOOGLE_CLOUD_LOCATION", raising=False)
    seen: dict[str, Any] = {}

    async def fake(prompt: str, workspace: Path, settings: VertexSettings) -> ReviewResult:
        seen.update(prompt=prompt, workspace=workspace, settings=settings)
        return ReviewResult(
            summary="ok",
            findings=[
                Finding(
                    file="a.py", line=1, severity=Severity.HIGH, category="bug", description="d"
                )
            ],
        )

    out = tmp_path / "out" / "review.md"
    assert cli.main(argv(ws, out, "--model", "gemini-x"), runner=fake) == cli.EXIT_OK
    assert seen["settings"] == VertexSettings("proj", "global", "gemini-x", 40)
    assert seen["workspace"] == ws.resolve()
    assert "+x = 1" in seen["prompt"]
    text = out.read_text()
    assert "1 finding: 1 high." in text
    assert "model: `gemini-x`" in text


def test_failed_run_writes_failure_comment(
    ws: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "proj")
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "us-central1")

    async def broken(prompt: str, workspace: Path, settings: VertexSettings) -> ReviewResult:
        assert settings.location == "us-central1"
        assert settings.model is None
        raise ReviewError("quota exhausted")

    out = tmp_path / "review.md"
    assert cli.main(argv(ws, out), runner=broken) == cli.EXIT_REVIEW_FAILED
    assert "could not finish: quota exhausted" in out.read_text()


def test_config_is_read_only_and_keyless(ws: Path) -> None:
    config = build_config(ws, VertexSettings("proj", "global", None, 12))
    assert config.vertex is True
    assert config.api_key is None
    assert config.project == "proj"
    assert config.model is None
    assert config.capabilities.enabled_tools == list(agent.READ_ONLY_BUILTINS)
    assert config.capabilities.enable_subagents is False
    assert config.workspaces == [str(ws.resolve())]
    assert config.budget_config is not None
    assert config.budget_config.max_model_calls == 12
    assert '"title": "ReviewResult"' in str(config.response_schema)
    with_model = build_config(ws, VertexSettings("proj", "global", "gemini-y", 5))
    assert with_model.model == "gemini-y"


async def test_hook_blocks_shell_and_outside_paths(ws: Path) -> None:
    config = build_config(ws, VertexSettings("proj", "global", None, 5))
    assert len(config.hooks) == 1
    hook = make_tool_guard(ws.resolve())
    shell = await hook(types.ToolCall(name=types.BuiltinTools.RUN_COMMAND, args={"cmd": "id"}))
    assert shell.allow is False
    outside = await hook(types.ToolCall(name="view_file", args={"AbsolutePath": "/etc/passwd"}))
    assert outside.allow is False
    inside = await hook(
        types.ToolCall(name="view_file", args={"AbsolutePath": str(ws / "pr.diff")})
    )
    assert inside.allow is True


class _Response:
    def __init__(self, data: Any) -> None:
        self._data = data
        self.stop_reason = types.StopReason.UNSPECIFIED

    async def structured_output(self) -> Any:
        return self._data


class _Agent:
    data: Any = None

    def __init__(self, config: Any) -> None:
        self.config = config

    async def __aenter__(self) -> _Agent:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def chat(self, prompt: str) -> _Response:
        if isinstance(type(self).data, Exception):
            raise type(self).data
        return _Response(type(self).data)


async def test_run_review_validates_output(ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent, "Agent", _Agent)
    settings = VertexSettings("proj", "global", None, 5)

    _Agent.data = {"summary": "s", "findings": []}
    result = await agent.run_review("p", ws, settings)
    assert result == ReviewResult(summary="s")

    _Agent.data = None
    with pytest.raises(ReviewError, match="no structured review"):
        await agent.run_review("p", ws, settings)

    _Agent.data = RuntimeError("could not find default credentials for project secret-proj")
    with pytest.raises(ReviewError, match=r"model run failed \(RuntimeError\)") as caught:
        await agent.run_review("p", ws, settings)
    assert "secret-proj" not in str(caught.value)

    _Agent.data = {"findings": "nope"}
    with pytest.raises(ReviewError, match="did not match the schema"):
        await agent.run_review("p", ws, settings)

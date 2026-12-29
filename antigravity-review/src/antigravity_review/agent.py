"""Runs the review through the Antigravity SDK."""

from __future__ import annotations

import os
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from google.antigravity import Agent, LocalAgentConfig, types
from google.antigravity.hooks import hooks, policy

from antigravity_review.guard import READ_ONLY_TOOLS, decide
from antigravity_review.models import ReviewResult
from antigravity_review.prompt import SYSTEM_INSTRUCTIONS

READ_ONLY_BUILTINS: tuple[types.BuiltinTools, ...] = (
    types.BuiltinTools.VIEW_FILE,
    types.BuiltinTools.LIST_DIR,
    types.BuiltinTools.SEARCH_DIR,
    types.BuiltinTools.FIND_FILE,
    types.BuiltinTools.FINISH,
)


class ReviewError(RuntimeError):
    """The model run ended without a usable review."""


@dataclass(frozen=True)
class VertexSettings:
    project: str
    location: str
    model: str | None
    max_model_calls: int


def make_tool_guard(root: Path) -> Callable[[types.ToolCall], Awaitable[types.HookResult]]:
    """The pre-tool-call check: read-only tools, paths inside the workspace only."""

    async def only_read_inside_workspace(data: types.ToolCall) -> types.HookResult:
        name = data.name.value if isinstance(data.name, types.BuiltinTools) else str(data.name)
        verdict = decide(name, data.args, root, data.canonical_path)
        print(f"[tool] {name} allowed={verdict.allow}", flush=True)
        return types.HookResult(allow=verdict.allow, message=verdict.message)

    return only_read_inside_workspace


def build_config(workspace: Path, settings: VertexSettings) -> LocalAgentConfig:
    root = workspace.resolve()
    guard_hook = hooks.pre_tool_call_decide(make_tool_guard(root))

    kwargs: dict[str, Any] = {
        "system_instructions": SYSTEM_INSTRUCTIONS,
        "capabilities": types.CapabilitiesConfig(
            enable_subagents=False, enabled_tools=list(READ_ONLY_BUILTINS)
        ),
        "policies": [policy.deny_all(), *(policy.allow(tool) for tool in sorted(READ_ONLY_TOOLS))],
        "hooks": [guard_hook],
        "workspaces": [str(root)],
        "response_schema": ReviewResult,
        "budget_config": types.BudgetConfig(max_model_calls=settings.max_model_calls),
        "vertex": True,
        "project": settings.project,
        "location": settings.location,
    }
    if settings.model:
        kwargs["model"] = settings.model
    return LocalAgentConfig(**kwargs)


async def run_review(prompt: str, workspace: Path, settings: VertexSettings) -> ReviewResult:
    """Sends the prompt and returns the validated structured result."""
    config = build_config(workspace, settings)
    previous = Path.cwd()
    os.chdir(workspace)
    try:
        async with Agent(config) as agent:
            response = await agent.chat(prompt)
            data = await response.structured_output()
            stop = response.stop_reason
    except Exception as err:
        print(f"error: model run failed: {err}", file=sys.stderr, flush=True)
        raise ReviewError(
            f"the model run failed ({type(err).__name__}); the run log has the details"
        ) from err
    finally:
        os.chdir(previous)
    if data is None:
        raise ReviewError(f"the model returned no structured review (stop reason: {stop.value})")
    try:
        return ReviewResult.model_validate(data)
    except ValueError as err:
        raise ReviewError(f"the model's review did not match the schema: {err}") from err

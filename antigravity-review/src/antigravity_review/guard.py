"""Decides which tool calls the reviewer may make.

The reviewer reads untrusted pull request content, so it gets read-only file tools inside one
workspace directory and nothing else: no shell, no file writes, no web, no subagents.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

READ_ONLY_TOOLS: frozenset[str] = frozenset(
    {"view_file", "list_directory", "search_directory", "find_file", "finish"}
)


@dataclass(frozen=True)
class Decision:
    allow: bool
    message: str = ""


def _is_path_key(key: str) -> bool:
    lowered = key.lower()
    return "path" in lowered or "dir" in lowered or lowered in {"file", "target", "targetfile"}


def _as_path(value: str, workspace: Path, *, path_key: bool) -> Path | None:
    """Turns a tool argument into a path, or None if it does not look like one."""
    if value.startswith("file://"):
        return Path(unquote(urlparse(value).path))
    if value.startswith(("/", "~")):
        return Path(value).expanduser()
    if path_key or value.startswith(("./", "../")) or value in {".", ".."}:
        return workspace / value
    return None


def _inside(path: Path, workspace: Path) -> bool:
    try:
        resolved = path.resolve(strict=False)
    except (OSError, RuntimeError):
        return False
    return resolved == workspace or resolved.is_relative_to(workspace)


def _path_values(args: Mapping[str, Any]) -> list[tuple[str, bool]]:
    values: list[tuple[str, bool]] = []
    for key, value in args.items():
        path_key = _is_path_key(str(key))
        if isinstance(value, str):
            values.append((value, path_key))
        elif isinstance(value, list | tuple):
            values.extend((item, path_key) for item in value if isinstance(item, str))
    return values


def decide(
    tool_name: str,
    args: Mapping[str, Any],
    workspace: Path,
    canonical_path: str | None = None,
) -> Decision:
    """Allows only read-only tools, and only on paths inside the workspace (symlinks resolved)."""
    root = workspace.resolve(strict=False)
    if tool_name not in READ_ONLY_TOOLS:
        return Decision(False, f"Tool {tool_name!r} is not available to the reviewer.")
    if tool_name == "finish":
        return Decision(True)
    candidates: list[tuple[str, bool]] = [(canonical_path, True)] if canonical_path else []
    candidates.extend(_path_values(args))
    for value, path_key in candidates:
        if not value:
            continue
        path = _as_path(value, root, path_key=path_key)
        if path is not None and not _inside(path, root):
            return Decision(False, f"Path {value!r} is outside the review workspace.")
    return Decision(True)

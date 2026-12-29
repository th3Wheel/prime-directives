"""Command line entry point used by the reusable workflow."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from collections.abc import Callable, Coroutine, Sequence
from pathlib import Path
from typing import Any

from antigravity_review.models import ReviewResult
from antigravity_review.prompt import PullRequest, build_prompt
from antigravity_review.render import render_failure, render_review

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_REVIEW_FAILED = 3

Runner = Callable[[str, Path, Any], Coroutine[Any, Any, ReviewResult]]


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="antigravity-review", description=__doc__)
    p.add_argument("--workspace", type=Path, required=True, help="Directory the reviewer may read")
    p.add_argument("--diff", type=Path, required=True, help="Unified diff of the pull request")
    p.add_argument("--repo", required=True, help="owner/name")
    p.add_argument("--pr", type=int, required=True, help="Pull request number")
    p.add_argument("--head-sha", required=True)
    p.add_argument("--base-ref", required=True)
    p.add_argument("--title", default="")
    p.add_argument("--out", type=Path, required=True, help="Where to write the comment markdown")
    p.add_argument("--run-url", default="")
    p.add_argument("--model", default="", help="Model name; empty uses the SDK default")
    p.add_argument("--max-model-calls", type=int, default=40)
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Build the prompt and check the inputs, but do not call the model",
    )
    return p


def _default_runner() -> Runner:
    from antigravity_review.agent import run_review

    return run_review


def main(argv: Sequence[str] | None = None, runner: Runner | None = None) -> int:
    args = _parser().parse_args(argv)
    workspace: Path = args.workspace.resolve()
    diff: Path = args.diff.resolve()
    if not workspace.is_dir():
        print(f"error: workspace {workspace} is not a directory", file=sys.stderr)
        return EXIT_USAGE
    if not diff.is_file() or not diff.is_relative_to(workspace):
        print(f"error: diff {diff} must be a file inside the workspace", file=sys.stderr)
        return EXIT_USAGE
    if args.max_model_calls < 1:
        print("error: --max-model-calls must be at least 1", file=sys.stderr)
        return EXIT_USAGE

    pr = PullRequest(
        repo=args.repo,
        number=args.pr,
        head_sha=args.head_sha,
        base_ref=args.base_ref,
        title=args.title,
    )
    prompt = build_prompt(pr, workspace, diff)
    model = args.model or "SDK default"

    if args.dry_run:
        print(f"Dry run: prompt is {len(prompt)} characters; the model was not called.")
        return EXIT_OK

    project = os.environ.get("GOOGLE_CLOUD_PROJECT", "").strip()
    location = os.environ.get("GOOGLE_CLOUD_LOCATION", "").strip() or "global"
    if not project:
        print("error: GOOGLE_CLOUD_PROJECT is not set", file=sys.stderr)
        return EXIT_USAGE

    from antigravity_review.agent import ReviewError, VertexSettings

    settings = VertexSettings(
        project=project,
        location=location,
        model=args.model or None,
        max_model_calls=args.max_model_calls,
    )
    run = runner or _default_runner()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    try:
        result = asyncio.run(run(prompt, workspace, settings))
    except ReviewError as err:
        args.out.write_text(
            render_failure(head_sha=pr.head_sha, reason=str(err), run_url=args.run_url),
            encoding="utf-8",
        )
        print(f"error: {err}", file=sys.stderr)
        return EXIT_REVIEW_FAILED
    args.out.write_text(
        render_review(result, head_sha=pr.head_sha, model=model, run_url=args.run_url),
        encoding="utf-8",
    )
    print(f"Review written to {args.out}: {len(result.findings)} finding(s).")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())

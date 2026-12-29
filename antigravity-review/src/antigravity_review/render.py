"""Turns a review into the pull request comment."""

from __future__ import annotations

import html
import re

from antigravity_review.models import SEVERITY_ORDER, ReviewResult, Severity

MARKER = "<!-- antigravity-review -->"
MAX_COMMENT_CHARS = 60_000
MAX_FIELD_CHARS = 4_000

_MENTION = re.compile(r"@(?=[A-Za-z0-9-])")


def sha_marker(head_sha: str) -> str:
    return f"<!-- antigravity-review-sha: {head_sha} -->"


def _text(value: str, limit: int = MAX_FIELD_CHARS) -> str:
    """Model output is untrusted: no HTML (so no fake markers), no @mentions, bounded length."""
    cleaned = html.escape(value, quote=False)
    cleaned = _MENTION.sub("@\u200b", cleaned)
    cleaned = cleaned.strip()
    if len(cleaned) > limit:
        cleaned = cleaned[: limit - 1].rstrip() + "…"
    return cleaned


def _code(value: str) -> str:
    return "`" + _text(value, 300).replace("`", "'").replace("\n", " ") + "`"


def _headline(result: ReviewResult) -> str:
    if not result.findings:
        return "No findings."
    parts = [f"{result.count(sev)} {sev.value}" for sev in SEVERITY_ORDER if result.count(sev)]
    total = len(result.findings)
    return f"{total} finding{'s' if total != 1 else ''}: " + ", ".join(parts) + "."


def render_review(result: ReviewResult, *, head_sha: str, model: str, run_url: str) -> str:
    lines = [
        MARKER,
        sha_marker(head_sha),
        "## Antigravity review",
        "",
        f"**Head commit reviewed:** `{head_sha[:12]}`  ",
        f"**Reviewer:** Google Antigravity SDK on Vertex AI (model: `{_text(model, 80)}`), "
        "independent of the Claude reviewer.  ",
        f"**Result:** {_headline(result)}",
        "",
        _text(result.summary),
        "",
    ]
    for index, finding in enumerate(result.sorted_findings(), start=1):
        where = finding.file if finding.line <= 0 else f"{finding.file}:{finding.line}"
        lines.append(
            f"### {index}. [{finding.severity.value.upper()}] {_text(finding.category, 80)}"
        )
        lines.append("")
        lines.append(f"{_code(where)}")
        lines.append("")
        lines.append(_text(finding.description))
        if finding.proposed_fix.strip():
            lines.append("")
            lines.append(f"**Proposed fix:** {_text(finding.proposed_fix)}")
        lines.append("")
    lines.extend(
        [
            "---",
            "_This review is a comment only. It never approves or blocks the pull request. "
            f"[Run log]({run_url})_",
        ]
    )
    body = "\n".join(lines) + "\n"
    if len(body) > MAX_COMMENT_CHARS:
        cut = body[: MAX_COMMENT_CHARS - 200].rsplit("\n", 1)[0]
        body = cut + f"\n\n_The review was cut to fit a GitHub comment. [Run log]({run_url})_\n"
    return body


def render_failure(*, head_sha: str, reason: str, run_url: str) -> str:
    return (
        f"{MARKER}\n{sha_marker(head_sha)}\n## Antigravity review\n\n"
        f"**Head commit:** `{head_sha[:12]}`  \n"
        f"**Result:** the review could not finish: {_text(reason, 500)}\n\n"
        f"---\n_[Run log]({run_url})_\n"
    )


def worst_severity(result: ReviewResult) -> Severity | None:
    for sev in SEVERITY_ORDER:
        if result.count(sev):
            return sev
    return None

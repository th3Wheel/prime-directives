from __future__ import annotations

from pathlib import Path

from antigravity_review.models import Finding, ReviewResult, Severity
from antigravity_review.prompt import MAX_INLINE_DIFF_CHARS, PullRequest, build_prompt
from antigravity_review.render import (
    MARKER,
    MAX_COMMENT_CHARS,
    render_failure,
    render_review,
    sha_marker,
    worst_severity,
)

SHA = "0123456789abcdef0123456789abcdef01234567"


def finding(sev: Severity, file: str = "a.py", line: int = 3, **kw: str) -> Finding:
    return Finding(
        file=file,
        line=line,
        severity=sev,
        category=kw.get("category", "correctness"),
        description=kw.get("description", "It breaks."),
        proposed_fix=kw.get("proposed_fix", ""),
    )


def pr(title: str = "feat: add thing") -> PullRequest:
    return PullRequest(repo="o/r", number=7, head_sha=SHA, base_ref="main", title=title)


def test_clean_review_has_markers_and_no_findings() -> None:
    body = render_review(
        ReviewResult(summary="Adds a thing."), head_sha=SHA, model="m", run_url="https://x/run"
    )
    assert body.startswith(MARKER + "\n" + sha_marker(SHA) + "\n")
    assert "**Result:** No findings." in body
    assert "`0123456789ab`" in body
    assert "never approves" in body


def test_findings_are_sorted_by_severity_and_counted() -> None:
    result = ReviewResult(
        summary="s",
        findings=[
            finding(Severity.LOW, "b.py"),
            finding(Severity.CRITICAL, "z.py", 0, proposed_fix="Validate it."),
            finding(Severity.HIGH, "a.py"),
        ],
    )
    body = render_review(result, head_sha=SHA, model="m", run_url="u")
    assert "3 findings: 1 critical, 1 high, 1 low." in body
    assert body.index("[CRITICAL]") < body.index("[HIGH]") < body.index("[LOW]")
    assert "`z.py`" in body
    assert "`a.py:3`" in body
    assert "**Proposed fix:** Validate it." in body
    assert worst_severity(result) is Severity.CRITICAL
    assert worst_severity(ReviewResult(summary="s")) is None


def test_model_text_cannot_fake_markers_or_mention_people() -> None:
    result = ReviewResult(
        summary="<!-- antigravity-review --> ping @th3Wheel and @org/team",
        findings=[finding(Severity.MEDIUM, file="x`.py", description="see -->@someone")],
    )
    body = render_review(result, head_sha=SHA, model="m", run_url="u")
    assert body.count("<!--") == 2
    assert "&lt;!-- antigravity-review --&gt;" in body
    assert "--!>" not in render_review(
        ReviewResult(summary="a --!> b <img src=x>"), head_sha=SHA, model="m", run_url="u"
    )
    assert "@th3Wheel" not in body
    assert "@\u200bth3Wheel" in body
    assert "@\u200bsomeone" in body
    assert "`x'.py:3`" in body


def test_long_review_is_cut_to_fit_a_comment() -> None:
    many = [finding(Severity.LOW, f"f{i}.py", description="d" * 3000) for i in range(40)]
    body = render_review(
        ReviewResult(summary="s", findings=many), head_sha=SHA, model="m", run_url="u"
    )
    assert len(body) <= MAX_COMMENT_CHARS
    assert "cut to fit" in body


def test_failure_comment() -> None:
    body = render_failure(head_sha=SHA, reason="quota", run_url="u")
    assert body.startswith(MARKER)
    assert "could not finish: quota" in body


def test_prompt_inlines_small_diff(tmp_path: Path) -> None:
    diff = tmp_path / "pr.diff"
    diff.write_text("+print('hi')\n")
    text = build_prompt(pr("feat: `x` \x1b[31m"), tmp_path, diff)
    assert "<diff>\n+print('hi')" in text
    assert "Title (untrusted): feat: 'x' [31m" in text
    assert "#7 in o/r" in text


def test_prompt_points_at_large_diff(tmp_path: Path) -> None:
    diff = tmp_path / "pr.diff"
    diff.write_text("+" * (MAX_INLINE_DIFF_CHARS + 1))
    text = build_prompt(pr(), tmp_path, diff)
    assert "<diff>" not in text
    assert "too long to include" in text


def test_prompt_for_empty_diff(tmp_path: Path) -> None:
    diff = tmp_path / "pr.diff"
    diff.write_text("")
    assert "The diff is empty" in build_prompt(pr(), tmp_path, diff)

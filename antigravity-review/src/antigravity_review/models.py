"""Structured output the reviewer must return."""

from __future__ import annotations

from enum import StrEnum

import pydantic


class Severity(StrEnum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFO = "info"


SEVERITY_ORDER: tuple[Severity, ...] = (
    Severity.CRITICAL,
    Severity.HIGH,
    Severity.MEDIUM,
    Severity.LOW,
    Severity.INFO,
)


class Finding(pydantic.BaseModel):
    """One problem the reviewer found in the diff."""

    model_config = pydantic.ConfigDict(extra="ignore")

    file: str = pydantic.Field(description="Path of the changed file, relative to the repo root.")
    line: int = pydantic.Field(ge=0, description="Line in the new version of the file, 0 if none.")
    severity: Severity
    category: str = pydantic.Field(
        description="Short label such as security, correctness, error handling, tests, docs."
    )
    description: str = pydantic.Field(description="What is wrong and why it matters.")
    proposed_fix: str = pydantic.Field(default="", description="A concrete fix, if there is one.")


class ReviewResult(pydantic.BaseModel):
    """The whole review: a one-paragraph summary and the findings."""

    model_config = pydantic.ConfigDict(extra="ignore")

    summary: str = pydantic.Field(description="Two or three sentences on what the change does.")
    findings: list[Finding] = pydantic.Field(default_factory=list)

    def sorted_findings(self) -> list[Finding]:
        return sorted(
            self.findings, key=lambda f: (SEVERITY_ORDER.index(f.severity), f.file, f.line)
        )

    def count(self, severity: Severity) -> int:
        return sum(1 for f in self.findings if f.severity is severity)

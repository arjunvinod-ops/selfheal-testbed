"""Data shapes shared by the runners, the gate and both remediation arms."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

CATEGORIES = ("dependency", "configuration", "code", "test_environment", "deployment")


@dataclass
class StepResult:
    name: str
    conclusion: str  # success | failure | skipped | cancelled
    number: int = 0


@dataclass
class JobResult:
    name: str
    conclusion: str
    steps: list[StepResult] = field(default_factory=list)
    log: str = ""


@dataclass
class PipelineRun:
    run_id: str
    url: str
    branch: str
    sha: str
    conclusion: str
    jobs: list[JobResult]
    wall_seconds: float  # push -> completed, measured locally

    def job(self, name: str) -> JobResult | None:
        return next((j for j in self.jobs if j.name == name), None)

    @property
    def full_log(self) -> str:
        return "\n".join(f"=== job: {j.name} ===\n{j.log}" for j in self.jobs)


@dataclass
class FailureEvent:
    run_id: str
    url: str
    branch: str
    sha: str
    failed_job: str
    failed_step: str
    exit_code: int | None
    error_lines: list[str]
    log_excerpt: str
    signature: str
    detect_seconds: float

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Edit:
    path: str
    find: str
    replace: str
    replace_all: bool = False


@dataclass
class Remediation:
    root_cause: str
    category: str
    confidence: float
    edits: list[Edit]
    explanation: str = ""
    used_experience_ids: list[str] = field(default_factory=list)
    llm_seconds: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class GateVerdict:
    passed: bool
    mode: str  # multi | single
    signals: dict[str, bool]
    reasons: list[str]

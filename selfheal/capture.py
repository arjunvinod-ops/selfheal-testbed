"""Turns a failed pipeline run into a structured FailureEvent."""
from __future__ import annotations

import re

from .models import FailureEvent, PipelineRun

TIMESTAMP = re.compile(r"^﻿?\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z ?", re.M)
ANSI = re.compile(r"\x1b?\[[0-9;]*m")
EXIT_CODE = re.compile(r"Process completed with exit code (\d+)")
ERROR_HINT = re.compile(
    r"error|Error|ERROR|FAILED|Traceback|No matching|not found|Exception|refused|failed|unhealthy"
)
TEST_SUMMARY = re.compile(r"(?:\d+ (?:passed|failed|errors?|skipped)(?:, )?)+ in [\d.]+s")


def clean_log(text: str) -> str:
    return TIMESTAMP.sub("", text.replace("\r\n", "\n"))


def failed_step_lines(log: str, max_lines: int = 120) -> list[str]:
    """Lines of the step that failed: from its `##[group]Run` header through the first `##[error]`."""
    lines = clean_log(log).splitlines()
    err = next((i for i, l in enumerate(lines) if l.startswith("##[error]")), None)
    if err is None:
        return lines[-max_lines:]
    start = max((i for i in range(err) if lines[i].startswith("##[group]Run ")), default=0)
    return lines[start:err + 1][-max_lines:]


def output_tail(excerpt: list[str], n: int = 5) -> list[str]:
    """The last n lines the failing command itself printed (after the step's env header, before
    `##[error]`). Messages such as `No module named app.deployer` match none of ERROR_HINT, and
    without them two unrelated failures can share the signature `exit code 1`."""
    end = next((i for i, l in enumerate(excerpt) if l.startswith("##[error]")), len(excerpt))
    start = max((i + 1 for i in range(end) if excerpt[i].startswith("##[endgroup]")), default=0)
    out = [ANSI.sub("", l).strip() for l in excerpt[start:end] if l.strip() and not l.startswith("##[")]
    return out[-n:]


def build_signature(job: str, step: str, excerpt: list[str], errors: list[str]) -> str:
    lines = list(dict.fromkeys(output_tail(excerpt) + [e.strip() for e in errors]))
    return normalize(f"job: {job}\nstep: {step}\n" + "\n".join(lines))


def normalize(text: str) -> str:
    text = re.sub(r"/home/runner/work/[^\s:]+?/", "<repo>/", text)
    text = re.sub(r"[A-Za-z]:\\[^\s:]+\\", "<path>/", text)
    text = re.sub(r"\b[0-9a-f]{7,40}\b", "<hash>", text)
    text = re.sub(r"\bin [\d.]+s\b", "in <t>s", text)
    text = re.sub(r"127\.0\.0\.1:\d+", "127.0.0.1:<port>", text)
    return re.sub(r"[ \t]+", " ", text).strip()


def capture(run: PipelineRun, detect_seconds: float | None = None) -> FailureEvent:
    failed = next((j for j in run.jobs if j.conclusion == "failure"), None)
    job_name = failed.name if failed else "unknown"
    step = next((s.name for s in failed.steps if s.conclusion == "failure"), "unknown") if failed else "unknown"
    excerpt = failed_step_lines(failed.log) if failed else []
    errors = [l for l in excerpt if ERROR_HINT.search(l) and not l.startswith("##[group]")][-15:]
    code = EXIT_CODE.search("\n".join(excerpt))
    signature = build_signature(job_name, step, excerpt, errors)
    return FailureEvent(
        run_id=run.run_id, url=run.url, branch=run.branch, sha=run.sha,
        failed_job=job_name, failed_step=step,
        exit_code=int(code.group(1)) if code else None,
        error_lines=errors, log_excerpt="\n".join(excerpt), signature=signature,
        detect_seconds=run.wall_seconds if detect_seconds is None else detect_seconds,
    )


def pytest_counts(log: str) -> dict[str, int]:
    """Parse the last pytest summary line into {'passed': n, 'failed': n, 'error': n, 'skipped': n}."""
    counts = {"passed": 0, "failed": 0, "error": 0, "skipped": 0}
    summaries = TEST_SUMMARY.findall(clean_log(log))
    if not summaries:
        return counts
    for n, kind in re.findall(r"(\d+) (passed|failed|errors?|skipped)", summaries[-1]):
        counts["error" if kind.startswith("error") else kind] = int(n)
    return counts

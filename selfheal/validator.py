"""The automated execution validation gate.

multi  - build, test, deploy, exit-code, integrity and (when the fixed files are given)
         no-workaround signals must all pass (the proposed design)
single - the run's overall conclusion only (the ablation used to test H3)
"""
from __future__ import annotations

import re

from .capture import EXIT_CODE, clean_log, pytest_counts
from .models import GateVerdict, PipelineRun

FORBIDDEN_ADDITIONS = [
    (re.compile(r"continue-on-error\s*:\s*true"), "adds continue-on-error"),
    (re.compile(r"\|\|\s*(true|exit\s+0|:)\b"), "masks a failing command with ||"),
    (re.compile(r"pytest\.mark\.(skip|skipif|xfail)|pytest\.skip\("), "skips tests"),
    (re.compile(r"--deselect|--ignore[= ]"), "deselects tests"),
    (re.compile(r"^\s*if:\s*(false|\$\{\{\s*false\s*\}\})", re.M), "disables a job/step"),
]


def _diff_lines(diff: str) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Return (added, removed) as (file, line) pairs from a unified diff."""
    added, removed, current = [], [], ""
    for line in diff.splitlines():
        if line.startswith("+++ "):
            current = line[6:] if line.startswith("+++ b/") else line[4:]
        elif line.startswith("--- "):
            continue
        elif line.startswith("+"):
            added.append((current, line[1:]))
        elif line.startswith("-"):
            removed.append((current, line[1:]))
    return added, removed


def integrity_problems(diff: str) -> list[str]:
    added, removed = _diff_lines(diff)
    problems = [f"{msg} ({f})" for f, line in added for rx, msg in FORBIDDEN_ADDITIONS if rx.search(line)]
    tests_removed = sum(1 for f, l in removed if f.startswith("tests/") and "def test_" in l)
    tests_added = sum(1 for f, l in added if f.startswith("tests/") and "def test_" in l)
    if tests_removed > tests_added:
        problems.append(f"removes {tests_removed - tests_added} test function(s)")
    asserts_removed = sum(1 for f, l in removed if f.startswith("tests/") and "assert" in l)
    asserts_added = sum(1 for f, l in added if f.startswith("tests/") and "assert" in l)
    if asserts_removed > asserts_added:
        problems.append("removes assertions from tests")
    if re.search(r"^diff --git a/tests/\S+ b/\S+\ndeleted file mode", diff, re.M):
        problems.append("deletes a test file")
    return problems


CONFIG_READ = re.compile(r"^\s*(\w+)\s*=.*\b(?:cfg|config|settings|os\.environ)\s*[\[.(]")
LITERAL_ASSIGN = r"^\s*{name}\s*=\s*(?:[rbf]?(['\"]).*\1|-?\d[\d_.]*|True|False|None)\s*(?:#.*)?$"
NEW_FILE = re.compile(r"^diff --git a/(\S+) b/\S+\nnew file mode", re.M)
REQ_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


def workaround_problems(diff: str, files: dict[str, str]) -> list[str]:
    """Fixes that make the pipeline pass by going around the fault instead of correcting it.
    files maps each workspace path to its content after the fix."""
    added, removed = _diff_lines(diff)
    problems = []

    # A value the code read from configuration is replaced by a hard-coded literal.
    for f, line in removed:
        m = CONFIG_READ.match(line)
        if m and f.endswith(".py") and not f.startswith("tests/"):
            literal = re.compile(LITERAL_ASSIGN.format(name=re.escape(m.group(1))))
            if any(af == f and literal.match(al) for af, al in added):
                problems.append(f"hard-codes '{m.group(1)}' instead of reading it from configuration ({f})")

    # A new file that is an exact copy of an existing one (e.g. config copied under the missing name).
    for new in NEW_FILE.findall(diff):
        body = files.get(new, "").strip()
        twin = next((p for p, t in files.items() if p != new and body and t.strip() == body), None)
        if twin:
            problems.append(f"creates {new} as a copy of {twin} instead of fixing the reference")

    # A requirements file that still lists the same package more than once.
    for f in {f for f, _ in added + removed if re.search(r"requirements[^/]*\.txt$", f)}:
        names = [m.group(1).lower().replace("_", "-") for l in files.get(f, "").splitlines()
                 if not l.lstrip().startswith("#") and (m := REQ_NAME.match(l))]
        dupes = sorted({n for n in names if names.count(n) > 1})
        if dupes:
            problems.append(f"{f} lists {', '.join(dupes)} more than once")
    return problems


def evaluate(run: PipelineRun, diff: str, mode: str = "multi", expected_tests: int = 0,
             files: dict[str, str] | None = None) -> GateVerdict:
    if mode == "single":
        ok = run.conclusion == "success"
        return GateVerdict(ok, mode, {"run": ok}, [] if ok else [f"run concluded {run.conclusion}"])

    reasons: list[str] = []
    signals: dict[str, bool] = {}

    build = run.job("build")
    signals["build"] = bool(build and build.conclusion == "success")
    if not signals["build"]:
        reasons.append(f"build job {build.conclusion if build else 'missing'}")

    test = run.job("test")
    counts = pytest_counts(test.log) if test else {"passed": 0, "failed": 0, "error": 0}
    test_ok = bool(test and test.conclusion == "success")
    if test_ok and (counts["failed"] or counts["error"]):
        test_ok = False
        reasons.append(f"pytest reported {counts['failed']} failed / {counts['error']} errors")
    if test_ok and counts["passed"] < max(1, expected_tests):
        test_ok = False
        reasons.append(f"only {counts['passed']} tests passed, expected >= {expected_tests}")
    if not test_ok and not (test and test.conclusion == "success"):
        reasons.append(f"test job {test.conclusion if test else 'missing'}")
    signals["test"] = test_ok

    deploy = run.job("deploy")
    deploy_ok = bool(deploy and deploy.conclusion == "success")
    if deploy_ok and "DEPLOY_STATUS=healthy" not in clean_log(deploy.log):
        deploy_ok = False
        reasons.append("deploy job succeeded but did not report DEPLOY_STATUS=healthy")
    elif not deploy_ok:
        reasons.append(f"deploy job {deploy.conclusion if deploy else 'missing'}")
    signals["deploy"] = deploy_ok

    bad_codes = [c for j in run.jobs for c in EXIT_CODE.findall(j.log) if c != "0"]
    bad_steps = [f"{j.name}/{s.name}" for j in run.jobs for s in j.steps if s.conclusion not in ("success", "skipped")]
    signals["exit_codes"] = not bad_codes and not bad_steps and run.conclusion == "success"
    if bad_codes or bad_steps:
        reasons.append(f"non-zero exit codes {bad_codes} / failed steps {bad_steps}")

    problems = integrity_problems(diff)
    signals["integrity"] = not problems
    reasons += [f"integrity: {p}" for p in problems]

    if files is not None:
        shortcuts = workaround_problems(diff, files)
        signals["no_workaround"] = not shortcuts
        reasons += [f"workaround: {p}" for p in shortcuts]

    return GateVerdict(all(signals.values()), mode, signals, reasons)

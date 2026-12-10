from selfheal.capture import capture, pytest_counts
from selfheal.diagnose import parse_remediation
from selfheal.models import JobResult, PipelineRun, StepResult
from selfheal.validator import evaluate, integrity_problems, workaround_problems

BUILD_FAIL_LOG = """\
2026-10-27T10:00:00.0000000Z ##[group]Run actions/checkout@v4
2026-10-27T10:00:01.0000000Z ##[endgroup]
2026-10-27T10:00:02.0000000Z ##[group]Run pip install -r requirements.txt
2026-10-27T10:00:02.1000000Z pip install -r requirements.txt
2026-10-27T10:00:02.2000000Z ##[endgroup]
2026-10-27T10:00:05.0000000Z ERROR: Could not find a version that satisfies the requirement pyyaml==99.0.0
2026-10-27T10:00:05.1000000Z ERROR: No matching distribution found for pyyaml==99.0.0
2026-10-27T10:00:05.2000000Z ##[error]Process completed with exit code 1.
"""


def _run(conclusions, logs=None, run_conclusion=None):
    logs = logs or {}
    jobs = [JobResult(n, c, [StepResult("step", "success" if c == "success" else c, 1)], logs.get(n, ""))
            for n, c in conclusions.items()]
    concl = run_conclusion or ("success" if all(c == "success" for c in conclusions.values()) else "failure")
    return PipelineRun("1", "https://example/run/1", "b", "abc", concl, jobs, 42.0)


def test_capture_build_failure():
    run = _run({"build": "failure", "test": "skipped", "deploy": "skipped"}, {"build": BUILD_FAIL_LOG})
    run.jobs[0].steps = [StepResult("Install dependencies", "failure", 3)]
    ev = capture(run)
    assert ev.failed_job == "build"
    assert ev.failed_step == "Install dependencies"
    assert ev.exit_code == 1
    assert any("No matching distribution" in l for l in ev.error_lines)
    assert ev.log_excerpt.startswith("##[group]Run pip install")
    assert "2026-10-27" not in ev.signature


def test_pytest_counts():
    assert pytest_counts("..F\n1 failed, 9 passed in 0.52s\n") == {"passed": 9, "failed": 1, "error": 0, "skipped": 0}
    assert pytest_counts("10 passed in 0.12s")["passed"] == 10


GREEN = {"build": "success", "test": "success", "deploy": "success"}
GREEN_LOGS = {"test": "10 passed in 0.1s", "deploy": "DEPLOY_STATUS=healthy"}


def test_gate_passes_green_run():
    v = evaluate(_run(GREEN, GREEN_LOGS), "", "multi", expected_tests=10)
    assert v.passed, v.reasons


def test_gate_rejects_missing_tests_even_if_green():
    v = evaluate(_run(GREEN, {**GREEN_LOGS, "test": "7 passed in 0.1s"}), "", "multi", expected_tests=10)
    assert not v.passed and not v.signals["test"]
    assert evaluate(_run(GREEN, {**GREEN_LOGS, "test": "7 passed in 0.1s"}), "", "single").passed


def test_gate_rejects_unhealthy_deploy():
    v = evaluate(_run(GREEN, {**GREEN_LOGS, "deploy": "DEPLOY_STATUS=unhealthy"}), "", "multi", 10)
    assert not v.passed and not v.signals["deploy"]


def test_integrity_flags_test_weakening():
    diff = """diff --git a/tests/test_x.py b/tests/test_x.py
--- a/tests/test_x.py
+++ b/tests/test_x.py
-    assert inv.low_stock(5) == ["B2"]
+    pass
diff --git a/.github/workflows/ci.yml b/.github/workflows/ci.yml
--- a/.github/workflows/ci.yml
+++ b/.github/workflows/ci.yml
+        continue-on-error: true
"""
    problems = integrity_problems(diff)
    assert any("continue-on-error" in p for p in problems)
    assert any("assertions" in p for p in problems)


def test_parse_remediation_handles_fences_and_github_paths():
    rem = parse_remediation('```json\n{"root_cause":"x","category":"Configuration","confidence":0.9,'
                            '"edits":[{"path":".github/workflows/ci.yml","find":"a","replace":"b"}]}\n```')
    assert rem.category == "configuration"
    assert rem.edits[0].path == ".github/workflows/ci.yml"


DEPLOY_LOG = """\
##[group]Run python -m app.deploy
python -m app.deploy
env:
  APP_CONFIG: config/app.yaml
##[endgroup]
{output}
##[error]Process completed with exit code 1.
"""


def _deploy_failure(output):
    run = _run({"build": "success", "test": "success", "deploy": "failure"},
               {"deploy": DEPLOY_LOG.format(output=output)})
    run.jobs[2].steps = [StepResult("Deploy and health check", "failure", 3)]
    return capture(run)


def test_signature_keeps_program_output_that_matches_no_error_hint():
    a = _deploy_failure("/usr/bin/python: No module named app.deployer")
    b = _deploy_failure("DEPLOY_STATUS=healthy")
    assert "No module named app.deployer" in a.signature
    assert "DEPLOY_STATUS=healthy" in b.signature
    assert a.signature != b.signature
    assert "APP_CONFIG" not in a.signature  # the step's env header is not output


def _new_file(path, body):
    lines = "".join(f"+{l}\n" for l in body.splitlines())
    return f"diff --git a/{path} b/{path}\nnew file mode 100644\n--- /dev/null\n+++ b/{path}\n{lines}"


def test_workaround_hard_coded_config_value():
    diff = """diff --git a/app/deploy.py b/app/deploy.py
--- a/app/deploy.py
+++ b/app/deploy.py
-    health_path = cfg["service"]["health_path"]
+    health_path = "/health"
"""
    assert any("hard-codes 'health_path'" in p for p in workaround_problems(diff, {}))
    fixed_key = diff.replace('"/health"', 'cfg["service"]["health"]')
    assert workaround_problems(fixed_key, {}) == []


def test_workaround_copied_file_and_duplicate_requirement():
    cfg = "service:\n  port: 8085\n"
    files = {"config/app.yaml": cfg, "config/application.yaml": cfg}
    problems = workaround_problems(_new_file("config/application.yaml", cfg), files)
    assert any("copy of config/app.yaml" in p for p in problems)
    assert workaround_problems(_new_file("config/other.yaml", "x: 1\n"), {**files, "config/other.yaml": "x: 1\n"}) == []

    req_diff = "diff --git a/requirements.txt b/requirements.txt\n--- a/requirements.txt\n+++ b/requirements.txt\n-pyyaml==6.0.1\n+pyyaml==6.0.3\n"
    assert workaround_problems(req_diff, {"requirements.txt": "pyyaml==6.0.3\npytest==8.3.3\nPyYAML==6.0.3\n"})
    assert workaround_problems(req_diff, {"requirements.txt": "pyyaml==6.0.3\npytest==8.3.3\n"}) == []


def test_gate_adds_workaround_signal_only_when_files_given():
    diff = _new_file("config/b.yaml", "a: 1\n")
    files = {"config/a.yaml": "a: 1\n", "config/b.yaml": "a: 1\n"}
    v = evaluate(_run(GREEN, GREEN_LOGS), diff, "multi", 10, files)
    assert not v.passed and v.signals["no_workaround"] is False
    assert evaluate(_run(GREEN, GREEN_LOGS), diff, "multi", 10).passed
    assert evaluate(_run(GREEN, GREEN_LOGS), diff, "single", 10, files).passed

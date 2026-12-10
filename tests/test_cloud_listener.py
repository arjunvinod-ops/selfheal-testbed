"""Event-driven mode without AWS: fake SQS queue, fake DynamoDB table, fake arm."""
import json
from decimal import Decimal

from selfheal.cloud import Listener, parse_fault_branch, to_dynamo
from selfheal.config import load_config
from selfheal.faults import load_faults
from selfheal.config import path_of
from selfheal.llm import build_llm
from selfheal.models import JobResult, PipelineRun, StepResult

REPO = "owner/selfheal-testbed"


class FakeSQS:
    def __init__(self, bodies):
        self.messages = [{"Body": json.dumps(b), "ReceiptHandle": f"h{i}"} for i, b in enumerate(bodies)]
        self.deleted = []

    def receive_message(self, **kw):
        return {"Messages": [self.messages.pop(0)]} if self.messages else {}

    def delete_message(self, QueueUrl, ReceiptHandle):
        self.deleted.append(ReceiptHandle)


class FakeTable:
    name = "selfheal-results"

    def __init__(self):
        self.items = []

    def put_item(self, Item):
        assert not any(isinstance(v, float) for v in Item.values()), "floats must be Decimals for DynamoDB"
        self.items.append(Item)


class FakeRunner:
    name = "fake"

    def __init__(self):
        self.fetched = []

    def fetch_run(self, run_id):
        self.fetched.append(run_id)
        log = ("##[group]Run pip install -r requirements.txt\n##[endgroup]\n"
               "ERROR: No matching distribution found for yaml\n##[error]Process completed with exit code 1.\n")
        job = JobResult("build", "failure", [StepResult("Install dependencies", "failure", 3)], log)
        run = PipelineRun(str(run_id), f"https://github.com/{REPO}/actions/runs/{run_id}",
                          "sh/live/fault/DEP-11/r1", "abc", "failure", [job], 0.0)
        return run, {"run_started_at": "2026-12-02T11:20:00Z"}


class FakeArm:
    name = "proposed"

    def __init__(self):
        self.calls = []

    def handle(self, ws, event, fault, rep, tag):
        self.calls.append((event.failed_job, fault.id, rep, tag, (ws.path / "requirements.txt").exists()))
        return {"arm": self.name, "fault_id": fault.id, "rep": rep, "correct": True, "false_positive": False,
                "attempts": 1, "reused": False, "detect_s": event.detect_seconds, "validate_s": 47.5}


def _listener(tmp_path, bodies):
    cfg = load_config(overrides={"llm.provider": "mock", "runner.github.repo": REPO,
                                 "paths.results": str(tmp_path / "results"), "paths.state": str(tmp_path / "state"),
                                 "paths.work": str(tmp_path / "work")})
    faults = {f.id: f for f in load_faults(path_of(cfg, "faults"))}
    sqs, table, runner = FakeSQS(bodies), FakeTable(), FakeRunner()
    lst = Listener(cfg, build_llm(cfg), runner, faults, ["proposed"], "live", sqs,
                   "https://sqs.us-east-1.amazonaws.com/1/selfheal-failures", table, echo=lambda *a: None)
    lst.arms = [FakeArm()]
    return lst, sqs, table, runner


def test_parse_fault_branch():
    assert parse_fault_branch("sh/demo-practice/fault/DEP-11/r1") == ("demo-practice", "DEP-11", 1)
    assert parse_fault_branch("sh/live/proposed/DEP-11/r1/a1") is None  # a fix attempt, not a fault
    assert parse_fault_branch("main") is None
    assert parse_fault_branch("") is None


def test_to_dynamo_turns_floats_into_decimals():
    item = to_dynamo({"a": 1.5, "b": [0.25], "c": {"d": 2}, "e": None})
    assert item == {"a": Decimal("1.5"), "b": [Decimal("0.25")], "c": {"d": 2}, "e": None}


def test_fault_failure_is_healed_and_stored(tmp_path):
    body = {"run_id": 46533381632, "branch": "sh/live/fault/DEP-11/r1", "repo": REPO, "url": "u"}
    lst, sqs, table, runner = _listener(tmp_path, [body])
    assert lst.poll(wait=0) == 1
    assert runner.fetched == ["46533381632"]
    failed_job, fault_id, rep, tag, has_files = lst.arms[0].calls[0]
    assert (failed_job, fault_id, rep, tag, has_files) == ("build", "DEP-11", 1, "live", True)
    assert sqs.deleted == ["h0"]
    assert table.items[0]["episode_id"] == "live/DEP-11/r1/proposed/46533381632"
    assert table.items[0]["source"] == "sqs"
    lines = (tmp_path / "results" / "live" / "episodes.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[0])["fault_id"] == "DEP-11"


def test_other_events_are_ignored_but_removed_from_queue(tmp_path):
    bodies = [
        {"run_id": 1, "branch": "sh/live/proposed/DEP-11/r1/a1", "repo": REPO},  # fix attempt failed
        {"run_id": 2, "branch": "sh/live/fault/DEP-11/r1", "repo": "someone/else"},
        {"run_id": 3, "branch": "sh/live/fault/XYZ-99/r1", "repo": REPO},
    ]
    lst, sqs, table, runner = _listener(tmp_path, bodies)
    while lst.poll(wait=0):
        pass
    assert runner.fetched == [] and table.items == [] and lst.arms[0].calls == []
    assert sqs.deleted == ["h0", "h1", "h2"]


def test_same_run_twice_is_healed_once(tmp_path):
    body = {"run_id": 7, "branch": "sh/live/fault/DEP-11/r1", "repo": REPO}
    lst, sqs, table, runner = _listener(tmp_path, [body, body])
    lst.poll(wait=0)
    lst.poll(wait=0)
    assert len(table.items) == 1 and sqs.deleted == ["h0", "h1"]

"""Event-driven mode on AWS.

GitHub webhook (workflow_run) -> API Gateway -> Lambda -> SQS  ... this module ...  -> DynamoDB

`selfheal listen` long-polls the SQS queue. Each message names a failed GitHub Actions run. If the run
is an injected-fault run (branch sh/<tag>/fault/<FAULT>/r<rep>), the listener loads its real logs,
captures the failure and hands it to the chosen arm(s), exactly as the experiment does. The episode
goes to results/<tag>/episodes.jsonl (so `selfheal analyze` works) and to the DynamoDB table.

Failures on any other branch (for example a remediation attempt `sh/<tag>/proposed/...`) are ignored;
otherwise every failed fix attempt would trigger a new heal and the loop would never end.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from .capture import capture
from .config import path_of
from .experiment import build_arms
from .ledger import Ledger
from .workspace import Workspace, remove_tree


def parse_fault_branch(branch: str, prefix: str = "sh") -> tuple[str, str, int] | None:
    """`sh/<tag>/fault/<FAULT>/r<rep>` -> (tag, fault_id, rep); anything else -> None."""
    m = re.fullmatch(rf"{re.escape(prefix)}/(?P<tag>[^/]+)/fault/(?P<fault>[A-Z]+-\d+)/r(?P<rep>\d+)", branch or "")
    return (m["tag"], m["fault"], int(m["rep"])) if m else None


def to_dynamo(value):
    """DynamoDB rejects Python floats; round-trip through JSON turning every float into a Decimal."""
    return json.loads(json.dumps(value, default=str), parse_float=Decimal)


def _ts(text: str | None) -> float | None:
    if not text:
        return None
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()


class Listener:
    def __init__(self, cfg: dict, llm, runner, faults: dict, arm_names: list[str], tag: str,
                 sqs, queue_url: str, table=None, echo=print, keep_work: bool = False):
        self.cfg = cfg
        self.llm = llm
        self.runner = runner
        self.faults = faults
        self.tag = tag
        self.sqs = sqs
        self.queue_url = queue_url
        self.table = table
        self.echo = echo
        self.keep_work = keep_work
        self.prefix = cfg["runner"]["branch_prefix"]
        self.repo = cfg["runner"]["github"]["repo"]
        self.out_dir = path_of(cfg, "results") / tag
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.ledger = Ledger(self.out_dir / "ledger.jsonl")
        self.arms = build_arms(arm_names, cfg, llm, runner, self.ledger, path_of(cfg, "state") / tag)
        meta = self.out_dir / "meta.json"
        if not meta.exists():
            meta.write_text(json.dumps({"tag": tag, "mode": "listen", "llm": llm.name, "embed": llm.embed_name,
                                        "runner": runner.name, "arms": arm_names, "queue": queue_url.rsplit("/", 1)[-1],
                                        "table": getattr(table, "name", None), "config": cfg}, indent=2),
                            encoding="utf-8")
        self.seen: set[str] = set()  # run ids handled in this session (SQS may deliver a message twice)

    def poll(self, wait: int = 20) -> int:
        """One long-poll of the queue; returns how many messages were received."""
        resp = self.sqs.receive_message(QueueUrl=self.queue_url, MaxNumberOfMessages=1,
                                        WaitTimeSeconds=wait, VisibilityTimeout=3600)
        messages = resp.get("Messages", [])
        for msg in messages:
            try:
                self.handle(json.loads(msg["Body"]))
            except Exception as exc:  # a bad message must not stop the listener
                self.echo(f"ERROR {type(exc).__name__}: {exc}")
                self.ledger.log("listen_error", body=msg.get("Body"), error=repr(exc))
            finally:  # handled, ignored or failed: never retry it forever
                self.sqs.delete_message(QueueUrl=self.queue_url, ReceiptHandle=msg["ReceiptHandle"])
        return len(messages)

    def handle(self, body: dict) -> list[dict]:
        received = time.time()
        run_id, branch = str(body.get("run_id")), body.get("branch") or ""
        parsed = parse_fault_branch(branch, self.prefix)
        reason = (
            "other repository" if body.get("repo") != self.repo else
            "already handled" if run_id in self.seen else
            "not a fault branch" if not parsed else
            f"unknown fault {parsed[1]}" if parsed[1] not in self.faults else None
        )
        if reason:
            self.echo(f"[run {run_id}] ignored ({reason}): {branch}")
            self.ledger.log("event_ignored", run_id=run_id, branch=branch, reason=reason)
            return []
        self.seen.add(run_id)
        _, fault_id, rep = parsed
        fault = self.faults[fault_id]
        self.echo(f"[run {run_id}] failure on {branch} -> healing {fault_id}")

        run, raw = self.runner.fetch_run(run_id)
        if run.conclusion == "success":
            self.echo(f"[run {run_id}] run is green now; nothing to heal")
            return []
        created = _ts(raw.get("run_started_at") or raw.get("created_at"))
        # detect = run start -> failure event in hand (pipeline time + webhook/SQS delivery)
        event = capture(run, detect_seconds=(received - created) if created else None)
        self.ledger.log("failure_captured", fault=fault_id, rep=rep, source="sqs", event=event.to_dict())

        ws = Workspace.create(path_of(self.cfg, "testbed"), path_of(self.cfg, "work") / self.tag / f"{fault_id}-r{rep}")
        results = []
        try:
            ws.inject(fault.inject, fault.id)  # same files as the branch that failed
            for arm in self.arms:
                result = arm.handle(ws, event, fault, rep, self.tag)
                result.update(llm=self.llm.name, runner=self.runner.name, tag=self.tag, source="sqs",
                              received_at=received, finished_at=time.time(),
                              episode_id=f"{self.tag}/{fault_id}/r{rep}/{arm.name}/{run_id}")
                with open(self.out_dir / "episodes.jsonl", "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(result) + "\n")
                if self.table is not None:
                    self.table.put_item(Item=to_dynamo(result))
                status = ("correct" if result["correct"] else
                          "FALSE POSITIVE" if result["false_positive"] else "escalated")
                self.echo(f"[{fault_id} r{rep}] {arm.name:16} {status:15} attempts={result['attempts']} "
                          f"reused={result['reused']} -> saved{' to DynamoDB' if self.table is not None else ''}")
                results.append(result)
        finally:
            if not self.keep_work:
                remove_tree(ws.path)
        return results


def inject_and_push(cfg: dict, runner, fault, tag: str, rep: int) -> str:
    """Push a faulty branch and return at once; the failure then reaches the listener through AWS."""
    branch = f"{cfg['runner']['branch_prefix']}/{tag}/fault/{fault.id}/r{rep}"
    ws = Workspace.create(path_of(cfg, "testbed"), path_of(cfg, "work") / tag / f"inject-{fault.id}-r{rep}")
    try:
        ws.inject(fault.inject, fault.id)
        runner.push(ws, branch)
    finally:
        remove_tree(ws.path)
    return branch

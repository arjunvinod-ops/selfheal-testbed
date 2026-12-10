"""Experimental campaign: inject each fault, capture the failure once, hand the same event to every arm."""
from __future__ import annotations

import json
import random
import time
from pathlib import Path

from .arms import ProposedArm, RagBaselineArm
from .capture import capture
from .config import path_of
from .experience import ExperienceRepository, HistoricalKB
from .faults import Fault
from .ledger import Ledger
from .workspace import Workspace, remove_tree

ARMS = ("proposed", "baseline", "proposed_single")


def build_arms(names: list[str], cfg: dict, llm, runner, ledger: Ledger, state_dir: Path) -> list:
    fw, bl = cfg["framework"], cfg["baseline"]
    prefix = cfg["runner"]["branch_prefix"]
    arms = []
    for name in names:
        if name in ("proposed", "proposed_single"):
            repo = ExperienceRepository(state_dir / f"experience_{name}.json", llm)
            arms.append(ProposedArm(
                name, llm, runner, repo, ledger, fw["top_k"], fw["similarity_threshold"],
                fw["max_attempts"], "single" if name == "proposed_single" else "multi", prefix,
            ))
        elif name == "baseline":
            kb = HistoricalKB(path_of(cfg, "historical_incidents"), state_dir, llm)
            arms.append(RagBaselineArm(llm, runner, kb, ledger, bl["top_k"], prefix))
        else:
            raise SystemExit(f"unknown arm {name}; choose from {ARMS}")
    return arms


def run_campaign(cfg: dict, llm, runner, faults: list[Fault], reps: int, arm_names: list[str],
                 seed: int = 0, keep_work: bool = False, tag: str | None = None,
                 echo=print, start_rep: int = 1) -> Path:
    tag = tag or time.strftime("%Y%m%d-%H%M%S")
    out_dir = path_of(cfg, "results") / tag
    out_dir.mkdir(parents=True, exist_ok=True)
    state_dir = path_of(cfg, "state") / tag
    ledger = Ledger(out_dir / "ledger.jsonl")
    arms = build_arms(arm_names, cfg, llm, runner, ledger, state_dir)
    episodes = out_dir / "episodes.jsonl"
    meta_path = out_dir / "meta.json"
    if meta_path.exists():  # resuming into an existing campaign: keep its meta, record the top-up
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta.setdefault("resumes", []).append({
            "at": time.strftime("%Y-%m-%d %H:%M:%S"), "start_rep": start_rep, "reps": reps,
            "arms": arm_names, "faults": [f.id for f in faults]})
    else:
        meta = {"tag": tag, "llm": llm.name, "embed": llm.embed_name, "runner": runner.name,
                "reps": reps, "arms": arm_names, "seed": seed, "faults": [f.id for f in faults],
                "config": cfg}
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")

    # Episodes already in this campaign (e.g. before an interruption) are not run again.
    done = set()
    if episodes.exists():
        for line in episodes.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(line)
                done.add((e["fault_id"], e["rep"], e["arm"]))
            except (json.JSONDecodeError, KeyError):
                continue  # e.g. a half-written last line from a power cut

    rng = random.Random(seed)
    prefix = cfg["runner"]["branch_prefix"]
    for rep in range(start_rep, start_rep + reps):
        order = faults[:]
        rng.shuffle(order)  # randomise fault order per replication so experience accrues in varied orders
        for fault in order:
            if all((fault.id, rep, a.name) in done for a in arms):
                rng.sample(arms, len(arms))  # keep the random stream as in an uninterrupted run
                echo(f"[{fault.id} r{rep}] already done; skipped")
                continue
            ws = Workspace.create(path_of(cfg, "testbed"), path_of(cfg, "work") / tag / f"{fault.id}-r{rep}")
            try:
                ws.inject(fault.inject, fault.id)
                run = runner.run(ws, f"{prefix}/{tag}/fault/{fault.id}/r{rep}")
                if run.conclusion == "success":
                    echo(f"[{fault.id} r{rep}] injection did not break the pipeline; skipped")
                    ledger.log("injection_ineffective", fault=fault.id, rep=rep, run=run.url)
                    continue
                event = capture(run)
                ledger.log("failure_captured", fault=fault.id, rep=rep, event=event.to_dict())
                for arm in rng.sample(arms, len(arms)):  # randomise arm order too
                    if (fault.id, rep, arm.name) in done:
                        continue
                    result = arm.handle(ws, event, fault, rep, tag)
                    result.update(llm=llm.name, runner=runner.name, tag=tag)
                    with open(episodes, "a", encoding="utf-8") as fh:
                        fh.write(json.dumps(result) + "\n")
                    status = ("correct" if result["correct"] else
                              "FALSE POSITIVE" if result["false_positive"] else "escalated")
                    echo(f"[{fault.id} r{rep}] {arm.name:16} {status:15} attempts={result['attempts']} "
                         f"reused={result['reused']} validate={result['validate_s']:.0f}s")
            except Exception as exc:  # keep the campaign going; the ledger records the problem
                if type(exc).__name__ == "QuotaExhausted":
                    echo(f"[{fault.id} r{rep}] STOPPING: {exc}")
                    ledger.log("campaign_aborted", fault=fault.id, rep=rep, error=str(exc))
                    return out_dir
                echo(f"[{fault.id} r{rep}] ERROR {type(exc).__name__}: {exc}")
                ledger.log("episode_error", fault=fault.id, rep=rep, error=repr(exc))
            finally:
                if not keep_work:
                    remove_tree(ws.path)
    return out_dir

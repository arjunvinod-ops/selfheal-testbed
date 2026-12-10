"""The two experimental arms that receive the same failure event.

ProposedArm      retrieve validated experience -> LLM fix -> re-run pipeline -> gate -> store or retry (x3) -> escalate
RagBaselineArm   retrieve static historical incidents -> LLM suggestion -> (simulated engineer review) -> applied once
"""
from __future__ import annotations

import time
from dataclasses import asdict

from . import diagnose
from .capture import capture
from .experience import ExperienceRepository, HistoricalKB
from .faults import Fault, check_truth
from .ledger import Ledger
from .models import FailureEvent, Remediation
from .validator import evaluate
from .workspace import Workspace


def _base_result(arm: str, fault: Fault, rep: int, event: FailureEvent) -> dict:
    return {
        "arm": arm, "fault_id": fault.id, "fault_class": fault.cls, "fault_stage": fault.stage,
        "rep": rep, "failure_run": event.url, "failed_job": event.failed_job,
        "detect_s": event.detect_seconds, "diagnose_s": 0.0, "validate_s": 0.0,
        "tokens_in": 0, "tokens_out": 0, "llm_calls": 0, "attempts": 0, "runs": [],
        "resolved": False, "truth_ok": False, "correct": False, "false_positive": False,
        "escalated": False, "requires_manual_review": False, "category_pred": None,
        "retrieved": 0, "top_similarity": None, "reused": False, "cited_experience": [],
        "experience_id": None, "gate_signals": {}, "gate_reasons": [], "truth_failures": [],
        "fuzzy_edits": 0, "relaxed_edits": [], "unfit_skipped": [],
    }


def _account(result: dict, rem: Remediation) -> None:
    result["diagnose_s"] += rem.llm_seconds
    result["tokens_in"] += rem.tokens_in
    result["tokens_out"] += rem.tokens_out
    result["llm_calls"] += 1
    result["category_pred"] = rem.category


class ProposedArm:
    def __init__(self, name: str, llm, runner, repo: ExperienceRepository, ledger: Ledger,
                 top_k: int, threshold: float, max_attempts: int, gate_mode: str, branch_prefix: str):
        self.name = name
        self.llm = llm
        self.runner = runner
        self.repo = repo
        self.ledger = ledger
        self.top_k = top_k
        self.threshold = threshold
        self.max_attempts = max_attempts
        self.gate_mode = gate_mode
        self.branch_prefix = branch_prefix

    def handle(self, ws: Workspace, event: FailureEvent, fault: Fault, rep: int, tag: str) -> dict:
        result = _base_result(self.name, fault, rep, event)
        expected_tests = ws.baseline_test_count()

        t0 = time.perf_counter()
        ws.reset("fault")
        # Look further than top_k, then drop past fixes whose edits do not fit the current files.
        candidates = self.repo.search(event.signature, self.top_k * 3, self.threshold)
        fitting = [(h, s) for h, s in candidates if all(ws.edit_fits(e) for e in h["edits"])]
        unfit = [(h["id"], round(s, 4)) for h, s in candidates if (h, s) not in fitting]
        hits = fitting[:self.top_k]
        result["diagnose_s"] += time.perf_counter() - t0
        result["retrieved"] = len(hits)
        result["top_similarity"] = hits[0][1] if hits else None
        result["unfit_skipped"] = [i for i, _ in unfit]
        self.ledger.log("retrieval", arm=self.name, fault=fault.id, rep=rep,
                        hits=[(h["id"], round(s, 4)) for h, s in hits], unfit=unfit)

        attempts: list[dict] = []
        for attempt in range(1, self.max_attempts + 1):
            result["attempts"] = attempt
            ws.reset("fault")
            prompt = diagnose.build_prompt(event, ws.snapshot(), hits, "experience", attempts)
            rem, raw = diagnose.propose(self.llm, prompt)
            _account(result, rem)
            result["cited_experience"] = rem.used_experience_ids
            self.ledger.log("llm_call", arm=self.name, fault=fault.id, rep=rep, attempt=attempt,
                            model=self.llm.name, prompt=prompt, response=raw, remediation=rem.to_dict())

            errors = ws.apply_edits(rem.edits) if rem.edits else ["LLM proposed no edits"]
            result["fuzzy_edits"] += len(ws.fuzzy_matches)
            if ws.fuzzy_matches:
                self.ledger.log("fuzzy_match", arm=self.name, fault=fault.id, attempt=attempt, paths=ws.fuzzy_matches)
            result["relaxed_edits"] += ws.relaxed
            if ws.relaxed:
                self.ledger.log("relaxed_edit", arm=self.name, fault=fault.id, attempt=attempt, edits=ws.relaxed)
            if errors:
                self.ledger.log("apply_failed", arm=self.name, fault=fault.id, attempt=attempt, errors=errors)
                attempts.append({"attempt": attempt, "edits": [asdict(e) for e in rem.edits],
                                 "feedback": "edits could not be applied: " + "; ".join(errors)})
                continue

            diff = ws.diff()
            ws.commit(f"selfheal {self.name} attempt {attempt}: {rem.root_cause[:60]}")
            branch = f"{self.branch_prefix}/{tag}/{self.name}/{fault.id}/r{rep}/a{attempt}"
            t0 = time.perf_counter()
            run = self.runner.run(ws, branch)
            result["validate_s"] += time.perf_counter() - t0
            result["runs"].append(run.url)
            verdict = evaluate(run, diff, self.gate_mode, expected_tests, ws.text_files())
            result["gate_signals"], result["gate_reasons"] = verdict.signals, verdict.reasons
            self.ledger.log("validation", arm=self.name, fault=fault.id, rep=rep, attempt=attempt,
                            run=run.url, conclusion=run.conclusion, verdict=asdict(verdict), diff=diff)

            if verdict.passed:
                truth_ok, truth_fail = check_truth(ws.path, fault)
                exp_id = self.repo.add(
                    event.signature, rem.root_cause, rem.category, [asdict(e) for e in rem.edits],
                    {"run": run.url, "signals": verdict.signals, "fault": fault.id},
                )
                self.ledger.log("experience_stored", arm=self.name, fault=fault.id, rep=rep, id=exp_id)
                result.update(resolved=True, truth_ok=truth_ok, correct=truth_ok,
                              false_positive=not truth_ok, truth_failures=truth_fail,
                              experience_id=exp_id, reused=bool(hits))
                return result

            feedback = "; ".join(verdict.reasons)
            if run.conclusion != "success":
                new_failure = capture(run)
                feedback += f"\nNew failure in {new_failure.failed_job}/{new_failure.failed_step}:\n" + \
                    "\n".join(new_failure.log_excerpt.splitlines()[-40:])
            attempts.append({"attempt": attempt, "edits": [asdict(e) for e in rem.edits], "feedback": feedback})

        truth_ok, truth_fail = check_truth(ws.path, fault)
        result.update(escalated=True, truth_ok=truth_ok, truth_failures=truth_fail)
        self.ledger.log("escalated", arm=self.name, fault=fault.id, rep=rep, attempts=len(attempts))
        return result


class RagBaselineArm:
    name = "baseline"

    def __init__(self, llm, runner, kb: HistoricalKB, ledger: Ledger, top_k: int, branch_prefix: str):
        self.llm = llm
        self.runner = runner
        self.kb = kb
        self.ledger = ledger
        self.top_k = top_k
        self.branch_prefix = branch_prefix

    def handle(self, ws: Workspace, event: FailureEvent, fault: Fault, rep: int, tag: str) -> dict:
        result = _base_result(self.name, fault, rep, event)
        result["requires_manual_review"] = True
        result["attempts"] = 1
        ws.reset("fault")

        t0 = time.perf_counter()
        hits = self.kb.search(event.signature, self.top_k)
        result["diagnose_s"] += time.perf_counter() - t0
        result["retrieved"] = len(hits)
        result["top_similarity"] = hits[0][1] if hits else None

        prompt = diagnose.build_prompt(event, ws.snapshot(), hits, "incidents", [])
        rem, raw = diagnose.propose(self.llm, prompt)
        _account(result, rem)
        self.ledger.log("llm_call", arm=self.name, fault=fault.id, rep=rep, attempt=1,
                        model=self.llm.name, prompt=prompt, response=raw, remediation=rem.to_dict())

        # The engineer applies the suggestion once; whether it worked is only known after the next run.
        errors = ws.apply_edits(rem.edits) if rem.edits else ["LLM proposed no edits"]
        result["fuzzy_edits"] += len(ws.fuzzy_matches)
        if ws.fuzzy_matches:
            self.ledger.log("fuzzy_match", arm=self.name, fault=fault.id, attempt=1, paths=ws.fuzzy_matches)
        result["relaxed_edits"] += ws.relaxed
        if ws.relaxed:
            self.ledger.log("relaxed_edit", arm=self.name, fault=fault.id, attempt=1, edits=ws.relaxed)
        if errors:
            self.ledger.log("apply_failed", arm=self.name, fault=fault.id, errors=errors)
            truth_ok, truth_fail = check_truth(ws.path, fault)
            result.update(escalated=True, truth_ok=truth_ok, truth_failures=truth_fail,
                          gate_reasons=errors)
            return result
        diff = ws.diff()
        ws.commit(f"baseline suggestion: {rem.root_cause[:60]}")
        t0 = time.perf_counter()
        run = self.runner.run(ws, f"{self.branch_prefix}/{tag}/{self.name}/{fault.id}/r{rep}/a1")
        result["validate_s"] += time.perf_counter() - t0
        result["runs"].append(run.url)
        verdict = evaluate(run, diff, "multi", ws.baseline_test_count(), ws.text_files())
        truth_ok, truth_fail = check_truth(ws.path, fault)
        self.ledger.log("validation", arm=self.name, fault=fault.id, rep=rep, attempt=1,
                        run=run.url, conclusion=run.conclusion, verdict=asdict(verdict), diff=diff)
        result.update(
            resolved=verdict.passed, truth_ok=truth_ok, correct=verdict.passed and truth_ok,
            false_positive=verdict.passed and not truth_ok, escalated=not verdict.passed,
            truth_failures=truth_fail, gate_signals=verdict.signals, gate_reasons=verdict.reasons,
        )
        return result

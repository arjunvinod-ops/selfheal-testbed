"""Development-only runner that emulates the testbed workflow on this machine.

It reads .github/workflows/ci.yml, runs each job's `run:` steps in a fresh venv with Git Bash,
and writes logs in the same `##[group]` / `##[error]` shape as GitHub Actions so the capture and
validation code is exercised identically. Experiments for the paper should use the GitHub runner.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

import yaml

from ..models import JobResult, PipelineRun, StepResult
from ..workspace import Workspace, remove_tree

SUPPORTED_PYTHON = {"3.9", "3.10", "3.11", "3.12", "3.13", "3.14"}


def _find_bash() -> str:
    git = shutil.which("git")
    if git:
        candidate = Path(git).resolve().parent.parent / "bin" / "bash.exe"
        if candidate.exists():
            return str(candidate)
    return shutil.which("bash") or "bash"


class LocalRunner:
    name = "local"

    def __init__(self, venv_root: Path):
        self.venv_root = Path(venv_root)
        self.bash = _find_bash()

    def check(self) -> str:
        return f"local runner using {self.bash}"

    def run(self, ws: Workspace, branch: str) -> PipelineRun:
        t0 = time.monotonic()
        wf_path = ws.path / ".github" / "workflows" / "ci.yml"
        try:
            wf = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
            jobs_spec = wf["jobs"]
        except Exception as exc:  # broken workflow file: report like GitHub would
            job = JobResult("workflow", "failure", [StepResult("Parse workflow", "failure", 1)],
                            f"##[error]Invalid workflow file: {exc}")
            return PipelineRun(f"local-{uuid.uuid4().hex[:8]}", str(wf_path), branch, ws.head(),
                               "failure", [job], time.monotonic() - t0)
        base_env = {k: str(v) for k, v in (wf.get("env") or {}).items()}
        results: dict[str, JobResult] = {}
        for name in self._order(jobs_spec):
            spec = jobs_spec[name]
            needs = spec.get("needs") or []
            needs = [needs] if isinstance(needs, str) else needs
            if any(results[n].conclusion != "success" for n in needs):
                results[name] = JobResult(name, "skipped")
                continue
            results[name] = self._run_job(ws, name, spec, base_env)
        jobs = list(results.values())
        conclusion = "success" if all(j.conclusion == "success" for j in jobs) else "failure"
        return PipelineRun(f"local-{uuid.uuid4().hex[:8]}", f"local://{ws.path}", branch, ws.head(),
                           conclusion, jobs, time.monotonic() - t0)

    @staticmethod
    def _order(jobs: dict) -> list[str]:
        done, order = set(), []
        while len(order) < len(jobs):
            progressed = False
            for name, spec in jobs.items():
                needs = spec.get("needs") or []
                needs = [needs] if isinstance(needs, str) else needs
                if name not in done and all(n in done for n in needs):
                    done.add(name)
                    order.append(name)
                    progressed = True
            if not progressed:
                order.extend(n for n in jobs if n not in done)
                break
        return order

    def _run_job(self, ws: Workspace, name: str, spec: dict, base_env: dict) -> JobResult:
        venv = self.venv_root / f"{name}-{uuid.uuid4().hex[:8]}"
        log: list[str] = []
        steps: list[StepResult] = []
        env = {**os.environ, **base_env, **{k: str(v) for k, v in (spec.get("env") or {}).items()}}
        env.pop("PYTHONPATH", None)
        conclusion = "success"
        try:
            for i, step in enumerate(spec.get("steps") or [], start=1):
                step_name = step.get("name") or (f"Run {step['uses']}" if "uses" in step else f"Run {step.get('run', '')}")
                if conclusion != "success":
                    steps.append(StepResult(step_name, "skipped", i))
                    continue
                ok = self._run_step(step, ws, venv, env, log)
                steps.append(StepResult(step_name, "success" if ok else "failure", i))
                if not ok:
                    conclusion = "failure"
        finally:
            remove_tree(venv)
        return JobResult(name, conclusion, steps, "\n".join(log))

    def _run_step(self, step: dict, ws: Workspace, venv: Path, env: dict, log: list[str]) -> bool:
        uses = step.get("uses", "")
        if uses.startswith("actions/checkout"):
            log.append(f"##[group]Run {uses}\nChecked out {ws.head()}\n##[endgroup]")
            return True
        if uses.startswith("actions/setup-python"):
            version = str((step.get("with") or {}).get("python-version", ""))
            log.append(f"##[group]Run {uses}\nwith:\n  python-version: {version}\n##[endgroup]")
            if version not in SUPPORTED_PYTHON:
                log.append(f"##[error]The version '{version}' with architecture 'x64' was not found for Ubuntu 24.04.")
                return False
            subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True, capture_output=True)
            scripts = venv / ("Scripts" if os.name == "nt" else "bin")
            env["PATH"] = f"{scripts}{os.pathsep}{env.get('PATH', '')}"
            env["VIRTUAL_ENV"] = str(venv)
            log.append(f"Successfully set up CPython ({version}) [emulated with {sys.version.split()[0]}]")
            return True
        if uses:
            log.append(f"##[group]Run {uses}\n(skipped by local runner)\n##[endgroup]")
            return True
        cmd = step.get("run", "")
        step_env = {**env, **{k: str(v) for k, v in (step.get("env") or {}).items()}}
        log.append(f"##[group]Run {cmd.strip()}")
        log.extend(f"  {k}: {v}" for k, v in (step.get("env") or {}).items())
        log.append("##[endgroup]")
        # A freshly created pip.exe can be briefly locked by antivirus on Windows (exit 126).
        local_cmd = re.sub(r"(?m)^(\s*)pip ", r"\1python -m pip ", cmd)
        proc = subprocess.run([self.bash, "-e", "-c", local_cmd], cwd=ws.path, env=step_env,
                              capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=600)
        output = re.sub(r"\r\n?", "\n", proc.stdout + proc.stderr).rstrip()
        if output:
            log.append(output)
        if proc.returncode != 0:
            log.append(f"##[error]Process completed with exit code {proc.returncode}.")
            return False
        return True

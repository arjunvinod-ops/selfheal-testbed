"""Runs the pipeline on real GitHub Actions: push a branch, wait for the run, download job logs."""
from __future__ import annotations

import time

import requests

from ..models import JobResult, PipelineRun, StepResult
from ..workspace import Workspace

API = "https://api.github.com"


class GitHubActionsRunner:
    name = "github"

    def __init__(self, repo: str, token: str, workflow: str = "ci.yml",
                 poll_interval: int = 10, timeout: int = 1200):
        self.repo = repo
        self.token = token
        self.workflow = workflow
        self.poll_interval = poll_interval
        self.timeout = timeout
        self.http = requests.Session()
        self.http.headers.update({
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        })

    def _get(self, path: str, **params) -> requests.Response:
        for attempt in range(5):
            resp = self.http.get(f"{API}{path}", params=params, timeout=60)
            if resp.status_code in (429, 500, 502, 503, 504):
                time.sleep(2 ** attempt)
                continue
            return resp
        return resp

    def check(self) -> str:
        resp = self._get(f"/repos/{self.repo}")
        if resp.status_code != 200:
            raise RuntimeError(f"cannot access {self.repo}: HTTP {resp.status_code} {resp.text[:200]}")
        perms = resp.json().get("permissions", {})
        return f"repo {self.repo} reachable (push={perms.get('push')})"

    def push(self, ws: Workspace, branch: str) -> None:
        remote = f"https://x-access-token:{self.token}@github.com/{self.repo}.git"
        try:
            ws.git("push", "--force", "--quiet", remote, f"HEAD:refs/heads/{branch}")
        except RuntimeError as exc:
            raise RuntimeError(str(exc).replace(self.token, "***")) from None

    def run(self, ws: Workspace, branch: str) -> PipelineRun:
        sha = ws.head()
        t0 = time.monotonic()
        self.push(ws, branch)
        run = self._wait_for_run(sha, t0)
        run = self._wait_for_completion(run["id"], t0)
        return self._build_run(run, branch, sha, time.monotonic() - t0)

    def fetch_run(self, run_id: int | str) -> tuple[PipelineRun, dict]:
        """Load a run that has already finished (e.g. one reported by the webhook), with its job logs.
        Also returns GitHub's run JSON, for its timestamps."""
        resp = self._get(f"/repos/{self.repo}/actions/runs/{run_id}")
        if resp.status_code != 200:
            raise RuntimeError(f"cannot load run {run_id}: HTTP {resp.status_code}")
        run = resp.json()
        return self._build_run(run, run.get("head_branch") or "", run.get("head_sha") or "", 0.0), run

    def _build_run(self, run: dict, branch: str, sha: str, wall: float) -> PipelineRun:
        jobs_json = self._get(f"/repos/{self.repo}/actions/runs/{run['id']}/jobs", per_page=100).json()
        jobs = [
            JobResult(
                name=j["name"],
                conclusion=j.get("conclusion") or "unknown",
                steps=[StepResult(s["name"], s.get("conclusion") or "unknown", s.get("number", 0))
                       for s in j.get("steps", [])],
                log=self._job_log(j["id"]),
            )
            for j in jobs_json.get("jobs", [])
        ]
        return PipelineRun(
            run_id=str(run["id"]), url=run["html_url"], branch=branch, sha=sha,
            conclusion=run.get("conclusion") or "unknown", jobs=jobs, wall_seconds=wall,
        )

    def _wait_for_run(self, sha: str, t0: float) -> dict:
        while time.monotonic() - t0 < self.timeout:
            resp = self._get(f"/repos/{self.repo}/actions/workflows/{self.workflow}/runs",
                             head_sha=sha, per_page=5)
            if resp.status_code == 200 and resp.json().get("workflow_runs"):
                return resp.json()["workflow_runs"][0]
            time.sleep(self.poll_interval)
        raise TimeoutError(f"no workflow run appeared for {sha}")

    def _wait_for_completion(self, run_id: int, t0: float) -> dict:
        while time.monotonic() - t0 < self.timeout:
            run = self._get(f"/repos/{self.repo}/actions/runs/{run_id}").json()
            if run.get("status") == "completed":
                return run
            time.sleep(self.poll_interval)
        raise TimeoutError(f"run {run_id} did not complete within {self.timeout}s")

    def _job_log(self, job_id: int) -> str:
        # Logs can lag a few seconds behind job completion.
        for _ in range(6):
            resp = self._get(f"/repos/{self.repo}/actions/jobs/{job_id}/logs")
            if resp.status_code == 200:
                return resp.content.decode("utf-8", errors="replace")
            time.sleep(5)
        return ""

    def delete_branches(self, prefix: str) -> int:
        refs = self._get(f"/repos/{self.repo}/git/matching-refs/heads/{prefix}/").json()
        count = 0
        for ref in refs if isinstance(refs, list) else []:
            name = ref["ref"].removeprefix("refs/")
            if self.http.delete(f"{API}/repos/{self.repo}/git/refs/{name}", timeout=60).status_code == 204:
                count += 1
        return count

"""Pipeline runners: real GitHub Actions, or a local emulator for development."""
from __future__ import annotations

import os

from ..config import path_of


def build_runner(cfg: dict):
    mode = cfg["runner"]["mode"]
    if mode == "github":
        from .github import GitHubActionsRunner

        gh = cfg["runner"]["github"]
        token = os.environ.get("GITHUB_TOKEN")
        if not token or not gh["repo"]:
            raise SystemExit("runner.mode=github needs GITHUB_TOKEN and GITHUB_REPO (see .env.example)")
        return GitHubActionsRunner(
            gh["repo"], token, gh["workflow"], gh["poll_interval"], gh["timeout"]
        )
    if mode == "local":
        from .local import LocalRunner

        return LocalRunner(path_of(cfg, "work") / "_venvs")
    raise SystemExit(f"unknown runner.mode: {mode}")

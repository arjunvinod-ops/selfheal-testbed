"""Fault catalog loading and ground-truth checking."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from .models import Edit


@dataclass
class Fault:
    id: str
    cls: str
    stage: str
    severity: str
    description: str
    root_cause: str
    inject: list[Edit]
    truth: list[dict]


def load_faults(path: Path) -> list[Fault]:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return [
        Fault(
            id=f["id"],
            cls=f["class"],
            stage=f["stage"],
            severity=f["severity"],
            description=f["description"],
            root_cause=f["root_cause"],
            inject=[Edit(**e) for e in f["inject"]],
            truth=f["truth"],
        )
        for f in raw
    ]


def check_truth(root: Path, fault: Fault) -> tuple[bool, list[str]]:
    """Return (ok, failures) for the fault's ground-truth regex checks against files under root."""
    failures = []
    for check in fault.truth:
        target = Path(root) / check["path"]
        if not target.exists():
            failures.append(f"{check['path']}: file missing")
            continue
        text = target.read_text(encoding="utf-8")
        if "must_match" in check and not re.search(check["must_match"], text):
            failures.append(f"{check['path']}: expected /{check['must_match']}/")
        if "must_not_match" in check and re.search(check["must_not_match"], text):
            failures.append(f"{check['path']}: unexpected /{check['must_not_match']}/")
    return not failures, failures

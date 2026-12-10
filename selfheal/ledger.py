"""Append-only JSONL audit ledger: every decision, prompt, retrieval and verdict with a timestamp."""
from __future__ import annotations

import json
import time
from pathlib import Path


class Ledger:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def log(self, kind: str, **data) -> None:
        record = {"ts": time.time(), "kind": kind, **data}
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, default=str) + "\n")

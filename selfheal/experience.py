"""Vector-searchable stores: the experience repository and the baseline's historical knowledge base."""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

import numpy as np


def _search(items: list[dict], query: list[float], k: int, threshold: float) -> list[tuple[dict, float]]:
    if not items:
        return []
    matrix = np.array([it["vector"] for it in items], dtype=float)
    q = np.array(query, dtype=float)
    sims = matrix @ q / (np.linalg.norm(matrix, axis=1) * np.linalg.norm(q) + 1e-12)
    order = np.argsort(-sims)[:k]
    return [({k2: v for k2, v in items[i].items() if k2 != "vector"}, float(sims[i]))
            for i in order if sims[i] >= threshold]


class ExperienceRepository:
    """Remediations that passed the validation gate, keyed by an embedding of the failure signature."""

    def __init__(self, path: Path, llm):
        self.path = Path(path)
        self.llm = llm
        if self.path.exists():
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data["embed_model"] != llm.embed_name:
                raise SystemExit(
                    f"{self.path} was built with {data['embed_model']}, not {llm.embed_name}; "
                    "use a different state dir or delete it"
                )
            self.items = data["items"]
        else:
            self.items = []

    def search(self, signature: str, k: int, threshold: float) -> list[tuple[dict, float]]:
        if not self.items:
            return []
        return _search(self.items, self.llm.embed(signature), k, threshold)

    def add(self, signature: str, root_cause: str, category: str, edits: list[dict], evidence: dict) -> str:
        exp_id = f"EXP-{uuid.uuid4().hex[:8]}"
        self.items.append({
            "id": exp_id, "signature": signature, "root_cause": root_cause, "category": category,
            "edits": edits, "evidence": evidence, "created_at": time.time(),
            "vector": self.llm.embed(signature),
        })
        self.save()
        return exp_id

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"embed_model": self.llm.embed_name, "items": self.items}),
                             encoding="utf-8")


class HistoricalKB:
    """Static incident write-ups for the traditional RAG baseline. Embeddings are cached per model."""

    def __init__(self, source: Path, cache_dir: Path, llm):
        self.llm = llm
        incidents = json.loads(Path(source).read_text(encoding="utf-8"))
        cache = Path(cache_dir) / f"kb_{llm.embed_name.replace(':', '_').replace('/', '_')}.json"
        cached = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}
        for inc in incidents:
            text = f"{inc['symptom']}\n{inc['root_cause']}"
            if text not in cached:
                cached[text] = llm.embed(text)
            inc["vector"] = cached[text]
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(cached), encoding="utf-8")
        self.items = incidents

    def search(self, signature: str, k: int) -> list[tuple[dict, float]]:
        return _search(self.items, self.llm.embed(signature), k, threshold=-1.0)

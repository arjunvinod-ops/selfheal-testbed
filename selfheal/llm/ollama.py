"""Local models through an Ollama server."""
from __future__ import annotations

import time

import requests

from . import LLMResponse


class OllamaClient:
    def __init__(self, host: str, model: str, embed_model: str, temperature: float = 0.0):
        self.host = host.rstrip("/")
        self.model = model
        self.embed_model = embed_model
        self.temperature = temperature
        self.name = f"ollama:{model}"
        self.embed_name = f"ollama:{embed_model}"

    def _post(self, path: str, body: dict) -> dict:
        resp = requests.post(f"{self.host}{path}", json=body, timeout=600)
        if resp.status_code != 200:
            raise RuntimeError(f"Ollama HTTP {resp.status_code}: {resp.text[:500]}")
        return resp.json()

    def complete(self, system: str, prompt: str) -> LLMResponse:
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            "stream": False,
            "format": "json",
            "options": {"temperature": self.temperature, "num_ctx": 16384},
        }
        t0 = time.perf_counter()
        data = self._post("/api/chat", body)
        return LLMResponse(
            text=data["message"]["content"],
            tokens_in=data.get("prompt_eval_count", 0),
            tokens_out=data.get("eval_count", 0),
            seconds=time.perf_counter() - t0,
        )

    def embed(self, text: str) -> list[float]:
        return self._post("/api/embed", {"model": self.embed_model, "input": text})["embeddings"][0]

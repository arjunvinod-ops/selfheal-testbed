"""Google Gemini via the Generative Language REST API."""
from __future__ import annotations

import time

import requests

from . import LLMResponse

BASE = "https://generativelanguage.googleapis.com/v1beta"


class QuotaExhausted(RuntimeError):
    """Daily quota used up; retrying within this campaign is pointless."""


class GeminiClient:
    def __init__(self, api_key: str, model: str, embed_model: str, temperature: float = 0.0):
        self.model = model
        self.embed_model = embed_model
        self.temperature = temperature
        self.name = f"gemini:{model}"
        self.embed_name = f"gemini:{embed_model}"
        self.http = requests.Session()
        self.http.headers.update({"x-goog-api-key": api_key, "Content-Type": "application/json"})

    def _post(self, url: str, body: dict) -> dict:
        for attempt in range(6):
            try:
                resp = self.http.post(url, json=body, timeout=180)
            except (requests.Timeout, requests.ConnectionError):
                if attempt == 5:
                    raise
                time.sleep(min(60, 2 ** attempt * 2))
                continue
            if resp.status_code == 429 and "PerDay" in resp.text:
                raise QuotaExhausted(f"Gemini daily quota exhausted: {resp.json()['error']['message'][:400]}")
            if resp.status_code in (429, 500, 502, 503, 504):
                time.sleep(min(60, 2 ** attempt * 2))
                continue
            if resp.status_code != 200:
                raise RuntimeError(f"Gemini HTTP {resp.status_code}: {resp.text[:500]}")
            return resp.json()
        raise RuntimeError(f"Gemini kept failing: HTTP {resp.status_code}: {resp.text[:300]}")

    def complete(self, system: str, prompt: str) -> LLMResponse:
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": self.temperature, "responseMimeType": "application/json"},
        }
        t0 = time.perf_counter()
        data = self._post(f"{BASE}/models/{self.model}:generateContent", body)
        seconds = time.perf_counter() - t0
        candidates = data.get("candidates") or []
        if not candidates:
            raise RuntimeError(f"Gemini returned no candidates: {str(data)[:300]}")
        parts = candidates[0].get("content", {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        usage = data.get("usageMetadata", {})
        return LLMResponse(
            text=text,
            tokens_in=usage.get("promptTokenCount", 0),
            tokens_out=usage.get("candidatesTokenCount", 0) + usage.get("thoughtsTokenCount", 0),
            seconds=seconds,
        )

    def embed(self, text: str) -> list[float]:
        body = {"model": f"models/{self.embed_model}", "content": {"parts": [{"text": text}]}}
        data = self._post(f"{BASE}/models/{self.embed_model}:embedContent", body)
        return data["embedding"]["values"]

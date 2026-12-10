"""LLM clients. Each exposes complete(system, prompt) -> LLMResponse and embed(text) -> list[float]."""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass
class LLMResponse:
    text: str
    tokens_in: int = 0
    tokens_out: int = 0
    seconds: float = 0.0


def build_llm(cfg: dict):
    llm = cfg["llm"]
    provider = llm["provider"]
    if provider == "gemini":
        from .gemini import GeminiClient

        key = os.environ.get("GEMINI_API_KEY")
        if not key:
            raise SystemExit("llm.provider=gemini needs GEMINI_API_KEY (see .env.example)")
        g = llm["gemini"]
        return GeminiClient(key, g["model"], g["embed_model"], llm["temperature"])
    if provider == "ollama":
        from .ollama import OllamaClient

        o = llm["ollama"]
        return OllamaClient(o["host"], o["model"], o["embed_model"], llm["temperature"])
    if provider == "mock":
        from .mock import MockClient

        return MockClient()
    raise SystemExit(f"unknown llm.provider: {provider}")

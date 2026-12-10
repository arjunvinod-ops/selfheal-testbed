"""Offline stand-in for an LLM, for wiring tests only (never for reported results).

It pattern-matches a few well-known error messages in the prompt and returns canned edits;
anything else gets an empty remediation, which the framework escalates. Embeddings are a
hashed bag of words so similarity search still behaves sensibly.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import math
import re

from . import LLMResponse

KNOWN_VERSIONS = {"pyyaml": "6.0.2", "pytest": "8.3.3"}


def _result(category, root_cause, edits):
    return {"root_cause": root_cause, "category": category, "confidence": 0.6,
            "used_experience_ids": [], "edits": edits, "explanation": "mock rule"}


class MockClient:
    name = "mock"
    embed_name = "mock:hash-bow-256"

    def complete(self, system: str, prompt: str) -> LLMResponse:
        failure = prompt.split("## Repository files", 1)[0]
        out = _result("code", "unknown (mock has no rule)", [])
        if m := re.search(r"No matching distribution found for ([\w.-]+)==([\w.]+)", failure):
            pkg, ver = m.groups()
            good = difflib.get_close_matches(pkg.lower(), KNOWN_VERSIONS, n=1, cutoff=0.6)
            if good:
                name = good[0]
                out = _result("dependency", f"{pkg}=={ver} cannot be installed",
                              [{"path": "requirements.txt", "find": f"{pkg}=={ver}",
                                "replace": f"{name}=={KNOWN_VERSIONS[name]}"}])
        elif "No module named 'yaml'" in failure:
            out = _result("dependency", "pyyaml missing from requirements",
                          [{"path": "requirements.txt", "find": "pytest==",
                            "replace": "pyyaml==6.0.2\npytest=="}])
        elif m := re.search(r"The version '([^']+)' with architecture", failure):
            out = _result("configuration", f"Python {m.group(1)} is not available",
                          [{"path": ".github/workflows/ci.yml", "find": f'python-version: "{m.group(1)}"',
                            "replace": 'python-version: "3.12"', "replace_all": True}])
        text = json.dumps(out)
        return LLMResponse(text, tokens_in=len(prompt) // 4, tokens_out=len(text) // 4, seconds=0.0)

    def embed(self, text: str) -> list[float]:
        vec = [0.0] * 256
        for tok in re.findall(r"[a-z_]{3,}", text.lower()):
            vec[int(hashlib.md5(tok.encode()).hexdigest(), 16) % 256] += 1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

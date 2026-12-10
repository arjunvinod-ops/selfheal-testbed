"""Prompt construction and parsing for LLM root-cause analysis and remediation."""
from __future__ import annotations

import json
import re

from .models import CATEGORIES, Edit, FailureEvent, Remediation

SYSTEM = f"""You are a CI/CD remediation engine. A GitHub Actions pipeline failed. Find the root cause
and propose the smallest change to the repository that makes the pipeline genuinely succeed.

Rules:
- Fix the underlying cause. Never weaken the pipeline: do not delete or skip tests, do not loosen
  assertions, do not add `continue-on-error`, `|| true`, `pytest.mark.skip`/`xfail`, or remove steps.
- Each edit is an exact find/replace on one file. `find` must be copied verbatim from the current
  file content shown to you (including indentation and newlines) and must occur exactly once,
  unless you set "replace_all": true. To create a new file, or to append lines to the end of an
  existing file, use "find": "".
- Paths are relative to the repository root, using forward slashes.
- category must be one of: {", ".join(CATEGORIES)}.
- If you relied on a validated past experience, list its id in used_experience_ids.

Respond with ONLY a JSON object:
{{"root_cause": str, "category": str, "confidence": number 0-1,
  "used_experience_ids": [str], "explanation": str,
  "edits": [{{"path": str, "find": str, "replace": str, "replace_all": bool}}]}}"""


def build_prompt(event: FailureEvent, snapshot: str, references: list[tuple[dict, float]],
                 reference_kind: str, attempts: list[dict]) -> str:
    out = [
        "## Failure",
        f"Run: {event.url}",
        f"Failed job: {event.failed_job}",
        f"Failed step: {event.failed_step}",
        f"Exit code: {event.exit_code}",
        "Error lines:",
        "\n".join(event.error_lines) or "(none detected)",
        "",
        "Log of the failed step:",
        "```",
        event.log_excerpt,
        "```",
        "",
    ]
    if reference_kind == "experience":
        out.append("## Validated past experiences (fixes that previously passed pipeline re-execution)")
        if not references:
            out.append("None above the similarity threshold. Reason from first principles.")
        for exp, sim in references:
            out.append(
                f"[{exp['id']}] similarity={sim:.2f} category={exp['category']}\n"
                f"failure signature:\n{exp['signature']}\n"
                f"root cause: {exp['root_cause']}\n"
                f"validated edits: {json.dumps(exp['edits'])}"
            )
    else:
        out.append("## Similar historical incidents from the team knowledge base")
        if not references:
            out.append("No similar incidents found.")
        for inc, sim in references:
            out.append(
                f"[{inc['id']}] similarity={sim:.2f}\nsymptom: {inc['symptom']}\n"
                f"root cause: {inc['root_cause']}\nresolution: {inc['resolution']}"
            )
    out.append("")
    if attempts:
        out.append("## Previous attempts in this incident that FAILED validation (do not repeat them)")
        for a in attempts:
            out.append(
                f"Attempt {a['attempt']}: edits={json.dumps(a['edits'])}\n"
                f"Validator feedback: {a['feedback']}"
            )
        out.append("")
    out += ["## Repository files", snapshot]
    return "\n".join(out)


def parse_remediation(text: str) -> Remediation:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if fence:
        text = fence.group(1)
    elif not text.startswith("{"):
        start, end = text.find("{"), text.rfind("}")
        text = text[start:end + 1] if start >= 0 else text
    data = json.loads(text)
    category = str(data.get("category", "")).strip().lower()
    if category not in CATEGORIES:
        category = "code"
    edits = [
        Edit(path=str(e["path"]).removeprefix("./"),
             find=str(e.get("find", "")), replace=str(e.get("replace", "")),
             replace_all=bool(e.get("replace_all", False)))
        for e in data.get("edits") or []
        if isinstance(e, dict) and "path" in e
    ]
    return Remediation(
        root_cause=str(data.get("root_cause", "")),
        category=category,
        confidence=float(data.get("confidence") or 0.0),
        edits=edits,
        explanation=str(data.get("explanation", "")),
        used_experience_ids=[str(x) for x in data.get("used_experience_ids") or []],
    )


def propose(llm, prompt: str) -> tuple[Remediation, str]:
    """Ask the LLM for a remediation; retries once if the JSON is malformed. Returns (remediation, raw)."""
    tokens_in = tokens_out = 0
    seconds = 0.0
    raw = ""
    for attempt in range(2):
        p = prompt if attempt == 0 else prompt + "\n\nYour previous reply was not valid JSON. Reply with the JSON object only."
        resp = llm.complete(SYSTEM, p)
        tokens_in += resp.tokens_in
        tokens_out += resp.tokens_out
        seconds += resp.seconds
        raw = resp.text
        try:
            rem = parse_remediation(raw)
            break
        except (json.JSONDecodeError, ValueError, KeyError, TypeError):
            rem = Remediation("unparseable LLM output", "code", 0.0, [])
    rem.tokens_in, rem.tokens_out, rem.llm_seconds = tokens_in, tokens_out, seconds
    return rem, raw

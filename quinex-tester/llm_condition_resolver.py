"""Optional Bailian/DashScope LLM resolver for claim conditions."""
from __future__ import annotations

import json
import os
from typing import Any

import requests


BAILIAN_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
DEFAULT_MODEL = "qwen-plus"


def resolve_conditions_with_llm(
    claims: list[dict[str, Any]],
    full_text: str,
    candidate_conditions: list[str],
    *,
    model: str | None = None,
) -> list[dict[str, Any]]:
    """Ask an LLM to select the most likely condition for each claim.

    The LLM is deliberately constrained to choose from candidate_conditions or
    "unknown". It does not decide numeric consistency.
    """
    api_key = os.getenv("DASHSCOPE_API_KEY")
    if not api_key:
        raise RuntimeError("Missing DASHSCOPE_API_KEY environment variable.")

    if not candidate_conditions:
        return claims

    resolved = []
    for claim in claims:
        if claim.get("extraction_issue") or claim.get("value") is None:
            resolved.append(claim)
            continue
        if claim.get("condition_source") == "respectively":
            updated = dict(claim)
            updated["condition_confidence"] = 1.0
            updated["llm_evidence"] = "Condition assigned deterministically from a respectively list."
            updated["needs_review"] = False
            resolved.append(updated)
            continue

        llm_result = _resolve_one_claim(
            claim,
            full_text=full_text,
            candidate_conditions=candidate_conditions,
            api_key=api_key,
            model=model or os.getenv("BAILIAN_MODEL") or DEFAULT_MODEL,
        )
        updated = dict(claim)
        condition = llm_result.get("condition")
        if condition and condition != "unknown":
            updated["condition"] = condition
            updated["condition_source"] = "llm"
        else:
            updated["condition_source"] = updated.get("condition_source") or "rule"

        updated["condition_confidence"] = llm_result.get("confidence")
        updated["llm_evidence"] = llm_result.get("evidence")
        updated["needs_review"] = bool(llm_result.get("needs_review"))
        resolved.append(updated)

    return resolved


def collect_candidate_conditions(*texts: str, claims: list[dict[str, Any]] | None = None) -> list[str]:
    """Collect known canonical conditions from text and current rule outputs."""
    from claim_compare import CONDITION_ALIASES

    combined = " ".join(texts).lower()
    candidates = []

    for phrase, canonical in CONDITION_ALIASES.items():
        start = combined.find(phrase)
        if start >= 0:
            candidates.append((start, start + len(phrase), phrase, canonical))

    candidates.sort(key=lambda item: (item[1] - item[0]), reverse=True)
    selected: list[tuple[int, int, str]] = []
    found: list[str] = []
    for start, end, _, canonical in candidates:
        overlaps = any(not (end <= s or start >= e) for s, e, _ in selected)
        if overlaps or canonical in found:
            continue
        selected.append((start, end, canonical))
        found.append(canonical)

    selected.sort(key=lambda item: item[0])
    found = [canonical for _, _, canonical in selected]

    for claim in claims or []:
        condition = claim.get("condition")
        if condition and condition not in found:
            found.append(condition)

    return found


def _resolve_one_claim(
    claim: dict[str, Any],
    *,
    full_text: str,
    candidate_conditions: list[str],
    api_key: str,
    model: str,
) -> dict[str, Any]:
    payload = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are a scientific-paper numeric-claim normalizer. "
                    "Your only task is to choose which experimental condition "
                    "a numeric claim belongs to. You must output strict JSON."
                ),
            },
            {
                "role": "user",
                "content": _build_prompt(claim, full_text, candidate_conditions),
            },
        ],
        "temperature": 0,
        "response_format": {"type": "json_object"},
    }

    response = requests.post(
        f"{BAILIAN_BASE_URL}/chat/completions",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=45,
    )
    response.raise_for_status()
    content = response.json()["choices"][0]["message"]["content"]
    result = json.loads(content)

    condition = result.get("condition")
    if condition not in candidate_conditions and condition != "unknown":
        result["condition"] = "unknown"
        result["needs_review"] = True
    return result


def _build_prompt(
    claim: dict[str, Any],
    full_text: str,
    candidate_conditions: list[str],
) -> str:
    local_context = claim.get("source_window") or claim.get("evidence") or full_text[:1200]
    compact_claim = {
        "value": claim.get("value"),
        "unit": claim.get("unit"),
        "raw_value": claim.get("raw_value"),
        "entity": claim.get("entity"),
        "property": claim.get("property"),
        "current_condition": claim.get("condition"),
        "material": claim.get("material"),
        "modifier": claim.get("modifier"),
    }

    return (
        "Given the numeric claim, local source context, and candidate conditions, "
        "choose the single best condition for the numeric claim.\n\n"
        "Rules:\n"
        "- Choose only one value from candidate_conditions, or \"unknown\".\n"
        "- Do not judge whether two numbers are consistent.\n"
        "- Prefer the condition directly governing the reported numeric value.\n"
        "- If a sentence says parameters of one treatment resulted in a value, "
        "assign the value to that treatment.\n\n"
        f"candidate_conditions: {json.dumps(candidate_conditions, ensure_ascii=False)}\n\n"
        f"numeric_claim: {json.dumps(compact_claim, ensure_ascii=False)}\n\n"
        f"local_context: {local_context}\n\n"
        "Return strict JSON with this schema:\n"
        "{\n"
        '  "condition": "one candidate condition or unknown",\n'
        '  "confidence": 0.0,\n'
        '  "evidence": "short explanation using the source text",\n'
        '  "needs_review": false\n'
        "}"
    )

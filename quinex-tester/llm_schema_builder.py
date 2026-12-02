"""Build paper-specific canonical schemas with Bailian/DashScope."""
from __future__ import annotations

import json
import os
from typing import Any

import requests

from llm_condition_resolver import BAILIAN_BASE_URL, DEFAULT_MODEL


EMPTY_SCHEMA = {
    "conditions": [],
    "materials": [],
    "properties": [],
    "modifiers": [],
}


def build_schema_with_llm(
    text_a: str,
    text_b: str,
    raw_a: list[dict[str, Any]],
    raw_b: list[dict[str, Any]],
    *,
    model: str | None = None,
) -> dict[str, Any]:
    """Ask the LLM to build a document-specific canonical schema.

    This step discovers candidate experimental conditions and alias mappings
    before per-claim condition attribution.
    """
    api_key = os.getenv("DASHSCOPE_API_KEY")
    if not api_key:
        raise RuntimeError("Missing DASHSCOPE_API_KEY environment variable.")

    payload = {
        "model": model or os.getenv("BAILIAN_MODEL") or DEFAULT_MODEL,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You build canonical schemas for scientific numeric-claim "
                    "comparison. Extract only terms needed to compare numeric "
                    "claims. Output strict JSON."
                ),
            },
            {
                "role": "user",
                "content": _build_schema_prompt(text_a, text_b, raw_a, raw_b),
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
        timeout=60,
    )
    response.raise_for_status()
    content = response.json()["choices"][0]["message"]["content"]
    return _sanitize_schema(json.loads(content))


def merge_rule_and_llm_schema(rule_conditions: list[str], llm_schema: dict[str, Any] | None) -> dict[str, Any]:
    """Combine rule candidates with the LLM schema for robust fallback."""
    schema = _sanitize_schema(llm_schema or EMPTY_SCHEMA)
    known = {item["canonical"] for item in schema["conditions"]}
    for condition in rule_conditions:
        if condition and condition not in known:
            schema["conditions"].append({
                "canonical": condition,
                "aliases": [condition],
                "type": "unknown",
                "evidence": "rule candidate",
            })
            known.add(condition)
    schema["conditions"] = _prune_broad_conditions(schema["conditions"])
    return schema


def schema_condition_names(schema: dict[str, Any]) -> list[str]:
    return [item["canonical"] for item in schema.get("conditions", []) if item.get("canonical")]


def apply_schema_to_claims(claims: list[dict[str, Any]], schema: dict[str, Any]) -> list[dict[str, Any]]:
    """Normalize claim fields with a paper-specific schema."""
    normalized = []
    for claim in claims:
        updated = dict(claim)
        for schema_key, claim_key in (
            ("conditions", "condition"),
            ("materials", "material"),
            ("properties", "property"),
            ("modifiers", "modifier"),
        ):
            if claim_key == "condition" and updated.get("condition_source") == "respectively":
                continue
            current = updated.get(claim_key)
            text = " ".join(
                str(part or "")
                for part in (
                    current,
                    updated.get("entity"),
                    updated.get("property"),
                    updated.get("evidence"),
                    updated.get("source_window"),
                )
            )
            canonical = _canonical_from_schema(text, schema.get(schema_key, []))
            if canonical:
                updated[claim_key] = canonical
                if claim_key == "condition" and updated.get("condition_source") != "llm":
                    updated["condition_source"] = "schema"
        normalized.append(updated)
    return normalized


def _prune_broad_conditions(conditions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop broad duplicate conditions when a more specific condition exists."""
    canonicals = {item.get("canonical") for item in conditions}
    broad_to_specific = {
        "plasma treatment": "optimal plasma treatment",
        "laser treatment": "optimal laser treatment",
    }
    return [
        item for item in conditions
        if broad_to_specific.get(item.get("canonical")) not in canonicals
    ]


def _canonical_from_schema(text: str, items: list[dict[str, Any]]) -> str | None:
    lowered = text.lower()
    best: tuple[int, str] | None = None
    for item in items:
        canonical = item.get("canonical")
        aliases = [canonical, *(item.get("aliases") or [])]
        for alias in aliases:
            if not alias:
                continue
            alias_l = str(alias).lower()
            if alias_l in lowered:
                rank = len(alias_l)
                if best is None or rank > best[0]:
                    best = (rank, canonical)
    return best[1] if best else None


def _build_schema_prompt(
    text_a: str,
    text_b: str,
    raw_a: list[dict[str, Any]],
    raw_b: list[dict[str, Any]],
) -> str:
    compact_raw = {
        "A": _compact_raw(raw_a),
        "B": _compact_raw(raw_b),
    }
    return (
        "Extract a paper-specific canonical schema for comparing numeric claims.\n\n"
        "Focus on:\n"
        "- experimental conditions or treatment groups\n"
        "- materials or measured objects\n"
        "- measured properties\n"
        "- statistical modifiers such as average, maximum, minimum\n\n"
        "Do not include numeric values, units, methods, or generic words as conditions.\n"
        "Merge aliases that refer to the same concept.\n\n"
        f"text_A:\n{text_a[:3500]}\n\n"
        f"text_B:\n{text_b[:3500]}\n\n"
        f"quinex_outputs:\n{json.dumps(compact_raw, ensure_ascii=False)}\n\n"
        "Return strict JSON with this schema:\n"
        "{\n"
        '  "conditions": [\n'
        '    {"canonical": "...", "aliases": ["..."], "type": "treatment|aging|temperature|other", "evidence": "..."}\n'
        "  ],\n"
        '  "materials": [\n'
        '    {"canonical": "...", "aliases": ["..."], "evidence": "..."}\n'
        "  ],\n"
        '  "properties": [\n'
        '    {"canonical": "...", "aliases": ["..."], "evidence": "..."}\n'
        "  ],\n"
        '  "modifiers": [\n'
        '    {"canonical": "...", "aliases": ["..."], "evidence": "..."}\n'
        "  ]\n"
        "}"
    )


def _compact_raw(raw_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    keys = (
        "raw_value",
        "normalized_value",
        "normalized_unit",
        "entity",
        "property",
        "measurement_type",
        "qualifier",
        "determination_method",
        "statement_type",
    )
    return [{key: item.get(key) for key in keys} for item in raw_items[:30]]


def _sanitize_schema(schema: dict[str, Any]) -> dict[str, Any]:
    clean = {}
    for key in EMPTY_SCHEMA:
        clean[key] = []
        value = schema.get(key, [])
        if not isinstance(value, list):
            continue
        seen = set()
        for item in value:
            if not isinstance(item, dict):
                continue
            canonical = str(item.get("canonical") or "").strip()
            if not canonical or canonical.lower() in seen:
                continue
            aliases = item.get("aliases") or []
            if not isinstance(aliases, list):
                aliases = []
            clean[key].append({
                "canonical": canonical,
                "aliases": [str(alias).strip() for alias in aliases if str(alias).strip()],
                "type": str(item.get("type") or "").strip(),
                "evidence": str(item.get("evidence") or "").strip(),
            })
            seen.add(canonical.lower())
    return clean

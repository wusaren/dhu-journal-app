"""Claim normalization and comparison helpers for Quinex outputs."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import math
import re
from typing import Any
from duration_units import MS_PER_UNIT, as_ms


PROPERTY_ALIASES = {
    "average peel strengths": "average peel strength",
    "average peel strength": "average peel strength",
    "peel strengths": "peel strength",
    "peel strength": "peel strength",
    "laser scanning line spacing": "laser scanning line spacing",
    "laser scanning rate": "laser scanning rate",
    "laser frequency": "laser frequency",
    "gas flow rate": "gas flow rate",
    "processing distance": "processing distance",
    "processing time": "processing time",
}

CONDITION_ALIASES = {
    "untreated": "untreated",
    "without treatment": "untreated",
    "optimal plasma processing parameters": "optimal plasma treatment",
    "optimal plasma treatment": "optimal plasma treatment",
    "plasma treatment": "plasma treatment",
    "optimal laser processing parameters": "optimal laser treatment",
    "optimal laser treatment": "optimal laser treatment",
    "laser treatment": "laser treatment",
    "laser-plasma co-treatment": "laser-plasma co-treatment",
    "laser plasma co-treatment": "laser-plasma co-treatment",
    "laser and plasma processing parameters": "laser-plasma co-treatment",
    "optimal laser-plasma co-treatment condition": "laser-plasma co-treatment",
}

MATERIAL_ALIASES = {
    "aa 6061": "AA 6061",
    "aa6061": "AA 6061",
    "6061 aluminum alloy": "AA 6061",
    "aluminum alloy (aa 6061)": "AA 6061",
    "cfrp-aa 6061": "CFRP-AA 6061",
    "cfrp/aa 6061": "CFRP-AA 6061",
    "cfrp-aluminum": "CFRP-AA 6061",
}

MODIFIER_ALIASES = {
    "average": "average",
    "mean": "average",
    "maximum": "maximum",
    "minimum": "minimum",
    "max": "maximum",
    "min": "minimum",
}


@dataclass
class Claim:
    index: int
    source: str
    raw_value: str | None
    value: float | None
    unit: str
    entity: str
    property: str
    material: str | None
    measured_object: str | None
    condition: str | None
    modifier: str | None
    method: str | None
    statement_type: str | None
    evidence: str
    source_window: str
    condition_source: str
    condition_confidence: float | None = None
    llm_evidence: str | None = None
    needs_review: bool = False
    extraction_issue: str | None = None


def normalize_claims(raw_items: list[dict[str, Any]], full_text: str, source: str) -> list[dict[str, Any]]:
    """Convert Quinex extraction rows into stable comparison claims."""
    inferred_conditions = _extract_respectively_conditions(full_text)
    list_items = [item for item in raw_items if item.get("statement_type") == "list"]
    can_assign_list_conditions = inferred_conditions and len(inferred_conditions) == len(list_items)
    list_position = 0
    claims: list[Claim] = []

    for index, item in enumerate(raw_items):
        value = _to_float(item.get("normalized_value"))
        unit = _clean_unit(item.get("normalized_unit") or "")
        entity = _clean_text(item.get("entity"))
        prop = _canonical_from_aliases(item.get("property"), PROPERTY_ALIASES, fallback_to_text=True)
        source_window = _source_window_for_item(item, full_text)
        context = " ".join(
            [
                *(
                    _clean_text(item.get(key))
                    for key in (
                        "entity",
                        "property",
                        "measurement_type",
                        "spatial_scope",
                        "temporal_scope",
                        "determination_method",
                        "qualifier",
                    )
                ),
                source_window,
            ]
        )

        condition = _canonical_from_aliases(context, CONDITION_ALIASES)
        condition_source = "rule" if condition else "none"
        if item.get("statement_type") == "list" and can_assign_list_conditions:
            condition = inferred_conditions[list_position]
            list_position += 1
            condition_source = "respectively"

        material = _canonical_from_aliases(context, MATERIAL_ALIASES)
        method = _clean_text(item.get("determination_method")) or None
        claim = Claim(
            index=index,
            source=source,
            raw_value=item.get("raw_value"),
            value=value,
            unit=unit,
            entity=entity,
            property=prop,
            material=material,
            measured_object=entity or material,
            condition=condition,
            modifier=_canonical_from_aliases(context, MODIFIER_ALIASES),
            method=method,
            statement_type=item.get("statement_type"),
            evidence=context,
            source_window=source_window,
            condition_source=condition_source,
            extraction_issue=_detect_extraction_issue(item, value, unit, prop),
        )
        claims.append(claim)

    return [asdict(claim) for claim in claims]


def compare_claims(
    claims_a: list[dict[str, Any]],
    claims_b: list[dict[str, Any]],
    *,
    abs_tolerance: float = 0.02,
    relative_tolerance: float = 0.002,
    top_k: int = 3,
    semantic_pairs: list[dict[str, Any]] | None = None,
    allowed_pairs: set[tuple[int, int]] | None = None,
    strict_units: bool = False,
) -> dict[str, Any]:
    """Match A claims to B claims and classify numeric consistency."""
    matches = []
    semantic_lookup = _semantic_lookup(semantic_pairs or [])
    assignments = _global_assignments(claims_a, claims_b, semantic_lookup, allowed_pairs)

    for claim_a in claims_a:
        top_candidates = _top_candidates(claim_a, claims_b, top_k, semantic_lookup, allowed_pairs)
        best_score, best_b = assignments.get(claim_a["index"], (0.0, None))

        if not best_b or best_score < 0.48:
            matches.append(
                {
                    "status": "missing_counterpart",
                    "label": "未找到对应项",
                    "score": round(best_score, 3),
                    "claim_a": claim_a,
                    "claim_b": None,
                    "top_candidates": top_candidates,
                    "diff": None,
                    "relative_diff": None,
                    "message": "A 中这条数值声明在 B 中没有找到足够相似的对应项。",
                }
            )
            continue

        status, label, message, diff, relative_diff = _classify_pair(
            claim_a,
            best_b,
            abs_tolerance=abs_tolerance,
            relative_tolerance=relative_tolerance,
            strict_units=strict_units,
        )
        matches.append(
            {
                "status": status,
                "label": label,
                "score": round(best_score, 3),
                "claim_a": claim_a,
                "claim_b": best_b,
                "top_candidates": top_candidates,
                "diff": diff,
                "relative_diff": relative_diff,
                "diff_unit": ("ms" if strict_units and claim_a.get("unit") in MS_PER_UNIT
                              and best_b.get("unit") in MS_PER_UNIT and diff is not None else None),
                "message": message,
            }
        )

    used_b = {claim_b["index"] for _, claim_b in assignments.values() if claim_b is not None}
    unmatched_b = [claim for claim in claims_b if claim["index"] not in used_b]
    summary = {
        "total_a": len(claims_a),
        "total_b": len(claims_b),
        "matched": sum(1 for item in matches if item["claim_b"] is not None),
        "exact_match": sum(1 for item in matches if item["status"] == "exact_match"),
        "near_mismatch": sum(1 for item in matches if item["status"] == "near_mismatch"),
        "numeric_mismatch": sum(1 for item in matches if item["status"] == "numeric_mismatch"),
        "ambiguous_match": sum(1 for item in matches if item["status"] == "ambiguous_match"),
        "missing_counterpart": sum(1 for item in matches if item["status"] == "missing_counterpart"),
        "extraction_issue": sum(
            1
            for claim in [*claims_a, *claims_b]
            if claim.get("extraction_issue")
        ),
        "unmatched_b": len(unmatched_b),
    }

    return {
        "summary": summary,
        "matches": matches,
        "unmatched_b": unmatched_b,
    }


def _global_assignments(
    claims_a: list[dict[str, Any]],
    claims_b: list[dict[str, Any]],
    semantic_lookup: dict[tuple[int, int], dict[str, Any]],
    allowed_pairs=None,
) -> dict[int, tuple[float, dict[str, Any] | None]]:
    """Assign B claims globally so later A claims do not lose obvious matches."""
    pairs = []
    for claim_a in claims_a:
        for claim_b in claims_b:
            if allowed_pairs is not None and (claim_a["index"], claim_b["index"]) not in allowed_pairs:
                continue
            score = _combined_score(claim_a, claim_b, semantic_lookup)
            pairs.append((score, claim_a["index"], claim_b["index"], claim_b))

    pairs.sort(key=lambda row: row[0], reverse=True)
    assigned_a: set[int] = set()
    assigned_b: set[int] = set()
    result: dict[int, tuple[float, dict[str, Any] | None]] = {}
    for score, a_index, b_index, claim_b in pairs:
        if a_index in assigned_a or b_index in assigned_b:
            continue
        if score < 0.48:
            continue
        result[a_index] = (score, claim_b)
        assigned_a.add(a_index)
        assigned_b.add(b_index)

    return result


def _top_candidates(
    claim_a: dict[str, Any],
    claims_b: list[dict[str, Any]],
    top_k: int,
    semantic_lookup: dict[tuple[int, int], dict[str, Any]],
    allowed_pairs=None,
) -> list[dict[str, Any]]:
    candidates = []
    for claim_b in claims_b:
        if allowed_pairs is not None and (claim_a["index"], claim_b["index"]) not in allowed_pairs:
            continue
        semantic = semantic_lookup.get((claim_a["index"], claim_b["index"]))
        candidates.append(
            {
                "score": round(_combined_score(claim_a, claim_b, semantic_lookup), 3),
                "claim_b": claim_b,
                "reasons": _match_reasons(claim_a, claim_b, semantic),
                "semantic_reason": semantic.get("reason") if semantic else None,
                "semantic_score": semantic.get("score") if semantic else None,
            }
        )
    candidates.sort(key=lambda row: row["score"], reverse=True)
    return candidates[:top_k]


def _semantic_lookup(pairs: list[dict[str, Any]]) -> dict[tuple[int, int], dict[str, Any]]:
    lookup = {}
    for pair in pairs:
        try:
            key = (int(pair["a_index"]), int(pair["b_index"]))
        except (KeyError, TypeError, ValueError):
            continue
        lookup[key] = pair
    return lookup


def _combined_score(
    claim_a: dict[str, Any],
    claim_b: dict[str, Any],
    semantic_lookup: dict[tuple[int, int], dict[str, Any]],
) -> float:
    rule_score = _match_score(claim_a, claim_b)
    semantic = semantic_lookup.get((claim_a["index"], claim_b["index"]))
    if not semantic:
        return rule_score

    semantic_score = float(semantic.get("score") or 0.0)
    if not (semantic.get("same_property") and semantic.get("same_condition")):
        semantic_score = min(semantic_score, 0.45)
    if not semantic.get("same_material"):
        semantic_score = min(semantic_score, 0.65)

    return max(rule_score, semantic_score)


def _classify_pair(
    claim_a: dict[str, Any],
    claim_b: dict[str, Any],
    *,
    abs_tolerance: float,
    relative_tolerance: float,
    strict_units: bool = False,
) -> tuple[str, str, str, float | None, float | None]:
    if claim_a.get("extraction_issue") or claim_b.get("extraction_issue"):
        return "extraction_issue", "疑似提取错误", "至少一侧像是被误提取的数量，建议先人工确认。", None, None
    unit_a, unit_b = claim_a.get("unit"), claim_b.get("unit")
    duration = strict_units and unit_a in MS_PER_UNIT and unit_b in MS_PER_UNIT
    if strict_units and (not unit_a or (unit_a != unit_b and not duration)
                         or claim_a.get("needs_review") or claim_b.get("needs_review")):
        return "ambiguous_match", "待人工复核", "单位未核实、单位不同或声明不明确，不计算差值。", None, None

    value_a = claim_a.get("value")
    value_b = claim_b.get("value")
    if value_a is None or value_b is None or not (math.isfinite(value_a) and math.isfinite(value_b)):
        return "ambiguous_match", "疑似对应", "两侧语义相近，但缺少可比较的标准化数值。", None, None

    if duration:
        value_a, value_b = as_ms(value_a, unit_a), as_ms(value_b, unit_b)
    delta = value_b - value_a
    if not math.isfinite(delta):
        return "ambiguous_match", "待人工复核", "差值超出可表示范围。", None, None
    diff = float(f"{delta:.12g}")
    relative_diff = float(abs(delta) / abs(value_a)) if value_a else (0.0 if delta == 0 else None)
    if relative_diff is not None and not math.isfinite(relative_diff):
        relative_diff = None

    if delta == 0:
        message = "换算为毫秒后数值一致。" if duration and unit_a != unit_b else "两侧数值完全一致。"
        return "exact_match", "一致", message, diff, relative_diff

    if abs(delta) <= abs_tolerance or (relative_diff is not None and relative_diff <= relative_tolerance):
        return (
            "near_mismatch",
            "轻微差异",
            f"两侧疑似同一声明，但数值差异较小：B - A = {diff:g}{' ms' if duration else ''}。",
            diff,
            relative_diff,
        )

    return (
        "numeric_mismatch",
        "数值不一致",
        f"两侧疑似同一声明，但数值不同：B - A = {diff:g}{' ms' if duration else ''}。",
        diff,
        relative_diff,
    )


def _match_score(a: dict[str, Any], b: dict[str, Any]) -> float:
    property_same = _field_match(a.get("property"), b.get("property"), "property")
    unit_same = _unit_match(a.get("unit"), b.get("unit"))
    condition_same = _field_match(a.get("condition"), b.get("condition"), "condition")
    material_same = _field_match(a.get("material"), b.get("material"), "material")
    modifier_same = _field_match(a.get("modifier"), b.get("modifier"), "modifier")

    # Hard gates: these fields define whether two claims are comparable at all.
    if a.get("property") and b.get("property") and not property_same:
        return 0.12
    if a.get("unit") and b.get("unit") and not unit_same:
        return 0.18

    score = 0.0
    score += 0.34 if property_same else 0.0
    score += 0.26 if unit_same else 0.0
    score += 0.25 if condition_same else 0.0
    score += 0.10 if material_same else 0.0
    score += 0.05 if modifier_same else 0.0

    if not a.get("condition") or not b.get("condition"):
        score += 0.03
    elif not condition_same:
        score -= 0.18

    if not a.get("material") or not b.get("material"):
        score += 0.02
    elif not material_same:
        score -= 0.08

    return max(0.0, min(score, 1.0))


def _match_reasons(a: dict[str, Any], b: dict[str, Any], semantic: dict[str, Any] | None = None) -> list[str]:
    if semantic:
        return [
            f"semantic property {'matched' if semantic.get('same_property') else 'differs'}",
            f"semantic material {'matched' if semantic.get('same_material') else 'differs'}",
            f"semantic condition {'matched' if semantic.get('same_condition') else 'differs'}",
        ]

    reasons = []
    for field, label in (
        ("property", "property"),
        ("unit", "unit"),
        ("condition", "condition"),
        ("material", "material"),
        ("modifier", "modifier"),
    ):
        if _field_match(a.get(field), b.get(field), field):
            reasons.append(f"{label} matched")
        elif a.get(field) and b.get(field):
            reasons.append(f"{label} differs")
        else:
            reasons.append(f"{label} missing")
    return reasons


def _extract_respectively_conditions(text: str) -> list[str]:
    lowered = _clean_text(text).lower()
    if "respectively" not in lowered:
        return []

    candidates: list[tuple[int, int, str, str]] = []
    for phrase, canonical in CONDITION_ALIASES.items():
        for match in re.finditer(re.escape(phrase), lowered):
            candidates.append((match.start(), match.end(), phrase, canonical))

    candidates.sort(key=lambda item: (item[1] - item[0]), reverse=True)
    selected: list[tuple[int, int, str]] = []
    selected_canonicals: set[str] = set()
    for start, end, _, canonical in candidates:
        overlaps = any(not (end <= s or start >= e) for s, e, _ in selected)
        if overlaps or canonical in selected_canonicals:
            continue
        selected.append((start, end, canonical))
        selected_canonicals.add(canonical)

    selected.sort(key=lambda item: item[0])
    return [canonical for _, _, canonical in selected]


def _source_window_for_item(item: dict[str, Any], full_text: str) -> str:
    text = _clean_text(full_text)
    if not text:
        return ""

    raw_value = _clean_text(item.get("raw_value"))
    needles = [raw_value]
    number_match = re.search(r"[-+]?\d+(?:\.\d+)?", raw_value)
    if number_match:
        needles.append(number_match.group(0))

    lowered = text.lower()
    position = -1
    for needle in needles:
        if not needle:
            continue
        position = lowered.find(needle.lower())
        if position >= 0:
            break

    if position < 0:
        return ""

    start = max(0, position - 260)
    end = min(len(text), position + 180)
    return text[start:end].strip()


def _detect_extraction_issue(
    item: dict[str, Any],
    value: float | None,
    unit: str,
    prop: str,
) -> str | None:
    context = " ".join(
        _clean_text(item.get(key))
        for key in ("raw_value", "entity", "property", "measurement_type", "qualifier")
    ).lower()

    if value is not None and not unit and re.search(r"\bconditions?\b", context):
        return "Count-like text such as 'four conditions' was extracted as a measurement."
    if prop in {"", "number"} and not unit:
        return "No stable property or unit was extracted for this numeric value."
    return None


def _canonical_from_aliases(
    value: Any,
    aliases: dict[str, str],
    *,
    fallback_to_text: bool = False,
) -> str | None:
    text = _clean_text(value).lower()
    if not text:
        return None

    best: tuple[int, str] | None = None
    for phrase, canonical in aliases.items():
        match_index = text.find(phrase)
        if match_index >= 0:
            rank = len(phrase)
            if best is None or rank > best[0]:
                best = (rank, canonical)
    if best:
        return best[1]
    return _clean_text(value) if fallback_to_text else None


def _clean_unit(unit: str) -> str:
    return (
        _clean_text(unit)
        .replace("路", ".")
        .replace("脳", "x")
        .replace("·", ".")
        .replace("×", "x")
        .replace(" ", "")
    )


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def _same_nonempty(left: Any, right: Any) -> bool:
    return bool(left and right and str(left).lower() == str(right).lower())


def _field_match(left: Any, right: Any, field: str) -> bool:
    if not left or not right:
        return False
    left_n = _normalize_match_text(left, field)
    right_n = _normalize_match_text(right, field)
    if not left_n or not right_n:
        return False
    if left_n == right_n:
        return True
    if field in {"condition", "material", "property"}:
        if left_n in right_n or right_n in left_n:
            return True
    if field == "material":
        return bool(set(left_n.split()) & set(right_n.split()) & {"aa", "6061", "lfp", "lifepo4", "cfrp"})
    return False


def _unit_match(left: Any, right: Any) -> bool:
    if not left or not right:
        return False
    return _normalize_match_text(left, "unit") == _normalize_match_text(right, "unit")


def _normalize_match_text(value: Any, field: str) -> str:
    text = _clean_text(value).lower()
    text = text.replace("·", ".").replace("×", "x")
    text = re.sub(r"[^a-z0-9.%/+\u3400-\u9fff-]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()

    replacements = {
        "condition": {
            "under ": "",
            " condition": "",
            "conditions": "",
            "optimal laser processing parameters": "optimal laser treatment",
            "optimal plasma processing parameters": "optimal plasma treatment",
            "optimal laser plasma co treatment": "laser plasma co treatment",
            "laser plasma co treatment": "laser plasma co treatment",
            "laser-plasma co-treatment": "laser plasma co treatment",
        },
        "material": {
            "6061 aluminum alloy": "aa 6061",
            "aluminum alloy aa 6061": "aa 6061",
            "aa6061": "aa 6061",
            "cfrp aa 6061 composites": "cfrp aa 6061",
            "cfrp aa 6061 composite": "cfrp aa 6061",
        },
        "property": {
            "average peel strengths": "average peel strength",
            "peel strengths": "peel strength",
        },
        "unit": {
            "n mm / mm": "n.mm/mm",
            "n.mm / mm": "n.mm/mm",
            "n mm/mm": "n.mm/mm",
        },
    }
    for src, dst in replacements.get(field, {}).items():
        text = text.replace(src, dst)
    text = re.sub(r"\s+", " ", text).strip()

    if field == "condition":
        # Strip parameter details after the canonical treatment is identified.
        for canonical in (
            "optimal laser treatment",
            "optimal plasma treatment",
            "laser plasma co treatment",
            "untreated",
        ):
            if canonical in text:
                return canonical
    if field == "unit":
        return text.replace(" ", "")
    return text


def _to_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None

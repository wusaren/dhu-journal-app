"""Shared bilingual pipeline for the prototype and the main project."""
from collections import Counter
import os

from candidate_extractors import extract_candidates, MAX_CANDIDATES
from claim_compare import compare_claims, normalize_claims
from llm_claim_structurer import result_claims_only, structure_claims_with_llm
from llm_semantic_matcher import semantic_match_claims_with_llm
from paper_sections import inspect_paper_sections


def validate_payload(data):
    if not isinstance(data, dict):
        raise ValueError("请提交 JSON 对象。")
    language = data.get("language", "en")
    if language not in ("zh", "en"):
        raise ValueError("请选择中文或英文。")
    if type(data.get("useLLM", False)) is not bool:
        raise ValueError("模型开关必须是布尔值。")
    if "paperText" in data:
        if "textA" in data or "textB" in data:
            raise ValueError("请只提交一篇论文原文。")
        abstract, results, sections = inspect_paper_sections(
            data["paperText"], language, data.get("chapterOffsets", ()), data.get("headingOffsets", ()))
        return abstract, results, language, data.get("useLLM", False), sections
    for name in ("textA", "textB"):
        if not isinstance(data.get(name), str) or not 1 <= len(data[name].strip()) <= 6000:
            raise ValueError("两段文本均不能为空，每段最多 6000 字符。")
    return data["textA"].strip(), data["textB"].strip(), language, data.get("useLLM", False), None


def _local_chinese(items, text, source):
    claims = normalize_claims(items, text, source)
    for claim, item in zip(claims, items):
        eligible = bool(item["local_signature"])
        claim.update(
            value=item["normalized_value"], unit=item["normalized_unit"],
            condition=None, material=None, measured_object=None, modifier=None,
            evidence=item["evidence"], source_window=item["evidence"],
            claim_role="result_value" if eligible else "ambiguous",
            local_signature=item["local_signature"], needs_review=not eligible,
        )
    return claims


def _local_pairs(a, b):
    counts_a = Counter(c["local_signature"] for c in a)
    counts_b = Counter(c["local_signature"] for c in b)
    unique_b = {c["local_signature"]: c["index"] for c in b if counts_b[c["local_signature"]] == 1}
    return [{"a_index": c["index"], "b_index": unique_b[c["local_signature"]], "score": 1.0,
             "same_property": True, "same_material": True, "same_condition": True,
             "reason": "去掉当前数值后，两个独立句子的原文表述相同。"}
            for c in a if counts_a[c["local_signature"]] == 1 and c["local_signature"] in unique_b]


def compare_texts(data):
    text_a, text_b, language, use_llm, sections = validate_payload(data)
    extraction = extract_candidates([text_a, text_b], language)
    raw_a, raw_b = (row["items"] for row in extraction)
    if max(len(raw_a), len(raw_b)) > MAX_CANDIDATES:
        raise ValueError("候选数值过多，请缩短文本后重试。")
    local = _local_chinese if language == "zh" else normalize_claims
    claims_a, claims_b = local(raw_a, text_a, "A"), local(raw_b, text_b, "B")
    llm = {"enabled": use_llm, "used": False, "error": None, "schema": None,
           "schema_used": False, "candidate_conditions": [], "claim_structurer_used": False,
           "semantic_matcher_used": False, "semantic_pairs": []}
    pairs = []
    mode = "local_exact" if language == "zh" else "english_rules"
    if use_llm and os.getenv("DASHSCOPE_API_KEY") and raw_a and raw_b:
        try:
            structured_a = structure_claims_with_llm(text_a, raw_a, "A")
            structured_b = structure_claims_with_llm(text_b, raw_b, "B")
            compare_a, compare_b = result_claims_only(structured_a), result_claims_only(structured_b)
            if max(len(compare_a), len(compare_b)) > 40:
                raise ValueError("Too many claims for semantic pairing")
            semantic = semantic_match_claims_with_llm(compare_a, compare_b) if compare_a and compare_b else {"pairs": []}
        except Exception:
            llm["error"] = "云端语义匹配未完成，结果仅使用本地初筛。"
        else:
            claims_a, claims_b = structured_a, structured_b
            pairs = semantic["pairs"]
            llm.update(used=True, claim_structurer_used=True, semantic_matcher_used=bool(compare_a and compare_b),
                       semantic_pairs=pairs)
            mode = "qwen"
    elif use_llm:
        llm["error"] = "云端语义匹配不可用，或一侧没有候选；未执行语义匹配。"

    if mode == "qwen" or language == "zh":
        compare_a, compare_b = result_claims_only(claims_a), result_claims_only(claims_b)
    else:
        compare_a, compare_b = claims_a, claims_b
    allowed_pairs = None
    if language == "zh":
        if mode == "local_exact":
            pairs = _local_pairs(compare_a, compare_b)
        else:
            pairs = [pair for pair in pairs if pair["score"] >= .8 and pair["same_property"]
                     and pair["same_material"] and pair["same_condition"]]
        # Multiple plausible counterparts are not promoted to a unique comparison.
        counts_a = Counter(pair["a_index"] for pair in pairs)
        counts_b = Counter(pair["b_index"] for pair in pairs)
        pairs = [pair for pair in pairs if counts_a[pair["a_index"]] == counts_b[pair["b_index"]] == 1]
        allowed_pairs = {(pair["a_index"], pair["b_index"]) for pair in pairs}
    comparison = compare_claims(compare_a, compare_b, semantic_pairs=pairs,
                                allowed_pairs=allowed_pairs, strict_units=language == "zh")
    return {"success": True, "language": language, "mode": mode, "llm": llm,
            "scope": "paper_sections" if "paperText" in data else "text_pair",
            **({"sections": sections} if sections is not None else {}),
            "extraction": {side: {key: value for key, value in row.items() if key != "items"}
                           for side, row in zip(("A", "B"), extraction)},
            "raw": {"A": raw_a, "B": raw_b}, "claims": {"A": claims_a, "B": claims_b},
            "compare_claims": {"A": compare_a, "B": compare_b}, "comparison": comparison}

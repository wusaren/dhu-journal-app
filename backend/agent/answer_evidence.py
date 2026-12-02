"""High-confidence checks for claims in single-paper detector answers."""

import re
import unicodedata


_TARGET = r"(?:全文|(?:论文|标题|正文)原文|原文(?:片段|摘录|段落)|(?:具体|准确)(?:页码|段落|位置)|精确定位)"
_VERB = r"(?:查看|读取|查询|调取|展示|提取|提供|给出|定位)"
_POSITIVE_ACCESS = re.compile(
    rf"(?<![不未否无])(?:可以|能够|支持|我能|可|已(?:经)?)(?:为您|为你|继续|直接|准确|成功)*"
    rf"{_VERB}[^，,。；;！？\n]{{0,24}}?{_TARGET}")
_OFFERED_ACCESS = re.compile(
    rf"(?:如需|若需|如果需要|想要){_VERB}[^，,。；;！？\n]{{0,70}}?{_TARGET}"
    rf"[^，,。；;！？\n]{{0,40}}?[，,]\s*(?:我可(?:以)?|我能|我会|可(?:以)?(?:继续|告知|回复|请求)|请(?:回复|告知|告诉我))"
    rf"[^。；;！？\n]{{0,38}}")
_NEGATION = re.compile(r"(?:无法|不能|不可|不支持|不提供|不会|未能|没有|尚未|并未|并非|不是|不一定|不代表)[^，,。；;！？\n]{0,14}$")
_DOCUMENT_PAGE = re.compile(r"第\s*(\d{1,7}|[零一二三四五六七八九十百两]{1,8})\s*页")
_PAGE_ARTIFACT = r"(?:检测报告|批注报告|诊断明细|检测明细|诊断说明|明细列表)"
_ARTIFACT_BEFORE = re.compile(rf"{_PAGE_ARTIFACT}\s*(?:的|中|里)?\s*$")
_ARTIFACT_AFTER = re.compile(rf"\s*的?\s*{_PAGE_ARTIFACT}")
_COUNTS = {
    "total_checks": re.compile(r"(?:共计|总共|共)\s*(?:检查|检测|执行)(?:了)?\s*(\d+)\s*项"),
    "failed_checks": re.compile(r"(\d+)\s*项(?:格式规则|规则|检查项?)?\s*(?:未通过|不通过|失败)"),
    "returned_count": re.compile(r"(?:本页|当前页)(?:共|有|显示|返回|列出)?\s*(\d+)\s*条"),
    "total_items": re.compile(r"共(?:有|计|存在)?\s*(\d+)\s*条[^，,。；;！？\n]{0,24}?诊断说明"),
}


def format_rule_counts(summary):
    if not isinstance(summary, dict):
        return {}
    return {key: summary[key] for key in ("total_checks", "failed_checks") if type(summary.get(key)) is int}


def _page_key(value):
    digits = dict(zip("零一二三四五六七八九两", "01234567892"))
    if value.isdecimal():
        return str(int(value))
    if "百" in value or "十" in value:
        total, digit = 0, 0
        for char in value:
            if char in digits:
                digit = int(digits[char])
            else:
                total += (digit or 1) * {"十": 10, "百": 100}[char]
                digit = 0
        return str(total + digit)
    return "".join(digits[char] for char in value)


def observed_document_pages(messages):
    return sorted({_page_key(number) for message in messages if isinstance(message, str)
                   for number in _DOCUMENT_PAGE.findall(unicodedata.normalize("NFKC", message))})


def extract_answer_evidence(tool_result):
    """Keep only observed format counts and page metadata, never paper content."""
    result = tool_result.get("format_check") or {}
    summary = ((result.get("data") or {}).get("summary") or {}) if result.get("success") else {}
    pages = [{key: page.get(key) for key in ("module", "offset", "returned_count", "total_items")}
             for page in tool_result.get("detail_pages") or [] if page.get("item_unit") == "diagnostic_message"]
    return {"format_counts": format_rule_counts(summary), "format_pages": pages}


def audit_answer(answer, evidence=None):
    """Check explicit promises and unambiguous counts, not general factual accuracy."""
    evidence = evidence or {}
    answer = unicodedata.normalize("NFKC", answer or "").replace("**", "").replace("`", "")
    issues = []
    for pattern in (_POSITIVE_ACCESS, _OFFERED_ACCESS):
        for match in pattern.finditer(answer):
            if not _NEGATION.search(answer[max(0, match.start() - 24):match.start()]):
                issues.append({"code": "unsupported_paper_access", "excerpt": match.group().strip()})
                break
        if issues:
            break

    if "document_pages" in evidence:
        for match in _DOCUMENT_PAGE.finditer(answer):
            prefix = answer[max(0, match.start() - 24):match.start()]
            if _ARTIFACT_BEFORE.search(prefix) or _ARTIFACT_AFTER.match(answer[match.end():]) or _NEGATION.search(prefix):
                continue
            page = _page_key(match.group(1))
            if page not in evidence["document_pages"]:
                issues.append({"code": "unsupported_document_page", "excerpt": match.group(), "observed": page})

    expected = {key: {value} for key, value in (evidence.get("format_counts") or {}).items() if type(value) is int}
    for key in ("returned_count", "total_items"):
        expected[key] = {page[key] for page in evidence.get("format_pages") or [] if type(page.get(key)) is int}
    for key, pattern in _COUNTS.items():
        values = expected.get(key) or set()
        if not values:
            continue
        for match in pattern.finditer(answer):
            if int(match.group(1)) not in values and not _NEGATION.search(answer[max(0, match.start() - 24):match.start()]):
                issues.append({"code": f"incorrect_{key}", "excerpt": match.group(),
                               "observed": int(match.group(1)), "expected_values": sorted(values)})
    return issues


def audit_decision_report(report):
    rows = []
    for case in report.get("results") or []:
        for turn in case.get("turns") or []:
            actual = turn.get("actual") or {}
            kind = (actual.get("turn_state") or {}).get("kind")
            # Do not score ordinary chats or school knowledge answers as detector replies.
            if kind not in {"check", "result_followup"} or not (
                actual.get("detector_calls") or {"get_last_result", "get_result_details"}.intersection(actual.get("tool_actions") or [])
            ):
                continue
            evidence = actual.get("answer_evidence") or {}
            issues = audit_answer(actual.get("answer"), evidence)
            rows.append({"case_id": case["case_id"], "turn": turn["turn"], "issues": issues,
                         "counts_verifiable": bool(evidence.get("format_counts") or evidence.get("format_pages"))})
    return {"mode": "detector_answer_evidence_audit", "evaluated_turns": len(rows),
            "count_evidence_turns": sum(row["counts_verifiable"] for row in rows),
            "flagged_turns": sum(bool(row["issues"]) for row in rows), "results": rows}

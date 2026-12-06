"""Rewrite only a detector reply, leaving tools and task status untouched."""

import asyncio
import json

from agent.answer_evidence import audit_answer, format_rule_counts, observed_document_pages
from agent.decision import parse_agent_decision


PAPER_LIMIT = "这里只能查看已保存的检测说明，不能读取论文原文片段或额外定位准确页码。"
CHECK_LABELS = {"format_check": "格式检查", "term_check": "术语检查", "structure_check": "结构合理性检测", "numeric_check": "数值一致性检测"}


def _format_messages(format_info):
    return [message for item in format_info.get("failed_items") or [] for message in item.get("messages") or []]


def _observations(run, compact_observation):
    current = {action: compact_observation(result) for action, result in run.results.items() if result.get("success")}
    failed = [action for action, result in run.results.items() if not result.get("success")]
    has_summary = any(row["action"] == "get_last_result" and row.get("success") for row in run.trace)
    last = run.context.get("last_result_summary") if has_summary else None
    pages = [row["result"]["data"] for row in run.read_observations
             if row["action"] == "get_result_details" and row["result"].get("success") and row["result"].get("data")]
    format_pages = [page for page in pages if page.get("section") == "format_issues"]
    summary = ((current.get("format_check") or {}).get("summary")
               or (format_pages[-1].get("source_summary") if format_pages else None)
               or (((last or {}).get("format") or {}).get("summary") if not format_pages else None) or {})
    counts = {"format_counts": format_rule_counts(summary),
              "format_pages": [page.get("page_summary") or {} for page in format_pages]}
    messages = _format_messages(current.get("format_check") or {}) + _format_messages((last or {}).get("format") or {})
    messages.extend(row.get("message") for page in format_pages for row in page.get("items") or [])
    counts["document_pages"] = observed_document_pages(messages)
    return {"current": current, "failed_checks": failed, "last_result": last, "pages": pages}, counts


def grounded_detector_reply(observations):
    current, last = observations["current"], observations["last_result"] or {}
    pages = observations["pages"]
    format_info = current.get("format_check") or (last.get("format") if not pages else None) or {}
    term_info = current.get("term_check") or (last.get("term") if not pages else None) or {}
    parts = []
    counts = format_rule_counts(format_info.get("summary") or {})
    rule_parts = []
    if "total_checks" in counts:
        rule_parts.append(f"共检查 {counts['total_checks']} 项规则")
    if "failed_checks" in counts:
        rule_parts.append(f"{counts['failed_checks']} 项未通过")
    if rule_parts:
        parts.append("格式检查：" + "，".join(rule_parts) + "。")
    elif "format_check" in current:
        parts.append("格式检查结果已保留。")
    if format_info.get("incomplete") or format_info.get("warnings"):
        parts.append("格式结果有运行限制，请核对检测报告中的提示。")
    term_counts = [f"{label} {term_info[key]} {unit}" for key, label, unit in
                   (("total_terms", "候选术语", "个"), ("new_term_count", "疑似新术语", "个"),
                    ("similar_pair_count", "相似术语对", "组")) if type(term_info.get(key)) is int]
    if term_counts:
        parts.append("术语检查：" + "，".join(term_counts) + "。疑似项仅供人工核对。")
    elif "term_check" in current:
        parts.append("术语检查结果已保留。")
    if (term_info.get("runtime") or {}).get("warnings"):
        parts.append("术语结果有运行限制，请核对检测结果中的提示。")
    for action in ('structure_check', 'numeric_check'):
        if action in current:
            parts.append(current[action].get('overview') or f"{CHECK_LABELS[action]}结果已保留。")
    for action in observations["failed_checks"]:
        parts.append(f"{CHECK_LABELS[action]}未成功，本轮没有重复执行。")
    if pages:
        page = pages[-1]
        display = (page.get("page_summary") or {}).get("display")
        if display:
            parts.append(display)
        if page.get("next_offset") is None:
            parts.append("当前这类明细没有下一页。")
        messages = [row.get("message") for row in page.get("items") or []]
    else:
        messages = _format_messages(format_info)
    diagnostics = [msg.strip()[:240] for msg in messages if isinstance(msg, str) and msg.strip()]
    if diagnostics:
        parts.append("已返回的诊断说明" + ("（节选）" if len(diagnostics) > 3 else "") + "：\n" +
                     "\n".join(f"- {msg}" for msg in diagnostics[:3]))
    if not parts:
        parts.append("本轮没有取得可说明的检测结果。")
    parts.append(PAPER_LIMIT)
    return "\n".join(parts)


async def validate_detector_reply(run, compact_observation):
    decision, state = run.decision or {}, run.turn_state or {}
    if (decision.get("action") != "reply" or state.get("kind") not in {"check", "result_followup"}
            or state.get("knowledge_query") or "search_paper_knowledge" in decision.get("evidence_tools", ())):
        return
    observations, counts = _observations(run, compact_observation)
    issues = audit_answer(decision["answer"], counts)
    if not issues:
        return
    codes = sorted({issue["code"] for issue in issues})
    run.finalizing = True
    run.trace.append({"action": "repair_detector_reply", "issues": codes})
    data = {"message": run.payload.get("message", ""), "draft": decision["answer"],
            "validation_issues": issues, "observations": observations}
    if style := run.answer_style():
        data["answer_style"] = style
    try:
        response = await asyncio.wait_for(run.llm.invoke(messages=[
            {"role": "system", "content": "只改写最终答复，不调用工具，不更改任务状态。只返回 JSON 对象 {\"answer\":\"...\"}。"
             "只依据观察，不补造数字、位置或原文片段；区分检查规则项数和分页诊断条数。"
             "若提供 answer_style，仅在不改变本轮明确要求和实际证据的前提下遵循。"
             "用户请求论文原文、准确页码时，说明只能读取已保存的检测说明。没有观察到论文页码时不要给出任何具体论文页码，包括作为建议；诊断分页与论文页码不同。"},
            {"role": "user", "content": json.dumps(data, ensure_ascii=False)},
        ], tools=None, response_format={"type": "json_object"}, temperature=0.0, max_tokens=800), timeout=6)
        revised = parse_agent_decision({**decision, "answer": json.loads(response.content)["answer"]})
        if not audit_answer(revised["answer"], counts):
            run.apply_decision(revised)
            run.trace.append({"action": "detector_reply_repaired", "issues": codes})
            return
    except Exception:
        # Model/API failures here must not change a detector's confirmed outcome.
        pass
    run.decision = {**decision, "answer": grounded_detector_reply(observations)}
    run.trace.append({"action": "detector_reply_grounded_fallback", "issues": codes})

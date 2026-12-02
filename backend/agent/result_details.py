"""Bounded pages of existing detector output; never starts a detector."""

import re

SECTIONS = {"format_issues": "format_check", "term_pairs": "term_check",
            "new_terms": "term_check", "candidate_terms": "term_check"}

_EXPLICIT_READ_MODULES = {
    "Title": re.compile(r"(?<![a-z0-9_])title(?![a-z0-9_])|(?<![图表章节小])标题", re.IGNORECASE),
    "References": re.compile(r"(?<![a-z0-9_])references(?![a-z0-9_])|参考文献", re.IGNORECASE),
}


def explicit_read_module(message):
    matches = [module for module, pattern in _EXPLICIT_READ_MODULES.items() if pattern.search(message)]
    return matches[0] if len(matches) == 1 else None


def validate_detail_query(section, module, offset, limit):
    if not isinstance(section, str) or section not in SECTIONS or not isinstance(module, str) or len(module) > 100:
        raise ValueError("检测明细类型或模块不正确。")
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 10:
        raise ValueError("offset 必须为非负整数，limit 必须为 1 至 10 的整数。")
    if section != "format_issues" and module:
        raise ValueError("术语明细不使用格式模块筛选。")


def _bounded(value, depth=0):
    if isinstance(value, str):
        return value[:2000], len(value) > 2000
    if isinstance(value, (dict, list)) and depth >= 5:
        return "[nested data omitted]", True
    if isinstance(value, dict):
        result, truncated = {}, len(value) > 30
        for key, item in list(value.items())[:30]:
            result[key], shortened = _bounded(item, depth + 1)
            truncated = truncated or shortened
        return result, truncated
    if isinstance(value, list):
        result, truncated = [], len(value) > 8
        for item in value[:8]:
            bounded, shortened = _bounded(item, depth + 1)
            result.append(bounded)
            truncated = truncated or shortened
        return result, truncated
    return value, False


def build_details_page(result, section, module="", offset=0, limit=5, source=None):
    validate_detail_query(section, module, offset, limit)
    if not isinstance(result, dict) or result.get("success") is not True or not isinstance(result.get("data"), dict):
        return {"success": False, "message": "没有可读取的成功检测结果。"}
    data = result["data"]
    source = dict(source or {})
    rows, modules = [], []
    if section == "format_issues":
        snapshot = data.get("template_snapshot")
        if isinstance(snapshot, dict) and isinstance(snapshot.get("sha256"), str):
            source["template_sha256"] = snapshot["sha256"]
        results = data.get("results")
        if not isinstance(results, dict):
            return {"success": False, "message": "现有结果只有摘要，没有结构化格式明细；可查看已有检测报告。"}
        modules = list(results)
        if module and module not in results:
            requested = module.strip().casefold()
            if requested == "参考文献":
                requested = "references"
            matches = [name for name in modules if name.casefold() == requested]
            if len(matches) != 1:
                return {"success": False, "message": "未找到该格式模块。", "available_modules": modules}
            module = matches[0]
        for module_name, info in results.items():
            if module and module_name != module:
                continue
            checks = info.get("checks") if isinstance(info, dict) else None
            if not isinstance(checks, dict):
                return {"success": False, "message": "已保存的格式明细结构不完整，不能据此判断没有问题。"}
            for check_name, check in checks.items():
                if not isinstance(check, dict) or type(check.get("ok")) is not bool:
                    return {"success": False, "message": "已保存的格式检查项结构不正确，不能据此判断没有问题。"}
                if check["ok"] is not False:
                    continue
                messages = check.get("messages") or ["检测器标记未通过，但未返回具体说明。"]
                if not isinstance(messages, list):
                    messages = [messages]
                for index, message in enumerate(messages):
                    rows.append({"item_id": f"{module_name}.{check_name}.{index}", "module": module_name,
                                 "check": check_name, "message": message})
        unit = "diagnostic_message"
    else:
        key = {"term_pairs": "similar_pairs", "new_terms": "new_terms", "candidate_terms": "all_candidate_terms"}[section]
        if not isinstance(data.get(key), list):
            return {"success": False, "message": "原检测结果没有保存这一类明细；不会因此重新检测。"}
        rows = [{"item_id": f"{key}.{index}", "detail": item} for index, item in enumerate(data[key])]
        unit = {"term_pairs": "similar_pair", "new_terms": "suspected_new_term", "candidate_terms": "candidate_term"}[section]
    items = []
    for row in rows[offset:offset + limit]:
        bounded, truncated = _bounded(row)
        items.append({**bounded, "content_truncated": truncated})
    next_offset = offset + len(items) if offset + len(items) < len(rows) else None
    label, counter = {"diagnostic_message": ("格式诊断说明", "条"), "similar_pair": ("相似术语对", "组"),
                      "suspected_new_term": ("疑似新术语", "个"), "candidate_term": ("候选术语", "个")}[unit]
    first, last = (offset + 1, offset + len(items)) if items else (0, 0)
    display = (f"本页第 {first} 至 {last} {counter}，共 {len(rows)} {counter}{label}。" if items else
               f"本页无条目，共 {len(rows)} {counter}{label}。")
    page_summary = {"returned_count": len(items), "first_item": first, "last_item": last,
                    "total_items": len(rows), "label": label, "counter": counter, "display": display}
    return {"success": True, "data": {"section": section, "module": module, "items": items,
            "page_summary": page_summary,
            "total_items": len(rows), "item_unit": unit, "offset": offset, "limit": limit,
            "next_offset": next_offset, "available_modules": modules,
            "source_summary": data.get("summary") if section == "format_issues" else None,
            "source": source}, "interpretation_limits": [
        "这是一页已保存的检测记录，不是新检测；total_items 是明细条目数，不是格式规则项数。",
        "术语对只是算法提示，不是确定错误。明细仅覆盖检测器保存的内容，不能声称已读取全文或定位未返回的页码。",
        "继续分页只会返回同一结果中已保存的说明，不会读取论文原文或额外定位段落。",
        "content_truncated 为真表示单条内容被缩短；next_offset 非空表示仍有后续条目。",
        "用户指定模块时应使用 module 筛选；全局某一页没有列出该模块，不代表该模块没有失败项或已通过。",
        "数量说明请使用 page_summary.display 的口径；不能将本页 returned_count 说成全部问题数量。",
    ]}

"""Conversation references to confirmed detector runs, independent of the model."""

from difflib import SequenceMatcher
import re

from agent.dynamic_access import CHECK_TOOLS
from agent.result_details import SECTIONS


HISTORY_CODE = re.compile(r"(?<![a-z0-9])R-[0-9a-f]{12}(?![a-z0-9])", re.IGNORECASE)
HISTORY_CHECK_LIMIT = 32
GENERIC_PAPER_REFERENCES = {"论文", "稿件", "结果", "标题", "格式", "术语", "那篇", "这篇", "那份", "这份"}
GENERIC_OVERLAPS = GENERIC_PAPER_REFERENCES | {"实验", "研究", "设计", "检测", "检查", "问题", "报告", "格式检查"}
HISTORY_ORDER_EVIDENCE = {
    "first": re.compile(r"第[一1][次轮]|首次|首轮|最早(?:的)?(?:一次|一轮)"),
    "latest": re.compile(r"最近(?:的)?(?:一次|一轮)|最后(?:的)?(?:一次|一轮)|最新(?:的)?(?:一次|一轮)"),
}


def history_code(run_id):
    return "R-" + run_id[:12]


def history_order_is_grounded(order, quote, message):
    return (order is None and not quote) or (isinstance(order, str) and order in HISTORY_ORDER_EVIDENCE
        and isinstance(quote, str) and quote in message and bool(HISTORY_ORDER_EVIDENCE[order].search(quote)))


def grounded_history_quote(quote, message):
    if quote in message:
        return quote
    overlap = SequenceMatcher(None, quote, message, autojunk=False).find_longest_match(0, len(quote), 0, len(message))
    text = message[overlap.b:overlap.b + overlap.size].strip()
    if len(text) >= 2 and text not in GENERIC_OVERLAPS:
        return text
    return message.strip()[:240]


def explicit_history_order(message):
    mentions = {}
    negated = re.compile(r"(?:不是|不看|不选|不要|别看|排除)\s*$")
    for order, pattern in HISTORY_ORDER_EVIDENCE.items():
        for match in pattern.finditer(message):
            if not negated.search(message[max(0, match.start() - 8):match.start()]):
                mentions[order] = match[0]
    return next(iter(mentions.items())) if len(mentions) == 1 else (None, None)


def _mentions_name(name, text):
    if not name or name in GENERIC_PAPER_REFERENCES or (len(name) == 1 and not (name.isascii() and name.isalnum())):
        return False
    pattern = re.escape(name)
    if re.match(r"[a-z0-9]", name):
        pattern = r"(?<![a-z0-9_])" + pattern
    if re.search(r"[a-z0-9]$", name):
        pattern += r"(?![a-z0-9_])"
    return bool(re.search(pattern, text))


def resolve_history(catalog, message, state, cursor):
    """None means the ordinary result reference; an empty list must not fall back to it."""
    codes = {match[0].lower() for match in HISTORY_CODE.finditer(message)}
    if codes:
        matches = [row for row in catalog if history_code(row["run_id"]).lower() in codes]
        return matches if {history_code(row["run_id"]).lower() for row in matches} == codes else []
    text = message.casefold()
    named = [row for row in catalog if _mentions_name(row["title"].strip().casefold(), text)]
    quote = (state.get("history_quote") or "").strip().casefold()
    if quote:
        alias = re.sub(r"(?:的)?[这那]一?[篇份]$", "", quote).strip()
        file_number = re.fullmatch(r"#([0-9]+)", alias)
        if file_number:
            matches = [row for row in catalog if row["file_id"] == int(file_number[1])]
        else:
            matches = [row for row in catalog if _mentions_name(alias, row["title"].casefold())]
        if matches:
            candidates = {row["run_id"] for row in (*named, *matches)}
            matches = [row for row in catalog if row["run_id"] in candidates]
    else:
        matches = named
        if not matches and state.get("history_continue") and cursor:
            return [row for row in catalog if row["run_id"] == cursor.get("run_id")]
        if not matches:
            return None
    action = state.get("history_action")
    filtered = [row for row in matches if not action or action in row["checks"]]
    order = state.get("history_order")
    if order and len({row["file_id"] for row in filtered}) == 1:
        # The catalog is ordered by request creation, not by detector completion.
        return filtered[-1:] if order == "first" else filtered[:1]
    return filtered


def check_result_binding(snapshot, results, carried=None):
    file_id = results.get("file_id")
    if type(file_id) is not int or not snapshot:
        return None
    actions = {action for action in CHECK_TOOLS if isinstance(results.get(action), dict)
               and results[action].get("success") is True}
    runs = {}
    plan = snapshot.get("plan") or {}
    if plan.get("file_id") == file_id:
        runs.update({action: task_id for action, task_id in plan["carried"].items() if action in actions})
    for binding in (carried, (snapshot.get("response") or {}).get("result_binding")):
        if binding and binding.get("file_id") == file_id:
            runs.update({action: task_id for action, task_id in binding["runs"].items() if action in actions})
    # A newly executed check supersedes a carried result of the same type.
    for row in snapshot["tools"]:
        if row["action"] in actions and row["file_id"] == file_id and row["status"] == "succeeded":
            runs[row["action"]] = snapshot["task_id"]
    return {"file_id": file_id, "runs": runs} if runs else None


def detail_read_context(file_id, binding, cursor):
    if file_id is None:
        return {}, None
    runs = dict(binding["runs"]) if binding and binding.get("file_id") == file_id else {}
    if not cursor or cursor.get("file_id") != file_id:
        return runs, None
    action = SECTIONS.get(cursor.get("section"))
    cursor_task = (cursor.get("source") or {}).get("task_id")
    if action and action in runs and runs[action] != cursor_task:
        return runs, None
    if action and cursor_task:
        runs[action] = cursor_task
    return runs, cursor

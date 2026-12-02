"""Conversation-local pending paper tasks; distinct from detector run IDs."""

import json
import re
from uuid import uuid4

from agent.format_profiles import DEFAULT_PROFILE
from agent.scope_proposal import current_scope_proposal


MAX_PAPER_TASKS = 5
TASKS = "agent_paper_tasks"
FOCUS = "agent_paper_task_focus"
SELECTED = "agent_paper_task_selected"
TASK_ATTACHMENT = "agent_paper_task_attachment"
_BARE_REFERENCE = re.compile(
    r"(?:请|帮我)?\s*(?:继续|接着做|接着来|取消|上传好了|传好了)"
    r"\s*(?:(?:刚才|上次|之前)\s*(?:的)?\s*(?:那个|那项|那篇|那份))?\s*(?:吧|一下)?[。！？!?\s]*")
_NAMED_REFERENCE = re.compile(
    r"(?P<name>[^，。！？；、,.!?;]+?)\s*(?:的)?[这那](?:一)?[篇份项个]"
    r"(?:的(?:论文)?(?:版式|排版|格式|术语|用词|专业名词|专业术语|综合)(?:检查|核对|检测)?)?"
)
_GENERIC_NAMES = {"这", "那", "刚才", "刚提到", "之前", "前面", "上次", "论文", "稿子", "稿件", "材料", "附件"}
_UNNAMED_PREFIXES = ("刚才", "刚刚", "刚提", "之前", "先前", "前面", "上次", "我说", "我提", "你说", "你提")


def needs_task_choice(message, tasks):
    return len(tasks) > 1 and bool(_BARE_REFERENCE.fullmatch(message.strip()))


def task_attachment_matches(state, task_id, file_id):
    return bool(file_id and state.get(TASK_ATTACHMENT) == {"task_id": task_id, "file_id": file_id})


def task_catalog(tasks):
    return [{"task_id": task_id, "goal": row["pending"].get("goal", "待处理论文"), "label": row["label"],
             "checks": row["pending"].get("requested_checks", []), "missing_slots": row["pending"].get("missing_slots", []),
             "file_id": (row["file"] or {}).get("file_id"), "title": (row["file"] or {}).get("title"),
             "status": row.get("status", "awaiting_input"), "format_profile": row["pending"].get("format_profile")}
            for task_id, row in tasks.items()]


def paper_task_data(state):
    tasks = state.get(TASKS) or {}
    selected = state.get(SELECTED)
    proposal = current_scope_proposal(state, tasks)
    return {"paper_tasks": task_catalog(tasks), "selected_paper_task_id": selected if selected in tasks else None,
            "scope_confirmation_id": proposal['id'] if proposal else None}


def _quoted_tasks(tasks, quote):
    name = quote.strip().casefold()
    if not name or _BARE_REFERENCE.fullmatch(name):
        return []
    exact_id = [row for row in tasks if name.lstrip("#") == row["task_id"].casefold()]
    if exact_id:
        return exact_id
    pattern = re.escape(name)
    # Match Latin labels as words without treating adjacent Chinese text as part of the word.
    if re.match(r"[a-z0-9]", name):
        pattern = r"(?<![a-z0-9_])" + pattern
    if re.search(r"[a-z0-9]$", name):
        pattern += r"(?![a-z0-9_])"
    return [row for row in tasks if any(re.search(pattern, (row.get(key) or "").casefold())
                                        for key in ("goal", "title", "label"))]


def _task_evidence(tasks, quote):
    matches = _quoted_tasks(tasks, quote)
    named = _NAMED_REFERENCE.fullmatch(quote.strip())
    if not named:
        return matches
    alias = named.group("name").strip()
    if alias.casefold() in _GENERIC_NAMES or alias.startswith(_UNNAMED_PREFIXES):
        return []
    # Only trim a grammatical suffix of the original quote, never invent a name.
    evidence = {row["task_id"]: row for row in matches}
    evidence.update((row["task_id"], row) for row in _quoted_tasks(tasks, alias))
    return list(evidence.values())


def parse_task_route(value, payload):
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, dict) or set(value) != {"action", "task_id", "quote"}:
        raise ValueError("Invalid paper task route")
    action, task_id, quote = value["action"], value["task_id"], value["quote"]
    if action not in ("resume", "new", "other", "clarify") or not isinstance(quote, str):
        raise ValueError("Invalid paper task action")
    if quote and (not quote.strip() or quote not in payload["message"]):
        raise ValueError("Task route evidence must quote the current message")
    tasks = payload["tasks"]
    selected_id = (payload.get("attachment") or {}).get("file_id")
    if needs_task_choice(payload["message"], tasks):
        return {"action": "clarify", "task_id": None, "quote": ""}
    if action != "resume":
        if task_id is not None:
            raise ValueError("Only resume may select a task")
        return value
    task = next((row for row in tasks if row["task_id"] == task_id), None)
    if not task:
        raise ValueError("Unknown task")
    if len(tasks) > 1:
        same_file = [row for row in tasks if selected_id and row.get("file_id") == selected_id]
        label_matches = _task_evidence(tasks, quote)
        conflicts = len(same_file) == len(label_matches) == 1 and same_file != label_matches
        if conflicts or (same_file != [task] and label_matches != [task]):
            return {"action": "clarify", "task_id": None, "quote": ""}
    return value


def project_task(state, task_id, row):
    for key in ("agent_pending_task", "agent_unfinished_task_id", "agent_active_file"):
        state.pop(key, None)
    if row is None:
        if (state.get("agent_dynamic_pending_task") or {}).get("task_kind") != "work":
            state.pop("agent_dynamic_pending_task", None)
        state.pop(FOCUS, None)
        return
    state[FOCUS] = task_id
    state["agent_dynamic_pending_task"] = row["pending"]
    if row["file"]:
        state["agent_active_file"] = row["file"]
    if row.get("unfinished_id"):
        state["agent_unfinished_task_id"] = row["unfinished_id"]


def save_task(state, tasks, focus_id, message, pending, active_file, status, run_id, completed_check, format_profile=None):
    if status == "cancelled" or completed_check:
        if focus_id:
            tasks.pop(focus_id, None)
            if state.get(SELECTED) == focus_id:
                state.pop(SELECTED, None)
            if (state.get(TASK_ATTACHMENT) or {}).get("task_id") == focus_id:
                state.pop(TASK_ATTACHMENT, None)
        state.pop(FOCUS, None)
    elif status in {"awaiting_input", "partial", "uncertain"} and pending and pending.get("task_kind") == "paper_check":
        task_id = focus_id or uuid4().hex[:8]
        previous = tasks.get(task_id) or {}
        if previous or len(tasks) < MAX_PAPER_TASKS:
            pending = {**pending, "format_profile": pending.get("format_profile") or format_profile or DEFAULT_PROFILE}
            tasks[task_id] = {"label": previous.get("label") or message[:160], "pending": pending,
                              "file": active_file, "status": status,
                              "unfinished_id": run_id if status in {"partial", "uncertain"} else previous.get("unfinished_id")}
            if active_file and task_attachment_matches(state, task_id, active_file["file_id"]):
                state.pop(TASK_ATTACHMENT, None)
            state[FOCUS] = task_id
    state[TASKS] = tasks

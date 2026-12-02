"""Bound model context around a validated paper task, without granting tools."""

from copy import deepcopy


MAX_CONTEXT_TURNS = 6
MAX_TASK_TURNS = 2


def _turn(row):
    result = {"user": str(row.get("user") or "")[:120],
              "agent": str(row.get("agent") or "")[:180]}
    for key in ("request_id", "intent", "success"):
        if key in row:
            result[key] = row[key]
    return result


def build_task_context(source, *, pending_task=None, active_file=None,
                       paper_task_id=None, paper_task=None, task_turns=()):
    context = deepcopy({key: source.get(key) for key in
                        ("page_context", "last_result_summary", "pending_task")})
    if pending_task is not None:
        context["pending_task"] = deepcopy(pending_task)
    if paper_task_id and paper_task:
        context["pending_task"] = deepcopy(paper_task["pending"])
        file = paper_task.get("file") or {}
        context["task_reference"] = {
            "paper_task_id": paper_task_id, "status": paper_task["status"],
            "file": {key: file[key] for key in ("file_id", "title") if key in file} or None,
        }
    else:
        context["task_reference"] = None

    recent = [_turn(row) for row in (source.get("recent_turns") or [])[-MAX_CONTEXT_TURNS:]]
    signatures = set()
    related = []
    # Persisted task IDs establish relevance; text resemblance is not authority.
    if context["task_reference"]:
        for row in reversed(task_turns):
            turn = _turn(row)
            signature = (turn["user"], turn["agent"])
            if signature not in signatures:
                related.append(turn)
                signatures.add(signature)
            if len(related) == MAX_TASK_TURNS:
                break
    context["relevant_task_turns"] = list(reversed(related))
    recent = [row for row in recent if (row["user"], row["agent"]) not in signatures]
    context["recent_turns"] = recent[-(MAX_CONTEXT_TURNS - len(related)):]
    reference = context["task_reference"]
    expected_file = active_file or ((reference or {}).get("file") if reference else None)
    if ((reference or active_file) and (not expected_file or
            (context.get("last_result_summary") or {}).get("file_id") != expected_file["file_id"])):
        context["last_result_summary"] = None
    return context

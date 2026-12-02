"""Cited, conversation-local discussion summaries; never execution authority."""

from copy import deepcopy
import json
import os
import time


SUMMARY_KEY = "agent_context_summary"
RETRY_KEY = "agent_context_summary_retry_after"
VERSION = 1
MIN_BATCH = 4
MAX_BATCH = 8
MAX_ITEMS = 6
MAX_NOTE = 240
MAX_SOURCES = 3
USER_LIMIT = 1200
ANSWER_LIMIT = 1800


def _source(row):
    if not isinstance(row, dict):
        raise ValueError("Invalid summary source")
    request_id, sequence = row.get("request_id"), row.get("sequence")
    task_id, file_id = row.get("paper_task_id"), row.get("file_id")
    if (not isinstance(request_id, str) or not 1 <= len(request_id) <= 128
            or type(sequence) is not int or sequence < 1
            or (task_id is not None and (not isinstance(task_id, str) or not 1 <= len(task_id) <= 80))
            or (file_id is not None and (type(file_id) is not int or file_id < 1))):
        raise ValueError("Invalid summary source")
    return {"request_id": request_id, "sequence": sequence, "paper_task_id": task_id, "file_id": file_id}


def _scope(source):
    if source["paper_task_id"]:
        return "task", source["paper_task_id"]
    return ("file", source["file_id"]) if source["file_id"] else ("conversation", None)


def _stored_items(items):
    if not isinstance(items, list) or len(items) > MAX_ITEMS:
        raise ValueError("Invalid summary items")
    for item in items:
        if (not isinstance(item, dict) or set(item) != {"text", "kind", "sources"}
                or not isinstance(item["text"], str) or not item["text"].strip() or len(item["text"]) > MAX_NOTE
                or not isinstance(item["kind"], str) or item["kind"] not in {"discussion", "open_question"}
                or not isinstance(item["sources"], list) or not 1 <= len(item["sources"]) <= MAX_SOURCES):
            raise ValueError("Invalid summary item")
        sources = [_source(row) for row in item["sources"]]
        if any(set(row) != {"request_id", "sequence", "paper_task_id", "file_id"} for row in item["sources"]):
            raise ValueError("Unexpected summary source fields")
        if (len({_scope(row) for row in sources}) != 1
                or len({row["file_id"] for row in sources if row["file_id"]}) > 1):
            raise ValueError("A summary item must not merge different papers or tasks")
    return items


def validate_summary_input(payload):
    if not isinstance(payload, dict) or set(payload) != {"previous_items", "turns"}:
        raise ValueError("Invalid summary input")
    previous = _stored_items(payload["previous_items"])
    turns = payload["turns"]
    if not isinstance(turns, list) or not 1 <= len(turns) <= MAX_BATCH:
        raise ValueError("Invalid summary batch")
    known = {}
    for item in previous:
        for row in item["sources"]:
            source = _source(row)
            prior = known.setdefault(source["request_id"], source)
            if prior != source:
                raise ValueError("Conflicting summary source")
    last_sequence = max((row["sequence"] for row in known.values()), default=0)
    for row in turns:
        source = _source(row)
        if (set(row) != {"request_id", "sequence", "paper_task_id", "file_id", "user", "agent", "truncated"}
                or type(row["truncated"]) is not bool
                or source["sequence"] <= last_sequence or source["request_id"] in known
                or not isinstance(row.get("user"), str) or len(row["user"]) > USER_LIMIT
                or not isinstance(row.get("agent"), str) or len(row["agent"]) > ANSWER_LIMIT):
            raise ValueError("Invalid summary turn")
        known[source["request_id"]] = source
        last_sequence = source["sequence"]
    return known


def parse_summary(proposal, payload):
    known = validate_summary_input(payload)
    if isinstance(proposal, str):
        proposal = json.loads(proposal)
    if not isinstance(proposal, dict) or set(proposal) != {"items"}:
        raise ValueError("Invalid summary response")
    if not isinstance(proposal["items"], list) or len(proposal["items"]) > MAX_ITEMS:
        raise ValueError("Summary exceeds item budget")
    items = []
    for item in proposal["items"]:
        if not isinstance(item, dict) or set(item) != {"text", "kind", "source_request_ids"}:
            raise ValueError("Invalid summary proposal")
        ids = item["source_request_ids"]
        if (not isinstance(ids, list) or not 1 <= len(ids) <= MAX_SOURCES
                or any(not isinstance(key, str) or key not in known for key in ids)
                or len(set(ids)) != len(ids)):
            raise ValueError("Summary cites an unknown or duplicate source")
        items.append({"text": item["text"], "kind": item["kind"],
                      "sources": [deepcopy(known[key]) for key in ids]})
    return deepcopy(_stored_items(items))


def saved_summary(value, conversation_id):
    try:
        if (not isinstance(value, dict) or type(value.get("version")) is not int or value["version"] != VERSION
                or value.get("conversation_id") != conversation_id
                or type(value.get("through_sequence")) is not int or value["through_sequence"] < 1
                or not isinstance(value.get("through_request_id"), str) or not 1 <= len(value["through_request_id"]) <= 128):
            return None
        _stored_items(value["items"])
        if any(source["sequence"] > value["through_sequence"]
               for item in value["items"] for source in item["sources"]):
            return None
        return deepcopy(value)
    except (KeyError, TypeError, ValueError):
        return None


def refresh_summary(store, state, owner, role, conversation_id, summarize):
    previous = saved_summary(state.get(SUMMARY_KEY), conversation_id)
    status = "reused" if previous else "not_needed"
    if os.getenv("AGENT_CONTEXT_SUMMARY", "1") == "0":
        return None, {"status": "disabled"}
    if time.time() < state.get(RETRY_KEY, 0):
        return previous, {"status": "deferred"}
    turns = store.summary_batch(owner, role, conversation_id, (previous or {}).get("through_sequence", 0))
    if len(turns) >= MIN_BATCH:
        payload = {"previous_items": (previous or {}).get("items", []), "turns": turns}
        try:
            items = parse_summary(summarize(payload), payload)
            previous = {"version": VERSION, "conversation_id": conversation_id,
                        "through_sequence": turns[-1]["sequence"], "through_request_id": turns[-1]["request_id"],
                        "items": items}
            state[SUMMARY_KEY] = previous
            state.pop(RETRY_KEY, None)
            status = "updated"
        except Exception:
            # A failed optional model call must not alter task or result state.
            state[RETRY_KEY] = time.time() + 60
            status = "unavailable"
    return previous, {"status": status, "through_request_id": (previous or {}).get("through_request_id"),
                      "item_count": len((previous or {}).get("items", []))}


def summary_context(summary, *, active_file=None, paper_task_id=None):
    if not summary:
        return None
    file_id = (active_file or {}).get("file_id")
    items = []
    for item in summary["items"]:
        if paper_task_id or file_id:
            matches = all((paper_task_id and row["paper_task_id"] == paper_task_id)
                          or (file_id and row["file_id"] == file_id) for row in item["sources"])
            if not matches:
                continue
        items.append(deepcopy(item))
    if not items:
        return None
    return {"background_only": True, "through_request_id": summary["through_request_id"], "items": items}

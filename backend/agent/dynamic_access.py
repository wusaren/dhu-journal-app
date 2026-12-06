"""Short-lived grants for tools called by the separate Core process."""

import base64
import hashlib
import hmac
import json
import os
import time

from agent.role_policy import can_use_intent
from agent.decision import CHECK_ACTIONS


CHECK_TOOLS = frozenset(CHECK_ACTIONS)
READ_TOOLS = {"get_result_details"}
BATCH_TOOLS = {'list_batches', 'get_batch_analysis', 'export_batch_report'}
WORK_TOOLS = {'start_batch_format', 'start_pdf_extract', 'get_work_status', 'cancel_work'}
HISTORY_LOOKUP = "lookup_result_history"


def _signature(body):
    secret = os.getenv("AGENT_INTERNAL_TOKEN", "dev-agent-internal-token")
    return hmac.new(secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).hexdigest()


def issue_tool_grant(user_id, role, file_ids, task_id=None, read_file_ids=None, batch_ids=None, work_ids=None,
                     read_result_runs=None, check_actions=None, plan_context=None, history_runs=None, history_context=None):
    data = {"user_id": str(user_id), "role": role, "file_ids": file_ids, "issued_at": time.time(),
            "read_file_ids": list(file_ids if read_file_ids is None else read_file_ids)}
    data['batch_ids'] = list(batch_ids or [])
    data['work_ids'] = list(work_ids or [])
    if task_id:
        data["task_id"] = task_id
    if read_result_runs:
        data["read_result_runs"] = read_result_runs
    if history_runs:
        data["history_runs"] = history_runs
    if history_context:
        data["history_context"] = history_context
    if check_actions is not None:
        data["check_actions"] = list(check_actions)
    if plan_context is not None:
        data["plan_context"] = plan_context
    body = base64.urlsafe_b64encode(json.dumps(data).encode("utf-8")).decode("ascii")
    return body + "." + _signature(body)


def authorize_tool(grant, action, file_id, *, history_run_id=None, history_check=None):
    """Validate role and the exact file scope established by the login session."""
    try:
        body, signature = grant.rsplit(".", 1)
        if not hmac.compare_digest(signature, _signature(body)):
            raise ValueError("invalid signature")
        data = json.loads(base64.urlsafe_b64decode(body).decode("utf-8"))
        age = time.time() - data["issued_at"]
        if not 0 <= age <= 600:
            raise ValueError("expired grant")
        if action in WORK_TOOLS:
            if data['role'] != 'secretary' or not isinstance(file_id, str) or file_id not in data.get('work_ids', []):
                raise ValueError('work is outside the granted scope')
        elif action in BATCH_TOOLS:
            if data['role'] != 'secretary':
                raise ValueError('batch tools require a secretary')
            if action != 'list_batches' and (type(file_id) is not int or file_id not in data.get('batch_ids', [])):
                raise ValueError('batch is outside the granted scope')
        elif action == HISTORY_LOOKUP:
            if data["role"] not in {"student", "secretary"} or not data.get("history_context"):
                raise ValueError("history lookup requires an active conversation")
        elif action in READ_TOOLS:
            if data["role"] not in {"student", "secretary"} or type(file_id) is not int:
                raise ValueError("result is outside the read scope")
            if history_run_id is not None:
                entry = data.get("history_runs", {}).get(history_run_id) if isinstance(history_run_id, str) else None
                if not entry or entry["file_id"] != file_id or history_check not in entry["checks"]:
                    raise ValueError("result is outside the history scope")
            elif file_id not in data.get("read_file_ids", []):
                raise ValueError("result is outside the read scope")
        elif action not in CHECK_TOOLS | {"statistics"} or not can_use_intent(data["role"], action):
            raise ValueError("tool is not permitted")
        if action in CHECK_TOOLS and (type(file_id) is not int or file_id not in data["file_ids"]):
            raise ValueError("file is outside the current task")
        if action in CHECK_TOOLS and action not in data.get("check_actions", CHECK_TOOLS):
            raise ValueError("check is outside the current task scope")
    except (ValueError, TypeError, KeyError, AttributeError, UnicodeError) as exc:
        raise ValueError("当前任务没有该工具或论文的访问权限。") from exc
    return data

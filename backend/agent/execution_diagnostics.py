"""Derive the next safe step from actual request state, not model wording."""

from agent.request_recovery import check_outcomes


def journal_tool_statuses(snapshot, request_status):
    return [{"action": row["action"],
             "status": "uncertain" if request_status == "uncertain" and row["status"] == "running" else row["status"]}
            for row in snapshot["tools"]]


def execution_diagnostic(response, snapshot=None):
    status = response.get("status")
    error = response.get("error_code")
    trace = response.get("execution_trace") or []
    recovery = response.get("recovery") or {}
    if status == "completed" and recovery.get("source") == "batch_launch_journal":
        return {"code": "batch_restored", "next_action": "check_progress"}
    if status == "completed" and recovery.get("source") == "pdf_launch_journal":
        return {"code": "pdf_job_restored", "next_action": "check_progress"}
    if status == "completed" and recovery.get("source") == "batch_export_journal":
        return {"code": "batch_report_restored", "next_action": "view_result"}
    if status == "completed" and recovery.get("source") == "tool_journal":
        return {"code": "result_restored", "next_action": "view_result"}
    if status == "uncertain":
        outcomes = check_outcomes(snapshot) if snapshot and snapshot.get("plan") else None
        code = "outcomes_recorded" if outcomes else "execution_unconfirmed"
        return {"code": code, "next_action": "check_progress"}
    if status == "in_progress" or (status == "blocked" and response.get("related_request_id")):
        return {"code": "request_in_progress", "next_action": "check_progress"}
    if status == "partial":
        outcomes = check_outcomes(snapshot) if snapshot and snapshot.get("plan") else None
        if recovery or (outcomes and any(not row["success"] for row in outcomes.values())):
            return {"code": "checks_remaining", "next_action": "resume_pending"}
    if status == "awaiting_input":
        if any(row.get("action") == "select_history_result" and row.get("status") == "unavailable" for row in trace):
            return {"code": "history_unavailable", "next_action": "retry_read"}
        if response.get("read_only_reference") and any(row.get("action") == "external_reference_read_only" for row in trace):
            return {"code": "read_only_reference", "next_action": "rephrase"}
        missing = (response.get("clarification") or {}).get("missing_slots")
        missing = (missing or (response.get("tool_result") or {}).get("missing_slots")
                   or (response.get("pending_task") or {}).get("missing_slots") or [])
        if "task_selection" in missing:
            return {"code": "needs_task_selection", "next_action": "provide_input"}
        if "check_result" in missing:
            return {"code": "needs_result_selection", "next_action": "provide_input"}
        if missing:
            return {"code": "needs_input", "next_action": "provide_input"}
    if status == "unavailable":
        if error in {"missing_model_key", "model_account_unavailable"}:
            return {"code": "model_setup", "next_action": "check_service"}
        if error == "invalid_turn_state":
            return {"code": "intent_unconfirmed", "next_action": "rephrase"}
        if error == "invalid_agent_decision":
            return {"code": "reply_unconfirmed", "next_action": "check_service"}
        if error == "agent_timeout":
            return {"code": "agent_timeout", "next_action": "check_service"}
        return {"code": "agent_unavailable", "next_action": "check_service"}
    return None

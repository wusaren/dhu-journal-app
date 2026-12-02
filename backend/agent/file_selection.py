"""Explicit file references; no model calls or ownership policy."""

from agent.paper_tasks import TASK_ATTACHMENT


def validate_file_selection(selection):
    if (not isinstance(selection, dict) or "file_id" not in selection
            or set(selection) - {"file_id", "source", "usage"}
            or selection.get('source', 'format_check') not in ('format_check', 'pdf_upload', 'pdf_paper')
            or (selection["file_id"] is not None
                and (type(selection["file_id"]) is not int or selection["file_id"] <= 0))
            or ("usage" in selection and (selection["usage"] != "context" or selection["file_id"] is None
                                          or selection.get("source", "format_check") != "format_check"))):
        raise ValueError("论文选择需要有效的 file_id，取消选择请使用 null。")
    return selection["file_id"]


def file_reference(record, source="existing_selection"):
    from agent.format_profiles import FileFormatProfiles
    return {"file_id": record.id, "title": record.title, "source": source,
            'file_type': 'docx', 'selection_source': 'format_check',
            'format_profile': FileFormatProfiles().get(record.id)}


def set_current_file(state, record, source="existing_selection", external=False):
    state.pop('agent_active_pdf', None)
    previous = state.get("agent_active_file")
    if previous and previous["file_id"] != record.id:
        for key in ("agent_dynamic_pending_task", "agent_pending_task", "agent_unfinished_task_id"):
            state.pop(key, None)
    state["agent_active_file"] = file_reference(record, source)
    if external:
        state.pop("agent_history_cursor", None)
        state.pop("agent_latest_task_id", None)
        state["agent_file_selection_changed"] = True
    return state["agent_active_file"]


def clear_current_file(state):
    for key in ("agent_active_file", "agent_active_pdf", "agent_work_selection", "agent_dynamic_pending_task", "agent_pending_task",
                "agent_unfinished_task_id", "agent_latest_task_id", "agent_history_cursor", TASK_ATTACHMENT):
        state.pop(key, None)
    state["agent_file_selection_changed"] = True

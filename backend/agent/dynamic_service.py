"""Business-session adapter for the Jiuwen ReAct service."""

import json
import hashlib
import logging
import os
import re
from urllib import request as urlrequest
from uuid import uuid4
from pathlib import Path

from flask import session

from agent.context_summary import refresh_summary, summary_context
from agent.work_request_recovery import WORK_REQUEST_ACTIONS, work_launch_record, work_progress, reconcile_agent_request
from agent.dynamic_access import CHECK_TOOLS, issue_tool_grant
from agent.execution_diagnostics import execution_diagnostic, journal_tool_statuses
from agent.execution_status import add_reply_execution, scope_confirmation
from agent.file_selection import set_current_file, validate_file_selection
from agent.intents import CLARIFICATION_OPTIONS
from agent.paper_tasks import (
    FOCUS, MAX_PAPER_TASKS, SELECTED, TASKS, needs_task_choice, parse_task_route,
    project_task, save_task, task_attachment_matches, task_catalog,
)
from agent.preferences import AgentPreferenceStore
from agent.result_context import HISTORY_CODE, check_result_binding, detail_read_context
from agent.request_recovery import check_outcomes, complete_check_after_reply_error, remaining_checks
from agent.role_policy import allowed_intents, display_role
from agent.scope_proposal import SCOPE_PROPOSAL, make_scope_proposal
from agent.tools import save_format_file
from agent.task_store import AgentTaskStore, RequestConflict, successful_check_results
from agent.task_context import build_task_context
from models import BatchJob, FormatCheckFile


logger = logging.getLogger(__name__)


def _call_core(path, payload, timeout):
    base = os.getenv("AGENT_CORE_URL", "http://127.0.0.1:5055").rstrip("/")
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urlrequest.Request(base + path, data=raw, method="POST",
                             headers={"Content-Type": "application/json", "X-Agent-Internal-Token":
                                      os.getenv("AGENT_INTERNAL_TOKEN", "dev-agent-internal-token")})
    with urlrequest.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def call_dynamic_core(payload):
    result = _call_core("/agent-run", payload, 250)
    if (not isinstance(result, dict) or not isinstance(result.get("answer"), str)
            or result.get("routed_by") != "jiuwen_react_agent"):
        raise ValueError("invalid dynamic Agent response")
    return result


def call_paper_task_route(payload):
    result = _call_core("/paper-task-route", payload, 16)
    return result.get("route")


def call_context_summary(payload):
    result = _call_core("/context-summary", payload, 16)
    if not isinstance(result, dict) or result.get("success") is not True:
        raise ValueError("Context summary unavailable")
    return {"items": result.get("items")}


def _paper_choice_response(service, role, tasks, message, page_context):
    choices = task_catalog(tasks)
    labels = [f"#{row['task_id']}：{' '.join((row['title'] or row['label'] or row['goal']).split())[:80]}"
              for row in choices]
    clarification = {"missing_slots": ["task_selection"], "requested_checks": [], "question": message}
    answer = message + ("\n\n" + "\n".join(labels) if labels else "")
    response = service._response(role, "clarification", 0.0, True, answer, routed_by="paper_task_selection",
                                 page_context=page_context, tool_result={"missing_slots": ["task_selection"], "recoverable": True})
    response.update(status="awaiting_input", clarification=clarification, file_received=False, paper_tasks=choices)
    return response


def request_fingerprint(role, message, files, page_context, file_selection=None):
    uploads = []
    for file in files:
        digest = hashlib.sha256()
        stream = getattr(file, "stream", None)
        if stream is not None:
            position = stream.tell()
            try:
                stream.seek(0)
                for chunk in iter(lambda: stream.read(65536), b""):
                    digest.update(chunk)
            finally:
                stream.seek(position)
        uploads.append([file.filename, digest.hexdigest()])
    parts = [role, message, page_context, uploads]
    if file_selection is not None:
        parts.append(file_selection)
    raw = json.dumps(parts, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def handle_dynamic_chat(service, user, role, message, files, page_context, request_id=None, file_selection=None):
    if not allowed_intents(role):
        return service._response(role, "unknown", 0.0, False, "当前角色尚未开放智能体功能。")
    if page_context.get('format_profile') is not None:
        from agent.format_profiles import validate_profile
        try:
            validate_profile(page_context['format_profile'])
        except ValueError as exc:
            return service._response(role, 'unknown', 0.0, False, str(exc))
    request_id = request_id or uuid4().hex
    if not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", request_id):
        return service._response(role, "unknown", 0.0, False, "请求编号格式不正确。")
    if file_selection is not None:
        try:
            selected_id = validate_file_selection(file_selection)
            if selected_id and files:
                raise ValueError("请不要同时上传论文和选择已有论文。")
        except ValueError as exc:
            return service._response(role, "unknown", 0.0, False, str(exc), routed_by="dynamic_file_guard")
    store = AgentTaskStore()
    try:
        fingerprint = request_fingerprint(role, message, files, page_context, file_selection)
        task_id, claimed = store.claim_request(user.id, request_id, fingerprint)
    except RequestConflict as exc:
        return service._response(role, "unknown", 0.0, False, str(exc), routed_by="request_conflict")
    external_reference = page_context.get("external_history_reference")
    report = (page_context.get('workspace') or {}).get('report_run')
    advice = (page_context.get('workspace') or {}).get('advice_id')
    workspace = page_context.get('workspace') or {}
    batch_preview = workspace.get('batch_queue') is not None and workspace.get('area') == '批量检测'
    batch_result = workspace.get('batch_result_id')
    knowledge_paper = workspace.get('knowledge_paper')
    reference_only = bool(external_reference or report or advice or batch_preview or batch_result or knowledge_paper)
    if not claimed:
        snapshot = reconcile_agent_request(store, service, user.id, role, store.get_task(task_id, user.id))
        response = task_response(service, role, snapshot)
        if response.get("task_id") and not reference_only:
            restore_task_session(service, user.id, snapshot, response)
        return response
    if not reference_only:
        _isolate_user_session(user.id)
        session["agent_latest_task_id"] = task_id
        session.pop("agent_file_selection_changed", None)
    try:
        if knowledge_paper:
            from agent.knowledge_paper_reader import explain
            try:
                answer, sources = explain(user.id, knowledge_paper, message)
                ok = True
            except (ValueError, PermissionError, FileNotFoundError):
                ok, answer, sources = False, '这篇论文不可访问或原文版本已变化，请重新打开。未读取其他论文。', []
            response = service._response(role, 'result_followup', 1.0, ok, answer,
                                         tool_result={'evidence_sources':sources}, routed_by='knowledge_paper_read')
            response.update(status='completed' if ok else 'unavailable', knowledge_paper=knowledge_paper)
        elif batch_result:
            from services.agent_batch_service import explain_saved_batch
            try:
                if 'batch_check' not in allowed_intents(role):
                    raise PermissionError('仅教务秘书可解读本人的批次。')
                answer = explain_saved_batch(user.id, batch_result, message)
                ok = True
            except (PermissionError, ValueError) as exc:
                ok, answer = False, str(exc)
            response = service._response(role, 'result_followup', 1.0, ok, answer, routed_by='batch_result_read')
            response.update(status='completed' if ok else 'unavailable', batch_result_id=batch_result)
        elif batch_preview:
            from agent.batch_workspace import explain
            allowed = 'batch_check' in allowed_intents(role)
            answer = explain(workspace, message, lambda data: _call_core('/batch-page-question', data, 17)) if allowed else '仅教务秘书可核对批次。'
            response = service._response(role, 'general_chat', 1.0, allowed, answer, routed_by='batch_workspace_read')
            response['status'] = 'completed' if allowed else 'blocked'
        elif advice:
            from flask import g
            from agent.conversations import ConversationStore
            from agent.writing_advice_reader import explain
            from services.writing_advice_history import WritingAdviceHistory
            snapshot = WritingAdviceHistory().discussion_result(user.fs_uniquifier, advice, getattr(g,'writing_discussion_receipt',None))
            prior = ConversationStore().last_advice_chapters(user.id, role, page_context['conversation_id'], advice) if page_context.get('conversation_id') else []
            reading = explain(snapshot, advice, message, prior, lambda data: _call_core('/writing-advice-question', data, 45))
            response = service._response(role, 'result_followup', 1.0, reading.ok, reading.answer, routed_by='writing_advice_read')
            response.update(status='completed' if reading.ok else 'unavailable', advice_focus={
                'version': advice, 'chapters': reading.focus_chapters, 'displayed_chapters': reading.displayed_chapters})
        elif report:
            from services.paper_check_history import PaperCheckHistory
            structure = report.endswith('-structure')
            cursor = None
            if 'format_check' not in allowed_intents(role):
                ok, answer = False, '当前账号没有检测历史访问权限。'
            elif structure:
                from agent.structure_report_reader import explain_report
                ok, answer = explain_report(user.id, report, message, PaperCheckHistory().result,
                                            lambda data: _call_core('/structure-report-question', data, 45))
            else:
                from agent.single_report_reader import asks_for_remainder, explain
                prior = None
                if report.endswith('-format') and page_context.get('conversation_id') and asks_for_remainder(message):
                    from agent.conversations import ConversationStore
                    prior = ConversationStore().last_format_page(user.id, role, page_context['conversation_id'], report)
                ok, answer, cursor = explain(user.id, report, message, PaperCheckHistory().result, prior)
            response = service._response(role, 'result_followup', 1.0, ok, answer, routed_by='structure_report_read' if structure else 'single_report_read')
            response['report_run'] = report
            if cursor is not None:
                response['format_page'] = cursor
            response['status'] = 'completed' if ok else 'unavailable'
        elif external_reference:
            response = _read_external_result(service, user.id, role, message, external_reference)
        else:
            response = _handle_dynamic_task(service, user, role, message, files, page_context,
                                            task_id, store, file_selection)
    except Exception:
        logger.exception("Agent request status uncertain: task=%s", task_id)
        response = service._response(role, "unknown", 0.0, False,
                                     "任务完成状态暂时无法确认，请查询任务进度；不会自动再次执行检查。",
                                     routed_by="task_uncertain")
        response["status"] = "uncertain"
    response.update({"task_id": task_id, "request_id": request_id})
    if reference_only:
        response["read_only_reference"] = True
    response.setdefault("status", "awaiting_input" if response["intent"] == "clarification" else "completed")
    if response.get("reply_error_code") or response.get("status") in {"uncertain", "partial", "awaiting_input", "unavailable", "blocked"}:
        snapshot = store.get_task(task_id, user.id) if response["status"] in {"uncertain", "partial"} else None
        if snapshot and not response.get("execution") and not reference_only:
            add_reply_execution(response, snapshot)
        diagnostic = execution_diagnostic(response, snapshot)
        if diagnostic:
            response["execution_diagnostic"] = diagnostic
        if snapshot and snapshot["tools"]:
            response["tool_statuses"] = journal_tool_statuses(snapshot, response["status"])
    saved = store.finish_request(task_id, user.id, response)
    if saved is not response or reference_only:
        if saved is not response:
            diagnostic = execution_diagnostic(saved)
            if diagnostic:
                saved["execution_diagnostic"] = diagnostic
        return saved
    if response["status"] in {"partial", "uncertain"}:
        session["agent_unfinished_task_id"] = task_id
    elif response["status"] == "cancelled" or (response["status"] == "completed"
                                              and CHECK_TOOLS.intersection(response.get("tool_result") or {})):
        session.pop("agent_unfinished_task_id", None)
    return response


def _isolate_user_session(user_id):
    if session.get("agent_dynamic_user_id") not in {None, str(user_id)}:
        for key in list(session):
            if key.startswith("agent_"):
                session.pop(key, None)
    session["agent_dynamic_user_id"] = str(user_id)


def _read_external_result(service, owner, role, message, record):
    result = call_dynamic_core({
        "message": message or "解读这条已保存检测结果，告诉我主要问题。",
        "role": role, "context": {}, "available_files": [], "allowed_checks": [],
        "result_reply_style": AgentPreferenceStore().get_result_style(owner, role),
        "external_history_reference": record,
        "tool_grant": issue_tool_grant(owner, role, [], history_runs={
            record["run_id"]: {"file_id": record["file_id"], "checks": record["checks"]}}),
    })
    response = service._response(role, result["intent"], 0.0, result.get("success", False), result["answer"],
                                 tool_result=result.get("tool_result"), routed_by=result["routed_by"])
    response.update(status=result.get("status"), execution_trace=result.get("execution_trace") or [],
                    turn_state=result.get("turn_state"), error_code=result.get("error_code"))
    return response


def _handle_dynamic_task(service, user, role, message, files, page_context, task_id, store, file_selection=None):
    user_id = str(user.id)
    uploads = [file for file in files if file and file.filename]
    explicit_task = page_context.get("paper_task_id")
    if explicit_task:
        tasks = session.get(TASKS) or {}
        if (page_context.get("conversation_id") != session.get("agent_conversation_id")
                or session.get(SELECTED) != explicit_task or explicit_task not in tasks):
            return _paper_choice_response(service, role, tasks, "该待办不再处于续做状态，请重新选择。", page_context)
        if (len(uploads) > 1 or any(not file.filename.lower().endswith('.docx') for file in uploads)
                or (file_selection or {}).get('source') in {'pdf_upload', 'pdf_paper'}
                or session.get('agent_active_pdf')):
            return _paper_choice_response(service, role, tasks, "续做仅接受单篇 Word 论文。请退出当前待办后再提交 PDF 或批量任务。", page_context)
    if len(uploads) > 1 and page_context.get('format_profile') == 'english_journal':
        return service._response(role, 'unknown', 0, False, '英文期刊首版仅支持单篇DOCX格式检测，请逐篇提交；不会改用硕士论文批量检测。')
    selected_pdf = (file_selection if file_selection and file_selection.get('file_id')
                    and file_selection.get('source') in {'pdf_upload', 'pdf_paper'} else None)
    if not uploads and file_selection is None and session.get('agent_active_pdf'):
        selected = session['agent_active_pdf']
        selected_pdf = {'file_id': selected['file_id'], 'source': selected['selection_source']}
    if selected_pdf:
        if role != 'secretary':
            return service._response(role, 'unknown', 0, False, 'PDF信息提取仅向教务秘书开放。')
        from agent.existing_files import get_pdf_reference
        from agent.paper_pdf import selected_pdf_stream
        from agent.work_store import WorkStore
        from services.agent_work_service import stage_uploads
        from werkzeug.datastructures import FileStorage
        try:
            reference, path = get_pdf_reference(user.id, selected_pdf['file_id'], selected_pdf['source'])
            key = {**selected_pdf, 'size': path.stat().st_size, 'modified': path.stat().st_mtime_ns,
                   'paper_scope': {name: reference.get(name) for name in ('title', 'page_start', 'page_end', 'pdf_pages')}}
            work = None
            if session.get('agent_work_selection') == key and session.get('agent_work_id'):
                try:
                    saved = WorkStore().get(session['agent_work_id'], user.id)
                    work = WorkStore().public(saved['id'], user.id)
                except ValueError:
                    pass
            if work is None:
                with selected_pdf_stream(user.id, reference, path) as stream:
                    work = stage_uploads(user.id, [FileStorage(stream, filename=reference['file_name'])],
                                         page_context.get('pdf_extraction_consent') is True)
                session['agent_work_selection'] = key
            elif (page_context.get('pdf_extraction_consent') is True and not work['extraction_consent']
                  and work['status'] == 'staged'):
                with WorkStore()._connect() as database:
                    database.execute('UPDATE agent_work SET consent=1 WHERE id=? AND owner=?', (work['job_id'], str(user.id)))
            session['agent_work_id'] = work['job_id']
            session['agent_active_pdf'] = reference
            session.pop('agent_active_file', None)
        except ValueError as exc:
            return service._response(role, 'clarification', 0, False, str(exc),
                tool_result={'missing_slots': ['file'], 'required_file_type': 'pdf'}, routed_by='dynamic_file_guard')
    work_uploads = bool(len(uploads) > 1 or (uploads and uploads[0].filename.lower().endswith('.pdf')))
    if work_uploads:
        if role != 'secretary':
            return service._response(role, 'unknown', 0, False, '批量检测与PDF提取仅向教务秘书开放。')
        from services.agent_work_service import stage_uploads
        try:
            staged = stage_uploads(user.id, uploads, page_context.get('pdf_extraction_consent') is True)
        except ValueError as exc:
            return service._response(role, 'unknown', 0, False, str(exc))
        session['agent_work_id'] = staged['job_id']
        session.pop('agent_active_file', None)
        session.pop('agent_active_pdf', None)
        session.pop('agent_work_selection', None)
        uploads = []
    if any(not file.filename.lower().endswith(".docx") for file in uploads):
        return service._response(
            role, "clarification", 0.0, True,
            "当前动态检查支持一篇 .docx 论文。PDF 提取和批量检测请先使用原页面入口。",
            tool_result={"recoverable": True, "missing_slots": ["file"], "required_file_type": "docx"},
            routed_by="dynamic_file_guard", page_context=page_context,
        )

    conversation_scoped = bool(page_context.get("conversation_id") and page_context["conversation_id"] == session.get("agent_conversation_id"))
    paper_managed = conversation_scoped and not selected_pdf and not work_uploads
    tasks = dict(session.get(TASKS) or {}) if paper_managed else {}
    paper_action, focus_id = "single", None
    attachment_scope = None
    contextual_file = (file_selection or {}).get("usage") == "context"
    if contextual_file and (session.get("agent_active_file") or {}).get("file_id") != file_selection["file_id"]:
        response = service._response(role, "clarification", 0.0, False, "当前论文已变化，请核对选择后再发送。",
                                     routed_by="dynamic_file_guard", page_context=page_context)
        return {**response, "status": "awaiting_input"}
    if tasks:
        selected_id = (file_selection or {}).get("file_id")
        hint = ({"filename": uploads[0].filename[:160]} if uploads else
                {"file_id": selected_id} if selected_id and not contextual_file else None)
        route_payload = {"message": message, "tasks": task_catalog(tasks), "attachment": hint}
        if explicit_task:
            route = {"action": "resume", "task_id": explicit_task}
        elif needs_task_choice(message, tasks):
            route = {"action": "clarify", "task_id": None}
        elif HISTORY_CODE.fullmatch(message.strip()) and not uploads:
            route = {"action": "other", "task_id": None}
        else:
            try:
                route = parse_task_route(call_paper_task_route(route_payload), route_payload)
            except Exception:
                return _paper_choice_response(service, role, tasks, "暂时无法确认你要操作哪项论文待办，本轮没有启动检测。", page_context)
        paper_action = route["action"]
        if paper_action == "clarify":
            return _paper_choice_response(service, role, tasks, "你要继续哪项论文待办？请回复编号或论文名称。", page_context)
        if paper_action == "new":
            if len(tasks) >= MAX_PAPER_TASKS:
                return _paper_choice_response(service, role, tasks, "本对话已有 5 项待办，请先完成或取消一项。", page_context)
            project_task(session, None, None)
            if contextual_file:
                file_selection = None
        elif paper_action == "resume":
            focus_id = route["task_id"]
            task = tasks[focus_id]
            bound = (task["file"] or {}).get("file_id")
            if contextual_file and (bound or not task_attachment_matches(session, focus_id, selected_id)):
                # The composer selection is not a new attachment for this task.
                selected_id, file_selection = None, None
            conflicts = not bound and selected_id and any(key != focus_id and (row["file"] or {}).get("file_id") == selected_id
                                             for key, row in tasks.items())
            if (bound and (uploads or (selected_id and selected_id != bound))) or conflicts:
                return _paper_choice_response(service, role, tasks, "当前附件与要续做的待办不一致。请移除附件后续做，或明确另开一项检查。", page_context)
            project_task(session, focus_id, task)
            if not bound and (uploads or selected_id):
                attachment_scope = task["pending"].get("requested_checks") or None
            if bound and file_selection is not None and not selected_id and not uploads:
                file_selection = None

    active_file = session.get("agent_active_file")
    try:
        if uploads:
            profile = (session.get('agent_dynamic_pending_task') or {}).get('format_profile') or page_context.get('format_profile')
            record = save_format_file(uploads[0], format_profile=profile or 'master_thesis', owner=getattr(user, 'fs_uniquifier', None))
            active_file = set_current_file(session, record, "current_upload")
        elif file_selection is not None and not selected_pdf:
            selected_id = file_selection["file_id"]
            record = FormatCheckFile.query.get(selected_id) if selected_id else None
            if selected_id and (not record or not Path(record.temp_file_path).is_file()):
                session.pop("agent_active_file", None)
                result = service._response(role, "clarification", 0.0, True,
                                           "选中的论文已不存在，请重新选择或上传。",
                                           tool_result={"missing_slots": ["file"]},
                                           routed_by="dynamic_file_guard", page_context=page_context)
                result["status"] = "awaiting_input"
                return result
            if record:
                active_file = set_current_file(session, record)
            else:
                session.pop("agent_active_file", None)
                session.pop('agent_active_pdf', None)
                active_file = None
        elif active_file and not FormatCheckFile.query.get(active_file["file_id"]):
            session.pop("agent_active_file", None)
            active_file = None
    except ValueError as exc:
        return service._response(role, "clarification", 0.0, False, str(exc),
                                 tool_result={"missing_slots": ["file"]},
                                 routed_by="dynamic_file_guard", page_context=page_context)
    except Exception:
        logger.exception("Dynamic Core request did not return a confirmed response: task=%s", task_id)
        return service._response(role, "clarification", 0.0, False, "论文保存失败，请重新上传后重试。",
                                 routed_by="dynamic_file_guard", page_context=page_context)

    related_turns = []
    if conversation_scoped:
        from agent.conversations import ConversationStore
        conversation_store = ConversationStore()
        conversation_id = session["agent_conversation_id"]
        if focus_id:
            related_turns = conversation_store.task_turns(user_id, role, conversation_id, focus_id)
    context = build_task_context(
        service._conversation_context(page_context), pending_task=session.get("agent_dynamic_pending_task"),
        active_file=active_file, paper_task_id=focus_id, paper_task=tasks.get(focus_id), task_turns=related_turns)
    available_files = [active_file] if active_file else []
    file_ids = [] if paper_action == "other" else [item["file_id"] for item in available_files]
    summary = context.get("last_result_summary") or {}
    result_reference = active_file or ({"file_id": summary["file_id"], "title": summary.get("title")}
                                       if type(summary.get("file_id")) is int else None)
    result_file_id = result_reference["file_id"] if result_reference else None
    read_runs, context["last_detail_page"] = detail_read_context(
        result_file_id, session.get("agent_result_binding"), session.get("agent_last_detail_page"))
    history, history_limited = [], False
    history_context = None
    history_cursor = session.get("agent_history_cursor") if not uploads else None
    if paper_managed:
        history, history_limited = conversation_store.result_history(user_id, role, conversation_id)
        history_context = {"conversation_id": conversation_id, "cursor_run": (history_cursor or {}).get("run_id"),
                           "message_hash": hashlib.sha256(message.encode("utf-8")).hexdigest()}
    if active_file:
        store.bind_file(task_id, user_id, active_file)
        busy = store.running_tool_for_file(user_id, active_file["file_id"])
        if busy:
            result = service._response(role, "unknown", 0.0, False,
                                       "这篇论文仍有检查在处理，或执行状态尚未确认。请查询原任务进度，不要重复启动。",
                                       tool_result={"recoverable": True}, routed_by="task_in_progress")
            result.update({"status": "blocked", "related_request_id": busy["request_id"],
                           "file_received": bool(uploads)})
            return result
    previous = store.get_task(session.get("agent_unfinished_task_id"), user_id)
    previous_results = {}
    carried_binding = None
    required_profile = None
    write_checks = attachment_scope
    if not uploads and active_file and previous and (previous.get("file") or {}).get("file_id") == active_file["file_id"]:
        previous_results = successful_check_results(previous)
        carried_binding = check_result_binding(previous, {**previous_results, "file_id": active_file["file_id"]})
        if previous.get("plan") and paper_action in {"single", "resume"}:
            remaining = remaining_checks(previous)
            if not remaining or not explicit_task:
                answer = ("请先查询原请求进度，本轮不会重新检测。" if not remaining else
                          "成功项已保留。请先在论文待办中选择「继续」，再点击发送，仅执行未启动或明确失败的检查。")
                blocked = service._response(role, "unknown", 0.0, False, answer,
                                            tool_result={"recoverable": True}, routed_by="task_recovery_guard")
                blocked.update(status="blocked", related_request_id=previous["request_id"], file_received=False)
                return blocked
            attachment_scope = previous["plan"]["checks"]
            required_profile = previous["plan"]["format_profile"]
            write_checks = remaining
    context["completed_checks"] = sorted(previous_results)
    compaction = None
    if conversation_scoped:
        digest, compaction = refresh_summary(conversation_store, session, user_id, role, conversation_id, call_context_summary)
        context["conversation_summary"] = summary_context(digest, active_file=active_file, paper_task_id=focus_id)
    work_id = session.get('agent_work_id') if role == 'secretary' else None
    available_work = None
    if work_id:
        from services.agent_work_service import get_work
        try:
            available_work = get_work(user.id, work_id)
            available_work.pop('result', None)
        except (ValueError, PermissionError):
            session.pop('agent_work_id', None)
    payload = {"message": message, "role": role, "context": context, "available_files": available_files,
               "result_reply_style": AgentPreferenceStore().get_result_style(user_id, role),
               "allowed_checks": [] if paper_action == "other" else sorted(CHECK_TOOLS & allowed_intents(role)),
               "can_query_statistics": "statistics" in allowed_intents(role),
               "task_id": task_id, "previous_results": previous_results,
               "result_reference": result_reference,
               "result_history": history,
               "result_history_limited": history_limited,
               "history_cursor": history_cursor,
               "history_lookup_available": bool(history_context),
               "previous_file_id": active_file["file_id"] if previous_results else None,
               "record_check_plan": True,
               "tool_grant": issue_tool_grant(user_id, role, file_ids, task_id=task_id,
                                              read_file_ids=[result_file_id] if result_reference else [],
                                              read_result_runs={str(result_file_id): read_runs} if read_runs else None,
                                              history_context=history_context,
                                              check_actions=write_checks,
                                              plan_context={"paper_task_id": focus_id, "expected_profile": required_profile,
                                                            "goal": (context.get("pending_task") or {}).get("goal") or message[:300],
                                                            "carried": (carried_binding or {}).get("runs", {})},
                                              batch_ids=[b.id for b in BatchJob.query.filter_by(operator_id=user.id).order_by(BatchJob.created_at.desc(), BatchJob.id.desc()).limit(50)] if role == 'secretary' else [],
                                              work_ids=[work_id] if available_work else [])}
    payload['available_work'] = available_work
    if attachment_scope:
        payload["paper_attachment_scope"] = attachment_scope
    if page_context.get('format_profile'):
        payload['format_profile'] = page_context['format_profile']
    payload['can_query_batches'] = role == 'secretary'
    payload['batch_reference'] = session.get('agent_batch_reference') if role == 'secretary' else None
    try:
        result = call_dynamic_core(payload)
    except Exception:
        # Never fall back to executing checks after an uncertain HTTP outcome.
        result = {"success": False, "intent": "unknown", "status": "uncertain",
                  "answer": "动态智能体服务暂时无法连接。已上传论文仍保留在当前会话。"
                            "若请求曾开始处理，请先查看论文记录再重试，避免重复检测。",
                  "tool_result": {"recoverable": True}, "routed_by": "jiuwen_react_unavailable",
                  "plan": {}, "execution_trace": []}

    journal = store.get_task(task_id, user_id)
    journal_plan = journal.get("plan") if journal else None
    if paper_action != "other":
        result = complete_check_after_reply_error(result, journal, role, active_file, focus_id) or result
    pending = result.get("pending_task")
    status = result.get("status")
    tool_result = result.get("tool_result") or {}
    if status in {"partial", "unavailable", "uncertain"} and journal and any(
        row['action'] in WORK_REQUEST_ACTIONS and row['status'] != 'failed' for row in journal['tools']
    ):
        status = "uncertain"
        result["answer"] = "后台任务的回复未完整返回，请先查看原请求进度，不要重新提交。"
        result["success"] = False
    if journal_plan and (status == "unavailable" or (status in {"partial", "uncertain"} and not check_outcomes(journal))):
        status = "uncertain"
        result["answer"] = "检测完成状态仍待确认。已落盘的结果会保留，请查询进度，不要重复启动检测。"
        result["success"] = False
        pending = {"task_kind": "paper_check", "goal": journal_plan["goal"], "requested_checks": journal_plan["checks"],
                   "missing_slots": [], "format_profile": journal_plan["format_profile"]}
        tool_result = {**active_file, **successful_check_results(journal), "success": False, "recoverable": True}
    if result.get("error_code") == "paper_attachment_scope_conflict" and focus_id:
        project_task(session, focus_id, tasks[focus_id])
        note = "附件已保存到论文列表，但未绑定待办。" if uploads else ""
        file = (journal or {}).get("file")
        execution = scope_confirmation(file, focus_id, attachment_scope or [], result.get("proposed_checks"))
        proposal = None
        if execution and not journal['tools'] and not journal_plan:
            proposal = make_scope_proposal(role, focus_id, tasks[focus_id], file, record, execution['proposed_checks'])
        if proposal:
            session[SCOPE_PROPOSAL] = {**proposal, 'source_request_id': journal['request_id']}
            response = service._response(role, 'clarification', 0.0, True, note + '本轮检查范围与原待办不同，尚未启动检测。',
                                         routed_by='paper_task_selection', page_context=page_context)
            response.update(status='awaiting_input', execution={**execution, 'confirmation_id': proposal['id']})
        else:
            response = _paper_choice_response(service, role, tasks,
                note + '本轮检查范围与原待办不同。请重新选择待办或为这篇论文另开检查。', page_context)
        response["file_received"] = bool(uploads)
        return response
    completed_check = status == "completed" and bool(CHECK_TOOLS.intersection(tool_result))
    if paper_managed and paper_action != "other":
        if (status == "partial" and not pending and (result.get("turn_state") or {}).get("kind") == "check"):
            turn = result["turn_state"]
            pending = {"task_kind": "paper_check", "goal": turn["goal"], "requested_checks": turn["requested_checks"], "missing_slots": []}
            if turn.get("format_profile"):
                pending["format_profile"] = turn["format_profile"]
        focused_pending = (tasks.get(focus_id) or {}).get("pending") or {}
        profile = ((result.get("turn_state") or {}).get("format_profile") or focused_pending.get("format_profile") or page_context.get("format_profile")
                   or (active_file or {}).get("format_profile"))
        if status != "uncertain" or journal_plan:
            save_task(session, tasks, focus_id, message, pending, active_file, status, task_id, completed_check, profile)
        if completed_check and tasks:
            result["answer"] += f"\n\n本对话另有 {len(tasks)} 项论文待办已保留。"
    if available_work:
        tool_result.setdefault('background_job', available_work)
    if status == 'completed' and tool_result.get('background_job') and result.get('intent') == 'background_work':
        session.pop('agent_dynamic_pending_task', None)
    batch_reference = tool_result.get('batch_reference')
    if role == 'secretary' and isinstance(batch_reference, dict) and type(batch_reference.get('batch_id')) is int:
        owned = BatchJob.query.filter_by(id=batch_reference['batch_id'], operator_id=user.id).first()
        if owned:
            session['agent_batch_reference'] = batch_reference
    if status == 'cancelled':
        session.pop('agent_batch_reference', None)
    history_page = None
    history_ids = {row["run_id"]: row["file_id"] for row in history}
    for page in tool_result.get("detail_pages") or []:
        if not isinstance(page, dict):
            continue
        run_id = (page.get("source") or {}).get("task_id")
        if page.get("history_ref") and paper_managed and isinstance(run_id, str):
            if run_id not in history_ids:
                matches, _ = conversation_store.result_history(user_id, role, conversation_id, limit=None, run_id=run_id)
                history_ids[run_id] = matches[0]["file_id"] if matches else None
            if type(page.get("file_id")) is int and page["file_id"] == history_ids[run_id]:
                history_page = {"run_id": run_id, "page": page}
            continue
        if (result_reference and page.get("file_id") == result_reference["file_id"]
                and type(page.get("offset")) is int and type(page.get("limit")) is int):
            session["agent_last_detail_page"] = page
    if history_page:
        session["agent_history_cursor"] = history_page
    elif completed_check or uploads or (result.get("intent") == "result_followup" and status == "completed"):
        session.pop("agent_history_cursor", None)
    if pending:
        session["agent_dynamic_pending_task"] = pending
    elif status == 'completed' and batch_reference and 'batch_id' in (session.get('agent_dynamic_pending_task') or {}).get('missing_slots', []):
        session.pop('agent_dynamic_pending_task', None)
    elif status == "cancelled" or (status == "completed" and any(key in tool_result for key in CHECK_TOOLS)):
        session.pop("agent_dynamic_pending_task", None)
        session.pop("agent_pending_task", None)
        if status == "cancelled":
            session.pop("agent_active_file", None)
    clarification = result.get("clarification") if "clarification" in result else pending
    if (status == "awaiting_input" and "task_type" in (clarification or {}).get("missing_slots", [])
            and (clarification or {}).get('task_kind') != 'work'
            and (result.get('turn_state') or {}).get('kind') not in {'work', 'batch', 'other', 'conversation', 'result_followup'}):
        tool_result["clarification_options"] = [*CLARIFICATION_OPTIONS,
            {"intent": "structure_check", "label": "结构合理性检测", "message": "只检查论文结构合理性。"},
            {"intent": "numeric_check", "label": "数值一致性检测", "message": "只核对论文数值一致性。"}]
    else:
        tool_result.pop('clarification_options', None)

    result_binding = None
    if tool_result.get("file_id") and any(key in tool_result for key in CHECK_TOOLS):
        record = FormatCheckFile.query.get(tool_result["file_id"])
        if record:
            service._remember_file(record, result["intent"])
        result_binding = check_result_binding(journal, tool_result, carried_binding)
        _remember_check_result(service, result["intent"], tool_result, result_binding, reset_cursor=True)
        if status == "completed":
            session.pop("agent_active_file", None)
        tool_result["suggested_prompts"] = service._next_step_prompts(result["intent"])
    service._remember_turn(message, result["answer"], result["intent"], result.get("success", False))
    response = service._response(
        role, result["intent"], 0.0, result.get("success", False), result["answer"], tool_result=tool_result,
        routed_by=result["routed_by"], page_context=page_context,
    )
    response.update({"status": status, "plan": result.get("plan") or {},
                     "execution_trace": result.get("execution_trace") or [],
                     "pending_task": pending,
                     "clarification": result.get("clarification"),
                     "turn_state": result.get("turn_state"),
                     "decision": result.get("decision"),
                     "error_code": result.get("error_code"),
                     "file_received": bool((uploads and active_file) or work_uploads)})
    if result_binding:
        response["result_binding"] = result_binding
    if compaction:
        response["context_compaction"] = compaction
    if result.get("reply_error_code"):
        response.update(reply_error_code=result["reply_error_code"], recovery=result["recovery"],
                        tool_statuses=journal_tool_statuses(journal, status))
    if paper_managed and tasks:
        response["paper_tasks"] = task_catalog(tasks)
    add_reply_execution(response, journal, focus_id or (session.get(FOCUS) if paper_managed and paper_action != "other" else None))
    return response


def _remember_check_result(service, intent, results, binding, reset_cursor=False):
    if reset_cursor or session.get("agent_result_binding") != binding:
        session.pop("agent_last_detail_page", None)
    service._remember_result(intent, results)
    if binding:
        session["agent_result_binding"] = binding
    else:
        session.pop("agent_result_binding", None)


def task_response(service, role, snapshot):
    saved = snapshot.get("response") or {}
    if role != 'secretary' and (saved.get('intent') in {'batch_report', 'background_work'}
                               or any((saved.get('tool_result') or {}).get(key) for key in ('background_job', 'batch_reference', 'batch_choices', 'batch_analysis', 'batch_artifacts'))
                               or any(item['action'] in WORK_REQUEST_ACTIONS for item in snapshot['tools'])):
        return service._response(role, 'unknown', 0.0, False, '当前角色没有批次结果访问权限。')
    if not allowed_intents(role) or ((saved.get("intent") == "statistics"
                                    or any(item["action"] == "statistics" for item in snapshot["tools"]))
                                   and "statistics" not in allowed_intents(role)):
        return service._response(role, "unknown", 0.0, False, "当前角色没有该任务的访问权限。")
    status = snapshot["status"]
    if snapshot["response"] and status not in {"running", "uncertain"}:
        response = dict(snapshot["response"])
    else:
        results = dict(saved.get("tool_result") or {})
        results.update(snapshot.get("carried") or {})
        results.update({item["action"]: item["result"] for item in snapshot["tools"]
                        if item["action"] in CHECK_TOOLS and item["result"] is not None})
        statistics = next((item["result"] for item in snapshot["tools"]
                           if item["action"] == "statistics" and item["result"] is not None), None)
        if statistics:
            results["data"] = statistics.get("data") or {}
        if snapshot["file"]:
            results.update(snapshot["file"])
        intent = "paper_check" if len(CHECK_TOOLS & results.keys()) > 1 else next(iter(CHECK_TOOLS & results.keys()), "unknown")
        if statistics and intent == "unknown":
            intent = "statistics"
        response = service._response(role, intent, 0.0, False,
                                     "任务仍在处理或完成状态尚未确认。已经返回的检查结果保留在下方；查询进度不会重新检测。",
                                     tool_result=results, routed_by="task_status")
        response["status"] = "in_progress" if status == "running" else "uncertain"
        if status == "uncertain" and snapshot.get("plan"):
            plan = snapshot["plan"]
            response["pending_task"] = {"task_kind": "paper_check", "goal": plan["goal"],
                                        "requested_checks": plan["checks"], "missing_slots": [],
                                        "format_profile": plan["format_profile"]}
    if role == 'secretary' and work_launch_record(snapshot):
        job = work_progress(snapshot['owner_id'], snapshot)
        results = dict(response.get('tool_result') or {})
        results.pop('background_job', None)
        if job:
            results['background_job'] = job
        if job and job['batch_id']:
            results['batch_reference'] = {'batch_id': job['batch_id']}
        else:
            results.pop('batch_reference', None)
        if not job and response.get('status') == 'completed':
            response.update(success=False, status='unavailable', answer='原后台任务当前不可访问，没有重新提交。')
            response.pop('execution_diagnostic', None)
            response.pop('recovery', None)
        response['tool_result'] = results
    tool_statuses = journal_tool_statuses(snapshot, status)
    if (response.get('recovery') or {}).get('source') == 'batch_launch_journal':
        for item in tool_statuses:
            if item['action'] == 'start_batch_format':
                item['status'] = 'succeeded'
    if status == "recovered":
        tool_statuses.extend({"action": action, "status": "reused"} for action in sorted(snapshot["carried"]))
        tool_statuses.extend({"action": action, "status": "not_started"}
                             for action in (response.get("recovery") or {}).get("not_started_checks", []))
    response.update({"role": role, "role_name": display_role(role),
                     "task_id": snapshot["task_id"], "request_id": snapshot["request_id"],
                     "file_received": bool(snapshot["file"]),
                     "tool_statuses": tool_statuses,
                     "replayed": True})
    if saved.get("read_only_reference"):
        response["read_only_reference"] = True
    if not response.get("read_only_reference"):
        add_reply_execution(response, snapshot)
    diagnostic = execution_diagnostic(response, snapshot)
    if diagnostic:
        response["execution_diagnostic"] = diagnostic
    return response


def restore_task_session(service, user_id, snapshot, response):
    _isolate_user_session(user_id)
    if (response.get('execution') or {}).get('state') == 'awaiting_confirmation':
        return
    if session.get("agent_file_selection_changed"):
        return
    if session.get("agent_latest_task_id") not in {None, snapshot["task_id"]}:
        return
    batch_reference = (response.get('tool_result') or {}).get('batch_reference')
    if batch_reference and type(batch_reference.get('batch_id')) is int:
        batch = BatchJob.query.filter_by(id=batch_reference['batch_id'], operator_id=int(user_id)).first()
        if batch:
            session['agent_batch_reference'] = batch_reference
    if response.get('status') == 'cancelled':
        session.pop('agent_batch_reference', None)
    job = (response.get('tool_result') or {}).get('background_job') or {}
    if job.get('kind') == 'batch_format' and job.get('batch_id'):
        session['agent_work_id'] = job['job_id']
        if (session.get('agent_dynamic_pending_task') or {}).get('work_action') == 'start_batch_format':
            session.pop('agent_dynamic_pending_task', None)
    if job.get('kind') == 'pdf_extract' and job.get('status') != 'staged':
        session['agent_work_id'] = job['job_id']
        if (session.get('agent_dynamic_pending_task') or {}).get('work_action') == 'start_pdf_extract':
            session.pop('agent_dynamic_pending_task', None)
    session["agent_latest_task_id"] = snapshot["task_id"]
    session["agent_dynamic_user_id"] = str(user_id)
    recovery = response.get("recovery") or (snapshot.get("plan") if response.get("status") == "uncertain" else None)
    if recovery and snapshot.get("plan") and session.get("agent_conversation_id"):
        tasks = dict(session.get(TASKS) or {})
        task_id = recovery.get("paper_task_id") or next((key for key, row in tasks.items()
                    if row.get("unfinished_id") == snapshot["task_id"]), None)
        if response["status"] in {"partial", "uncertain"} and not task_id:
            task_id = snapshot["task_id"][:8]
        save_task(session, tasks, task_id, "", response.get("pending_task"), snapshot["file"], response["status"],
                  snapshot["task_id"], response["status"] == "completed")
    if snapshot["file"] and response.get("status") not in {"completed", "cancelled"}:
        session["agent_active_file"] = snapshot["file"]
    pending = response.get("pending_task") or (snapshot.get("response") or {}).get("pending_task")
    if pending:
        session["agent_dynamic_pending_task"] = pending
    elif batch_reference and response.get('status') == 'completed' and 'batch_id' in (session.get('agent_dynamic_pending_task') or {}).get('missing_slots', []):
        session.pop('agent_dynamic_pending_task', None)
    elif response.get("status") == "cancelled" or (response.get("status") == "completed"
                                                   and any(action in (response.get("tool_result") or {}) for action in CHECK_TOOLS)):
        session.pop("agent_dynamic_pending_task", None)
        session.pop("agent_pending_task", None)
    if response.get("status") == "cancelled" or (response.get("status") == "completed"
                                                 and CHECK_TOOLS.intersection(response.get("tool_result") or {})):
        session.pop("agent_active_file", None)
        session.pop("agent_unfinished_task_id", None)
    results = response.get("tool_result") or {}
    if results.get("file_id") and any(action in results for action in CHECK_TOOLS):
        record = FormatCheckFile.query.get(results["file_id"])
        if record:
            service._remember_file(record, response["intent"])
        _remember_check_result(service, response["intent"], results, check_result_binding(snapshot, results))
    if response.get("status") in {"partial", "uncertain", "in_progress"}:
        session["agent_unfinished_task_id"] = snapshot["task_id"]

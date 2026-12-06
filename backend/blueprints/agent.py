"""Agent API routes."""

import json
import os
import re
from pathlib import Path

from flask import Blueprint, g, jsonify, request, session, send_file
from flask_security import auth_required, current_user

from agent.service import PaperAgentService
from agent.dynamic_access import BATCH_TOOLS, CHECK_TOOLS, WORK_TOOLS, authorize_tool
from agent.dynamic_service import _isolate_user_session, restore_task_session, task_response
from agent.execution_status import background_execution
from agent.file_selection import clear_current_file, file_reference, set_current_file, validate_file_selection
from agent.paper_tasks import SELECTED, TASKS, TASK_ATTACHMENT, project_task
from agent.role_policy import allowed_intents, normalize_role
from agent.scope_proposal import SCOPE_ID_PATTERN, SCOPE_LABELS, SCOPE_PROPOSAL
from agent.task_store import AgentTaskStore
from agent.tools import get_statistics, run_format_check, run_term_check
from agent.result_reader import read_result_details
from models import FormatCheckFile


agent_bp = Blueprint("agent", __name__, url_prefix="/api/agent")


@agent_bp.route('/preferences', methods=['GET', 'PUT', 'DELETE'])
@auth_required()
def answer_preferences():
    from agent.conversations import identity
    from agent.preferences import AgentPreferenceStore

    try:
        owner, role = identity()
    except ValueError:
        return jsonify({'success': False, 'message': '当前角色没有答复偏好访问权限。'}), 403
    store = AgentPreferenceStore()
    if request.method == 'PUT':
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or set(data) != {'result_style'}:
            return jsonify({'success': False, 'message': '答复偏好格式不正确。'}), 400
        try:
            store.save_result_style(owner, role, data['result_style'])
        except ValueError:
            return jsonify({'success': False, 'message': '不支持该答复偏好。'}), 400
    elif request.method == 'DELETE':
        store.clear_result_style(owner, role)
    return jsonify({'success': True, 'data': {'result_style': store.get_result_style(owner, role)}})


@agent_bp.get('/files')
@auth_required()
def existing_agent_files():
    role = normalize_role([item.name for item in current_user.roles])
    file_type = request.args.get('file_type', 'docx')
    if not allowed_intents(role) or (file_type == 'pdf' and role != 'secretary'):
        return jsonify({'success': False, 'message': '当前角色无权选择此类论文。'}), 403
    from agent.existing_files import file_catalog
    try:
        data = file_catalog(current_user.id, file_type, request.args.get('q', '').strip(), request.args.get('catalog'))
        data['can_select_pdf'] = role == 'secretary'
        return jsonify({'success': True, 'data': data})
    except ValueError as exc:
        return jsonify({'success': False, 'message': str(exc)}), 400


@agent_bp.get('/files/<int:file_id>/format-report')
@auth_required()
def single_format_report(file_id):
    role = normalize_role([item.name for item in current_user.roles])
    if 'format_check' not in allowed_intents(role):
        return jsonify({'success': False, 'message': '当前角色未开放格式报告访问。'}), 403
    _isolate_user_session(current_user.id)
    saved = AgentTaskStore().latest_check_result(current_user.id, file_id, 'format_check')
    selected = session.get('agent_active_file') or {}
    if not saved and selected.get('file_id') != file_id:
        return jsonify({'success': False, 'message': '请先选择该论文，或从本账号的检测记录打开报告。'}), 403
    record = FormatCheckFile.query.get(file_id)
    if not record or not record.report_path:
        return jsonify({'success': False, 'message': '该论文尚无已保存的检测报告。'}), 404
    from flask import current_app
    root = Path(current_app.config['FORMAT_CHECK_REPORTS_FOLDER']).resolve()
    path = Path(record.report_path).resolve()
    if not path.is_relative_to(root) or not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
        return jsonify({'success': False, 'message': '报告文件不存在或不在有效目录中。'}), 404
    if request.args.get('download') == '1':
        return send_file(path, as_attachment=True, download_name=record.title + '_格式检测报告.txt', mimetype='text/plain')
    import hashlib
    from agent.format_profiles import FileFormatProfiles, PROFILES, result_profile
    profile = FileFormatProfiles().get(file_id)
    if saved and result_profile(saved['result']) != profile:
        saved = None
    raw = path.read_bytes()
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        return jsonify({'success': False, 'message': '报告文本编码无法识别，请下载原件查看。'}), 422
    return jsonify({'success': True, 'data': {'file_id': file_id, 'title': record.title, 'report_text': text,
        'format_profile': profile, 'format_profile_label': PROFILES[profile]['label'],
        'summary': {'total_checks': record.total_checks, 'passed_checks': record.passed_checks,
                    'failed_checks': record.failed_checks, 'pass_rate': record.pass_rate},
        'template_snapshot': ((saved or {}).get('result', {}).get('data') or {}).get('template_snapshot'),
        'sha256': hashlib.sha256(raw).hexdigest()}})


@agent_bp.route("/chat", methods=["POST"])
@auth_required()
def chat():
    """Agent chat endpoint.

    Accepts either JSON text requests or multipart requests with file/files.
    """
    if request.content_type and request.content_type.startswith("multipart/form-data"):
        message = request.form.get("message", "")
        page_context = _parse_page_context(request.form.get("page_context"))
        request_id = request.form.get("request_id")
        conversation_id = request.form.get('conversation_id')
        paper_task_id = request.form.get('paper_task_id')
        selection_text = request.form.get("file_selection")
        reference_text = request.form.get("history_reference")
        try:
            file_selection = json.loads(selection_text) if selection_text is not None else None
            history_reference = json.loads(reference_text) if reference_text is not None else None
        except (ValueError, TypeError):
            return jsonify({"success": False, "message": "论文选择或检测引用格式不正确。"}), 400
        files = request.files.getlist("files") or request.files.getlist("file")
    else:
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict):
            return jsonify({"success": False, "message": "请求内容必须是 JSON 对象。"}), 400
        message = data.get("message", "")
        page_context = data.get("page_context") or {}
        request_id = data.get("request_id")
        conversation_id = data.get('conversation_id')
        paper_task_id = data.get('paper_task_id')
        file_selection = data.get("file_selection")
        history_reference = data.get("history_reference")
        files = []

    if not isinstance(message, str) or not isinstance(page_context, dict):
        return jsonify({"success": False, "message": "消息和页面上下文格式不正确。"}), 400
    page_context.pop('paper_task_id', None)
    if 'workspace' in page_context:
        from agent.task_context import workspace_snapshot
        raw_workspace = page_context.pop('workspace')
        snapshot = workspace_snapshot(raw_workspace)
        if isinstance(raw_workspace, dict) and (set(raw_workspace) & {'report_run','advice_id','advice_receipt','knowledge_paper'}
                or raw_workspace.get('phase') in ('解读结构报告','解读本轮报告','解读写作建议','解读参考论文')):
            targets = set(raw_workspace) & {'report_run','advice_id','knowledge_paper'}
            if len(targets) != 1 or not targets.issubset(snapshot or {}) or set(raw_workspace) & {'batch_queue', 'batch_result_id'}:
                return jsonify(success=False, message='解读对象无效，请重新打开原结果。'), 400
            if 'advice_receipt' in raw_workspace:
                from flask import g
                from services.writing_advice_history import MAX_RECEIPT
                token = raw_workspace['advice_receipt']
                if 'advice_id' not in targets or not isinstance(token, str) or len(token) > MAX_RECEIPT:
                    return jsonify(success=False, message='写作建议凭证无效。'), 400
                g.writing_discussion_receipt = token
            if files or file_selection is not None or paper_task_id is not None or history_reference is not None:
                return jsonify(success=False, message='解读是只读操作，不能同时提交其他论文或待办。'), 400
            if os.getenv('AGENT_MODE', 'react').lower() != 'react':
                return jsonify(success=False, message='当前助手模式不支持只读解读。'), 409
        if isinstance(raw_workspace, dict) and ('batch_result_id' in raw_workspace or raw_workspace.get('phase') == '解读批次结果'):
            from agent.role_policy import normalize_role, SECRETARY_ROLE
            if normalize_role(role.name for role in current_user.roles) != SECRETARY_ROLE:
                return jsonify(success=False, message='仅教务秘书可解读本人的批次。'), 403
            if ('batch_result_id' not in (snapshot or {}) or
                    set(raw_workspace) & {'batch_queue', 'report_run', 'advice_id', 'advice_receipt'} or files or
                    any(x is not None for x in (file_selection, paper_task_id, history_reference))):
                return jsonify(success=False, message='请选择一个已保存的批次，不能同时提交其他任务。'), 400
            if os.getenv('AGENT_MODE', 'react').lower() != 'react':
                return jsonify(success=False, message='当前助手模式不支持只读解读。'), 409
        elif isinstance(raw_workspace, dict) and ('batch_queue' in raw_workspace or
                raw_workspace.get('area') == '批量检测' and raw_workspace.get('phase') != '批次历史'):
            from agent.role_policy import normalize_role, SECRETARY_ROLE
            if normalize_role(role.name for role in current_user.roles) != SECRETARY_ROLE:
                return jsonify(success=False, message='仅教务秘书可核对批量检测配置。'), 403
            if 'batch_queue' not in (snapshot or {}) or files or any(x is not None for x in (file_selection, paper_task_id, history_reference)):
                return jsonify(success=False, message='批次清单不可用或与其他任务冲突，请重新核对页面。本轮未提交。'), 400
            if os.getenv('AGENT_MODE', 'react').lower() != 'react':
                return jsonify(success=False, message='当前助手模式不支持核对批次。本轮未提交。'), 409
        if snapshot:
            page_context['workspace'] = snapshot
    page_context.pop('external_history_reference', None)
    if paper_task_id is not None:
        if not conversation_id or not isinstance(paper_task_id, str) or not re.fullmatch(r'[a-f0-9]{8}', paper_task_id):
            return jsonify({'success': False, 'message': '请选择有效的当前对话待办。'}), 400
        page_context['paper_task_id'] = paper_task_id
    if len(message) > 12000:
        return jsonify({'success': False, 'message': '单条消息不能超过12000个字符。'}), 400
    if request_id is not None and (not isinstance(request_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', request_id)
                                   or re.fullmatch(SCOPE_ID_PATTERN, request_id)):
        return jsonify({'success': False, 'message': '请求编号格式不正确。'}), 400
    if file_selection is not None:
        try:
            selected_id = validate_file_selection(file_selection)
            if selected_id and files:
                raise ValueError("请在上传新论文和选择已有论文之间选择一种方式。")
        except ValueError as exc:
            return jsonify({"success": False, "message": str(exc)}), 400
    if history_reference is not None:
        if (not isinstance(history_reference, dict) or set(history_reference) != {'conversation_id', 'run_id'}
                or any(not isinstance(value, str) or not re.fullmatch(r'[a-f0-9]{32}', value)
                       for value in history_reference.values())
                or not isinstance(conversation_id, str) or files or file_selection is not None or paper_task_id is not None):
            return jsonify({'success': False, 'message': '只读检测引用必须单独发送，不能同时附论文或续做待办。'}), 400
        if os.getenv("AGENT_MODE", "react").lower() != "react":
            return jsonify({'success': False, 'message': '当前 Agent 模式不支持只读检测引用。'}), 409

    conversation = None
    if conversation_id is not None:
        from agent.conversations import ConversationStore, identity, restore_state
        from uuid import uuid4
        try:
            owner, role = identity()
            if not isinstance(conversation_id, str):
                raise ValueError('对话编号格式不正确。')
            request_id = request_id or uuid4().hex
            conversation = ConversationStore()
            filenames = [f.filename for f in files]
            if history_reference is not None:
                try:
                    record = conversation.get_reference_result(owner, role, conversation_id,
                        history_reference['conversation_id'], history_reference['run_id'])
                except ValueError:
                    return jsonify({'success': False, 'message': '引用的检测不存在或不可访问。'}), 404
                page_context['external_history_reference'] = record
                filenames = ["引用检测：" + (record["title"] or f"论文 #{record['file_id']}")]
            state = conversation.begin(owner, role, conversation_id, request_id, message, filenames)
            restore_state(state, conversation_id)
            page_context = {**page_context, 'conversation_id': conversation_id}
        except ValueError as exc:
            return jsonify({'success': False, 'message': str(exc)}), 409
    try:
        service = PaperAgentService()
        result = service.handle(current_user, message, files, page_context=page_context,
                                request_id=request_id, file_selection=file_selection)
    except Exception:
        if conversation:
            conversation.finish(owner, role, conversation_id, request_id,
                                {'success': False, 'status': 'uncertain', 'answer': '请求状态待确认，请查询原任务进度。'})
        raise
    if conversation:
        from agent.paper_tasks import paper_task_data
        result['conversation_id'] = conversation_id
        result.update(paper_task_data(session))
        conversation.finish(owner, role, conversation_id, request_id, result)
    return jsonify(result)


@agent_bp.post('/conversations/<key>/scope-confirmation')
@auth_required()
def confirm_check_scope(key):
    from agent.conversations import ConversationStore, identity, restore_state
    from agent.paper_tasks import paper_task_data
    from agent.scope_execution import resolve_scope

    data = request.get_json(silent=True)
    if (not isinstance(data, dict) or set(data) != {'confirmation_id', 'action'}
            or not re.fullmatch(r'[a-f0-9]{32}', key)
            or not isinstance(data['confirmation_id'], str) or not re.fullmatch(SCOPE_ID_PATTERN, data['confirmation_id'])
            or not isinstance(data['action'], str) or data['action'] not in SCOPE_LABELS):
        return jsonify({'success': False, 'message': '范围确认参数不正确。'}), 400
    if os.getenv('AGENT_MODE', 'react').lower() != 'react':
        return jsonify({'success': False, 'message': '当前模式不支持范围确认。'}), 409
    confirmation_id, action = data['confirmation_id'], data['action']
    try:
        owner, role = identity()
        store = ConversationStore()
        state, task_id, proposal = store.begin_scope_confirmation(owner, role, key, confirmation_id, action)
    except ValueError as exc:
        return jsonify({'success': False, 'message': str(exc)}), 409
    service = PaperAgentService()
    if not proposal:
        response = task_response(service, role, store.get_task(task_id, owner))
        return jsonify({**response, **paper_task_data(state), 'conversation_id': key})
    restore_state(state, key)
    try:
        response = resolve_scope(service, store, owner, role, task_id, action, proposal)
    except Exception:
        from flask import current_app
        current_app.logger.exception('Confirmed paper check status uncertain: task=%s', task_id)
        response = service._response(role, 'unknown', 0.0, False, '确认请求状态待核对，请查看进度，不要重复提交。',
                                     routed_by='scope_confirmation')
        response['status'] = 'uncertain'
    response.update(task_id=task_id, request_id=confirmation_id, conversation_id=key, **paper_task_data(session))
    saved = store.finish_request(task_id, owner, response)
    if saved is not response:
        return _task_status_response(store.get_task(task_id, owner))
    store.finish(owner, role, key, confirmation_id, response)
    return jsonify(response)


@agent_bp.route("/current-file", methods=["GET", "PUT", "DELETE"])
@auth_required()
def current_file():
    role = normalize_role([item.name for item in current_user.roles])
    if not allowed_intents(role):
        return jsonify({"success": False, "message": "当前角色尚未开放智能体功能。"}), 403
    _isolate_user_session(current_user.id)
    if request.method != "GET" and _file_selection_busy():
        return jsonify({"success": False, "message": "任务仍在处理，请先确认进度再切换论文。"}), 409
    if request.method == "DELETE":
        clear_current_file(session)
        return jsonify({"success": True, "data": {"current_file": None}})
    if request.method == "PUT":
        try:
            data = request.get_json(silent=True)
            if not isinstance(data, dict) or 'usage' in data:
                raise ValueError('论文选择格式不正确。')
            paper_task_id = data.get('paper_task_id')
            selection = {key: value for key, value in data.items() if key != 'paper_task_id'}
            file_id = validate_file_selection(selection)
            if 'paper_task_id' in data:
                if (not isinstance(paper_task_id, str) or not session.get('agent_conversation_id')
                        or not file_id or selection.get('source', 'format_check') != 'format_check'
                        or session.get(SELECTED) != paper_task_id):
                    raise ValueError('请先选择当前对话的待办，再为它选择 Word 论文。')
                tasks = session.get(TASKS) or {}
                task = tasks.get(paper_task_id)
                if not task or (task['file'] and task['file']['file_id'] != file_id):
                    raise ValueError('该待办已不存在或已绑定另一篇论文。')
                if not task['file'] and any((row['file'] or {}).get('file_id') == file_id
                                            for key, row in tasks.items() if key != paper_task_id):
                    raise ValueError('这篇论文已绑定另一项待办，请先核对论文选择。')
        except ValueError as exc:
            return jsonify({"success": False, "message": str(exc)}), 400
        if file_id is None:
            clear_current_file(session)
            return jsonify({"success": True, "data": {"current_file": None}})
        if selection.get('source') in {'pdf_upload', 'pdf_paper'}:
            if role != 'secretary':
                return jsonify({'success': False, 'message': 'PDF信息提取仅向教务秘书开放。'}), 403
            from agent.existing_files import get_pdf_reference
            try:
                selected, _ = get_pdf_reference(current_user.id, file_id, selection['source'])
            except ValueError as exc:
                return jsonify({'success': False, 'message': str(exc)}), 404
            _clear_task_file_choice()
            session['agent_active_pdf'] = selected
            session.pop('agent_active_file', None)
            session.pop('agent_latest_task_id', None)
            session['agent_file_selection_changed'] = True
            return jsonify({'success': True, 'data': {'current_file': selected}})
        record = FormatCheckFile.query.get(file_id)
        if not record or not Path(record.temp_file_path).is_file():
            return jsonify({"success": False, "message": "该论文记录或原文件已不存在，请刷新列表。"}), 404
        if paper_task_id:
            session[TASK_ATTACHMENT] = {"task_id": paper_task_id, "file_id": file_id}
        else:
            _clear_task_file_choice()
        selected = set_current_file(session, record, external=True)
        return jsonify({"success": True, "data": {"current_file": selected}})

    selected_pdf = session.get('agent_active_pdf')
    if selected_pdf:
        from agent.existing_files import get_pdf_reference
        try:
            if role != 'secretary':
                raise ValueError('当前角色无权使用PDF。')
            selected, _ = get_pdf_reference(current_user.id, selected_pdf['file_id'], selected_pdf['selection_source'])
            return jsonify({'success': True, 'data': {'current_file': selected}})
        except ValueError:
            session.pop('agent_active_pdf', None)
    selected = session.get("agent_active_file")
    if selected:
        record = FormatCheckFile.query.get(selected["file_id"])
        if not record or not Path(record.temp_file_path).is_file():
            clear_current_file(session)
            selected = None
        else:
            selected = file_reference(record, selected.get("source", "existing_selection"))
    return jsonify({"success": True, "data": {"current_file": selected}})


def _clear_task_file_choice():
    if session.pop(SELECTED, None) is not None:
        project_task(session, None, None)
    session.pop(TASK_ATTACHMENT, None)


def _file_selection_busy():
    latest_id = session.get("agent_latest_task_id")
    if not latest_id:
        return False
    store = AgentTaskStore()
    latest = store.get_task(latest_id, current_user.id)
    if latest and latest["status"] == "running":
        return True
    active = session.get("agent_active_file")
    return bool(active and store.running_tool_for_file(current_user.id, active["file_id"]))


@agent_bp.route("/requests/<request_id>", methods=["GET"])
@auth_required()
def request_status(request_id):
    snapshot = AgentTaskStore().get_request(request_id, current_user.id)
    return _task_status_response(snapshot)


@agent_bp.get("/requests/<request_id>/activity")
@auth_required()
def request_activity_status(request_id):
    from agent.conversations import ConversationStore

    role = normalize_role([item.name for item in current_user.roles])
    key = request.args.get('conversation_id', '')
    data = None
    if allowed_intents(role) and re.fullmatch(r'[a-f0-9]{32}', key) and re.fullmatch(r'[A-Za-z0-9_-]{8,80}', request_id):
        data = ConversationStore().read_request_activity(current_user.id, role, key, request_id)
    return jsonify({'success': data is not None, 'data': data}), 200 if data is not None else 404, {'Cache-Control': 'no-store'}


@agent_bp.route("/tasks/<task_id>", methods=["GET"])
@auth_required()
def task_status(task_id):
    snapshot = AgentTaskStore().get_task(task_id, current_user.id)
    return _task_status_response(snapshot)


@agent_bp.get('/tasks/<task_id>/artifacts/<int:file_id>/<kind>')
@auth_required()
def saved_check_artifact(task_id, file_id, kind):
    from flask import current_app

    variants = {'report': ('format_check', 'report_filename', 'FORMAT_CHECK_REPORTS_FOLDER', '.txt'),
                'annotation': ('format_check', 'annotated_filename', 'FORMAT_CHECK_ANNOTATE_FOLDER', '.docx'),
                'terms': ('term_check', None, None, None)}
    variant = variants.get(kind)
    role = normalize_role([item.name for item in current_user.roles])
    if not variant or variant[0] not in allowed_intents(role):
        return jsonify({'success': False, 'message': '无权访问该检测附件。'}), 403
    action, key, config, suffix = variant
    saved = AgentTaskStore().check_result_for_task(current_user.id, file_id, action, task_id)
    if not saved:
        return jsonify({'success': False, 'message': '该次检测没有可访问的保存结果。'}), 404
    if kind == 'terms':
        return jsonify(saved['result'])
    filename = (saved['result'].get('data') or {}).get(key)
    root = current_app.config.get(config)
    if (not root or not isinstance(filename, str) or Path(filename).name != filename or '/' in filename
            or '\\' in filename or not filename.lower().endswith(suffix)):
        return jsonify({'success': False, 'message': '该次检测没有可访问的保存附件。'}), 404
    root = Path(root).resolve()
    path = (root / filename).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        return jsonify({'success': False, 'message': '原附件已不存在，未改用其他检测的附件。'}), 404
    return send_file(path, as_attachment=True, download_name=filename)


def _task_status_response(snapshot):
    if not snapshot:
        return jsonify({"success": False, "status": "not_found", "answer": "未找到当前用户的任务。"}), 404
    role = normalize_role([role.name for role in current_user.roles])
    service = PaperAgentService()
    from agent.work_request_recovery import reconcile_agent_request
    snapshot = reconcile_agent_request(AgentTaskStore(), service, current_user.id, role, snapshot)
    response = task_response(service, role, snapshot)
    active_key = session.get('agent_conversation_id')
    # A legacy session may recover its own request, but a fresh session must not
    # acquire paper context just by reading a saved progress record.
    restore_allowed = not active_key and session.get('agent_latest_task_id') == snapshot['task_id']
    conversation = None
    if active_key:
        from agent.conversations import ConversationStore, restore_state
        conversations = ConversationStore()
        conversation = conversations.request_conversation(current_user.id, role, active_key, snapshot['request_id'])
        restore_allowed = conversation is not None
    response['conversation_context_applied'] = bool(restore_allowed and response.get('task_id'))
    if not restore_allowed:
        for key in ('paper_tasks', 'selected_paper_task_id', 'pending_task', 'clarification'):
            response.pop(key, None)
    if response.get("task_id") and restore_allowed:
        if conversation:
            restore_state(json.loads(conversation['state']), conversation['id'])
            if conversation['busy'] == snapshot['request_id'] and not response.get('read_only_reference'):
                session['agent_latest_task_id'] = snapshot['task_id']
                session.pop('agent_file_selection_changed', None)
        if not response.get('read_only_reference'):
            restore_task_session(service, current_user.id, snapshot, response)
        if conversation and response.get('status') not in {'running', 'in_progress', 'blocked'}:
            from agent.paper_tasks import paper_task_data
            response.update(paper_task_data(session))
            conversations.finish(current_user.id, role, conversation['id'], snapshot['request_id'], response,
                                 recovered=snapshot['status'] == 'recovered')
    return jsonify(response)


@agent_bp.route("/internal/statistics", methods=["POST"])
def internal_statistics():
    """Local-only endpoint used by the standalone Jiuwen Core service."""
    if not _is_allowed_internal_request():
        return jsonify({"success": False, "message": "forbidden"}), 403
    return jsonify(get_statistics())


@agent_bp.route("/internal/format-check", methods=["POST"])
def internal_format_check():
    """Local-only format check endpoint used by the standalone Jiuwen Core service."""
    if not _is_allowed_internal_request():
        return jsonify({"success": False, "message": "forbidden"}), 403

    data = request.get_json(silent=True) or {}
    file_id = data.get("file_id")
    if not file_id:
        return jsonify({"success": False, "message": "缺少 file_id"}), 400

    file_record = FormatCheckFile.query.get(file_id)
    if not file_record:
        return jsonify({"success": False, "message": "未找到论文文件记录"}), 404

    return jsonify(run_format_check(file_record))


@agent_bp.route("/internal/term-check", methods=["POST"])
def internal_term_check():
    """Local-only term check endpoint used by the standalone Jiuwen Core service."""
    if not _is_allowed_internal_request():
        return jsonify({"success": False, "message": "forbidden"}), 403

    data = request.get_json(silent=True) or {}
    file_id = data.get("file_id")
    if not file_id:
        return jsonify({"success": False, "message": "缺少 file_id"}), 400

    file_record = FormatCheckFile.query.get(file_id)
    if not file_record:
        return jsonify({"success": False, "message": "未找到论文文件记录"}), 404

    return jsonify(run_term_check(file_record))


@agent_bp.route("/internal/dynamic-tool", methods=["POST"])
def internal_dynamic_tool():
    if not _is_allowed_internal_request():
        return jsonify({"success": False, "message": "forbidden"}), 403
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"success": False, "message": "请求内容必须是 JSON 对象。"}), 400
    action, file_id = data.get("action"), data.get("file_id")
    if not isinstance(action, str) or action not in CHECK_TOOLS | {"statistics"}:
        return jsonify({"success": False, "message": "该接口只接受检测和统计工具。"}), 400
    try:
        grant = authorize_tool(data.get("grant", ""), action, file_id)
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 403
    task_id = grant.get("task_id")
    if not task_id:
        return jsonify({"success": False, "message": "缺少任务授权编号。"}), 403

    plan = None
    if action in CHECK_TOOLS and "plan_context" in grant:
        from agent.format_profiles import validate_profile
        try:
            checks = data.get("requested_checks")
            context = grant["plan_context"]
            carried = context.get("carried") or {}
            if (not isinstance(checks, list) or not checks or len(checks) > len(CHECK_TOOLS)
                    or not all(isinstance(name, str) for name in checks) or len(set(checks)) != len(checks)
                    or not set(checks) <= (CHECK_TOOLS & allowed_intents(grant["role"]))
                    or not set(checks) <= (set(grant.get("check_actions", CHECK_TOOLS)) | carried.keys())
                    or action not in checks):
                raise ValueError("检查范围未确认。")
            profile = validate_profile(data.get("format_profile"))
            if context.get("expected_profile") and profile != context["expected_profile"]:
                raise ValueError("续做不能更换原检测模板。")
            plan = {"file_id": file_id, "checks": sorted(checks), "format_profile": profile,
                    "paper_task_id": context.get("paper_task_id"), "goal": context["goal"],
                    "carried": {key: carried[key] for key in checks if key in carried}}
        except ValueError as exc:
            return jsonify({"success": False, "message": str(exc)}), 400

    def execute():
        if action == "statistics":
            return get_statistics()
        file_record = FormatCheckFile.query.get(file_id)
        if not file_record:
            return {"success": False, "message": "未找到论文文件记录。"}
        if action == 'format_check':
            from agent.format_profiles import validate_profile
            try:
                profile = data.get('format_profile')
                if profile is not None:
                    validate_profile(profile)
            except ValueError as exc:
                return {'success': False, 'message': str(exc)}
            return run_format_check(file_record, profile) if profile else run_format_check(file_record)
        if action == 'term_check':
            return run_term_check(file_record)
        from services.document_check_tools import run_agent_document_check
        return run_agent_document_check(action, file_record, AgentTaskStore(), grant['user_id'], data.get('format_profile'))

    result = AgentTaskStore().execute_tool_once(task_id, grant["user_id"], action, file_id, execute, plan=plan)
    return jsonify(result)


@agent_bp.post("/internal/result-history")
def internal_result_history():
    from hashlib import sha256

    from agent.conversations import ConversationStore
    from agent.dynamic_access import HISTORY_LOOKUP, issue_tool_grant
    from agent.result_context import explicit_history_order, history_order_is_grounded, resolve_history

    if not _is_allowed_internal_request():
        return jsonify({"success": False, "message": "forbidden"}), 403
    data = request.get_json(silent=True)
    fields = ("history_quote", "history_action", "history_continue", "history_order", "history_order_quote")
    if not isinstance(data, dict) or set(data) - {"grant", "message", *fields}:
        return jsonify({"success": False, "message": "历史查询参数不正确。"}), 400
    message, quote = data.get("message"), data.get("history_quote")
    if (not isinstance(message, str) or len(message) > 12000
            or (quote is not None and (not isinstance(quote, str) or not quote.strip()
                                      or len(quote) > 240 or quote not in message))
            or data.get("history_action") not in (None, "format_check", "term_check")
            or type(data.get("history_continue", False)) is not bool
            or not history_order_is_grounded(data.get("history_order"), data.get("history_order_quote"), message)):
        return jsonify({"success": False, "message": "历史查询必须以本轮用户原话为依据。"}), 400
    try:
        grant = authorize_tool(data.get("grant", ""), HISTORY_LOOKUP, None)
        scope = grant["history_context"]
        if sha256(message.encode("utf-8")).hexdigest() != scope["message_hash"]:
            raise ValueError("message outside history scope")
        store = ConversationStore()
        store.get(grant["user_id"], grant["role"], scope["conversation_id"])
    except (ValueError, KeyError):
        return jsonify({"success": False, "message": "当前请求没有该对话的历史查询权限。"}), 403
    catalog, _ = store.result_history(grant["user_id"], grant["role"], scope["conversation_id"], limit=None)
    order, _ = explicit_history_order(message)
    matches = resolve_history(catalog, message, {**data, "history_order": order}, {"run_id": scope.get("cursor_run")})
    if matches is None:
        return jsonify({"mode": "default"})
    action = data.get("history_action")
    if action:
        matches = [{**row, "checks": [action]} for row in matches if action in row["checks"]]
    if len(matches) == 1:
        row = matches[0]
        read_grant = issue_tool_grant(grant["user_id"], grant["role"], [], history_runs={
            row["run_id"]: {"file_id": row["file_id"], "checks": row["checks"]}})
        return jsonify({"mode": "selected", "record": row, "read_grant": read_grant})
    return jsonify({"mode": "ambiguous" if matches else "not_found", "options": (matches or catalog)[:6]})


@agent_bp.route("/internal/result-details", methods=["POST"])
def internal_result_details():
    if not _is_allowed_internal_request():
        return jsonify({"success": False, "message": "forbidden"}), 403
    data = request.get_json(silent=True)
    if (not isinstance(data, dict) or set(data) - {"grant", "file_id", "section", "module", "offset", "limit", "history_run_id"}):
        return jsonify({"success": False, "message": "明细查询参数不正确。"}), 400
    from agent.result_details import SECTIONS, validate_detail_query
    try:
        validate_detail_query(data.get("section"), data.get("module", ""), data.get("offset", 0), data.get("limit", 5))
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    history_run_id = data.get("history_run_id")
    check = SECTIONS[data["section"]]
    try:
        grant = authorize_tool(data.get("grant", ""), "get_result_details", data.get("file_id"),
                               history_run_id=history_run_id, history_check=check)
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 403
    record = FormatCheckFile.query.get(data["file_id"])
    if not record:
        return jsonify({"success": False, "message": "论文记录已不存在。"}), 404
    try:
        result_runs = ({check: history_run_id} if history_run_id is not None
                       else grant.get("read_result_runs", {}).get(str(record.id)))
        result = read_result_details(grant["user_id"], record, data.get("section"), data.get("module", ""),
                                     data.get("offset", 0), data.get("limit", 5), result_runs=result_runs)
    except ValueError as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    return jsonify(result)


def _secretary_required():
    return normalize_role([r.name for r in current_user.roles]) == 'secretary'


@agent_bp.route('/batches', methods=['GET'])
@auth_required()
def batch_catalog():
    if not _secretary_required():
        return jsonify({'success': False, 'message': '仅教务秘书可访问批次。'}), 403
    from services.agent_batch_service import list_batches
    return jsonify(list_batches(current_user.id, 50))


@agent_bp.route('/batches/<int:batch_id>/reports/<token>/<kind>', methods=['GET'])
@auth_required()
def download_batch_report(batch_id, token, kind):
    if not _secretary_required():
        return jsonify({'success': False, 'message': '仅教务秘书可访问批次报告。'}), 403
    from services.agent_batch_service import report_artifact
    try:
        path = report_artifact(current_user.id, batch_id, token, kind)
        return send_file(path, as_attachment=True, download_name=f'batch_{batch_id}_' + path.name)
    except PermissionError as exc:
        return jsonify({'success': False, 'message': str(exc)}), 403
    except (ValueError, FileNotFoundError) as exc:
        return jsonify({'success': False, 'message': str(exc)}), 404


@agent_bp.route('/batches/<int:batch_id>/papers/<int:paper_id>/<kind>', methods=['GET'])
@auth_required()
def download_batch_paper(batch_id, paper_id, kind):
    if not _secretary_required():
        return jsonify({'success': False, 'message': '仅教务秘书可访问批次文件。'}), 403
    from services.agent_batch_service import paper_artifact
    try:
        path = paper_artifact(current_user.id, batch_id, paper_id, kind)
        return send_file(path, as_attachment=True, download_name=path.name)
    except PermissionError as exc:
        return jsonify({'success': False, 'message': str(exc)}), 403
    except (ValueError, FileNotFoundError) as exc:
        return jsonify({'success': False, 'message': str(exc)}), 404


@agent_bp.route('/internal/batch-tool', methods=['POST'])
def internal_batch_tool():
    if not _is_allowed_internal_request():
        return jsonify({'success': False, 'message': 'forbidden'}), 403
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or set(data) - {'grant', 'action', 'batch_id'}:
        return jsonify({'success': False, 'message': '批次工具参数不正确。'}), 400
    action, batch_id = data.get('action'), data.get('batch_id')
    if not isinstance(action, str) or action not in BATCH_TOOLS:
        return jsonify({'success': False, 'message': '仅支持已有批次读取和报告导出。'}), 400
    try:
        grant = authorize_tool(data.get('grant', ''), action, batch_id)
        from services.agent_batch_service import export_reports, get_analysis, list_batches
        if action == 'list_batches':
            result = list_batches(grant['user_id'], 50)
            result['data']['batches'] = [b for b in result['data']['batches'] if b['batch_id'] in grant.get('batch_ids', [])]
            return jsonify(result)
        if action == 'get_batch_analysis':
            return jsonify(get_analysis(grant['user_id'], batch_id))
        if not grant.get('task_id'):
            raise PermissionError('缺少当前任务授权。')
        # Export is idempotent for the request; it does not start any detector.
        from services.agent_batch_service import owned_batch
        owned_batch(grant['user_id'], batch_id)
        result = AgentTaskStore().execute_tool_once(grant['task_id'], grant['user_id'], action, batch_id,
                                                  lambda: export_reports(grant['user_id'], batch_id))
        return jsonify(result)
    except (ValueError, PermissionError) as exc:
        return jsonify({'success': False, 'message': str(exc)}), 403


@agent_bp.route('/jobs/<job_id>', methods=['GET'])
@auth_required()
def background_job(job_id):
    if not _secretary_required():
        return jsonify({'success': False, 'message': '仅教务秘书可访问后台任务。'}), 403
    from services.agent_work_service import get_work
    try:
        job = get_work(current_user.id, job_id)
        return jsonify({'success': True, 'data': job, 'execution': background_execution(job)})
    except (ValueError, PermissionError):
        return jsonify({'success': False, 'message': '任务不存在或无权访问。'}), 404


@agent_bp.route('/jobs/<job_id>/<action>', methods=['POST'])
@auth_required()
def change_background_job(job_id, action):
    if not _secretary_required():
        return jsonify({'success': False, 'message': '仅教务秘书可操作后台任务。'}), 403
    from services.agent_work_service import cancel_work, retry_failed, resume_batch, get_work
    from agent.work_store import WorkStore
    try:
        if action == 'consent':
            work = WorkStore().get(job_id, current_user.id)
            if work['state'] != 'staged' or work['kind'] != 'pdf_extract':
                raise ValueError('仅尚未提交的PDF附件可以补充授权。')
            with WorkStore()._connect() as database:
                database.execute('UPDATE agent_work SET consent=1 WHERE id=? AND owner=?', (job_id, str(current_user.id)))
            result = get_work(current_user.id, job_id)
        elif action == 'cancel':
            result = cancel_work(current_user.id, job_id)
        elif action == 'retry':
            result = retry_failed(current_user.id, job_id)
        elif action == 'resume':
            result = resume_batch(current_user.id, job_id)
        elif action == 'recover-pdf':
            from services.agent_pdf_work_service import launch_pdf_worker
            launch_pdf_worker(WorkStore(), current_user.id, job_id, recover=True)
            result = get_work(current_user.id, job_id)
        else:
            raise ValueError('不支持的后台任务操作。')
        return jsonify({'success': True, 'data': result, 'execution': background_execution(result)})
    except (ValueError, PermissionError) as exc:
        return jsonify({'success': False, 'message': str(exc)}), 400


@agent_bp.route('/jobs/<job_id>/metadata', methods=['GET'])
@auth_required()
def download_metadata(job_id):
    if not _secretary_required():
        return jsonify({'success': False, 'message': '仅教务秘书可访问提取结果。'}), 403
    from agent.work_store import WorkStore
    try:
        work = WorkStore().get(job_id, current_user.id)
        if work['kind'] != 'pdf_extract' or work['state'] != 'completed':
            raise ValueError('元数据尚未成功生成。')
        path = Path(work['files'][0]['path']).parent / 'extracted.json'
        if path.is_symlink() or not path.is_file():
            raise ValueError('元数据文件不存在。')
        return send_file(path, as_attachment=True, download_name='paper_metadata.json')
    except ValueError as exc:
        return jsonify({'success': False, 'message': str(exc)}), 404


@agent_bp.route('/internal/work-tool', methods=['POST'])
def internal_work_tool():
    if not _is_allowed_internal_request():
        return jsonify({'success': False, 'message': 'forbidden'}), 403
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict) or not isinstance(data.get('action'), str) or data['action'] not in WORK_TOOLS:
        return jsonify({'success': False, 'message': '后台工具参数不正确。'}), 400
    try:
        action, job_id = data['action'], data.get('job_id')
        grant = authorize_tool(data.get('grant', ''), action, job_id)
        from services.agent_work_service import start_work, get_work, cancel_work
        from agent.work_store import WorkStore
        work = WorkStore().get(job_id, grant['user_id'])
        if action.startswith('start_'):
            kind = 'pdf_extract' if action == 'start_pdf_extract' else 'batch_format'
            if work['kind'] != kind:
                raise ValueError('附件类型与工具不匹配。')
            if not grant.get('task_id'):
                raise ValueError('后台任务需要请求日志。')

            def submit():
                result = start_work(grant['user_id'], job_id)
                if result.get('success'):
                    result['data'].pop('result', None)
                return result

            result = WorkStore().execute_tool_once(grant['task_id'], grant['user_id'], action, 'work:' + job_id, submit)
            if not result.get('success'):
                return jsonify(result)
            public = result['data']
        elif action == 'cancel_work':
            public = cancel_work(grant['user_id'], job_id)
        else:
            public = get_work(grant['user_id'], job_id)
        # Metadata content goes directly to the logged-in browser, not to the LLM.
        public.pop('result', None)
        return jsonify({'success': True, 'data': public})
    except (ValueError, PermissionError) as exc:
        return jsonify({'success': False, 'message': str(exc)}), 403


def _is_allowed_internal_request():
    expected = os.getenv("AGENT_INTERNAL_TOKEN", "dev-agent-internal-token")
    token = request.headers.get("X-Agent-Internal-Token")
    if token != expected or request.remote_addr not in {"127.0.0.1", "::1", "localhost"}:
        return False
    return True


def _parse_page_context(raw):
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


from agent.conversations import conversation_bp
agent_bp.register_blueprint(conversation_bp)


@agent_bp.after_request
def save_selected_file_context(response):
    if request.path.endswith('/current-file') and request.method in {'PUT', 'DELETE'} and response.status_code < 300:
        key = session.get('agent_conversation_id')
        if key and current_user.is_authenticated:
            from agent.conversations import ConversationStore, identity
            owner, role = identity()
            session.pop(SCOPE_PROPOSAL, None)
            store = ConversationStore()
            if not store.save_state(owner, role, key, getattr(g, 'agent_file_previous_state', None)):
                from agent.conversations import restore_state
                try:
                    restore_state(json.loads(store.get(owner, role, key)['state']), key)
                except ValueError:
                    session.pop('agent_conversation_id', None)
                failure = jsonify({'success': False, 'message': '对话状态已变化，请重新选择论文。'})
                failure.status_code = 409
                return failure
    return response

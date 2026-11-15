"""Authenticated page checks and read-only, per-run detection history."""

from pathlib import Path

from flask import Blueprint, current_app, jsonify, request
from flask_security import auth_required, current_user
from werkzeug.exceptions import RequestEntityTooLarge

from agent.format_profiles import FileFormatProfiles
from agent.role_policy import allowed_intents, normalize_role
from agent.task_store import RequestConflict
from agent.tools import run_format_check, run_term_check
from models import FormatCheckFile
from services.paper_check_history import KINDS, PaperCheckHistory, submission_fingerprint, validate_submission
from services.paper_file_catalog import list_word_papers
from services.writing_advice_history import WritingAdviceHistory


paper_checks_bp = Blueprint('paper_checks', __name__, url_prefix='/api/paper-checks')


@paper_checks_bp.after_request
def private_response(response):
    response.headers['Cache-Control'] = 'private, no-store'
    return response


def _role():
    return normalize_role([row.name for row in current_user.roles])


@paper_checks_bp.get('/files')
@auth_required()
def paper_file_catalog():
    if 'format_check' not in allowed_intents(_role()):
        return jsonify(success=False, message='当前角色未开放论文检测。'), 403
    try:
        return jsonify(success=True, data=list_word_papers(request.args))
    except (ValueError, OverflowError):
        return jsonify(success=False, message='论文筛选参数不正确。'), 400


@paper_checks_bp.get('/runs')
@auth_required()
def history_catalog():
    if 'format_check' not in allowed_intents(_role()):
        return jsonify(success=False, message='当前角色没有检测历史访问权限。'), 403
    try:
        return jsonify(success=True, data=PaperCheckHistory().catalog(current_user.id, request.args))
    except (ValueError, OverflowError):
        return jsonify(success=False, message='历史筛选参数不正确。'), 400


@paper_checks_bp.get('/runs/<reference>')
@auth_required()
def history_result(reference):
    if 'format_check' not in allowed_intents(_role()):
        return jsonify(success=False, message='当前角色没有检测历史访问权限。'), 403
    result = PaperCheckHistory().result(current_user.id, reference)
    if result is None:
        return jsonify(success=False, message='该检测轮次不存在或不属于当前账号。'), 404
    return jsonify(success=True, data=result)


@paper_checks_bp.get('/requests/<request_id>')
@auth_required()
def page_request_status(request_id):
    if 'format_check' not in allowed_intents(_role()):
        return jsonify(success=False, message='当前角色没有检测历史访问权限。'), 403
    result = PaperCheckHistory().request_result(current_user.id, request_id)
    if result is None:
        return jsonify(success=False, message='尚未找到当前账号的这次检测请求。'), 404
    return jsonify(success=True, data=result)


@paper_checks_bp.post('/runs')
@auth_required()
def start_page_check():
    role = _role()
    try:
        request.max_content_length = 16 * 1024
        data = validate_submission(request.get_json(silent=True))
    except RequestEntityTooLarge:
        return jsonify(success=False, data={'accepted': False}, message='检测请求过大。'), 413
    except ValueError as exc:
        return jsonify(success=False, data={'accepted': False}, message=str(exc)), 400
    action = KINDS[data['kind']]
    if action not in allowed_intents(role):
        return jsonify(success=False, data={'accepted': False}, message='当前角色未开放该检测。'), 403
    history = PaperCheckHistory()
    owner, request_id = current_user.id, data['request_id']
    prior = history.store.get_request('workspace-' + request_id, owner)
    writing_origin = None
    if prior is None:
        if 'writing_advice_id' in data:
            try:
                advice = WritingAdviceHistory().get(str(current_user.fs_uniquifier), data['writing_advice_id'])
            except Exception:
                current_app.logger.error('Writing source lookup failed before check submission')
                return jsonify(success=False, data={'accepted': False}, message='写作来源暂时无法核对，本轮未启动检测。请稍后重试或取消关联。'), 503
            if advice is None:
                return jsonify(success=False, data={'accepted': False}, message='写作建议已删除、不可用或不属于当前账号；本轮未启动检测，请重新选择或取消关联。'), 409
            # Snapshot the selected generation, never the mutable draft or a title match.
            writing_origin = {'schemaVersion': 1, 'adviceId': advice['id'], 'fields': advice['fields'],
                              'generatedAt': advice['result']['generated_at'], 'savedAt': advice['saved_at']}
        record = FormatCheckFile.query.get(data['file_id'])
        if not record or not record.temp_file_path or not Path(record.temp_file_path).is_file():
            return jsonify(success=False, data={'accepted': False}, message='论文原件不可用，请重新上传。'), 404
        if FileFormatProfiles().get(record.id) != data['format_profile']:
            return jsonify(success=False, data={'accepted': False}, message='所选论文类型与检测模板不一致。'), 400
    try:
        task_id, claimed = history.store.claim_request(owner, 'workspace-' + request_id, submission_fingerprint(data))
    except RequestConflict:
        return jsonify(success=False, data={'accepted': False}, message='该请求编号已用于不同论文、检测范围或写作来源。'), 409
    if not claimed:
        result = history.request_result(owner, request_id)
        return jsonify(success=bool((result.get('result') or {}).get('success')), data=result, replayed=True)
    file_info = {'file_id': record.id, 'title': record.title, 'format_profile': data['format_profile'],
                 'modules': data['modules'], 'history_source': 'workspace'}
    if writing_origin is not None:
        file_info['writing_origin'] = writing_origin
    history.store.bind_file(task_id, owner, file_info)
    plan = {'file_id': record.id, 'checks': [action], 'format_profile': data['format_profile'],
            'goal': '页面格式检测' if data['kind'] == 'format' else '页面术语检测',
            'paper_task_id': None, 'carried': {}, 'modules': data['modules']}
    result = history.store.execute_tool_once(task_id, owner, action, record.id,
        lambda: run_format_check(record, data['format_profile'], modules=data['modules']) if data['kind'] == 'format' else run_term_check(record), plan=plan)
    status = 'completed' if result.get('success') else 'uncertain' if result.get('status') == 'uncertain' else 'blocked' if result.get('status') == 'in_progress' else 'failed'
    history.store.finish_request(task_id, owner, {'success': result.get('success', False), 'status': status,
        'intent': action, 'answer': result.get('message', ''), 'routed_by': 'workspace_check',
        'tool_result': {'file_id': record.id, action: result}})
    saved = history.request_result(owner, request_id)
    return jsonify(success=result.get('success', False), data=saved, message=result.get('message', ''))

"""Authenticated page checks and read-only, per-run detection history."""

from io import BytesIO
from pathlib import Path

from flask import Blueprint, current_app, jsonify, request, send_file
from flask_security import auth_required, current_user
from werkzeug.exceptions import RequestEntityTooLarge

from agent.format_profiles import FileFormatProfiles
from agent.role_policy import allowed_intents, normalize_role
from agent.task_store import RequestConflict
from agent.tools import run_format_check, run_term_check
from models import FormatCheckFile, db
from services.check_docx_reader import document_text, read_document
from services.numeric_consistency import MAX_PAPER_CHARS, run_numeric
from services.paper_check_history import KINDS, PaperCheckHistory, structure_requires_review, submission_fingerprint, submission_kinds, validate_submission
from services.paper_file_catalog import list_word_papers
from services.paper_structure_check import inspect_structure
from services.paper_structure_report import structure_review_report
from services.word_file_service import owns_word_upload
from services.writing_advice_history import WritingAdviceHistory


paper_checks_bp = Blueprint('paper_checks', __name__, url_prefix='/api/paper-checks')


@paper_checks_bp.after_request
def private_response(response):
    response.headers['Cache-Control'] = 'private, no-store'
    return response


def _role():
    return normalize_role([row.name for row in current_user.roles])


def _run_workspace_tool(action, record, data, store):
    if action == 'format_check':
        return run_format_check(record, data['format_profile'], modules=data['modules'])
    if action == 'term_check':
        return run_term_check(record)
    if not owns_word_upload(store, record, current_user.fs_uniquifier):
        return {'success': False, 'message': '这份旧原件没有当前账号的上传记录，请重新上传 Word 后再做数值或结构检查。'}
    if Path(record.temp_file_path).suffix.lower() != '.docx':
        return {'success': False, 'message': '数值和结构检查需要 DOCX 原件。'}
    try:
        with Path(record.temp_file_path).open('rb') as stream:
            document = read_document(stream)
        if action == 'structure_check':
            result = inspect_structure(document, filename=record.title)
            return {'success': True, 'data': result}
        heading_offsets = []
        text = document_text(document, heading_offsets=heading_offsets)
        if len(text) > MAX_PAPER_CHARS:
            return {'success': False, 'message': '正文超过数值检测可读取的长度上限。'}
        result = run_numeric({'paperText': text, 'headingOffsets': heading_offsets, 'language': data['numeric_language'], 'useLLM': False})
        if not result['success']:
            return {'success': False, 'message': result['message']}
        return {'success': True, 'data': result}
    except ValueError as exc:
        return {'success': False, 'message': str(exc)}
    except OSError:
        return {'success': False, 'message': '论文原件暂不可读取，请重新上传。'}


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


@paper_checks_bp.get('/runs/<reference>/report')
@auth_required()
def saved_structure_report(reference):
    if 'format_check' not in allowed_intents(_role()):
        return jsonify(success=False, message='当前角色没有检测报告访问权限。'), 403
    saved = PaperCheckHistory().result(current_user.id, reference)
    if not saved or saved['record']['kind'] != 'structure' or not saved['record']['reportUrl']:
        return jsonify(success=False, message='该轮次没有可下载的结构报告。'), 404
    content = structure_review_report(saved['record'], saved['result']['data'])
    response = send_file(BytesIO(content), as_attachment=True, mimetype='text/plain',
                         download_name=f'structure-review-{reference}.txt')
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response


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
    kinds = submission_kinds(data)
    checks = [KINDS[kind] for kind in kinds]
    required = {'format_check' if kind in ('numeric', 'structure') else KINDS[kind] for kind in kinds}
    if not required <= allowed_intents(role):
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
        success = (bool(any((item.get('result') or {}).get('success') for item in result['checks']))
                   if result.get('checkKind') == 'combined' else bool((result.get('result') or {}).get('success')))
        return jsonify(success=success, data=result, replayed=True)
    file_info = {'file_id': record.id, 'title': record.title, 'format_profile': data['format_profile'],
                 'modules': data['modules'], 'history_source': 'workspace', 'workspace_check_kind': data['kind']}
    if data['kind'] == 'selection':
        file_info['requested_kinds'] = kinds
    if 'numeric_language' in data:
        file_info['numeric_language'] = data['numeric_language']
    if writing_origin is not None:
        file_info['writing_origin'] = writing_origin
    history.store.bind_file(task_id, owner, file_info)
    plan = {'file_id': record.id, 'checks': list(checks), 'format_profile': data['format_profile'],
            'goal': '页面论文检测',
            'paper_task_id': None, 'carried': {}, 'modules': data['modules']}
    results = {}
    for action in checks:
        result = history.store.execute_tool_once(task_id, owner, action, record.id,
            lambda: _run_workspace_tool(action, record, data, history.store), plan=plan)
        results[action] = result
        if result.get('status') in ('uncertain', 'in_progress'):
            break
        if not result.get('success'):
            # A detector may leave the ORM session dirty on a failed write.
            db.session.rollback()
    successes = sum(bool(item.get('success')) for item in results.values())
    needs_review = any((action == 'structure_check' and structure_requires_review(item['data']))
                       or (action == 'numeric_check' and (not item['data']['comparison']['summary']['matched']
                           or item['data'].get('sections', {}).get('omitted_count')))
                       for action, item in results.items() if item['success'])
    status = ('partial' if successes == len(checks) and needs_review else
              'completed' if successes == len(checks) else 'uncertain' if result.get('status') == 'uncertain'
              else 'blocked' if result.get('status') == 'in_progress' and not successes else 'partial' if successes else 'failed')
    message = result.get('message', '') if len(checks) == 1 else {
        'completed': '所选检测已完成。', 'partial': '部分项目未完成或需要核对；已保存可用结果。',
        'uncertain': '综合检测状态待核对，不会自动重跑。', 'blocked': '原检测仍在处理，本轮未重复启动。',
        'failed': '本轮所选检测均未完成。',
    }[status]
    history.store.finish_request(task_id, owner, {'success': bool(successes), 'status': status,
        'intent': checks[0] if len(checks) == 1 else 'paper_check', 'answer': message, 'routed_by': 'workspace_check',
        'tool_result': {'file_id': record.id, **({} if set(kinds) & {'numeric', 'structure'} else results)}})
    saved = history.request_result(owner, request_id)
    return jsonify(success=bool(successes), data=saved, message=message)

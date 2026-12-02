"""Read-only access to student check rounds from an advisor lookup or explicit grant."""

from copy import deepcopy
from pathlib import Path
import sqlite3

from flask import Blueprint, current_app, jsonify, request, send_file, session
from flask_security import auth_required, current_user
from sqlalchemy import func
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.exceptions import RequestEntityTooLarge

from agent.role_policy import ROLE_ALIASES, STUDENT_ROLE, allowed_intents, normalize_role
from models import Role, User
from services.paper_check_history import PaperCheckHistory
from services.supervision_links import LinkConflict, SupervisionLinks


supervision_bp = Blueprint('supervision', __name__, url_prefix='/api/supervision')
HISTORY_FILTERS = {'q', 'kind', 'source', 'page', 'page_size', 'from_date', 'to_date', 'format_profile'}
RESULT_FIELDS = {'summary', 'results', 'total_terms', 'new_terms', 'similar_pairs',
                 'all_candidate_terms', 'warnings', 'incomplete', 'format_profile'}
SUPERVISOR_ROLE = 'supervisor'
LOOKUP_SESSION_KEY = 'supervision_student_lookup'


@supervision_bp.after_request
def private_response(response):
    response.headers['Cache-Control'] = 'private, no-store'
    return response


@supervision_bp.errorhandler(sqlite3.Error)
@supervision_bp.errorhandler(SQLAlchemyError)
def unavailable(_error):
    current_app.logger.error('Supervision storage unavailable; access is not granted')
    return jsonify(success=False, message='学生检测历史服务暂不可用，请稍后重试。'), 503


def eligible(user):
    return bool(user and user.active and 'format_check' in allowed_intents(normalize_role([r.name for r in user.roles])))


def can_lookup_students():
    return current_user.has_role(SUPERVISOR_ROLE)


def lookup_target(student):
    if not student or not student.active or student.id == current_user.id or student.has_role(SUPERVISOR_ROLE):
        return False
    roles = [role.name.strip() for role in student.roles if role.name]
    return normalize_role(roles) == STUDENT_ROLE and any(ROLE_ALIASES.get(role) == STUDENT_ROLE for role in roles)


@supervision_bp.before_request
def require_account():
    if request.method != 'OPTIONS':
        return authenticated_account()


@auth_required()
def authenticated_account():
    if not eligible(current_user):
        return jsonify(success=False, message='当前账号未开放论文检测关联。'), 403


def advisor_state(store):
    row = store.get(str(current_user.fs_uniquifier))
    advisor = None
    if row and row['advisor_uid']:
        user = User.query.filter_by(fs_uniquifier=row['advisor_uid']).first()
        advisor = {'id': user.id if user else None, 'username': user.username if user else '账号已不可用',
                   'available': eligible(user)}
    return {'accountId': current_user.id, 'advisor': advisor, 'revision': row['revision'] if row else 0,
            'updatedAt': row['updated_at'] if row else None}


@supervision_bp.get('/advisor')
def get_advisor():
    return jsonify(success=True, data=advisor_state(SupervisionLinks()))


@supervision_bp.route('/advisor', methods=['PUT', 'DELETE'])
def change_advisor():
    request.max_content_length = 4096
    try:
        data = request.get_json(silent=True)
    except RequestEntityTooLarge:
        return jsonify(success=False, message='关联请求过大。'), 413
    fields = {'advisor_username', 'revision', 'consent', 'account_id'} if request.method == 'PUT' else {'revision', 'account_id'}
    if not isinstance(data, dict) or set(data) != fields:
        return jsonify(success=False, message='关联请求字段不正确。'), 400
    if type(data['account_id']) is not int or data['account_id'] != current_user.id:
        return jsonify(success=False, message='登录账号已变化，请刷新页面后重新确认。'), 409
    target = None
    if request.method == 'PUT':
        name = data['advisor_username']
        if (data['consent'] is not True or not isinstance(name, str) or not 1 <= len(name.strip()) <= 50
                or any(ord(char) < 32 for char in name)):
            return jsonify(success=False, message='请填写导师账号，并明确确认共享检测历史。'), 400
        target = User.query.filter_by(username=name.strip()).first()
        if not eligible(target) or target.id == current_user.id:
            return jsonify(success=False, message='导师账号不可用，请核对完整账号；不能关联自己。'), 400
    store = SupervisionLinks()
    try:
        store.change(str(current_user.fs_uniquifier), current_user.id,
                     str(target.fs_uniquifier) if target else None, data['revision'])
    except ValueError as exc:
        return jsonify(success=False, message=str(exc)), 400
    except LinkConflict:
        return jsonify(success=False, message='关联已在其他页面发生变化，请重新读取后确认。'), 409
    return jsonify(success=True, data=advisor_state(store))


@supervision_bp.get('/students')
def students():
    try:
        if set(request.args) - {'q', 'page', 'page_size'}:
            raise ValueError()
        query = request.args.get('q', '').strip()
        page, size = int(request.args.get('page', 1)), int(request.args.get('page_size', 20))
        if len(query) > 50 or not 1 <= page <= 10000 or not 1 <= size <= 100:
            raise ValueError()
    except (ValueError, OverflowError):
        return jsonify(success=False, message='学生筛选参数不正确。'), 400
    ids = SupervisionLinks().students(str(current_user.fs_uniquifier))
    rows = User.query.filter(User.fs_uniquifier.in_(ids), User.active.is_(True), User.id != current_user.id,
                             ~User.roles.any(func.trim(Role.name) == 'admin'))
    if query:
        rows = rows.filter(User.username.contains(query, autoescape=True))
    total = rows.count()
    users = rows.order_by(User.username, User.id).offset((page - 1) * size).limit(size).all()
    overviews = PaperCheckHistory().overview([u.id for u in users]) if users else {}
    return jsonify(success=True, data={'items': [{'id': u.id, 'username': u.username, 'summary': overviews[str(u.id)]} for u in users],
                                      'total': total, 'page': page, 'pageSize': size})


@supervision_bp.post('/student-lookup')
def lookup_student():
    if not can_lookup_students():
        return jsonify(success=False, message='仅导师账号可按学生账号查询检测历史。'), 403
    session.pop(LOOKUP_SESSION_KEY, None)
    request.max_content_length = 4096
    try:
        data = request.get_json(silent=True)
    except RequestEntityTooLarge:
        return jsonify(success=False, message='查询请求过大。'), 413
    name = data.get('username') if isinstance(data, dict) and set(data) == {'username'} else None
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 50 or any(ord(char) < 32 for char in name):
        return jsonify(success=False, message='请填写完整的学生账号。'), 400
    name = name.strip()
    student = User.query.filter_by(username=name).first()
    if not lookup_target(student) or student.username != name:
        return jsonify(success=False, message='未找到可查询的学生账号，请核对账号。'), 404
    summary = PaperCheckHistory().overview([student.id])[str(student.id)]
    session[LOOKUP_SESSION_KEY] = [str(current_user.fs_uniquifier), student.id, str(student.fs_uniquifier)]
    return jsonify(success=True, data={'id': student.id, 'username': student.username, 'summary': summary})


def permitted_student(student_id):
    student = User.query.filter_by(id=student_id).first()
    if not eligible(student) or student.id == current_user.id:
        return None
    if can_lookup_students():
        scope = [str(current_user.fs_uniquifier), student.id, str(student.fs_uniquifier)]
        if lookup_target(student) and session.get(LOOKUP_SESSION_KEY) == scope:
            return student
    return student if SupervisionLinks().allows(student, str(current_user.fs_uniquifier)) else None


def shared_record(record, student_id):
    row = deepcopy(record)
    row.pop('writingOrigin', None)
    base = f"/api/supervision/students/{student_id}/runs/{row['id']}/artifacts/"
    row['reportUrl'] = base + 'report' if row['reportUrl'] else None
    row['annotatedUrl'] = base + 'annotation' if row['annotatedUrl'] else None
    return row


@supervision_bp.get('/students/<int:student_id>/runs')
def student_history(student_id):
    student = permitted_student(student_id)
    if student is None:
        return jsonify(success=False, message='该学生的检测历史不可访问，请重新查询学生账号。'), 404
    if set(request.args) - HISTORY_FILTERS or request.args.get('format_profile', 'master_thesis') != 'master_thesis':
        return jsonify(success=False, message='仅支持学位论文检测历史的有效筛选条件。'), 400
    try:
        data = PaperCheckHistory().catalog(student.id, request.args, shared=True)
    except (ValueError, OverflowError):
        return jsonify(success=False, message='检测历史筛选参数不正确。'), 400
    data['items'] = [shared_record(row, student.id) for row in data['items']]
    return jsonify(success=True, data=data)


def original_round(student_id, reference):
    if len(reference) > 100 or not reference.endswith(('-format', '-terms')):
        return None
    if permitted_student(student_id) is None:
        return None
    saved = PaperCheckHistory().result(student_id, reference)
    return saved if saved and saved['record']['formatProfile'] == 'master_thesis' else None


@supervision_bp.get('/students/<int:student_id>/runs/<reference>')
def student_result(student_id, reference):
    saved = original_round(student_id, reference)
    if saved is None:
        return jsonify(success=False, message='该学生的原检测轮次不可访问。'), 404
    row, result = shared_record(saved['record'], student_id), saved['result']
    if result:
        data = result.get('data') if isinstance(result.get('data'), dict) else {}
        result = {'success': result.get('success') is True,
                  'data': {key: deepcopy(value) for key, value in data.items() if key in RESULT_FIELDS}}
        if row['reportUrl']:
            result['data']['report_download_url'] = row['reportUrl']
        if row['annotatedUrl']:
            result['data']['annotated_download_url'] = row['annotatedUrl']
    return jsonify(success=True, data={'record': row, 'result': result})


@supervision_bp.get('/students/<int:student_id>/runs/<reference>/artifacts/<kind>')
def student_artifact(student_id, reference, kind):
    saved = original_round(student_id, reference)
    variants = {'report': ('report_filename', 'FORMAT_CHECK_REPORTS_FOLDER', '.txt'),
                'annotation': ('annotated_filename', 'FORMAT_CHECK_ANNOTATE_FOLDER', '.docx')}
    if (saved is None or saved['record']['kind'] != 'format' or kind not in variants
            or not (saved['result'] or {}).get('success')):
        return jsonify(success=False, message='该轮次的原附件不可访问。'), 404
    key, config, suffix = variants[kind]
    name = (saved['result'].get('data') or {}).get(key)
    folder = current_app.config.get(config)
    if not folder or not isinstance(name, str) or '/' in name or '\\' in name or not name.lower().endswith(suffix):
        return jsonify(success=False, message='该轮次的原附件不存在。'), 404
    root = Path(folder).resolve()
    path = (root / name).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        return jsonify(success=False, message='原附件已不可用，不会替换成其他轮次。'), 404
    return send_file(path, as_attachment=True, download_name=name)

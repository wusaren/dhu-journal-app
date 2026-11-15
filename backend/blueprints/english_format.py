"""Single-DOCX English journal checks using existing authenticated file records."""

from pathlib import Path
from flask import Blueprint, jsonify, request
from flask_security import auth_required, current_user

from agent.format_profiles import ENGLISH_PROFILE
from agent.role_policy import allowed_intents, normalize_role
from agent.tools import run_format_check
from models import FormatCheckFile

english_format_bp = Blueprint('english_format', __name__, url_prefix='/api/english-paper-format')


@english_format_bp.post('/check-all')
@auth_required()
def check_english_format():
    role = normalize_role([item.name for item in current_user.roles])
    if 'format_check' not in allowed_intents(role):
        return jsonify(success=False, message='当前角色未开放格式检测。'), 403
    data = request.get_json(silent=True)
    allowed = {'file_id', 'temp_file_path', 'modules', 'skip_checks', 'enableFigureApi', 'enableClassificationApi'}
    if not isinstance(data, dict) or set(data) - allowed or type(data.get('file_id')) is not int or data['file_id'] <= 0:
        return jsonify(success=False, message='请提供已上传论文的有效file_id。'), 400
    if any(data.get(key, False) is not False for key in ('enableFigureApi', 'enableClassificationApi')):
        return jsonify(success=False, message='英文期刊检测当前只启用本地规则，不启用额外外部API。'), 400
    record = FormatCheckFile.query.get(data['file_id'])
    if not record or not record.temp_file_path or not Path(record.temp_file_path).is_file():
        return jsonify(success=False, message='论文原文件不存在，请重新上传DOCX。'), 404
    if data.get('temp_file_path') and data['temp_file_path'] != record.temp_file_path:
        return jsonify(success=False, message='论文引用与上传文件不一致。'), 400
    modules = data.get('modules')
    if isinstance(modules, str):
        modules = [item.strip() for item in modules.split(',') if item.strip()]
    skip = data.get('skip_checks') or {}
    if not isinstance(skip, dict) or any(not isinstance(value, list) or any(not isinstance(v, str) for v in value) for value in skip.values()):
        return jsonify(success=False, message='跳过检测项配置不正确。'), 400
    result = run_format_check(record, ENGLISH_PROFILE, modules=modules, skip_checks=skip)
    return jsonify(result), 200 if result.get('success') else result.get('status_code', 500)

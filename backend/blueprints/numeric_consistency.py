"""Authenticated bridge to the existing numeric consistency prototype."""
from pathlib import PureWindowsPath

from flask import Blueprint, jsonify, request
from flask_security import auth_required, current_user

from agent.role_policy import allowed_intents, normalize_role
from services.check_docx_reader import MAX_DOCX_BYTES, document_text, read_document
from services.numeric_consistency import MAX_PAPER_CHARS, configured_key, run_numeric

numeric_consistency_bp = Blueprint("numeric_consistency", __name__, url_prefix="/api/numeric-consistency")


def _allowed():
    return "format_check" in allowed_intents(normalize_role([role.name for role in current_user.roles]))


@numeric_consistency_bp.get("/status")
@auth_required()
def status():
    if not _allowed():
        return jsonify(success=False, message="当前角色无权使用此检测。"), 403
    return jsonify(success=True, qwen_configured=bool(configured_key()))


@numeric_consistency_bp.post("/compare")
@auth_required()
def compare():
    if not _allowed():
        return jsonify(success=False, message="当前角色无权使用此检测。"), 403
    multipart = request.mimetype == "multipart/form-data"
    limit = MAX_DOCX_BYTES + 128 * 1024 if multipart else 1024 * 1024
    request.max_content_length = limit
    if (request.content_length or 0) > limit:
        return jsonify(success=False, message="论文超过文件大小或文本长度限制。"), 413
    if multipart:
        language, cloud = request.form.get("language"), request.form.get("useLLM", "false")
        uploads = request.files.getlist("file")
        if language not in ("zh", "en") or cloud not in ("true", "false") or len(uploads) != 1:
            return jsonify(success=False, message="请选择检测语言并上传一篇 DOCX 论文。"), 400
        if cloud == "true" and not configured_key():
            return jsonify(success=False, message="云端语义匹配暂不可用，请关闭该选项后重试。"), 422
        heading_offsets = []
        word_tables = {} if language == 'zh' else None
        try:
            paper_text = _read_docx(uploads[0], heading_offsets=heading_offsets, word_tables=word_tables)
        except ValueError as exc:
            return jsonify(success=False, message=str(exc)), 400
        data = {"language": language, "paperText": paper_text, "headingOffsets": heading_offsets, "useLLM": cloud == "true"}
        if word_tables is not None:
            data['wordTables'] = word_tables
    else:
        data = request.get_json(silent=True)
        if isinstance(data, dict) and 'wordTables' in data:
            return jsonify(success=False, message="表格证据必须来自上传的 DOCX。"), 400
    if (not isinstance(data, dict) or data.get("language") not in ("zh", "en")
            or type(data.get("useLLM", False)) is not bool):
        return jsonify(success=False, message="请选择中文或英文并提交论文原文。"), 400
    if "paperText" in data:
        if (not isinstance(data["paperText"], str) or not 1 <= len(data["paperText"].strip()) <= MAX_PAPER_CHARS
                or "textA" in data or "textB" in data):
            return jsonify(success=False, message=f"请只提交一篇 1–{MAX_PAPER_CHARS} 字符的论文原文。"), 400
    elif any(not isinstance(data.get(key), str) or not 1 <= len(data[key].strip()) <= 6000
             for key in ("textA", "textB")):
        return jsonify(success=False, message="两段文本均须为 1–6000 字符。"), 400
    if data.get("useLLM") and not configured_key():
        return jsonify(success=False, message="云端语义匹配暂不可用，请关闭该选项后重试。"), 422
    result = run_numeric(data)
    return jsonify(result), 200 if result['success'] else result.get('status', 503)


def _read_docx(upload, *, chapter_offsets=None, heading_offsets=None, word_tables=None):
    filename = PureWindowsPath(upload.filename or "").name
    if not filename.lower().endswith(".docx"):
        raise ValueError("请选择 .docx 格式的论文。")
    return document_text(read_document(upload.stream), chapter_offsets=chapter_offsets, heading_offsets=heading_offsets,
                         word_tables=word_tables)

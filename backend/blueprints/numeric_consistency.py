"""Authenticated bridge to the existing numeric consistency prototype."""
from io import BytesIO
import json
import os
from pathlib import Path, PureWindowsPath
import subprocess
import sys
from threading import Lock
from zipfile import ZipFile

from flask import Blueprint, jsonify, request
from flask_security import auth_required, current_user

from agent.role_policy import allowed_intents, normalize_role

ROOT = Path(__file__).resolve().parents[2]
WORKER = ROOT / "quinex-tester" / "numeric_worker.py"
numeric_consistency_bp = Blueprint("numeric_consistency", __name__, url_prefix="/api/numeric-consistency")
_worker_lock = Lock()
MAX_DOCX_BYTES = 10 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024


def _allowed():
    return "format_check" in allowed_intents(normalize_role([role.name for role in current_user.roles]))


def _key():
    return os.getenv("DASHSCOPE_API_KEY") or os.getenv("BAILIAN_API_KEY")


@numeric_consistency_bp.get("/status")
@auth_required()
def status():
    if not _allowed():
        return jsonify(success=False, message="当前角色无权使用此检测。"), 403
    return jsonify(success=True, qwen_configured=bool(_key()))


@numeric_consistency_bp.post("/compare")
@auth_required()
def compare():
    if not _allowed():
        return jsonify(success=False, message="当前角色无权使用此检测。"), 403
    multipart = request.mimetype == "multipart/form-data"
    limit = MAX_DOCX_BYTES + 128 * 1024 if multipart else 300000
    if (request.content_length or 0) > limit:
        return jsonify(success=False, message="论文超过文件大小或文本长度限制。"), 413
    if multipart:
        language, cloud = request.form.get("language"), request.form.get("useLLM", "false")
        uploads = request.files.getlist("file")
        if language not in ("zh", "en") or cloud not in ("true", "false") or len(uploads) != 1:
            return jsonify(success=False, message="请选择检测语言并上传一篇 DOCX 论文。"), 400
        if cloud == "true" and not _key():
            return jsonify(success=False, message="云端语义匹配暂不可用，请关闭该选项后重试。"), 422
        try:
            paper_text = _read_docx(uploads[0])
        except ValueError as exc:
            return jsonify(success=False, message=str(exc)), 400
        data = {"language": language, "paperText": paper_text, "useLLM": cloud == "true"}
    else:
        data = request.get_json(silent=True)
    if (not isinstance(data, dict) or data.get("language") not in ("zh", "en")
            or type(data.get("useLLM", False)) is not bool):
        return jsonify(success=False, message="请选择中文或英文并提交论文原文。"), 400
    if "paperText" in data:
        if (not isinstance(data["paperText"], str) or not 1 <= len(data["paperText"].strip()) <= 40000
                or "textA" in data or "textB" in data):
            return jsonify(success=False, message="请只提交一篇 1–40000 字符的论文原文。"), 400
    elif any(not isinstance(data.get(key), str) or not 1 <= len(data[key].strip()) <= 6000
             for key in ("textA", "textB")):
        return jsonify(success=False, message="两段文本均须为 1–6000 字符。"), 400
    if data.get("useLLM") and not _key():
        return jsonify(success=False, message="云端语义匹配暂不可用，请关闭该选项后重试。"), 422
    if not _worker_lock.acquire(blocking=False):
        return jsonify(success=False, message="已有数值检测在运行，请稍后再试。"), 429
    try:
        return _run(data)
    finally:
        _worker_lock.release()


def _read_docx(upload):
    filename = PureWindowsPath(upload.filename or "").name
    if not filename.lower().endswith(".docx"):
        raise ValueError("请选择 .docx 格式的论文。")
    content = upload.stream.read(MAX_DOCX_BYTES + 1)
    if not 0 < len(content) <= MAX_DOCX_BYTES:
        raise ValueError("DOCX 不能为空，且不得超过 10 MB。")
    try:
        with ZipFile(BytesIO(content)) as archive:
            entries = archive.infolist()
            if len(entries) > 2000 or sum(entry.file_size for entry in entries) > MAX_UNCOMPRESSED_BYTES:
                raise ValueError("文档解压后过大。")
            if not {"[Content_Types].xml", "word/document.xml"}.issubset(archive.namelist()):
                raise ValueError("无效的 DOCX 结构。")
        from docx import Document

        document = Document(BytesIO(content))
    except Exception as exc:
        raise ValueError("无法读取 DOCX，请检查文件是否完整。") from exc
    text = "\n".join(paragraph.text for paragraph in document.paragraphs).strip()
    if not text:
        raise ValueError("DOCX 没有可读取的正文文字。")
    return text


def _run(data):
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    for name in ("PYTHONPATH", "DASHSCOPE_API_KEY", "BAILIAN_API_KEY", "API_KEY"):
        env.pop(name, None)
    if data.get("useLLM"):
        env["DASHSCOPE_API_KEY"] = _key()
    input_keys = ("paperText",) if "paperText" in data else ("textA", "textB")
    payload = {name: data[name] for name in (*input_keys, "language")}
    payload["useLLM"] = data.get("useLLM", False)
    try:
        proc = subprocess.run(
            [sys.executable, str(WORKER)], input=json.dumps(payload, ensure_ascii=False),
            encoding="utf-8", capture_output=True, cwd=str(WORKER.parent), env=env, timeout=280,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode:
            raise ValueError("Worker failed")
        result = json.loads(proc.stdout)
        if not isinstance(result, dict):
            raise ValueError("Invalid response")
        return jsonify(result), 200 if result.get("success") else result.get("status", 503)
    except subprocess.TimeoutExpired:
        return jsonify(success=False, message="数值检测超时，请缩短文本或先使用本地初筛。"), 504
    except (OSError, ValueError):
        return jsonify(success=False, message="无法启动数值检测，请检查本地运行环境。"), 503

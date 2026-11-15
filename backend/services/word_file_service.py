"""Shared Word upload persistence for the review page and Agent."""

from datetime import date, datetime
from pathlib import Path
from uuid import uuid4

from flask import current_app
from werkzeug.utils import secure_filename

from models import FormatCheckFile, db


def save_word_file(upload, title=None, submit_date=None, format_profile='master_thesis'):
    from agent.format_profiles import FileFormatProfiles, validate_profile
    validate_profile(format_profile)
    if not upload or not upload.filename:
        raise ValueError("未上传论文文件")
    if not upload.filename.lower().endswith(".docx"):
        raise ValueError("当前只支持 .docx 论文文件")
    title = (title if title is not None else Path(upload.filename).stem).strip()
    if not title or len(title) > 500:
        raise ValueError("论文标题不能为空且不能超过 500 个字符")
    if isinstance(submit_date, str):
        try:
            submit_date = date.fromisoformat(submit_date)
        except ValueError as exc:
            raise ValueError("提交日期格式应为 YYYY-MM-DD") from exc
    submit_date = submit_date or date.today()
    if not isinstance(submit_date, date):
        raise ValueError("提交日期格式不正确")

    folder = Path(current_app.config["FORMAT_CHECK_TEMP_FOLDER"])
    folder.mkdir(parents=True, exist_ok=True)
    safe_name = secure_filename(upload.filename)
    if not safe_name.lower().endswith(".docx"):
        safe_name = "paper.docx"
    path = folder / (datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid4().hex + "_" + safe_name)
    limit = current_app.config.get("FORMAT_CHECK_MAX_FILE_BYTES", 10 * 1024 * 1024)
    profile_id = None
    try:
        size = 0
        with path.open("xb") as output:
            while chunk := upload.stream.read(65536):
                size += len(chunk)
                if size > limit:
                    raise ValueError("论文文件不能超过 10MB")
                output.write(chunk)
        if not size:
            raise ValueError("论文文件不能为空")
        record = FormatCheckFile(title=title, submit_date=submit_date,
                                 temp_file_path=str(path), check_status="pending")
        db.session.add(record)
        db.session.flush()
        profile_id = record.id
        FileFormatProfiles().set(record.id, format_profile)
        db.session.commit()
        return record
    except Exception:
        db.session.rollback()
        if profile_id is not None:
            try:
                FileFormatProfiles().delete(profile_id)
            except Exception:
                current_app.logger.warning('Could not clean up rolled-back format profile: file=%s', profile_id)
        path.unlink(missing_ok=True)
        raise

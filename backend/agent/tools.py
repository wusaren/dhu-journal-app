"""Tool layer used by the Jiuwen Core Agent entrypoint."""

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List
from uuid import uuid4
import logging

from flask import current_app
from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename

from models import BatchJob, FormatCheckFile, PaperCheckResult, db
from services.word_file_service import save_word_file as save_format_file


def run_format_check(file_record: FormatCheckFile, format_profile=None, modules=None, skip_checks=None) -> Dict[str, Any]:
    from agent.format_profiles import FileFormatProfiles, create_format_service, validate_profile
    profiles = FileFormatProfiles()
    profile = validate_profile(format_profile or profiles.get(file_record.id))
    service = create_format_service(profile)
    options = {}
    if modules is not None:
        options['modules'] = modules
    if skip_checks is not None:
        options['skip_checks'] = skip_checks
    result = service.check_all(
        file_record.temp_file_path,
        reports_dir=current_app.config["FORMAT_CHECK_REPORTS_FOLDER"],
        annotate_dir=current_app.config["FORMAT_CHECK_ANNOTATE_FOLDER"],
        **options,
    )
    if result.get("success"):
        _update_format_record(file_record, result)
        profiles.set(file_record.id, profile)
    return result


def run_term_check(file_record: FormatCheckFile) -> Dict[str, Any]:
    from services.term_detector import detect_terms_from_file

    result = detect_terms_from_file(file_record.temp_file_path)
    if result.get("success"):
        term_dir = current_app.config["FORMAT_CHECK_TERM_FOLDER"]
        os.makedirs(term_dir, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_title = secure_filename(file_record.title) or f"file_{file_record.id}"
        filename = f"{timestamp}_{safe_title}_term.json"
        path = os.path.join(term_dir, filename)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        file_record.term_result_path = path
        db.session.commit()
        result.setdefault("data", {})["term_result_path"] = path
        result["data"]["term_result_filename"] = filename
    return result


def run_batch_check(files: Iterable[FileStorage], pass_threshold: float = 85.0) -> Dict[str, Any]:
    from services.batch_check_service import BatchCheckService

    saved_files: List[Dict[str, str]] = []
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    temp_dir = os.path.join("uploads", "batch_check", "temp", f"agent_{timestamp}")
    os.makedirs(temp_dir, exist_ok=True)

    service = BatchCheckService()
    for index, file in enumerate(files, 1):
        if not file or not file.filename or not file.filename.lower().endswith(".docx"):
            continue
        filename = secure_filename(file.filename) or f"paper_{index}.docx"
        path = os.path.join(temp_dir, filename)
        file.save(path)
        parsed = service.parse_filename(file.filename) or {
            "student_id": str(index),
            "student_name": Path(file.filename).stem,
        }
        saved_files.append({
            "filename": file.filename,
            "student_id": parsed["student_id"],
            "student_name": parsed["student_name"],
            "path": path,
        })

    if not saved_files:
        return {"success": False, "message": "没有可用于批量检测的 .docx 文件"}

    return service.start_batch_check_from_files(saved_files, temp_dir, pass_threshold=pass_threshold)


def run_mineru_extract(file: FileStorage) -> Dict[str, Any]:
    if not file or not file.filename:
        return {"success": False, "message": "未上传 PDF 文件"}
    if not file.filename.lower().endswith(".pdf"):
        return {"success": False, "message": "MinerU 信息提取目前只处理 PDF 文件"}

    upload_dir = os.path.join("uploads", "agent_mineru")
    os.makedirs(upload_dir, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_filename = secure_filename(file.filename) or f"paper_{timestamp}.pdf"
    filename = f"{timestamp}_{safe_filename}"
    file_path = os.path.join(upload_dir, filename)
    file.save(file_path)

    from blueprints.files import _process_file_with_mineru_internal

    data_id = Path(file.filename).stem
    return _process_file_with_mineru_internal(file_path=file_path, data_id=data_id, wait=True)


def get_statistics() -> Dict[str, Any]:
    total_format_files = FormatCheckFile.query.count()
    completed_format_files = FormatCheckFile.query.filter_by(check_status="completed").count()
    batch_jobs = BatchJob.query.order_by(BatchJob.created_at.desc()).limit(10).all()

    latest_batches = []
    for job in batch_jobs:
        latest_batches.append({
            "batch_id": job.id,
            "status": job.status,
            "total_papers": job.total_papers,
            "processed": job.processed,
            "passed": job.passed,
            "failed": job.failed,
            "pass_threshold": job.pass_threshold,
            "created_at": job.created_at.isoformat() if job.created_at else None,
        })

    total_batch_papers = PaperCheckResult.query.count()
    return {
        "success": True,
        "data": {
            "format_files": {
                "total": total_format_files,
                "completed": completed_format_files,
            },
            "batch_papers": {
                "total": total_batch_papers,
            },
            "latest_batches": latest_batches,
        },
    }


def _update_format_record(file_record: FormatCheckFile, result: Dict[str, Any]) -> None:
    data = result.get("data") or {}
    if isinstance(data.get("results"), dict):
        folder = Path(current_app.config.get("FORMAT_CHECK_CONTENT_FOLDER") or
                      Path(current_app.config["FORMAT_CHECK_REPORTS_FOLDER"]).parent / "content_details")
        try:
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"file_{file_record.id}_{uuid4().hex}_content_details.json"
            with path.open("w", encoding="utf-8") as handle:
                json.dump(data["results"], handle, ensure_ascii=False)
            file_record.content_details_path = str(path)
            data["details_saved"] = True
        except OSError:
            logging.getLogger(__name__).warning("Could not save structured format details: file=%s", file_record.id)
            data["details_saved"] = False
    if data.get("report_saved"):
        file_record.report_path = os.path.join(
            current_app.config["FORMAT_CHECK_REPORTS_FOLDER"],
            data.get("report_filename", ""),
        )
    if data.get("annotated_saved"):
        file_record.annotated_path = os.path.join(
            current_app.config["FORMAT_CHECK_ANNOTATE_FOLDER"],
            data.get("annotated_filename", ""),
        )
    elif data.get('annotated_saved') is False:
        file_record.annotated_path = None
    summary = data.get("summary") or {}
    file_record.total_checks = summary.get("total_checks", file_record.total_checks)
    file_record.passed_checks = summary.get("passed_checks", file_record.passed_checks)
    file_record.failed_checks = summary.get("failed_checks", file_record.failed_checks)
    file_record.pass_rate = summary.get("pass_rate", file_record.pass_rate)
    file_record.check_status = "completed"
    db.session.commit()

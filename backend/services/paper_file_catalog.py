"""Paginated metadata for the existing Word library; no file ownership migration."""

from datetime import timezone
from pathlib import Path

from agent.format_profiles import DEFAULT_PROFILE, FileFormatProfiles, validate_profile
from models import FormatCheckFile


def _timestamp(value):
    if not value:
        return None
    return (value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)).isoformat().replace('+00:00', 'Z')


def _original(record):
    if not record.temp_file_path:
        return False, None, '原件未保存，请重新上传。', 'unknown'
    try:
        path = Path(record.temp_file_path)
        if path.suffix.lower() != '.docx':
            return False, None, '此记录不是 DOCX 原稿，请重新上传 Word 文件。', path.suffix.lower().lstrip('.') if path.suffix.lower() in ('.pdf', '.doc') else 'unknown'
        if not path.is_file():
            return False, None, '原件已不可用，请重新上传。', 'docx'
        size = path.stat().st_size
        return (True, size, '', 'docx') if size > 0 else (False, 0, '原件为空，请重新上传。', 'docx')
    except (OSError, ValueError):
        return False, None, '原件暂不可读取，请重新上传或检查文件。', 'unknown'


def list_word_papers(args):
    profile = validate_profile(args.get('format_profile', DEFAULT_PROFILE))
    q, status = args.get('q', '').strip(), args.get('status', '')
    page, size = int(args.get('page', 1)), int(args.get('page_size', 10))
    if len(q) > 200 or status not in ('', 'pending', 'completed', 'failed') or not 1 <= page <= 10000 or not 1 <= size <= 50:
        raise ValueError('论文筛选参数不正确。')
    profiles = FileFormatProfiles().all()
    query = FormatCheckFile.query
    if profile == DEFAULT_PROFILE:
        excluded = [ident for ident, value in profiles.items() if value != DEFAULT_PROFILE]
        if excluded:
            query = query.filter(FormatCheckFile.id.notin_(excluded))
    else:
        query = query.filter(FormatCheckFile.id.in_([ident for ident, value in profiles.items() if value == profile]))
    if q.startswith('#') and q[1:].isdigit():
        ident = int(q[1:])
        if not 1 <= ident <= 2147483647:
            raise ValueError('论文编号不正确。')
        query = query.filter(FormatCheckFile.id == ident)
    elif q:
        query = query.filter(FormatCheckFile.title.contains(q, autoescape=True))
    if status:
        query = query.filter(FormatCheckFile.check_status == status)
    total = query.count()
    records = query.order_by(FormatCheckFile.created_at.desc(), FormatCheckFile.id.desc()).offset((page - 1) * size).limit(size).all()
    items = []
    for record in records:
        available, byte_size, reason, file_type = _original(record)
        items.append({'id': record.id, 'fileId': record.id, 'title': record.title, 'fileType': file_type,
            'formatProfile': profile, 'submitDate': record.submit_date.isoformat() if record.submit_date else None,
            'createdAt': _timestamp(record.created_at), 'updatedAt': _timestamp(record.updated_at),
            'checkStatus': record.check_status, 'totalChecks': record.total_checks, 'passedChecks': record.passed_checks,
            'failedChecks': record.failed_checks, 'passRate': record.pass_rate,
            'available': available, 'unavailableReason': reason, 'byteSize': byte_size})
    return {'items': items, 'total': total, 'page': page, 'pageSize': size, 'scope': 'legacy_word_library'}

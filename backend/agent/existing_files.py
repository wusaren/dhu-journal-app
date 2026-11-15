"""Typed local originals for the Agent picker; never accepts client filesystem paths."""

from pathlib import Path
from flask import current_app
from models import FileUpload, FormatCheckFile, Journal, Paper
from agent.format_profiles import FileFormatProfiles, DEFAULT_PROFILE, ENGLISH_PROFILE

BACKEND = Path(__file__).resolve().parents[1]
PDF_SOURCES = {'pdf_upload', 'pdf_paper'}


def pdf_path(value):
    root = Path(current_app.config.get('UPLOAD_FOLDER', BACKEND / 'uploads'))
    root = (root if root.is_absolute() else BACKEND / root).resolve()
    path = Path(value or '')
    candidates = [path] if path.is_absolute() else [BACKEND / path, BACKEND.parent / path]
    for candidate in candidates:
        candidate = candidate.resolve()
        if candidate.is_relative_to(root) and candidate.suffix.lower() == '.pdf' and candidate.is_file():
            return candidate
    raise ValueError('PDF原件不存在或不在有效的上传目录中。')


def get_pdf_reference(owner, file_id, source):
    if source not in PDF_SOURCES:
        raise ValueError('PDF资料来源不正确。')
    model = FileUpload if source == 'pdf_upload' else Paper
    row = model.query.join(Journal, model.journal_id == Journal.id).filter(
        model.id == file_id, Journal.created_by == int(owner)).first()
    if not row or (source == 'pdf_upload' and row.file_type != 'pdf'):
        raise ValueError('PDF资料不存在或无权访问。')
    path = pdf_path(row.upload_path if source == 'pdf_upload' else row.file_path)
    filename = row.original_filename if source == 'pdf_upload' else path.name
    reference = {'file_id': row.id, 'title': filename if source == 'pdf_upload' else row.title,
                 'file_name': filename, 'file_type': 'pdf', 'selection_source': source, 'source': 'existing_selection',
                 'catalog': 'originals' if source == 'pdf_upload' else 'journals'}
    if source == 'pdf_paper':
        reference.update(paper_id=row.id, page_start=row.page_start, page_end=row.page_end,
                         pdf_pages=row.pdf_pages, file_name=f'paper_{row.id}_{row.title[:80]}.pdf')
    return reference, path


def file_catalog(owner, file_type, query='', catalog=None):
    if file_type not in {'docx', 'pdf'} or not isinstance(query, str) or len(query) > 200:
        raise ValueError('资料类型或检索参数不正确。')
    if catalog not in {None, 'masters', 'english', 'journals', 'originals'} or (catalog in {'masters', 'english'} and file_type != 'docx') or (catalog in {'journals', 'originals'} and file_type != 'pdf'):
        raise ValueError('论文来源与文件类型不匹配。')
    items, seen = [], set()
    if file_type == 'docx':
        profiles = FileFormatProfiles().all()
        english_ids = [file_id for file_id, profile in profiles.items() if profile == ENGLISH_PROFILE]
        records = FormatCheckFile.query
        if catalog == 'masters':
            records = records.filter(~FormatCheckFile.id.in_(english_ids))
        elif catalog == 'english':
            records = records.filter(FormatCheckFile.id.in_(english_ids))
        if query:
            records = records.filter(FormatCheckFile.title.contains(query, autoescape=True))
        rows = records.order_by(FormatCheckFile.created_at.desc()).limit(201).all()
        for row in rows[:200]:
            available = bool(row.temp_file_path and Path(row.temp_file_path).is_file() and Path(row.temp_file_path).suffix.lower() == '.docx')
            if not available and catalog is None:
                continue
            items.append({'id': row.id, 'title': row.title, 'file_type': 'docx', 'selection_source': 'format_check',
                          'submitDate': row.submit_date.isoformat(), 'file_name': Path(row.temp_file_path or '').name,
                          'catalog': 'english' if profiles.get(row.id) == ENGLISH_PROFILE else 'masters',
                          'format_profile': profiles.get(row.id, DEFAULT_PROFILE), 'available': available,
                          'unavailable_reason': '' if available else 'Word原文件已不存在，请重新上传'})
        truncated = len(rows) > 200
    else:
        truncated = False
        for source, model in (('pdf_upload', FileUpload), ('pdf_paper', Paper)):
            if (catalog == 'journals' and source != 'pdf_paper') or (catalog == 'originals' and source != 'pdf_upload'):
                continue
            records = model.query.join(Journal, model.journal_id == Journal.id).filter(Journal.created_by == int(owner))
            if source == 'pdf_upload':
                records = records.filter(FileUpload.file_type == 'pdf')
            if query:
                column = FileUpload.original_filename if source == 'pdf_upload' else Paper.title
                records = records.filter(column.contains(query, autoescape=True))
            ordering = (Paper.page_start, Paper.id) if catalog == 'journals' else (model.created_at.desc(), model.id.desc())
            rows = records.order_by(*ordering).limit(201).all()
            truncated = truncated or len(rows) > 200
            for row in rows[:200]:
                try:
                    reference, path = get_pdf_reference(owner, row.id, source)
                except ValueError as exc:
                    if catalog == 'journals':
                        items.append({'id': row.id, 'file_id': row.id, 'title': row.title, 'file_type': 'pdf',
                            'selection_source': source, 'catalog': 'journals', 'file_name': '',
                            'submitDate': row.created_at.strftime('%Y-%m-%d'), 'available': False,
                            'unavailable_reason': str(exc), 'page_start': row.page_start, 'page_end': row.page_end})
                    continue
                if catalog != 'journals' and str(path).casefold() in seen:
                    continue
                seen.add(str(path).casefold())
                items.append({'id': row.id, **reference, 'submitDate': row.created_at.strftime('%Y-%m-%d'),
                              'available': True, 'unavailable_reason': ''})
    return {'items': items, 'truncated': truncated}

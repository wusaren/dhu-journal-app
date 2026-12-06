"""DOCX detectors shared by the authenticated workspace and Agent tool runner."""

from pathlib import Path

from services.check_docx_reader import document_text, read_document
from services.numeric_consistency import MAX_PAPER_CHARS, run_numeric
from services.paper_structure_check import inspect_structure
from services.word_file_service import owns_word_upload


def check_structure_document(document, title, *, semantic_review, linked_outline=None):
    if not semantic_review:
        return inspect_structure(document, filename=title)
    from services.structure_semantic_review import ReadingPacket, evaluate
    reader = ReadingPacket()
    result = inspect_structure(document, filename=title, review_reader=reader)
    result['semantic_review'] = evaluate(reader, linked_outline)
    return result


def run_agent_document_check(action, record, store, user_id, profile):
    from agent.format_profiles import FileFormatProfiles
    from models import User, db
    user = db.session.get(User, int(user_id))
    if not user or profile != 'master_thesis' or FileFormatProfiles().get(record.id) != profile:
        return {'success': False, 'message': '请选择当前账号的学位论文 DOCX。'}
    return run_document_check(action, record, store, user.fs_uniquifier)


def run_document_check(action, record, store, owner_key, numeric_language='zh', *, semantic_review=False, linked_outline=None):
    if action not in {'structure_check', 'numeric_check'}:
        raise ValueError('未知检测类型。')
    if not owns_word_upload(store, record, owner_key):
        return {'success': False, 'message': '这份旧原件没有当前账号的上传记录，请重新上传 Word 后再做数值或结构检查。'}
    if Path(record.temp_file_path).suffix.lower() != '.docx':
        return {'success': False, 'message': '数值和结构检查需要 DOCX 原件。'}
    try:
        with Path(record.temp_file_path).open('rb') as stream:
            document = read_document(stream)
        if action == 'structure_check':
            result = check_structure_document(document, record.title, semantic_review=semantic_review, linked_outline=linked_outline)
            return {'success': True, 'data': result}
        heading_offsets = []
        tables = {} if numeric_language == 'zh' else None
        text = document_text(document, heading_offsets=heading_offsets, word_tables=tables)
        if len(text) > MAX_PAPER_CHARS:
            return {'success': False, 'message': '正文超过数值检测可读取的长度上限。'}
        result = run_numeric({'paperText': text, 'headingOffsets': heading_offsets, 'language': numeric_language,
                              'useLLM': False, **({'wordTables': tables} if tables is not None else {})})
        if not result['success']:
            return {'success': False, 'message': result['message']}
        return {'success': True, 'data': result}
    except ValueError as exc:
        return {'success': False, 'message': str(exc)}
    except OSError:
        return {'success': False, 'message': '论文原件暂不可读取，请重新上传。'}

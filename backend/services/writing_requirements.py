"""Private writing drafts and locally parsed attachments, independent of the shared KB."""

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
import sqlite3
from uuid import uuid4
from zipfile import ZipFile

from flask import current_app
from agent.writing_research import outcome_type


MAX_BYTES = 20 * 1024 * 1024
MAX_TEXT = 100000
LIMITS = {'title': 200, 'discipline': 100, 'direction': 150, 'requirements': 3000}
LEGACY_STAGES = ('proposal', 'literature', 'draft', 'revision')


class DraftConflict(Exception):
    pass


def empty_fields():
    return dict(title='', discipline='', direction='', requirements='')


def revision(value):
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 10:
        value = int(value)
    if type(value) is not int or not 0 <= value < 2147483647:
        raise ValueError('草稿版本无效，请重新加载。')
    return value


def validate_fields(value):
    if not isinstance(value, dict):
        raise ValueError('写作需求格式无效。')
    fields = empty_fields()
    for key, limit in LIMITS.items():
        text = value.get(key, '')
        if not isinstance(text, str) or len(text) > limit or '\x00' in text:
            raise ValueError(f'{key} 内容无效或超过 {limit} 字限制。')
        fields[key] = text
    if 'stage' in value and value['stage'] not in LEGACY_STAGES:
        raise ValueError('旧版写作阶段无效。')
    if 'outcome_type' in value:
        fields['outcome_type'] = outcome_type(value['outcome_type'])
    if 'completed_work' in value:
        work = value['completed_work']
        if not isinstance(work, str) or len(work) > 3000 or '\x00' in work:
            raise ValueError('研究内容与关键技术须为不超过3000字的文本。')
        fields['completed_work'] = work
    return fields


def extract_text(path, suffix):
    parts, length = [], 0

    def add(text):
        nonlocal length
        text = text.strip()
        if text:
            length += len(text) + 1
            if length > MAX_TEXT:
                raise ValueError('附件文字超过 10 万字，请拆分资料后上传。')
            parts.append(text)

    if suffix == '.docx':
        from docx import Document
        from docx.table import Table
        from docx.text.paragraph import Paragraph
        from docx.oxml.ns import qn
        with ZipFile(path) as archive:
            entries = archive.infolist()
            if len(entries) > 2000 or sum(row.file_size for row in entries) > 50 * 1024 * 1024 or any(row.flag_bits & 1 for row in entries):
                raise ValueError('DOCX 压缩包过大或已加密，请另存为普通 DOCX。')
        document = Document(path)
        for child in document.element.body:
            if child.tag == qn('w:p'):
                add(Paragraph(child, document).text)
            elif child.tag == qn('w:tbl'):
                table = Table(child, document)
                for row in table.rows:
                    seen, texts = set(), []
                    for cell in row.cells:
                        if cell._tc not in seen:
                            seen.add(cell._tc); texts.append(cell.text)
                    add('\t'.join(texts))
    elif suffix == '.pdf':
        import pdfplumber
        with pdfplumber.open(path) as document:
            if document.doc.encryption:
                raise ValueError('暂不支持加密 PDF，请解密后上传。')
            if len(document.pages) > 80:
                raise ValueError('需求附件最多支持 80 页 PDF，请拆分后上传。')
            for page in document.pages:
                add(page.extract_text() or '')
    else:
        raw = path.read_bytes()
        try:
            text = raw.decode('utf-8-sig')
        except UnicodeDecodeError:
            text = raw.decode('gb18030')
        if any(ord(char) < 32 and char not in '\n\r\t' for char in text):
            raise ValueError('附件不是可读取的文本文件。')
        add(text)
    text = '\n'.join(parts)
    if not text:
        raise ValueError('未读取到文字。扫描 PDF 暂不支持 OCR，请改传文字型 PDF、DOCX 或文本。')
    return text


class WritingRequirements:
    def __init__(self):
        backend = Path(__file__).resolve().parents[1]
        self.database = Path(current_app.config.get('WRITING_DRAFT_DB', backend / 'instance' / 'writing_requirements.sqlite3')).resolve()
        self.folder = Path(current_app.config.get('WRITING_ATTACHMENT_FOLDER', backend / 'uploads' / 'writing_requirements')).resolve()
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as conn:
            conn.execute('CREATE TABLE IF NOT EXISTS writing_drafts (owner TEXT PRIMARY KEY, revision INTEGER NOT NULL, fields_json TEXT NOT NULL, attachment_json TEXT, updated_at TEXT NOT NULL)')

    @contextmanager
    def connection(self):
        conn = sqlite3.connect(self.database, timeout=15)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _read(self, conn, owner):
        row = conn.execute('SELECT * FROM writing_drafts WHERE owner = ?', (owner,)).fetchone()
        return dict(revision=row['revision'], fields=validate_fields(json.loads(row['fields_json'])),
                    attachment=json.loads(row['attachment_json']) if row['attachment_json'] else None,
                    updatedAt=row['updated_at']) if row else dict(revision=0, fields=empty_fields(), attachment=None, updatedAt=None)

    @staticmethod
    def public(draft):
        result = {**draft}
        if draft['attachment']:
            result['attachment'] = {key: value for key, value in draft['attachment'].items() if key not in ('stored_name', 'text')}
        return result

    def get(self, owner):
        with self.connection() as conn:
            return self._read(conn, owner)

    def _path(self, owner, name):
        folder = self.folder / hashlib.sha256(owner.encode('utf-8')).hexdigest()
        path = (folder / name).resolve()
        if path.parent != folder or not path.is_relative_to(self.folder):
            raise ValueError('附件路径无效。')
        return path

    def _delete(self, owner, attachment):
        if attachment:
            try:
                self._path(owner, attachment['stored_name']).unlink(missing_ok=True)
            except (OSError, ValueError):
                logging.getLogger(__name__).warning('Private writing attachment cleanup deferred')
                return '旧附件已解除关联，但磁盘清理未完成，请联系维护人员。'
        return ''

    def update(self, owner, expected, *, fields=None, attachment=None, replace_attachment=False, clear=False):
        expected = revision(expected)
        with self.connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            draft = self._read(conn, owner)
            if draft['revision'] != expected:
                raise DraftConflict()
            old = draft['attachment']
            if clear:
                draft['fields'], draft['attachment'] = empty_fields(), None
            else:
                if fields is not None:
                    draft['fields'] = validate_fields(fields)
                if replace_attachment:
                    draft['attachment'] = attachment
            draft.update(revision=expected + 1, updatedAt=datetime.now(timezone.utc).isoformat())
            conn.execute('INSERT INTO writing_drafts VALUES (?, ?, ?, ?, ?) ON CONFLICT(owner) DO UPDATE SET revision=excluded.revision, fields_json=excluded.fields_json, attachment_json=excluded.attachment_json, updated_at=excluded.updated_at',
                (owner, draft['revision'], json.dumps(draft['fields'], ensure_ascii=False),
                 json.dumps(draft['attachment'], ensure_ascii=False) if draft['attachment'] else None, draft['updatedAt']))
        result = self.public(draft)
        if old and (clear or replace_attachment):
            warning = self._delete(owner, old)
            if warning:
                result['cleanupWarning'] = warning
        return result

    def upload(self, owner, expected, file):
        expected = revision(expected)
        if self.get(owner)['revision'] != expected:
            raise DraftConflict()
        name = (file.filename or '').replace('\\', '/').rsplit('/', 1)[-1]
        suffix = Path(name).suffix.lower()
        if suffix == '.doc':
            raise ValueError('旧版 DOC 暂不支持，请另存为 DOCX 后上传。')
        if not name or len(name) > 240 or any(ord(char) < 32 for char in name) or name.startswith('~$') or suffix not in ('.docx', '.pdf', '.txt', '.md'):
            raise ValueError('请选择 DOCX、TXT/MD 或文字型 PDF 附件。')
        ident = uuid4().hex
        path = self._path(owner, ident + suffix)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            size, digest = 0, hashlib.sha256()
            with path.open('xb') as output:
                while True:
                    block = file.stream.read(65536)
                    if not block:
                        break
                    size += len(block)
                    if size > MAX_BYTES:
                        raise ValueError('附件不得超过 20 MB。')
                    output.write(block); digest.update(block)
            if not size:
                raise ValueError('不能上传空附件。')
            try:
                text = extract_text(path, suffix)
            except ImportError as exc:
                raise RuntimeError('服务器缺少本地文档解析依赖，请联系维护人员。') from exc
            except ValueError:
                raise
            except Exception as exc:
                raise ValueError('附件无法解析，请检查文件是否损坏或加密。') from exc
            attachment = dict(id=ident, filename=name, suffix=suffix, byteSize=size, sha256=digest.hexdigest(),
                              textLength=len(text), stored_name=path.name, text=text)
            return self.update(owner, expected, attachment=attachment, replace_attachment=True)
        except Exception:
            path.unlink(missing_ok=True)
            raise

    def attachment(self, owner):
        value = self.get(owner)['attachment']
        if not value:
            raise FileNotFoundError()
        return value

    def download(self, owner):
        value = self.attachment(owner)
        return self._path(owner, value['stored_name']).read_bytes(), value['filename']

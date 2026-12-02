"""Bounded DOCX ingress for the structure and numeric detectors."""

from io import BytesIO
import re
from zipfile import ZipFile
from docx.oxml.ns import qn

MAX_DOCX_BYTES = 10 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
TOC_STYLE = re.compile(r'(?:toc|目录)\s*([1-9])', re.I)
HEADING_STYLE = re.compile(r'(?:heading|标题)\s*([1-3])', re.I)


def read_document(stream):
    content = stream.read(MAX_DOCX_BYTES + 1)
    if not 0 < len(content) <= MAX_DOCX_BYTES:
        raise ValueError('DOCX 不能为空，且不得超过 10 MB。')
    try:
        with ZipFile(BytesIO(content)) as archive:
            entries = archive.infolist()
            if (len(entries) > 2000 or sum(entry.file_size for entry in entries) > MAX_UNCOMPRESSED_BYTES
                    or any(entry.flag_bits & 1 for entry in entries)
                    or not {'[Content_Types].xml', 'word/document.xml'} <= set(archive.namelist())):
                raise ValueError('Invalid or oversized DOCX package')
        from docx import Document
        return Document(BytesIO(content))
    except Exception as exc:
        raise ValueError('无法读取 DOCX，请检查文件是否完整。') from exc


def document_text(document, *, chapter_offsets=None, heading_offsets=None):
    parts, offset = [], 0
    for paragraph in document.paragraphs:
        style = paragraph.style
        if TOC_STYLE.fullmatch(style.style_id or '') or TOC_STYLE.fullmatch(style.name or ''):
            continue
        text = paragraph.text.replace('\r\n', '\n').replace('\r', '\n').strip()
        if not text:
            continue
        if chapter_offsets is not None or heading_offsets is not None:
            props = paragraph._p.pPr
            level = props.find(qn('w:outlineLvl')) if props is not None else None
            match = HEADING_STYLE.fullmatch(style.style_id or '') or HEADING_STYLE.fullmatch(style.name or '')
            rank = level.get(qn('w:val')) if level is not None else str(int(match[1]) - 1) if match else None
            targets = (chapter_offsets if rank == '0' else None, heading_offsets if rank in ('0', '1', '2') else None)
            for offsets in targets:
                if offsets is not None:
                    if len(offsets) >= 1000:
                        raise ValueError('正文标题超过数值检测可读取的数量。')
                    offsets.append(offset)
        parts.append(text)
        offset += len(text) + 1
    text = '\n'.join(parts)
    if not text:
        raise ValueError('DOCX 没有可读取的正文文字。')
    return text

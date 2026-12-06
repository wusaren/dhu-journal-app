"""Bounded DOCX ingress for the structure and numeric detectors."""

from io import BytesIO
import re
from zipfile import ZipFile
from docx.oxml.ns import qn

MAX_DOCX_BYTES = 10 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
TOC_STYLE = re.compile(r'(?:toc|目录)\s*([1-9])', re.I)
HEADING_STYLE = re.compile(r'(?:heading|标题)\s*([1-3])', re.I)
TABLE_CAPTION = re.compile(r'^(?:续\s*)?表\s*\d+(?:\s*[-.－]\s*\d+)*')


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


def _table_grid(tbl):
    rows = tbl.findall(qn('w:tr'))
    if not 2 <= len(rows) <= 40:
        return {'notice': '表格为空或超过 40 行。'}
    if tbl.xpath('.//w:gridSpan | .//w:vMerge | .//w:hMerge | .//w:gridBefore | .//w:gridAfter | .//w:tbl | .//w:tblpPr | .//w:sdt | .//w:customXml | .//w:ins | .//w:del'):
        return {'notice': '合并、嵌套或浮动表格需核对原件。'}
    grid = []
    width = len(rows[0].findall(qn('w:tc')))
    if not 2 <= width <= 8:
        return {'notice': '仅自动核对 2 至 8 列的单层指标表。'}
    for row_index, row in enumerate(rows):
        cells = row.findall(qn('w:tc'))
        if len(cells) != width:
            return {'notice': '表格各行列数不一致，未推测缺失单元格的位置。'}
        line = []
        for column, cell in enumerate(cells):
            if len(cell.findall(qn('w:p'))) != 1 or cell.xpath('.//w:drawing | .//w:pict | .//w:object | .//w:fldChar | .//w:sdt | .//w:br | .//w:tab | .//w:ins | .//w:del | .//w:vanish | .//m:oMath'):
                return {'notice': '单元格包含复杂内容，未按纯文本判定。'}
            text = ''.join(cell.xpath('./w:p/w:r/w:t/text()')).strip()
            if (not text and (not row_index or not column)) or len(text) > 96 or ''.join(cell.xpath('.//w:t/text()')).strip() != text:
                return {'notice': '表头或分组为空、单元格过长或无法完整读取。'}
            line.append(text)
        grid.append(line)
    return {'grid': grid}


def document_text(document, *, chapter_offsets=None, heading_offsets=None, word_tables=None):
    parts, offset = [], 0
    positions, heading_starts = {}, set()
    for paragraph in document.paragraphs:
        style = paragraph.style
        if TOC_STYLE.fullmatch(style.style_id or '') or TOC_STYLE.fullmatch(style.name or ''):
            continue
        text = paragraph.text.replace('\r\n', '\n').replace('\r', '\n').strip()
        if not text:
            continue
        if chapter_offsets is not None or heading_offsets is not None or word_tables is not None:
            props = paragraph._p.pPr
            level = props.find(qn('w:outlineLvl')) if props is not None else None
            match = HEADING_STYLE.fullmatch(style.style_id or '') or HEADING_STYLE.fullmatch(style.name or '')
            rank = level.get(qn('w:val')) if level is not None else str(int(match[1]) - 1) if match else None
            if rank in ('0','1','2'):
                heading_starts.add(offset)
            targets = (chapter_offsets if rank == '0' else None, heading_offsets if rank in ('0', '1', '2') else None)
            for offsets in targets:
                if offsets is not None:
                    if len(offsets) >= 1000:
                        raise ValueError('正文标题超过数值检测可读取的数量。')
                    offsets.append(offset)
        if word_tables is not None:
            positions[paragraph._p] = offset
        parts.append(text)
        offset += len(text) + 1
    text = '\n'.join(parts)
    if not text:
        raise ValueError('DOCX 没有可读取的正文文字。')
    if word_tables is not None:
        # Anchor tables to actual top-level paragraphs in the same coordinate system as headings.
        entries, anchor = [], -1
        blocks = list(document.element.body)
        def neighbor(at, direction, limit):
            pieces = []
            size = 0
            while 0 <= at < len(blocks) and size < limit:
                block = blocks[at]
                if block.tag != qn('w:p'):
                    break
                if block in positions:
                    start = positions[block]
                    end = text.find('\n',start)
                    line = text[start:end if end>=0 else len(text)]
                    if TABLE_CAPTION.match(line) or start in heading_starts:
                        break
                    pieces.append(line)
                    size += len(line)+1
                at += direction
            return ('\n'.join(reversed(pieces))[-limit:] if direction < 0 else '\n'.join(pieces)[:limit])
        for i, block in enumerate(blocks):
            if block in positions:
                anchor = positions[block]
            elif block.tag == qn('w:tbl'):
                if len(entries) == 32:
                    word_tables.update(entries=[], overflow=True)
                    break
                entry = {'table': len(entries) + 1, 'anchor': anchor, **_table_grid(block)}
                prev = i-1
                while prev>=0 and blocks[prev].tag==qn('w:p') and blocks[prev] not in positions:
                    prev -= 1
                if 'grid' in entry and prev>=0 and blocks[prev] in positions:
                    caption = text[anchor:].split('\n',1)[0]
                    if len(caption) <= 160 and TABLE_CAPTION.match(caption):
                        entry.update(caption=caption, before=neighbor(prev-1,-1,450), after=neighbor(i+1,1,1000))
                entries.append(entry)
        else:
            word_tables.update(entries=entries, overflow=False)
    return text

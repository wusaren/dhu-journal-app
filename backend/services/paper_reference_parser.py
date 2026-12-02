"""Bounded local extraction with honest paragraph/page locations; no OCR or CAJ guessing."""

from pathlib import Path
import re
from unicodedata import normalize
from zipfile import ZipFile


MAX_TEXT = 160000
MAX_CHUNKS = 128
MAX_LOCAL_PDF_CHUNKS = 192
CHUNK_SIZE = 1400
PDF_CHUNK_SIZE = 1600  # Leave room under the embedding endpoint's 1800-character limit.


def reference_pdf_text(page, *, conference_pdf=False):
    if not conference_pdf:
        return page.extract_text() or ''
    x0, top, x1, bottom = page.bbox
    split = (x0 + x1) / 2
    return '\n'.join(page.crop((left, top, right, bottom)).extract_text() or ''
                     for left, right in ((x0, split), (split, x1)))


def parse_reference(path, *, pdf_identity=None, max_chunks=MAX_CHUNKS, conference_pdf=False, cohort_title=None, cohort_cover_pages=4,
                    max_text=MAX_TEXT, pdf_identity_label='题名与作者', pdf_identity_pages=3):
    path = Path(path)
    suffix = path.suffix.lower()
    if pdf_identity and suffix != '.pdf':
        raise ValueError('原文附件必须是 PDF。')
    chunk_size = PDF_CHUNK_SIZE if suffix == '.pdf' else CHUNK_SIZE
    page_count = None
    blocks, headings, length = [], [], 0
    section = '正文'

    def add(text, location, heading=False):
        nonlocal section, length
        text = text.strip()
        if not text:
            return
        length += len(text)
        if length > max_text:
            raise ValueError(f'论文正文超过当前{max_text // 10000}万字符解析上限，请提供较短的可解析版本。')
        if heading:
            section = text[:100]
            headings.append({'title': section, 'location': location})
        for offset in range(0, len(text), chunk_size - 100):
            part = text[offset:offset + chunk_size]
            blocks.append({'section': section, 'location': location + (f' · 字符{offset + 1}' if offset else ''), 'text': part})
            if offset + chunk_size >= len(text):
                break

    def is_heading(text, *, pdf=False):
        if len(text) > 100:
            return False
        # PDF text loses layout: TOC entries and single-number lines are not chapter boundaries.
        if pdf and re.search(r'[.．…·]{3,}\s*(?:\d+|[IVXLCDM]+)\s*$', text, re.I):
            return False
        numbered = (r'[1-9]\d?(?:\.\d+){0,3}(?=\s+[A-Za-z])' if conference_pdf
                    else r'\d+(?:\.\d+){1,3}' if pdf else r'\d+(?:\.\d+){0,3}')
        # A prose paragraph beginning with "总结" is not itself a chapter title.
        standalone = r'(?:摘\s*要|Abstract|目\s*录|参考文献|总结(?:与(?:展望|局限))?|结论(?:与展望)?)[：:]?'
        return bool(re.fullmatch(standalone, text, re.I) or re.match(
            rf'^(第[一二三四五六七八九十\d]+章|{numbered}\s+\S)', text))

    if suffix == '.docx':
        from docx import Document
        from docx.table import Table
        from docx.text.paragraph import Paragraph
        from docx.oxml.ns import qn
        with ZipFile(path) as package:
            entries = package.infolist()
            if len(entries) > 5000 or sum(row.file_size for row in entries) > 100 * 1024 * 1024 or any(row.flag_bits & 1 for row in entries):
                raise ValueError('DOCX 解压体积过大或已加密。')
        document = Document(path)
        for index, child in enumerate(document.element.body, 1):
            if child.tag == qn('w:p'):
                paragraph = Paragraph(child, document)
                style = (paragraph.style.name or '').lower()
                add(paragraph.text, f'正文块{index}（段落）', style.startswith(('heading', '标题')) or is_heading(paragraph.text.strip()))
            elif child.tag == qn('w:tbl'):
                table = Table(child, document)
                for row_index, row in enumerate(table.rows, 1):
                    add(' | '.join(dict.fromkeys(cell.text for cell in row.cells)), f'正文表格{index}第{row_index}行')
    elif suffix == '.pdf' and cohort_title:
        import fitz
        canonical = lambda value: ''.join(c for c in normalize('NFKC', value).casefold() if c.isalnum())
        with fitz.open(path) as document:
            if document.needs_pass or not document.permissions & fitz.PDF_PERM_COPY:
                raise ValueError('PDF 已加密或不允许文本提取。')
            page_count = len(document)
            if not 1 <= page_count <= 200:
                raise ValueError('页数超出本地收录范围。')
            cover = []
            for number, page in enumerate(document, 1):
                text = page.get_text()
                if number <= cohort_cover_pages:
                    cover.append(text)
                if number == 1:
                    continue  # The student cover is not a passage for retrieval.
                for line, value in enumerate(text.splitlines(), 1):
                    if re.search(r'(?:学\s*号|学生姓名|身份证|联系电话)\s*[:：]|(?<!\d)\d{9,11}(?!\d)', value):
                        continue
                    add(value, f'第{number}页第{line}行', is_heading(value.strip(), pdf=True))
            if canonical(cohort_title) not in canonical(''.join(cover)):
                raise ValueError('封面题名与名单不一致，待人工确认。')
    elif suffix == '.pdf':
        import pdfplumber
        from pdfminer.pdfdocument import PDFEncryptionError, PDFPasswordIncorrect
        cover = []
        try:
            with pdfplumber.open(path, password='') as document:
                if document.doc.is_extractable is not True:
                    raise ValueError('此 PDF 不允许提取文字，请提供允许提取的版本。')
                page_count = len(document.pages)
                if page_count > 200:
                    raise ValueError('PDF 超过当前200页解析上限。')
                for page_index, page in enumerate(document.pages, 1):
                    try:
                        if pdf_identity and page_index <= pdf_identity_pages:
                            cover.append(page.extract_text() or '')
                        page_text = (cover[-1] if not conference_pdf and pdf_identity and page_index <= pdf_identity_pages
                                     else reference_pdf_text(page, conference_pdf=conference_pdf))
                        for line_index, text in enumerate(page_text.splitlines(), 1):
                            add(text, f'第{page_index}页第{line_index}行', is_heading(text.strip(), pdf=True))
                    finally:
                        page.flush_cache()
        except PDFPasswordIncorrect:
            raise ValueError('此 PDF 需要打开密码，请提供无需密码且允许提取文字的版本。') from None
        except PDFEncryptionError:
            raise ValueError('暂不支持此 PDF 的加密方式，请提供可解析的版本。') from None
        if pdf_identity:
            def key(value):
                if conference_pdf:
                    return ''.join(ch for ch in normalize('NFKD', value).casefold() if ch.isalnum())
                return re.sub(r'[\u2010-\u2015]', '-', re.sub(r'\s+', '', normalize('NFKC', value))).casefold()
            cover_text = key('\n'.join(cover))
            if any(key(field) not in cover_text for field in pdf_identity):
                pages = '三' if pdf_identity_pages == 3 else str(pdf_identity_pages)
                raise ValueError(f'PDF 前{pages}页未能同时核对{pdf_identity_label}，未关联原件。')
    elif suffix in {'.txt', '.md'}:
        raw = path.read_bytes()
        try:
            text = raw.decode('utf-8-sig')
        except UnicodeDecodeError:
            text = raw.decode('gb18030')
        if '\x00' in text:
            raise ValueError('不是可读取的文本论文。')
        for index, paragraph in enumerate(text.splitlines(), 1):
            stripped = paragraph.lstrip('#').strip()
            add(stripped, f'第{index}行', paragraph.startswith('#') or is_heading(stripped))
    else:
        raise ValueError('全文解析仅支持 DOCX、文字型 PDF、TXT/MD；CAJ 和旧 DOC 请先提供可解析版本。')
    if not blocks or length < 60:
        raise ValueError('未提取到足够正文；扫描 PDF 暂不进行 OCR，也不会猜测论文内容。')
    # Merge adjacent short paragraphs in the same section without losing their locations.
    merged = []
    for block in blocks:
        prior = merged[-1] if merged else None
        if prior and prior['section'] == block['section'] and len(prior['text']) + len(block['text']) + 1 <= chunk_size:
            prior['text'] += '\n' + block['text']
            prior['location_end'] = block['location']
        else:
            merged.append(dict(block))
    outline = ''
    for item in headings:
        line = item['title'] + '（' + item['location'] + '）'
        if outline and len(outline) + len(line) + 1 > chunk_size:
            merged.append({'section': '章节标题索引', 'location': '原文标题位置', 'text': outline})
            outline = ''
        outline += ('\n' if outline else '') + line
    if outline:
        merged.append({'section': '章节标题索引', 'location': '原文标题位置', 'text': outline})
    if len(merged) > max_chunks:
        raise ValueError(f'解析片段超过当前{max_chunks}段上限，请拆分资料；不会静默只索引一部分正文。')
    for block in merged:
        if block.get('location_end') and block['location_end'] != block['location']:
            block['location'] += ' 至 ' + block.pop('location_end')
    return {'chunks': merged, 'headings': headings, 'characters': length, 'page_count': page_count}

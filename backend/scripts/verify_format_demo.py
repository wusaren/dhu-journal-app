"""Inspect downloaded artifacts and render all pages for visual acceptance."""

import json
from pathlib import Path
import shutil
from zipfile import ZipFile

from lxml import etree
from openpyxl import load_workbook
from pdf2image import convert_from_path, pdfinfo_from_path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1] / 'temp' / 'agent_format_demo_20261024_final'
POPLER = Path.home() / '.cache/codex-runtimes/codex-primary-runtime/dependencies/native/poppler/Library/bin'
NS = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}


def main():
    reports = ROOT / 'deliverables' / 'reports'
    annotated = next(reports.glob('*批注*.docx'))
    with ZipFile(annotated) as archive:
        comments = etree.fromstring(archive.read('word/comments.xml'))
        body = etree.fromstring(archive.read('word/document.xml'))
        ids = {c.get('{%s}id' % NS['w']) for c in comments.findall('w:comment', NS)}
        starts = {c.get('{%s}id' % NS['w']) for c in body.findall('.//w:commentRangeStart', NS)}
        ends = {c.get('{%s}id' % NS['w']) for c in body.findall('.//w:commentRangeEnd', NS)}
        refs = {c.get('{%s}id' % NS['w']) for c in body.findall('.//w:commentReference', NS)}
        assert ids and ids == starts == ends == refs
        comment_text = [''.join(c.itertext()) for c in comments.findall('w:comment', NS)]
    book = load_workbook(next(reports.glob('*.xlsx')), read_only=True, data_only=True)
    worksheets = {sheet.title: list(sheet.values) for sheet in book.worksheets}
    assert len(worksheets) == 2
    assert len(next(iter(worksheets.values()))) == 3
    book.close()
    metadata = {'comments': len(ids), 'comment_anchors_valid': True, 'worksheets': worksheets, 'documents': []}
    qa = ROOT / 'document_qa'
    all_images = []
    for name in ('document_01', 'paper_b', 'annotated', 'batch_analysis'):
        pdf = qa / (name + '.pdf')
        info = pdfinfo_from_path(str(pdf), poppler_path=str(POPLER))
        folder = qa / name
        folder.mkdir(exist_ok=True)
        pages = convert_from_path(str(pdf), dpi=125, poppler_path=str(POPLER))
        assert len(pages) == info['Pages']
        for index, page in enumerate(pages, 1):
            path = folder / f'page-{index}.png'
            page.save(path)
            all_images.append((name, index, page))
        metadata['documents'].append({'name': name, 'pages': len(pages)})
    width, height = 460, 690
    sheet = Image.new('RGB', (width * 3, height * ((len(all_images) + 2) // 3)), '#dfe3e8')
    draw = ImageDraw.Draw(sheet)
    for i, (name, page_number, page) in enumerate(all_images):
        thumb = page.copy()
        thumb.thumbnail((width - 20, height - 40))
        x, y = (i % 3) * width, (i // 3) * height
        draw.text((x + 10, y + 8), f'{name} page {page_number}', fill='black')
        sheet.paste(thumb, (x + (width - thumb.width) // 2, y + 30))
    sheet.save(qa / 'contact_sheet.png')
    shutil.copy2(qa / 'annotated/page-1.png', ROOT / 'deliverables/screenshots/07_批注文档第一页预览.png')
    shutil.copy2(qa / 'batch_analysis/page-1.png', ROOT / 'deliverables/screenshots/08_批量分析报告第一页预览.png')
    (ROOT / 'artifact_verification.json').write_text(json.dumps(metadata, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
    print(json.dumps({'comments': len(ids), 'valid_comment_anchors': True, 'documents': metadata['documents'],
                      'xlsx_sheets': list(worksheets)}, ensure_ascii=False))


if __name__ == '__main__':
    main()

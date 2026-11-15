"""Compare all rendered body pages and prepare local annotation previews."""

import json
from pathlib import Path

from pdf2image import convert_from_path, pdfinfo_from_path
from PIL import Image, ImageChops, ImageDraw
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1] / 'temp/real_paper_annotation_20261024_final'
POPLER = Path.home() / '.cache/codex-runtimes/codex-primary-runtime/dependencies/native/poppler/Library/bin'


def render(name, dpi):
    folder = ROOT / name
    folder.mkdir(exist_ok=True)
    return [Path(p) for p in convert_from_path(str(ROOT / (name + '.pdf')), dpi=dpi,
                output_folder=str(folder), fmt='png', paths_only=True, thread_count=2, poppler_path=str(POPLER))]


def main():
    originals, annotated = render('original', 80), render('annotated_plain', 80)
    if len(originals) != len(annotated):
        raise ValueError('Body pagination changed after annotation.')
    differences = []
    for i, (a, b) in enumerate(zip(originals, annotated), 1):
        with Image.open(a) as left, Image.open(b) as right:
            if left.size != right.size:
                differences.append({'page': i, 'size_changed': True})
            elif ImageChops.difference(left.convert('RGB'), right.convert('RGB')).getbbox():
                differences.append({'page': i, 'size_changed': False})
    markup = render('annotated_markup', 100)
    reader = PdfReader(ROOT / 'annotated_markup.pdf')
    comment_pages = [{'page': i + 1, 'labels': (p.extract_text() or '').count('批注')}
                     for i, p in enumerate(reader.pages) if '批注' in (p.extract_text() or '')]
    for start in range(0, len(markup), 12):
        sheet = Image.new('RGB', (1200, 1840), '#e3e6eb')
        draw = ImageDraw.Draw(sheet)
        for i, path in enumerate(markup[start:start + 12]):
            with Image.open(path) as page:
                page.thumbnail((380, 424))
                x, y = (i % 3) * 400, (i // 3) * 460
                draw.text((x + 10, y + 8), f'Page {start + i + 1}', fill='black')
                sheet.paste(page, (x + (400 - page.width) // 2, y + 30))
        sheet.save(ROOT / f'overview-{start // 12 + 1}.png')
    info = {'original_pages': len(originals), 'annotated_body_pages': len(annotated),
            'markup_pages': len(markup), 'body_pixel_differences': differences, 'comment_pages': comment_pages,
            'visible_comment_label_count': sum(p['labels'] for p in comment_pages)}
    (ROOT / 'render_verification.json').write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'pages': len(originals), 'body_pixel_differences': differences,
                      'pages_with_visible_comments': len(comment_pages),
                      'visible_comment_labels': info['visible_comment_label_count']}))


if __name__ == '__main__':
    main()

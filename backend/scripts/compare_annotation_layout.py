"""Compare every body page against an existing read-only Word-rendered baseline."""

import json
import argparse
from pathlib import Path
from pdf2image import convert_from_path
from PIL import Image, ImageChops
from pypdf import PdfReader

BACKEND = Path(__file__).resolve().parents[1]
BASELINE = BACKEND / 'temp/real_paper_annotation_20261024_final'
OUTPUT = BACKEND / 'temp/format_quality_real_20261025'
POPLER = Path.home() / '.cache/codex-runtimes/codex-primary-runtime/dependencies/native/poppler/Library/bin'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--baseline', type=Path, default=BASELINE)
    parser.add_argument('--output', type=Path, default=OUTPUT)
    args = parser.parse_args()
    original = {int(p.stem.rsplit('-', 1)[1]): p for p in (args.baseline / 'original').glob('*.png')}
    folder = args.output / 'body_pages'
    folder.mkdir(exist_ok=True)
    paths = convert_from_path(str(args.output / 'annotated_plain.pdf'), dpi=80, output_folder=str(folder),
                              fmt='png', paths_only=True, thread_count=2, poppler_path=str(POPLER))
    changes = []
    for index, path in enumerate(paths, 1):
        with Image.open(original[index]) as a, Image.open(path) as b:
            if a.size != b.size or ImageChops.difference(a.convert('RGB'), b.convert('RGB')).getbbox():
                changes.append(index)
    before = PdfReader(args.baseline / 'original.pdf')
    after = PdfReader(args.output / 'annotated_plain.pdf')
    info = {'original_pages': len(before.pages), 'annotated_pages': len(after.pages),
            'pixel_changed_pages': changes, 'pixel_identical_pages': len(paths) - len(changes),
            'pdf_extracted_text_equal': len(before.pages) == len(after.pages) and all(a.extract_text() == b.extract_text() for a, b in zip(before.pages, after.pages))}
    (args.output / 'layout_comparison.json').write_text(json.dumps(info, indent=2), encoding='utf-8')
    print(json.dumps(info))


if __name__ == '__main__':
    main()

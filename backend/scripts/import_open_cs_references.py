"""Add verified open proceedings PDFs without replacing any existing paper."""

import argparse
import json
from pathlib import Path
import sys

from flask import Flask

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from scripts.link_reference_pdfs import backup_database
from services.knowledge_papers import DEFAULT_ROOT, open_paper_entry
from services.paper_reference_index import PaperReferenceIndex


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-dir', required=True, type=Path)
    parser.add_argument('--database', type=Path, default=BACKEND / 'instance/paper_references.sqlite3')
    parser.add_argument('--paper-dir', type=Path, default=DEFAULT_ROOT)
    parser.add_argument('--target-total', type=int, default=100, choices=range(1, 251), metavar='1-250')
    parser.add_argument('--apply', action='store_true', required=True)
    args = parser.parse_args()
    folder = args.source_dir.resolve()
    rows = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
    ids = set()
    for row in rows:
        open_paper_entry(row)
        if row['id'] in ids:
            parser.error('Duplicate reference ID')
        ids.add(row['id'])
    database = args.database.resolve()
    backup = backup_database(database)
    app = Flask(__name__)
    app.config.update(PAPER_REFERENCE_DB=str(database), KNOWLEDGE_PAPER_DIR=str(args.paper_dir.resolve()))
    with app.app_context():
        index = PaperReferenceIndex()
        existing = {row['id'] for row in index.curated_papers()}
        print(json.dumps({'before': len(existing), 'backup': str(backup) if backup else None}), flush=True)
        added, skipped = 0, 0
        for row in rows:
            if len(existing) >= args.target_total:
                break
            if row['id'] in existing:
                continue
            try:
                changed = index.add_open_pdf(row, folder / row['filename'])
                existing.add(row['id'])
                added += int(changed)
                print(json.dumps({'id': row['id'], 'added': changed}), flush=True)
            except (OSError, ValueError) as exc:
                skipped += 1
                print(json.dumps({'id': row['id'], 'skipped': str(exc)}, ensure_ascii=False), flush=True)
    print(json.dumps({'added': added, 'skipped': skipped, 'total': len(existing)}), flush=True)
    return int(len(existing) < args.target_total)


if __name__ == '__main__':
    raise SystemExit(main())

"""Archive and locally index reviewed PDFs, optionally linking an existing Chinese degree notice."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from uuid import uuid4

from flask import Flask

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from services.knowledge_papers import DEFAULT_ROOT, PaperResources, validate_paper_entry
from services.paper_reference_index import PaperReferenceIndex


def backup_database(database):
    if not database.is_file():
        return None
    folder = database.parent / 'backups'
    folder.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    backup = folder / f'{database.stem}-before-pdf-{stamp}-{uuid4().hex[:8]}.sqlite3'
    source, destination = sqlite3.connect(database.as_uri() + '?mode=ro', uri=True), sqlite3.connect(backup)
    try:
        source.backup(destination)
        if destination.execute('PRAGMA quick_check').fetchone() != ('ok',):
            raise RuntimeError('Reference index backup did not pass integrity check.')
    finally:
        destination.close()
        source.close()
    return backup


def add_download_options(parser, *, required=False):
    group = parser.add_mutually_exclusive_group(required=required)
    group.add_argument('--allow-download', dest='allow_download', action='store_true',
                       help='Allow authenticated users to preview and download the complete PDF.')
    group.add_argument('--excerpts-only', dest='allow_download', action='store_false',
                       help='Allow excerpts, not access to the original PDF.')
    parser.set_defaults(allow_download=None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', required=True, action='store_true', help='Confirm a local database and files update.')
    parser.add_argument('--paper-dir', type=Path, default=DEFAULT_ROOT)
    parser.add_argument('--database', type=Path, default=BACKEND / 'instance' / 'paper_references.sqlite3')
    parser.add_argument('--pdf-catalog', type=Path, default=Path(__file__).parent / 'data/dhu_masters_2025_pdf.json')
    parser.add_argument('--notice-id', help='Identifier of the existing Chinese degree catalog record; requires one PDF.')
    parser.add_argument('--authorization-ref', help='Review record authorizing in-system indexing and excerpt viewing.')
    add_download_options(parser)
    parser.add_argument('--allow-model-excerpts', action=argparse.BooleanOptionalAction, default=None,
                        help='Allow previewed KB evidence in generation; separate from download permission.')
    parser.add_argument('--rebuild-embeddings', action='store_true', help='Refresh the offline title/abstract and body indexes after successful linking.')
    parser.add_argument('pdfs', type=Path, nargs='+')
    args = parser.parse_args()
    archive = PaperResources(args.paper_dir)
    if args.notice_id:
        if args.allow_download is None:
            parser.error('Choose --excerpts-only or --allow-download for this PDF.')
        if len(args.pdfs) != 1 or not args.authorization_ref:
            parser.error('A notice import needs exactly one PDF and --authorization-ref.')
        try:
            notice = archive.resource(args.notice_id)
        except ValueError as exc:
            parser.error(str(exc))
        if notice['file_type'] != '题录':
            parser.error('--notice-id only accepts a Chinese degree notice record.')
    elif args.authorization_ref or args.allow_download is not None or args.allow_model_excerpts is not None:
        parser.error('Notice permissions require --notice-id.')
    rows = {Path(row['filename']).stem: row for row in archive.resources() if row['filename']}
    pdf_entries = {}
    for entry in json.loads(args.pdf_catalog.read_text(encoding='utf-8-sig')):
        validate_paper_entry(entry)
        if entry['filename'] in pdf_entries:
            parser.error('Duplicate file in the reviewed PDF catalog: ' + entry['filename'])
        pdf_entries[entry['filename']] = entry
    plans, seen = [], set()
    for path in args.pdfs:
        archived = rows.get(re.sub(r' \(\d+\)$', '', path.stem))
        row = notice if args.notice_id else archived or pdf_entries.get(path.name)
        if not row:
            parser.error('No catalog entry matches: ' + path.name)
        if row['id'] in seen or not path.is_file():
            parser.error('Duplicate entry or missing PDF: ' + path.name)
        seen.add(row['id'])
        plans.append((row, path, bool(archived)))
    database = args.database.resolve()
    backup = backup_database(database)
    print(json.dumps({'backup': str(backup) if backup else None}, ensure_ascii=False), flush=True)
    app = Flask(__name__)
    app.config.update(KNOWLEDGE_PAPER_DIR=str(archive.root), PAPER_REFERENCE_DB=str(database))
    failed = False
    with app.app_context():
        index = PaperReferenceIndex()
        for row, path, has_caj in plans:
            key = row['id']
            try:
                if args.notice_id:
                    changed = index.attach_notice_pdf(key, path, authorization_ref=args.authorization_ref,
                                                      downloadable=args.allow_download, model_excerpts=args.allow_model_excerpts is not False)
                else:
                    changed = index.attach_archive_pdf(key, path) if has_caj else index.add_catalog_pdf(row, path)
                paper, _ = index.pdf_asset(key)
                detail = index.get(None, key)
                result = {'id': key, 'changed': changed, 'pages': paper['page_count'], 'chunks': len(detail['chunks'])}
            except (ValueError, OSError) as exc:
                failed = True
                result = {'id': key, 'error': str(exc)}
            print(json.dumps(result, ensure_ascii=False), flush=True)
    if args.rebuild_embeddings and not failed:
        command = [sys.executable, str(BACKEND / 'scripts/build_local_paper_embeddings.py'),
                   '--database', str(database), '--paper-dir', str(archive.root)]
        for flags in ([], ['--body']):
            if subprocess.run(command + flags).returncode != 0:
                print('PDF linkage is saved; an offline index did not rebuild. Run the builder again before acceptance.')
                return 1
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())

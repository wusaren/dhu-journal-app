"""Ingest locally supplied degree-project PDFs; roster identifiers never become catalog metadata."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from flask import Flask
from openpyxl import load_workbook

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from scripts.link_reference_pdfs import add_download_options, backup_database
from services.paper_reference_index import PaperReferenceIndex, reference_database_path


def intake(roster, archives, cover_reviews=None, *, downloadable=False, authorization_ref=None):
    book = load_workbook(roster, read_only=True, data_only=True)
    try:
        rows = iter(book.active.values)
        if tuple(next(rows)) != ('成果类型', '毕业论文题目', '成绩', '年级', '学号'):
            raise ValueError('名单表头不匹配。')
        selected = {}
        for outcome, title, _, year, sid in rows:
            if not re.fullmatch(r'\d{9}', str(sid)) or str(sid) in selected or not re.fullmatch(r'\d{2}级', year):
                raise ValueError('名单年级或匹配标识无效。')
            selected[str(sid)] = (title, year[:2], outcome)
    finally:
        book.close()
    entries, seen = [], set()
    for archive in archives:
        cohort = re.fullmatch(r'(\d{2})候选论文', archive.stem)
        if not cohort:
            raise ValueError('压缩包名称须对应选文年级。')
        with ZipFile(archive) as z:
            for f in z.infolist():
                if f.is_dir() or Path(f.filename).suffix.lower() != '.pdf':
                    continue
                sid = Path(f.filename).stem.strip()
                if sid not in selected or sid in seen or selected[sid][1] != cohort[1]:
                    raise ValueError('PDF 文件名与选文名单不唯一匹配，未开始写入。')
                if f.file_size > 100*1024**2 or f.flag_bits & 1:
                    raise ValueError('文件超过大小上限或压缩包已加密。')
                seen.add(sid)
                entries.append((archive, f.filename, *selected[sid]))
    if seen != set(selected):
        raise ValueError('压缩包与名单条数不一致，未开始写入。')
    backup = backup_database(reference_database_path())
    store = PaperReferenceIndex()
    results = []
    with TemporaryDirectory() as work:
        path = Path(work) / '本科参考论文.pdf'
        for archive, member, title, year, outcome in entries:
            try:
                with ZipFile(archive) as z, z.open(member) as source, path.open('wb') as dest:
                    shutil.copyfileobj(source, dest)
                review = (cover_reviews or {}).get(title)
                catalog_title = review['title'] if review else title
                key, changed = store.add_cohort_pdf(path, catalog_title, '20'+year, outcome, cover_review=review,
                                                    downloadable=downloadable, authorization_ref=authorization_ref)
                report = store.get(None, key)
                state = store.states([store.curated_paper(key)])[key]['reference_pdf']
                if not report['chunks'] or state['downloadable'] != downloadable or not state['model_excerpts']:
                    raise RuntimeError('入库核验失败。')
                results.append(dict(title=catalog_title, id=key, state='added' if changed else 'existing',
                                    chunks=len(report['chunks']), pages=state['page_count'],
                                    **({'roster_title': title, 'verified_by': 'pdf_cover'} if review else {})))
            except (ValueError, OSError, RuntimeError) as exc:
                results.append(dict(title=title, state='review', reason=str(exc)))
            print(len(results), results[-1]['state'], flush=True)
    return {'backup': str(backup), 'counts': dict(Counter(r['state'] for r in results)), 'papers': results}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', required=True)
    add_download_options(parser, required=True)
    parser.add_argument('--authorization-ref', help='Reference for the decision to release the originals to signed-in users.')
    parser.add_argument('--roster', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--cover-reviews', type=Path, help='Local visually verified cover titles, keyed by roster title.')
    parser.add_argument('archives', type=Path, nargs='+')
    args = parser.parse_args()
    if args.allow_download and not (args.authorization_ref or '').strip():
        parser.error('--allow-download requires --authorization-ref.')
    with Flask(__name__).app_context():
        reviews = json.loads(args.cover_reviews.read_text(encoding='utf8')) if args.cover_reviews else {}
        report = intake(args.roster, args.archives, reviews, downloadable=args.allow_download, authorization_ref=args.authorization_ref)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
    print(report['counts'])

"""Validate a complete reviewed chapter manifest against local PDFs and their citation index."""
import argparse
import json
import re
import sys
from pathlib import Path

import fitz
from flask import Flask

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.paper_reference_index import PaperReferenceIndex
from services.reference_structure import CHAPTER_FUNCTIONS


def compact(s):
    return ''.join(s.split())


def validate(store, item):
    key, digest = item['id'], item['sha256']
    resource, path = store.source(None, key, expected=digest)
    with fitz.open(path) as document:
        pages = [compact(p.get_text()) for p in document]
    chapters, stop = item['chapters'], item['references_page']
    starts = [c[0] for c in chapters] + [stop]
    if (not 2 <= len(chapters) <= 100 or len({c[4] for c in chapters}) != len(chapters)
            or sorted(set(starts)) != starts or not 1 <= starts[0] < stop <= len(pages)
            or '参考文献' not in pages[stop-1][:140]):
        raise ValueError(f'Invalid body bounds: {key}')
    cards = []
    with store.connect() as db:
        for number, (chapter, end) in enumerate(zip(chapters, starts[1:]),1):
            start,title,role,purpose,cid,needle = chapter
            if role not in CHAPTER_FUNCTIONS or not 1 <= len(title) <= 75 or not 1 <= len(purpose) <= 120:
                raise ValueError(f'Invalid chapter description: {key}, {number}')
            if not re.search(rf'{number}[.．、]?{re.escape(compact(title))}', pages[start-1][:180]):
                raise ValueError(f'Heading mismatch: {key}, {title}')
            matches = [i for i in range(start,end) if compact(needle) in pages[i-1]]
            row = db.execute('SELECT text,section FROM reference_chunks WHERE document_id=? AND citation_id=?',
                             (key,cid)).fetchone()
            match = row and re.search(r'\s*'.join(map(re.escape,compact(needle))), row['text'])
            if len(matches)!=1 or match is None or not 8 <= len(match[0]) <= 300:
                raise ValueError(f'Unverifiable evidence: {key} {number} {cid}')
            cards.append(dict(number=number, title=title, role=role, purpose=purpose, start=start,
                              end=end-1, page=matches[0], citation_id=cid, quote=match[0]))
    return resource['title'], cards


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest',type=Path, default=Path(__file__).parent/'data/reviewed_chapter_profiles.json')
    parser.add_argument('--apply',action='store_true',help='Install after every chapter passes; default is audit only.')
    args = parser.parse_args()
    with Flask(__name__).app_context():
        store = PaperReferenceIndex()
        rows = []
        for item in json.loads(args.manifest.read_text(encoding='utf-8')):
            title,cards = validate(store,item)
            rows.append((item['id'],item['sha256'],json.dumps(cards,ensure_ascii=False)))
            print(title, len(cards), 'chapters verified')
        if args.apply:
            with store.connect() as db:
                db.executemany('INSERT INTO reference_chapter_profiles_v1 VALUES (?,?,?) '
                               'ON CONFLICT(document_id,sha256) DO UPDATE SET cards_json=excluded.cards_json',rows)
            print('Installed',len(rows),'version-bound profiles.')


if __name__ == '__main__':
    main()

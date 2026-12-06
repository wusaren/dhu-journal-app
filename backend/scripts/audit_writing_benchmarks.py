"""Read-only audit of the top three archived cohort papers per roster outcome."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys
import unicodedata

import fitz
from openpyxl import load_workbook


def analyze(path):
    with fitz.open(path) as pdf:
        pages = [[unicodedata.normalize('NFKC', t).strip() for t in p.get_text(sort=True).splitlines()
                  if t.strip()] for p in pdf]
    headers = {s for s,n in Counter(p[0] for p in pages if p).items() if n >= 4}
    markers = []
    for i, lines in enumerate(pages, 1):
        for line in lines[:10]:
            compact = re.sub(r'\s+', '', line)
            if (re.fullmatch(r'(?:第[一二三四五六七八九十\d]+章.{1,38}|\d[\s、.]?[^\d.、].{1,34}|参考文献|致谢|附录[A-Z]?)', compact)
                    and not re.search(r'[.·…]{2}|\d+$', compact)):
                markers.append((i, compact))
    entry = re.compile(r'^\s*[\[【](\d+)[\]】]\s*(.*)')
    refs, active = [], False
    for page, lines in enumerate(pages, 1):
        for line in lines:
            label = re.sub(r'\s+', '', line)
            if label == '参考文献' and page > len(pages) // 2:
                active = True
                continue
            if active and re.fullmatch(r'致谢|附录(?:[A-Z].*)?|毕业设计小结', label):
                active = False
            if not active or line in headers:
                continue
            m = entry.match(line)
            if m:
                refs.append([int(m[1]), page, m[2]])
            elif refs and not line.isdecimal() and label not in ('东华大学本科毕业设计(论文)', '东华大学本科毕业论文'):
                refs[-1][2] += ' ' + line
    # Use the title/author portion before the publication type; leave ambiguous cases for review.
    def language(text):
        prefix = re.split(r'\[[A-Z]{1,3}(?:/[A-Z]+)?\]', text, maxsplit=1, flags=re.I)[0]
        if re.search(r'[\u3400-\u9fff]{2}', re.sub(r'\s+', '', prefix)):
            return 'zh'
        if re.search(r'[A-Za-z]{3,}', prefix):
            return 'en'
        return '?'
    return pages, markers, [(n, p, language(t)) for n,p,t in refs]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inspect-page', nargs=2, metavar=('ORDINAL', 'PAGE'), type=int)
    parser.add_argument('--contents', action='store_true', help='Show first-level contents entries only')
    parser.add_argument('--verify', action='store_true', help='Check shipped numeric observations against local archived originals')
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    folder = root / 'outputs/undergrad-selection-20261201'
    book = load_workbook(next(folder.glob('*成绩优先*.xlsx')), read_only=True, data_only=True)
    try:
        rows = list(book.active.values)[1:]
    finally:
        book.close()
    manifest = json.loads(next(folder.glob('*入库核对.json')).read_text(encoding='utf-8-sig'))['papers']
    archived = {r.get('roster_title',r['title']):r for r in manifest if r['state'] in ('added','existing')}
    instance = root / 'backend/instance'
    db = sqlite3.connect((instance / 'paper_references.sqlite3').as_uri() + '?mode=ro', uri=True)
    observed = {}
    with db:
        idx = 0
        for label in dict.fromkeys(r[0] for r in rows):
            ordered = sorted((r for r in rows if r[0] == label), key=lambda r: (-float(r[2]), r[1]))
            for _, title, score, *_ in ordered[:3]:
                idx += 1
                if args.inspect_page and args.inspect_page[0] != idx:
                    continue
                row = archived[title]
                digest, = db.execute('SELECT sha256 FROM reference_pdf_sources WHERE document_id=?', (row['id'],)).fetchone()
                path = instance / 'excellent_papers/pdf' / (digest + '.pdf')
                if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                    raise ValueError('PDF digest changed')
                pages, markers, refs = analyze(path)
                if args.verify:
                    key = {'理论研究': 'algorithm', '系统开发': 'application', '研究＋系统': 'hybrid'}[label]
                    if not refs or [n for n,p,k in refs] != list(range(1,len(refs)+1)) or any(k=='?' for n,p,k in refs):
                        raise ValueError('Incomplete reference list: ' + title)
                    counts = Counter(k for n,p,k in refs)
                    observed.setdefault(key, []).append((len(pages), counts['zh'], counts['en']))
                    continue
                if args.contents:
                    print(idx, row['title'], len(pages))
                    for k,page in enumerate(pages[:11],1):
                        headings = [line for line in page if re.match(r'^(?:第.{1,4}章|[1-9]\s*[^\d.\s、])',line)
                                    and re.search(r'[.·…]{2,}|\s+[0-9]+$',line)]
                        if headings:
                            print(k, headings[:12])
                    print('section starts', [(p, t) for p,t in markers if re.match(r'^(?:1(?:绪论|引言)|参考文献$|致谢$)',t)])
                    print('references',dict(Counter(k for n,p,k in refs)),[n for n,p,k in refs if k == 'zh'])
                    assert [n for n,p,k in refs] == list(range(1,len(refs)+1))
                    continue
                if args.inspect_page:
                    for line in pages[args.inspect_page[1]-1]:
                        print(line)
                    continue
                print(idx, label, score, row['title'], len(pages), row['id'])
                print('markers', markers, 'refs', [(n,p,k) for n,p,k in refs])
    db.close()
    if args.verify:
        sys.path.insert(0, str(root / 'backend'))
        from services.writing_cohort_benchmarks import SAMPLES_V1
        if {key:tuple(rows) for key,rows in observed.items()} != SAMPLES_V1:
            raise ValueError('Archived measurements do not match the published samples')
        print('Verified 9 original PDF digests, total pages and numbered bibliography counts by language.')


if __name__ == '__main__':
    main()

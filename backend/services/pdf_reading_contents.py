"""Recover numbered chapter entries from PDF navigation or printed contents pages."""

from functools import lru_cache
import re
from unicodedata import normalize


LEADER = re.compile(r'(?:[.．·…‥]\s*){3,}\s*(?:\d+|[IVXLCDM]+)\s*$', re.I)
PRINTED_PAGE = re.compile(r'\s+\d+\s*$')
NUMBER = re.compile(r'^(?:第([一二三四五六七八九十零〇\d]+)章\s*|([1-9]\d?(?:\.\d+){0,3})[.、)]?\s+)(\S.*)$')


def heading_parts(title):
    text = LEADER.sub('', normalize('NFKC', title)).strip()
    m = NUMBER.fullmatch(text)
    if not m:
        return None
    zh, number, name = m.groups()
    name = name.strip()
    if (len(name) > 110 or not re.search(r'[a-zA-Z\u3400-\u9fff]', name)
            or name in {'月', '日', '年', '页', '行'}
            or re.search(r'[。；;！？!?]', name)
            or (name not in {'本章小结', '本章总结'} and re.match(r'^[:：]?\s*(?:本章|本文|主要介绍|首先介绍|为绪论)', name))):
        return None
    if number:
        path = tuple(map(int, number.split('.')))
    elif zh.isdecimal():
        path = (int(zh),)
    else:
        digits = '零一二三四五六七八九'
        left, ten, right = zh.replace('〇', '零').partition('十')
        if any(v and (len(v) != 1 or v not in digits) for v in (left, right)):
            return None
        path = (((digits.index(left) if left else 1) * 10 + (digits.index(right) if right else 0)) if ten else digits.index(left),)
    return (path, name) if path[0] else None


def page_lines(page):
    # A PDF can encode a single printed row as separate number, title, and page text objects.
    words = sorted(page.get_text('words'), key=lambda w: ((w[1] + w[3]) / 2, w[0]))
    rows = []
    for w in words:
        y = (w[1] + w[3]) / 2
        if not rows or y - rows[-1][0] > 3:
            rows.append((y, []))
        rows[-1][1].append((w[0], w[4]))
    return [' '.join(text for _, text in sorted(row)) for _, row in rows]


def usable(entries):
    paths = [heading_parts(title)[0] for title, _ in entries]
    chapters = {p[0] for p in paths if len(p) == 1}
    return 1 in chapters and len(chapters) >= 2 and all(p[0] in chapters for p in paths)


@lru_cache(maxsize=64)
def pdf_outline(path, digest):
    import fitz
    with fitz.open(path) as pdf:
        if pdf.needs_pass or not pdf.permissions & fitz.PDF_PERM_COPY:
            return (), 0
        bookmarks = tuple((s, page) for _, s, page in pdf.get_toc()
                          if 1 <= page <= len(pdf) and heading_parts(s))
        if usable(bookmarks) and any(len(heading_parts(s)[0]) > 1 for s, _ in bookmarks):
            return bookmarks, 0
        entries, started, last = [], False, 0
        for i in range(min(32, len(pdf))):
            lines = page_lines(pdf[i])
            marker = any(re.sub(r'\s', '', line).casefold() in {'目录', 'contents', 'tableofcontents'} for line in lines)
            if not started and not marker:
                continue
            batch = []
            for line in lines:
                line = normalize('NFKC', line).strip()
                clean = LEADER.sub('', line) if LEADER.search(line) else PRINTED_PAGE.sub('', line)
                if clean != line and heading_parts(clean.strip()):
                    batch.append((clean.strip(), None))
            if batch:
                entries.extend(batch)
                started, last = True, i + 1
            elif started:
                break
        if usable(entries):
            return tuple(entries), last
        return (bookmarks, 0) if usable(bookmarks) else ((), 0)

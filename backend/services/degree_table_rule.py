"""Check the position of a numbered Chinese caption relative to a body table."""
from collections import Counter
import re
import sqlite3

from docx.oxml.ns import qn
from services.degree_caption_sources import resolve_sources


RULE = 'degree.table.caption_above.v1'
SOURCES = (('school-requirements', 'edd422d21da4666af0590621e18dfc372750ed874619706e7c53129545573ed6',
            'K39dead51ada0', '表序及表名置于表的上方。'),)
CAPTION = re.compile(r'(表|Table)\s*(\d+(?:\s*[-－—.]\s*\d+)*)\s*(\D.{0,95})$', re.I)
REF = re.compile(r'^(?:所示|显示|表明|给出|可以看出|可知|中|列出|为|展示|中的)')
BARRIERS = './/w:br | .//w:lastRenderedPageBreak | .//w:sectPr | .//w:pageBreakBefore | .//w:tab | .//w:drawing | .//w:object | .//w:pict | .//w:framePr'


def _near(blocks, start, step):
    for distance in (1, 2, 3):
        index = start + step * distance
        if not 0 <= index < len(blocks):
            break
        p = blocks[index]
        if p.tag == qn('w:tbl'):
            return index, ''
        if p.tag != qn('w:p') or p.xpath(BARRIERS):
            break
        text = ''.join(p.xpath('./w:r/w:t/text()')).strip()
        if text:
            return index, text
        if p.xpath('.//w:fldChar | .//w:sdt | .//w:hyperlink | .//w:sym | .//w:t'):
            break
    return None


def _match(text):
    m = CAPTION.fullmatch(text)
    if not m:
        return None
    title = m[3].strip()
    if (not title or re.search(r'[。！？；\t]|[（(]续(?:表)?[）)]', title) or REF.match(title)):
        return None
    return m[1].lower(), re.sub(r'\s+|[-－—.]', lambda x: '' if x[0].isspace() else '-', m[2])


def _candidate(blocks, at, step):
    near = _near(blocks, at, step)
    if not near:
        return None
    index, text = near
    first = _match(text)
    if not first:
        return None
    following = _near(blocks, index, step)
    second = _match(following[1]) if following else None
    if first[0] == 'table':
        if not second or second != ('表', first[1]):
            return None
        return following
    if second and second != ('table', first[1]):
        return None
    return near


def evaluate(doc, table_items, para_map, knowledge=None):
    result = {'rule_id': RULE, 'sources': [], 'checks': {}}
    blocks = list(doc.element.body)
    abstract = next((i for i in para_map if re.fullmatch(r'摘\s*要',
                    ''.join(blocks[i].xpath('./w:r/w:t/text()')).strip())), -1)
    tables = [item for item in table_items if item['table_body_index'] > abstract]
    if not tables:
        result['checks']['school_table_na'] = {'rule_id': RULE, 'label': '表题位置', 'skipped': True,
                                              'messages': ['未找到适用的正文表格，不检查嵌套表格或页眉。']}
        return result
    try:
        result['sources'] = resolve_sources(SOURCES, knowledge)
    except (KeyError, ValueError, TypeError, OSError, sqlite3.Error):
        result['checks']['school_table_source'] = {'rule_id': RULE, 'label': '表题位置 · 依据待核对',
                                                 'messages': ['知识库缺少已核实版本，本次不判定表题位置。']}
        return result
    options = {}
    uncertain = set()
    seen = Counter()
    for item in tables:
        at = item['table_body_index']
        options[at] = [(step, hit) for step in (-1, 1) if (hit := _candidate(blocks, at, step))]
        resolved_sides = {step for step, _ in options[at]}
        for step in (-1, 1):
            near = _near(blocks, at, step)
            if near and (not near[1] or (step not in resolved_sides and
                         re.match(r'(?:续表|表\s*\d|Table\s*\d)', near[1], re.I))):
                uncertain.add(at)
        seen.update(index for _, (index, _) in options[at])
    for item in tables:
        at, number = item['table_body_index'], item['table_index'] + 1
        row = {'rule_id': RULE, 'label': f'表题位置 · 第{number}个表格', 'expected': '表序及表名置于表的上方。'}
        result['checks'][f'school_table_{number}'] = row
        hits = options[at]
        if (at in uncertain or len(hits) != 1 or seen[hits[0][1][0]] != 1 or blocks[at].xpath('./w:tblPr/w:tblpPr')
                or any(re.search(r'续表|[（(]续(?:表)?[）)]', n[1])
                       for step in (-1, 1) if (n := _near(blocks, at, step)))):
            row['messages'] = [f'第{number}个表格：无法唯一核实中文表题与表格的版面关系，请人工核对。']
            continue
        step, (index, text) = hits[0]
        position = '上方' if step == -1 else '下方'
        row.update(ok=step == -1, actual='表题在表格' + position, caption_paragraph_index=para_map[index],
                   messages=[f'第{number}个表格：“{text}”位于表格{position}。'])
        if step == 1:
            row['suggestion'] = '将表号和表名一起移到该表格上方。'
    return result

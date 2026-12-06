"""Degree DOCX only: a reviewed school clause, not a free-text rule interpreter."""
import re
import sqlite3

from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph
from services.degree_caption_sources import resolve_sources


RULE = 'degree.figure.caption_below.v1'
SOURCES = (
    ('school-requirements', 'edd422d21da4666af0590621e18dfc372750ed874619706e7c53129545573ed6',
     'K39dead51ada0', '图序及图名置于图的下方。'),
    ('school-template', '21145dbc7dbba72d2710d10ff5f39902e9b766285bd52f8a45a72af38168555c',
     'K7596a760eb56', '图要有图题，并置于图的编号之后，图的编号和图题应置于图下方的居中位置，图题与正文之间空一行。'),
)


def _sources(knowledge):
    return resolve_sources(SOURCES, knowledge)


def _picture(p):
    return bool(p.xpath('.//w:drawing | .//w:pict | .//w:object'))


def _boundary(p):
    return bool(p.xpath('.//w:br | .//w:lastRenderedPageBreak | .//w:sectPr | .//w:pageBreakBefore | .//w:tab'))


def _adjacent(p, direction):
    for _ in range(3):
        p = p.getnext() if direction == 1 else p.getprevious()
        if p is None or p.tag != qn('w:p') or _boundary(p):
            return None
        if _picture(p) or ''.join(p.xpath('.//w:t/text()')).strip():
            return p
        if p.xpath('.//w:fldChar | .//w:sym | .//w:hyperlink | .//w:sdt'):
            return None
    return None


def _caption(p, parent):
    if p is None or _picture(p):
        return ''
    text = Paragraph(p, parent).text.strip()
    if not re.fullmatch(r'图\s*\d+(?:\s*[-－—.]\s*\d+)*\s+[^。！？；\t\n]{1,80}', text):
        return ''
    if re.search(r'\d\s+(?:显示|所示|表明|展示了|可以看出|给出了|为本文)', text):
        return ''
    return text


def evaluate(pictures, knowledge=None):
    result = {'rule_id': RULE, 'sources': [], 'checks': {}}
    if not pictures:
        result['checks']['school_caption_not_applicable'] = {
            'label': '图题位置', 'rule_id': RULE, 'skipped': True,
            'messages': ['未找到适用的正文图片段落。本项不检查表内、页眉或文本框中的图片。']}
        return result
    try:
        result['sources'] = _sources(knowledge)
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error):
        result['checks']['school_caption_source'] = {
            'label': '图题位置 · 依据待核对', 'rule_id': RULE,
            'messages': ['知识库缺少本规则已核实的条款版本，本次不判定图题位置。']}
        return result

    for item in pictures:
        para, number = item['paragraph'], item['paragraph_index'] + 1
        p = para._p
        row = {'rule_id': RULE, 'label': f'图题位置 · 第{number}段', 'expected': '图序及图名在图的下方。'}
        result['checks'][f'school_caption_p{number}'] = row
        before, after = _adjacent(p, -1), _adjacent(p, 1)
        candidates = [(n, direction, _caption(n, para._parent)) for n, direction in ((before, -1), (after, 1))]
        candidates = [(n, d, t) for n, d, t in candidates if t]
        # Paragraph order is evidence for a single inline image, not for floating art or groups.
        single = (len(p.xpath('./w:r/w:drawing/wp:inline')) == 1
                  and len(p.xpath('.//pic:pic')) == 1 and len(p.xpath('.//w:drawing')) == 1
                  and not p.xpath('.//wp:anchor | .//w:pict | .//w:object') and not _boundary(p)
                  and not ''.join(p.xpath('.//w:t/text()')).strip())
        neighbors = [before, after]
        if len(candidates) == 1:
            caption, direction, text = candidates[0]
            neighbors.append(_adjacent(caption, direction))
        if not single or len(candidates) != 1 or any(n is not None and _picture(n) for n in neighbors):
            row['messages'] = [f'第{number}段：不能从文档结构唯一确定该图与中文图题的位置，请核对 Word 版面。']
            continue
        node = p
        index = number - 1
        while node is not caption:
            node = node.getnext() if direction == 1 else node.getprevious()
            index += direction
        row.update(ok=direction == 1, caption_paragraph_index=index,
                   actual='图题在图的下方' if direction == 1 else '图题在图的上方',
                   messages=[f'第{number}段图片：“{text}”位于图的' + ('下方。' if direction == 1 else '上方。')])
        if direction == -1:
            row['suggestion'] = '将图号和图名一起移至该图下方。'
    return result

"""School typography for a uniquely located Chinese figure/table caption."""
import re
import sqlite3

from docx.oxml.ns import qn
from services.degree_caption_sources import resolve_sources


RULE = 'degree.caption.typography.v1'
SOURCE = (('school-requirements', 'edd422d21da4666af0590621e18dfc372750ed874619706e7c53129545573ed6',
           'K39dead51ada0', '图名和表名用五号宋体加粗（居中）。'),)
FIELDS = {'font_name': ('中文字体', '宋体'), 'font_size': ('字号', '五号（10.5 pt）'),
          'bold': ('字重', '加粗'), 'alignment': ('对齐', '居中')}
CJK = re.compile(r'[\u3400-\u9fff\uf900-\ufaff]')


def _val(el, name='val'):
    return el.get(qn('w:' + name)) if el is not None else None


def _child(el, name):
    return el.find(qn('w:' + name)) if el is not None else None


class _Styles:
    def __init__(self, doc):
        styles = doc.styles.element
        self.styles = {s.styleId: s for s in styles.xpath('./w:style')}
        self.defaults = {s.get(qn('w:type')): s.styleId for s in self.styles.values()
                         if _val(s, 'default') in ('1', 'true', 'on')}
        self.rpr = next(iter(styles.xpath('./w:docDefaults/w:rPrDefault/w:rPr')), None)
        self.ppr = next(iter(styles.xpath('./w:docDefaults/w:pPrDefault/w:pPr')), None)

    def chain(self, style_id, kind):
        key = style_id or self.defaults.get(kind)
        seen, chain = set(), []
        while key:
            if key in seen or key not in self.styles or _val(self.styles[key], 'type') != kind:
                raise ValueError('unresolved style')
            style = self.styles[key]
            chain.append(style)
            seen.add(key)
            key = _val(_child(style, 'basedOn'))
        return chain[::-1]


def _on(el):
    value = _val(el)
    if value in (None, 'true', '1', 'on'):
        return True
    if value in ('false', '0', 'off'):
        return False
    return None


def _font(rpr):
    fonts = _child(rpr, 'rFonts')
    if _val(fonts, 'eastAsiaTheme') is not None:
        return '主题字体（待核对）', None
    font = _val(fonts, 'eastAsia')
    if font:
        return font, font.casefold() in ('宋体', 'simsun')


def _size(rpr):
    size = _val(_child(rpr, 'sz'))
    if size is not None:
        return (f'{int(size) / 2:g} pt', int(size) == 21) if size.isascii() and size.isdecimal() and len(size) < 6 else ('字号不可读', None)


def _bold(defaults, styles, direct):
    # Word style bold is a toggle; direct run formatting is an absolute override.
    el = _child(direct, 'b')
    if el is not None:
        value = _on(el)
    else:
        el = _child(defaults, 'b')
        value = _on(el) if el is not None else False
        for rpr in styles:
            el = _child(rpr, 'b')
            if el is not None:
                flag = _on(el)
                value = None if flag is None or value is None else value ^ flag
    return {True: '加粗', False: '未加粗', None: '字重不可读'}[value], value


def _numbered_caption(para, label):
    """Accept only a cached caption SEQ, optionally preceded by a chapter STYLEREF.

    A list of figures, a REF in prose, or a broken/nested field is not a caption.
    Never update fields or use cached numbering as evidence for physical placement.
    """
    p = para._p
    if not p.xpath('./w:r/w:fldChar') or p.xpath('./*[not(self::w:pPr or self::w:r or self::w:bookmarkStart or self::w:bookmarkEnd or self::w:proofErr)]'):
        return False
    state, instr, result, parts, fields = '', '', '', [], []
    for run in p.xpath('./w:r'):
        for el in run:
            if el.tag == qn('w:rPr'):
                continue
            if el.tag == qn('w:fldChar'):
                action = _val(el, 'fldCharType')
                if action == 'begin' and not state:
                    state, instr, result = 'code', '', ''
                elif action == 'separate' and state == 'code':
                    state = 'result'
                elif action == 'end' and state == 'result' and re.fullmatch(r'[0-9]+', result):
                    fields.append(' '.join(instr.split()))
                    parts.append('#')
                    state = ''
                else:
                    return False
            elif el.tag == qn('w:instrText') and state == 'code':
                instr += el.text or ''
            elif el.tag == qn('w:t') and state != 'code':
                text = (el.text or '').replace('\u200e', '').replace('\u200f', '')
                if state:
                    result += text
                else:
                    parts.append(text)
            elif el.tag == qn('w:noBreakHyphen') and not state:
                parts.append('-')
            else:
                return False
    if state or not fields or (len(fields) != 1 and
            (len(fields) != 2 or not re.fullmatch(r'STYLEREF [1-9](?: \\s)?', fields[0], re.I))):
        return False
    seq = rf'SEQ (?:{label}|"{label}")(?:(?: \\\* ARABIC)|(?: \\s [1-9]))*'
    return bool(re.fullmatch(seq, fields[-1], re.I) and re.fullmatch(
        rf'{label}\s*#(?:\s*[-－—.]\s*#)?\s*[^#。；！？]{{1,96}}', ''.join(parts).strip()))


def _measure(para, styles, numbered=False):
    values = {key: [] for key in FIELDS}
    if (not numbered and para._p.xpath('.//w:fldChar')) or para._p.xpath('.//w:ins | .//w:del | .//w:fldSimple | .//w:hyperlink | .//w:sdt | .//w:rPrChange | .//w:pPrChange | .//w:txbxContent | .//w:moveTo | .//w:moveFrom'):
        return values
    ppr = para._p.pPr
    ps = styles.chain(_val(_child(ppr, 'pStyle')), 'paragraph')
    for prop in [ppr, *[_child(s, 'pPr') for s in reversed(ps)], styles.ppr]:
        jc = _val(_child(prop, 'jc'))
        if jc:
            name = {'center': '居中', 'left': '左对齐', 'right': '右对齐', 'both': '两端对齐'}.get(jc, jc)
            values['alignment'].append((name, jc == 'center'))
            break
    for run in para.runs:
        if not run.text.replace('\u200e', '').replace('\u200f', '').strip():
            continue
        direct = run._r.rPr
        cs = styles.chain(_val(_child(direct, 'rStyle')), 'character')
        props = [_child(s, 'rPr') for s in ps + cs]
        for key, get in [('font_name', _font), ('font_size', _size)]:
            if key == 'font_name' and not CJK.search(run.text):
                continue
            value = next((v for p in [direct, *reversed(props), styles.rpr] if (v := get(p))), ('未能确定', None))
            values[key].append(value)
        values['bold'].append(_bold(styles.rpr, props, direct))
    return values


def evaluate(doc, position, prefix, skip_checks=(), knowledge=None):
    active = [key for key in FIELDS if key not in (skip_checks or ())]
    anchors = {c['caption_paragraph_index'] for c in position['checks'].values()
               if type(c.get('ok')) is bool and type(c.get('caption_paragraph_index')) is int}
    group = {'rule_id': RULE, 'sources': [], 'checks': {}}
    if not active or not position['sources']:
        return group, set()
    paragraphs = doc.paragraphs
    start = next((i + 1 for i, p in enumerate(paragraphs) if re.fullmatch(r'摘\s*要', p.text.strip())), 0)
    numbered = {i for i, p in enumerate(paragraphs) if i >= start and
                p.text.lstrip().startswith(prefix[0]) and _numbered_caption(p, prefix[0])}
    anchors.update(numbered)
    if not anchors:
        return group, set()
    try:
        group['sources'] = resolve_sources(SOURCE, knowledge)
    except (KeyError, ValueError, TypeError, OSError, sqlite3.Error):
        group['checks']['school_style_source'] = {'rule_id': RULE, 'label': prefix + '排版 · 依据待核对',
            'messages': ['未能核实知识库中的题注排版条款。本次不判定这四项学校要求。']}
        return group, set(anchors)
    styles = _Styles(doc)
    for idx in sorted(anchors):
        para = paragraphs[idx]
        try:
            values = _measure(para, styles, idx in numbered)
        except ValueError:
            values = {}
        for key in active:
            label, expected = FIELDS[key]
            observed = values.get(key) or [('未能确定', None)]
            actual = '、'.join(dict.fromkeys(v for v, _ in observed))
            row = {'rule_id': RULE, 'label': f'{prefix}{label} · 第{idx+1}段', 'expected': expected,
                   'caption_paragraph_index': idx, 'actual': actual,
                   'messages': [f'“{para.text.strip()}”：{label}要求为{expected}，检测到{actual}。']}
            if any(ok is False for _, ok in observed):
                row.update(ok=False, suggestion=f'将该题注的{label}统一设为{expected}。')
            elif all(ok is True for _, ok in observed):
                row['ok'] = True
            else:
                row['messages'].append('请在 Word 中核对该题注的实际排版。')
            group['checks'][f'school_style_{idx}_{key}'] = row
    return group, set(anchors)

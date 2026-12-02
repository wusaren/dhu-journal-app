"""Recover common Word heading labels from the main-story list counters."""

from dataclasses import dataclass
import re
from unicodedata import normalize

from docx.opc.constants import RELATIONSHIP_TYPE
from docx.oxml.ns import qn


PPR = qn('w:pPr')
NUM_PR = qn('w:numPr')
VAL = qn('w:val')
TOKENS = re.compile(r'%([1-9])')
ROOT_PATTERN = re.compile(r'(?:%1[.)、]?|第\s*%1\s*章|Chapter\s+%1[.:]?)', re.I)
CHINESE_DIGITS = '零一二三四五六七八九'
FALSE_VALUES = {'0', 'off', 'false'}


def _child(element, key):
    return element.find(qn('w:' + key)) if element is not None else None


def _value(element, key, default=None):
    child = _child(element, key)
    return child.get(VAL) if child is not None else default


def _uint(value):
    return int(value) if value and len(value) <= 9 and value.isascii() and value.isdecimal() else None


def _num_pr(element):
    props = element.find(PPR)
    return props.find(NUM_PR) if props is not None else None


@dataclass(frozen=True)
class Level:
    start: int
    style: str
    template: str
    fmt: str
    legal: bool


class WordHeadingNumbering:
    """None represents no numbering; an empty pair means a declared but unresolved list."""

    def __init__(self, document, *, has_inline_list_fields=False):
        try:
            root = document.part.part_related_by(RELATIONSHIP_TYPE.NUMBERING).element
        except KeyError:
            root = None
        self.nums = {row.get(qn('w:numId')): row for row in root.findall(qn('w:num'))} if root is not None else {}
        self.abstracts = {row.get(qn('w:abstractNumId')): row for row in root.findall(qn('w:abstractNum'))} if root is not None else {}
        self.definitions, self.counters, self.uncertain = {}, {}, set()
        self.has_inline_list_fields = has_inline_list_fields

    def _definition(self, list_id):
        instance = self.nums.get(list_id)
        abstract = self.abstracts.get(_value(instance, 'abstractNumId'))
        if abstract is None or any(_child(abstract, tag) is not None for tag in ('numStyleLink', 'styleLink')):
            return None
        if any(key.endswith('}restartNumberingAfterBreak') and value.lower() not in FALSE_VALUES
               for key, value in abstract.attrib.items()):
            return None
        overrides = {}
        for row in instance.findall(qn('w:lvlOverride')):
            level = _uint(row.get(qn('w:ilvl')))
            start = _uint(_value(row, 'startOverride'))
            if level is None or start is None or level > 8 or level in overrides or _child(row, 'lvl') is not None:
                return None
            overrides[level] = start
        levels = {}
        styles = set()
        for row in abstract.findall(qn('w:lvl')):
            level = _uint(row.get(qn('w:ilvl')))
            # WPS/Word custom restarts are left unresolved. Do not invent a counter.
            if level is None or level > 8 or level in levels or _child(row, 'lvlRestart') is not None:
                return None
            start = overrides.get(level, _uint(_value(row, 'start')))
            if start is None:
                return None
            style = _value(row, 'pStyle', '')
            if style:
                if style in styles:
                    return None
                styles.add(style)
            legal, template = _child(row, 'isLgl'), _child(row, 'lvlText')
            text = template.get(VAL, '') if template is not None and template.get(qn('w:null'), '0').lower() in FALSE_VALUES else ''
            levels[level] = Level(start, style, text,
                                  _value(row, 'numFmt', 'decimal'),
                                  legal is not None and legal.get(VAL, '1').lower() not in FALSE_VALUES)
        return levels if levels and overrides.keys() <= levels.keys() else None

    def observe(self, paragraph, chain):
        direct = _num_pr(paragraph)
        list_id = _value(direct, 'numId')
        if list_id is None:
            for _, _, spec in chain:
                if spec is not None:
                    list_id = _value(_num_pr(spec), 'numId')
                    if list_id is not None:
                        break
        if list_id is None or list_id == '0':
            return None
        if self.has_inline_list_fields:
            # An inline LISTNUM can advance a list between two paragraphs.
            return '', ''
        if list_id not in self.definitions:
            self.definitions[list_id] = self._definition(list_id)
        levels = self.definitions[list_id]
        if not levels or list_id in self.uncertain:
            return '', ''

        raw_level = _value(direct, 'ilvl')
        if raw_level is not None:
            level = _uint(raw_level)
        elif _value(direct, 'numId') is not None:
            level = 0
        else:
            # Inherited style numPr uses the level with a matching pStyle, not a style ilvl.
            associated = {spec.style: index for index, spec in levels.items() if spec.style}
            matches = [associated[ident] for ident, _, _ in chain if ident in associated]
            level = matches[0] if matches else 0 if levels.keys() == {0} else None
        if level not in levels:
            self.uncertain.add(list_id)
            return '', ''

        state = self.counters.setdefault(list_id, [None] * 9)
        state[level] = levels[level].start if state[level] is None else state[level] + 1
        state[level + 1:] = [None] * (8 - level)
        if any(value is None or value > 9999 for value in state[:level + 1]):
            return '', ''

        spec = levels[level]
        template = normalize('NFKC', spec.template or '').strip()
        if (level == 0 and not ROOT_PATTERN.fullmatch(template)
                or level > 0 and template.removesuffix('.') != '.'.join(f'%{i + 1}' for i in range(level + 1))):
            return '', ''
        labels = []
        for index, count in enumerate(state[:level + 1]):
            fmt = 'decimal' if spec.legal else levels[index].fmt
            if fmt in ('decimal', 'decimalZero'):
                labels.append(str(count).zfill(2) if fmt == 'decimalZero' else str(count))
            elif level == 0 and fmt in ('ideographDigital', 'chineseCounting') and 0 <= count <= 9 and template.startswith('第'):
                labels.append(CHINESE_DIGITS[count])
            else:
                return '', ''
        prefix = TOKENS.sub(lambda match: labels[int(match[1]) - 1], template)
        return '.'.join(str(n) for n in state[:level + 1]), prefix

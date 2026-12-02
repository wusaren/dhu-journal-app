"""Contiguous windows copied from the original section text."""

import re

from services.outline_evidence_rules import is_prose_window


EXCERPT_LIMIT = 960
EVIDENCE_LIMIT = 160
WORKFLOW_EVIDENCE_LIMIT = 280
_SENTENCES = re.compile(r'\S.*?(?:[。！？；!?;]+|\.(?=\s|$)|\Z)', re.S)
_BREAKS = re.compile(r'[，、,:：\n]|\s+(?=\w)')


def _windows(text, ranges, limit):
    for left, right in ranges:
        previous = []
        for line in _SENTENCES.finditer(text, left, right):
            start, end = line.span()
            for earlier in previous:
                if end - earlier <= limit:
                    yield earlier, end
            previous = (previous + [start])[-(2 if limit > EVIDENCE_LIMIT else 1):]
            while end - start > limit:
                cut = start + limit
                for boundary in _BREAKS.finditer(text, cut - 65, cut):
                    cut = boundary.end()
                yield start, cut
                start = cut
            if end - start >= 12:
                yield start, end


def prose_windows(excerpt, ranges, limit):
    spans = dict.fromkeys(_windows(excerpt, ranges, EVIDENCE_LIMIT))
    if limit != EVIDENCE_LIMIT:
        spans.update(dict.fromkeys(_windows(excerpt, ranges, limit)))
    return [(start, end, quote) for start, end in spans
            if 12 <= len(quote := excerpt[start:end].strip()) <= limit and is_prose_window(quote)]

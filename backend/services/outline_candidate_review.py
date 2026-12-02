"""Bounded recall and literal anchor checks for local semantic evidence review."""

import re

from services.outline_evidence_rules import (
    _GAP_NEXT, _GAP_UNVERIFIED, _METRIC_NEGATED, _topic_terms,
    metric_calculation_requested, requested_metric_terms, text_has_any_term,
)


REVIEW_GOALS = {
    'identify_gap': ('research_gap', '可借鉴这段原文说明既有做法的适用边界或具体困难。'),
    'define_metrics': ('metric_meaning', '可借鉴这段原文解释该指标衡量什么；不作为计算依据。'),
}
_GAP_QUERY = re.compile(r'为什么|为何|不足|局限|难以|制约|限制|瓶颈|代价|约束|困境|影响|\b(?:why|limitation|bottleneck|constraint)\b', re.I)
_METRIC_DESCRIPTION = re.compile(r'衡量|反映|表示|度量|描述|定义|表征|量化|代表|刻画|指的是|用于|等于|\b(?:measures?|means?|represents?|reflects?|quantifies?)\b', re.I)
_END = re.compile(r'[。！？.!?；;]$')
_CLAUSE = re.compile(r'[^，,。！？；;!?：:]+')
_RELATION = re.compile(r'受限于|受制于|受到|无法|不能|只能|导致|制约|\b(?:cannot|limits?|prevents?)\b', re.I)
_VAGUE = re.compile(r'(?:一定|某些|一些|相关)(?:的)?(?:不足|局限|问题)|(?:后续|未来|另文|其他小节).{0,14}(?:展开|讨论|说明)|\b(?:some limitations|future work)\b', re.I)
_GAP_IMPACT = re.compile(r'受到.{2,55}(?:限制|制约)|受限于|受制于|无法|不能|难以|只能|迫使|导致|代价|开销|耗时|'
                         r'\b(?:cannot|limits?|restricts?|prevents?|fails?|too costly)\b', re.I)
_METRIC_CONTENT = re.compile(r'(?:与|和|相对于|相对|比上)[^，。]{2,46}(?:偏差|差异|偏离|误差|比例|比值|差值|程度)|'
                             r'\b(?:between|relative to|divided by|the ratio of)\b.{5,85}', re.I)


def review_fragments(subject, action, quote):
    fragments = {}

    def add(text):
        text = text.strip()
        if 3 <= len(text) <= 100:
            fragments.setdefault(text, None)

    aliases = requested_metric_terms(subject) if action == 'define_metrics' else ()
    for clause in _CLAUSE.findall(quote):
        if len(fragments) >= 6:
            break
        if aliases:
            match = next((hit for term in sorted(aliases, key=len, reverse=True)
                          if (hit := re.search(re.escape(term), clause, re.I))), None)
            if match:
                add(match.group())
                add(clause[match.end():])
                add(clause[:match.start()])
            else:
                add(clause)
        else:
            add(clause)
            if relation := _RELATION.search(clause):
                add(clause[:relation.start()])
                add(clause[relation.start():])
    parts = list(fragments)[:8]
    return {str(i): text for i, text in enumerate(parts, 1)}


def review_fit(subject, action, quote):
    if not _END.search(quote):
        return 0
    if action == 'identify_gap':
        if not _GAP_QUERY.search(subject) or _GAP_NEXT.match(quote) or _GAP_UNVERIFIED.search(quote):
            return 0
    elif action == 'define_metrics':
        aliases = requested_metric_terms(subject)
        if (not aliases or metric_calculation_requested(subject) or not text_has_any_term(quote, aliases)
                or not _METRIC_DESCRIPTION.search(quote) or _METRIC_NEGATED.search(quote)):
            return 0
    else:
        return 0
    fragments = review_fragments(subject, action, quote)
    if not any(review_anchors_match(subject, action, quote, [a, b]) for a in fragments.values() for b in fragments.values()):
        return 0
    overlap = _topic_terms(subject) & _topic_terms(quote)
    score = sum(min(3, len(term) - 1) for term in overlap)
    return (1 + score if score >= 5 else 0) if action == 'identify_gap' else 1 + score


def review_anchors_match(subject, action, quote, anchors):
    if not isinstance(anchors, list) or len(anchors) != 2:
        return False
    if any(not isinstance(anchor, str) or not 3 <= len(anchor.strip()) <= 100 for anchor in anchors):
        return False
    if action == 'define_metrics' and not text_has_any_term(anchors[0], requested_metric_terms(subject)):
        return False
    source, first, second = (''.join(value.split()) for value in (quote, *anchors))
    if len(first) < 3 or len(second) < 5 or first in second or second in first:
        return False
    return any(second in source[match.end():] or second in source[:match.start()]
               for match in re.finditer(re.escape(first), source))


def review_supports_action(action, impact):
    text = re.sub(r'(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])', '', ' '.join(impact.split()))
    if action == 'identify_gap':
        return bool(not _VAGUE.search(text) and not _GAP_UNVERIFIED.search(text) and _GAP_IMPACT.search(text))
    if action == 'define_metrics':
        return bool(not _METRIC_NEGATED.search(text) and _METRIC_CONTENT.search(text))
    return False

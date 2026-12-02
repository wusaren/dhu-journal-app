"""Rank navigable sections of one verified paper against a local writing query."""

from collections import Counter
from math import log1p
import re

from services.outline_candidate_review import review_fit, review_fragments, review_supports_action
from services.outline_evidence_rules import (
    _topic_terms, matches_writing_action, metric_calculation_requested, metric_evidence_requested, metric_evidence_strength,
    mismatched_validation_scope, prose_ranges, requested_metric_terms, research_gap_strength, text_has_any_term,
)
from services.outline_evidence_windows import EVIDENCE_LIMIT, EXCERPT_LIMIT, WORKFLOW_EVIDENCE_LIMIT, prose_windows
from services.writing_evidence import tidy


LIMIT = 3
_BOILERPLATE = re.compile(r'怎么写|如何写|怎样写|能否|为什么|应该|写作建议|写法参考|这篇论文|研究问题|论文写法|'
                          r'\b(?:please|explain|discuss|write|research|thesis|paper|about|what|why|how|this|that|using|with)\b', re.I)
_FOCUSES = tuple((kind, re.compile(pattern, re.I)) for kind, pattern in (
    ('background', r'研究缺口|不足|局限|约束|限制|代价|瓶颈|为何|为什么|\b(?:limitation|bottleneck|constraint|why)\b'),
    ('implementation', r'数据流|接口设计|系统(?:架构|设计|流程|实现|部署)|功能实现|\b(?:workflow|system architecture|implementation|deployment)\b'),
    ('evaluation', r'验证(?:方案|过程|结果)|对照|消融|泛化(?:试验|测试|验证)|(?:实验|测试)(?:设置|设计|结果|方案)|\b(?:evaluation|baselines?|validation|ablation)\b'),
    ('method', r'研究方法|模型训练|训练流程|算法步骤|数据预处理|\b(?:methodology|algorithm steps?|training procedure)\b'),
))


def _query_terms(text):
    return _topic_terms(_BOILERPLATE.sub(' ', tidy(text)))


def _focus(query):
    if metric_evidence_requested(query):
        return 'evaluation', 'metric'
    kind = next((kind for kind, pattern in _FOCUSES if pattern.search(query)), None)
    return kind, 'gap' if kind == 'background' else kind


def _basis(query, goal, quote, related):
    if goal == 'metric':
        if strength := metric_evidence_strength(query, quote):
            return 'metric_calculation' if strength == 2 else 'metric_definition'
        if (review_fit(query, 'define_metrics', quote) and any(review_supports_action('define_metrics', part)
                for part in review_fragments(query, 'define_metrics', quote).values())):
            return 'metric_review'
        return None
    if not related:
        return None
    if goal == 'gap':
        if research_gap_strength(query, quote):
            return 'gap_evidence'
        if (review_fit(query, 'identify_gap', quote) and any(review_supports_action('identify_gap', part)
                for part in review_fragments(query, 'identify_gap', quote).values())):
            return 'gap_review'
        return None
    if goal == 'implementation' and matches_writing_action('follow_workflow', quote):
        return 'workflow'
    return 'topic'


def recommend_sections(sections, chunks, requested, query):
    kind_filter, goal = _focus(query)
    wanted = _query_terms(query)
    aliases = requested_metric_terms(query)
    docs, frequency = [], Counter()
    by_id = {row['citation_id']: row['text'] for row in chunks}
    for section in sections:
        kind, key = section['kind'], section['citation_id']
        if kind_filter and kind != kind_filter:
            continue
        if not kind_filter and (requested, kind) in (('algorithm', 'implementation'), ('application', 'method')):
            continue
        heading, _, body = by_id.get(key, '').partition('\n')
        body = body.strip()[:EXCERPT_LIMIT]
        if heading != section['title'] or sum(char.isalnum() for char in body) < 24:
            continue
        cap = WORKFLOW_EVIDENCE_LIMIT if goal == 'implementation' else EVIDENCE_LIMIT
        windows = []
        for start, end, quote in prose_windows(body, list(prose_ranges(body)), cap):
            if kind == 'evaluation' and mismatched_validation_scope(query, requested, body, quote):
                continue
            terms = wanted & _query_terms(quote)
            windows.append((start, end, quote, terms))
        if windows:
            frequency.update(set().union(*(terms for _, _, _, terms in windows)))
            docs.append((section, body, windows))

    weights = {term: min(3, len(term) - 1) * log1p(len(docs) / count) for term, count in frequency.items()}
    bonus = {'metric_calculation': 2, 'metric_definition': 2, 'gap_evidence': 2, 'workflow': 2}
    ranked = []
    for priority, (section, body, windows) in enumerate(docs):
        title_weight = sum(weights.get(term, 0) for term in _query_terms(section['title']) & wanted)
        scored = []
        for start, end, quote, terms in windows:
            # A heading alone or one short common token is not a topic match.
            related = any(len(term) >= 4 for term in terms) or len(terms) >= 3
            if goal == 'gap' and not related and terms:
                nearby = wanted & _query_terms(body[max(0, start - 160):end + 160])
                related = len(nearby) >= 3 and any(frequency[term] <= max(2, len(docs) // 3) for term in terms)
            if goal == 'metric' and aliases and not text_has_any_term(quote, aliases):
                continue
            if goal == 'metric' and not aliases and not related:
                continue
            if not (basis := _basis(query, goal, quote, related)):
                continue
            score = sum(weights[term] for term in terms) + min(4, title_weight / 3) + bonus.get(basis, 0)
            scored.append((score, -start, basis))
        if scored:
            score, _, basis = max(scored)
            ranked.append((-score, priority, section['kind'], {'citation_id': section['citation_id'], 'basis': basis}))
    ordered = sorted(ranked)
    if kind_filter:
        # A focused request takes the best section, rather than filling the panel with weaker same-kind matches.
        limit = 1 if goal in ('gap', 'metric') else LIMIT
        return [row for _, _, _, row in ordered[:limit]]
    unique, seen = [], set()
    for _, _, kind, row in ordered:
        if kind not in seen:
            unique.append(row)
            seen.add(kind)
    return unique[:LIMIT]

"""Select original-backed references locally, without requiring a manual condition form."""

import re
import sqlite3

from flask import current_app

from agent.writing_advice_contract import BODY_SOURCE_SCOPE
from services.paper_reference_index import PaperReferenceIndex
from services.writing_body_evidence import body_relevance_scores, rank_body_excerpts
from services.writing_evidence import propose_conditions
from services.writing_evidence_review import EvidencePreviewChanged, find_evidence, reviewed_reference
from services.writing_resource_matches import paper_topic_clues
from services.writing_work_sections import completed_roles


GENERIC_TOPIC = re.compile(r'帮我|请|我想|给我|写作|撰写|写|一篇|计算机科学与技术|计算机|硕士|学位|毕业|论文|研究|选题|方向|主题|建议|人工智能|课题|什么|怎么|选择|寻找|还没想好|尚未确定|未确定|未定|待定|其他')
BILINGUAL_TOPICS = {
    '检索增强生成': ('retrieval-augmented generation', 'retrieval augmented generation'),
    '知识图谱': ('knowledge graph',),
    '信息检索': ('information retrieval',),
    '代码生成': ('code generation',),
    '知识蒸馏': ('knowledge distillation',),
    '模型量化': ('model quantization',),
    '图像分割': ('image segmentation',),
    '视觉语言模型': ('vision-language model', 'vision language model'),
    '时序预测': ('time series forecasting',),
    '时间序列预测': ('time series forecasting',),
    '异常检测': ('anomaly detection',),
}


def has_writing_topic(fields):
    for value in (fields['title'], fields['direction']):
        chinese, english = paper_topic_clues(GENERIC_TOPIC.sub(' ', value))
        if chinese or english:
            return True
    return False


def _topic_terms(text):
    if text in BILINGUAL_TOPICS:
        return [text, *BILINGUAL_TOPICS[text]]
    chinese, english = paper_topic_clues(text)
    ordered = sorted(chinese | english, key=lambda term: (-len(term), text.find(term), term))
    keep = [text] if 2 <= len(text) <= 24 and ordered else []
    for term in ordered:
        # Prefer distant anchors to many overlapping variants of the same word.
        if len(keep) >= 5:
            break
        if term not in keep and not any(term[:3] in other for other in keep if other != text):
            keep.append(term)
    return keep


def automatic_conditions(fields):
    if not has_writing_topic(fields):
        return []
    rows, _ = propose_conditions({**fields, 'requirements': ''})
    conditions = []
    for row in rows:
        if row['mode'] == 'excluded' or not has_writing_topic({'title': row['text'], 'direction': ''}):
            continue
        terms = _topic_terms(row['text'])
        if terms:
            conditions.append({**row, 'terms': terms})
    if conditions and not any(row['mode'] == 'required' for row in conditions):
        conditions[0] = {**conditions[0], 'mode': 'required', 'kind': 'object'}
    constraints, _ = propose_conditions(dict(fields, title='', direction=''))
    hard_constraints = [row for row in constraints if row['mode'] in ('required', 'excluded')]
    if any(not row['terms'] for row in hard_constraints):
        return []
    return [*hard_constraints, *conditions[:max(0, 8 - len(hard_constraints))]] if len(hard_constraints) < 8 else []


def select_automatic_references(owner, scope, fields):
    conditions = automatic_conditions(fields)
    if not conditions:
        return 'no_match', []
    title_terms = tuple(dict.fromkeys(term for row in conditions if row['source'] != 'requirements'
                                     and row['text'] in BILINGUAL_TOPICS for term in row['terms']))
    roles = completed_roles(fields.get('completed_work'))
    try:
        result = find_evidence(owner, scope, fields, conditions, title_terms=title_terms, candidate_limit=10,
                               work_roles=roles)
    except (EvidencePreviewChanged, OSError, sqlite3.Error, ValueError):
        current_app.logger.warning('Local automatic reference lookup unavailable')
        return 'unavailable', []
    explicit = {row['text'] for row in conditions if row['source'] == 'requirements'}
    topic_rows = [row for row in conditions if row['source'] != 'requirements' and row['mode'] == 'required']
    anchors = {row['text'] for row in topic_rows if row['kind'] == 'object'} or {row['text'] for row in topic_rows}
    topic_terms = {row['text']: row['terms'] for row in conditions if row['source'] != 'requirements'}
    choices = []
    for row in result['candidates']:
        supported = [check for check in row['checks'] if check['status'] == 'supported']
        if (not row.get('advice_token') or not any(check['condition'] in anchors for check in supported)
                or any(check['mode'] == 'required' and check['condition'] in explicit and check not in supported for check in row['checks'])):
            continue
        if roles and _shared_topic_only(supported, topic_terms):
            continue
        if not roles or row.get('work_sections'):
            choices.append(row)
    if not choices:
        return 'no_match', []
    if roles:
        # Preserve direct topic evidence first and the original retrieval order for ties.
        choices.sort(key=lambda row: (row['status'] != 'direct', -len(row['work_sections'])))
    return choices[0]['status'], [row['advice_token'] for row in choices[:3]]


def _shared_topic_only(supported, topic_terms):
    # One broad alias repeated for two compound conditions is not two independent topic signals.
    hits = [(r['condition'], r['matched_term'].casefold()) for r in supported
            if r['condition'] in topic_terms and r.get('matched_term')
            and (len(r['matched_term']) >= 4 or r['matched_term'].isascii())]
    if len(hits) < 2 or len({term for _, term in hits}) != 1:
        return False
    term = hits[0][1]
    return all(text not in BILINGUAL_TOPICS and term != text.casefold() and any(
        len(other) >= 3 and term not in other.casefold() and other.casefold() not in term
        for other in topic_terms[text]) for text, _ in hits)


def automatic_reference_snapshot(owner, scope, fields, state, tokens):
    return {'status': state, 'papers': [reviewed_reference(owner, scope, fields, token) for token in tokens]}


def paper_evidence_for_generation(owner, papers, fields):
    if not papers:
        return []
    index = PaperReferenceIndex()
    states = index.states(index.curated_papers())
    papers = [row for row in papers if states.get(row['resource_id'], {}).get('reference_pdf')
              and states[row['resource_id']]['reference_pdf'].get('model_excerpts') is not False]
    if not papers:
        return []
    references = {row['resource_id']: row['sha256'] for row in papers}
    query = '。'.join(fields.get(name, '')[:limit] for name, limit in (
        ('requirements', 200), ('completed_work', 320), ('title', 160), ('direction', 100)))
    try:
        scores = body_relevance_scores(index.database, references, query)
    except (ImportError, OSError, RuntimeError, ValueError):
        current_app.logger.debug('Local body vectors unavailable; using grounded lexical ranking')
        scores = {}
    groups = []
    for paper in papers:
        detail = index.get(owner, paper['resource_id'], expected=paper['sha256'])
        excerpts = []
        for key, excerpt in rank_body_excerpts(paper, detail['chunks'], fields, scores):
            row = index.excerpt(owner, key)
            if row['resource_id'] != paper['resource_id'] or row['sha256'] != paper['sha256'] or excerpt not in row['excerpt']:
                raise EvidencePreviewChanged('参考论文片段已变化。')
            excerpts.append({**row, 'scope': BODY_SOURCE_SCOPE + row['scope'], 'excerpt': excerpt,
                             'excerpt_truncated': excerpt != row['excerpt'].strip()})
        if excerpts:
            groups.append(excerpts)
    # Give each selected paper one excerpt before adding a second section from either paper.
    return [group[offset] for offset in range(3) for group in groups if len(group) > offset][:3]

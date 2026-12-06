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
from services.reference_structure import chapter_profile, rank_chapter_cards
from agent.writing_work_language import research_parts, research_roles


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


def _specific(value):
    value = re.sub(r'题目|暂(?:时)?未(?:确定|拟定)|暂定|未拟定|尚未拟定', ' ', value)
    return any(paper_topic_clues(GENERIC_TOPIC.sub(' ', value).strip()))


# Progress and generic operations alone do not identify the subject of a paper.
_ACTIVITY = re.compile(r'已(?:经)?|正在|计划|拟开展|拟研究|打算|下一步|后续|暂时|目前|准备|完成|进行|开展|研究|'
                       r'采集|收集|整理|数据|资料|样本|实验|对比|分析|测试|训练|模型|系统|平台|开发|实现|设计|'
                       r'比较|评估|验证|写作|论文|目录|章节|方法|工作|课题|撰写|相关|所需|部分|一些|一个|的|了')
_LEADING = re.compile(r'^(?:(?:本研究|本文|本人|我们|我|计划|准备|打算|已经|已完成|正在|拟|主要|重点|开展|研究|聚焦于|聚焦)\s*)+')


def _research_topics(fields):
    candidates = []
    for state, part in research_parts(fields.get('completed_work')):
        if state == 'outside' or re.search(r'不采用|不考虑|不使用|不研究|不涉及', part):
            continue
        # Preserve the original phrase for retrieval; remove generic activity only for the specificity check.
        if not any(_specific(word) for word in _ACTIVITY.sub(' ', part).split()):
            continue
        topic = _LEADING.sub('', part).strip(' ：:')
        if topic and topic not in candidates:
            candidates.append(topic[:160])
        if len(candidates) == 3:
            break
    return candidates


def has_writing_topic(fields):
    return any(_specific(fields[key]) for key in ('title', 'direction')) or bool(_research_topics(fields))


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
    named = {key: fields[key] if _specific(fields[key]) else '' for key in ('title', 'direction')}
    if any(named.values()):
        rows, _ = propose_conditions({**named, 'requirements': ''})
    else:
        topics = _research_topics(fields)
        if not topics:
            return []
        rows, _ = propose_conditions({'title': topics[0], 'direction': '。'.join(topics[1:]), 'requirements': ''})
        rows = [{**row, 'source': 'completed_work'} for row in rows]
    conditions = []
    for row in rows:
        if row['mode'] == 'excluded' or not _specific(row['text']):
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
    roles = research_roles(fields.get('completed_work'))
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
        if (not row.get('advice_token') or not any(check['condition'] in anchors and _specific_object_hit(check)
                                                  for check in supported)
                or any(check['mode'] == 'required' and check['condition'] in explicit and check not in supported for check in row['checks'])):
            continue
        if roles and _shared_topic_only(supported, topic_terms):
            continue
        if not roles or row.get('work_sections'):
            choices.append(row)
    if not choices:
        return 'no_match', []
    scores = {}
    if len(choices)>1 and all(row.get('resource_id') and row.get('sha256') for row in choices):
        from services.reference_structure import structure_fit
        scores = structure_fit(PaperReferenceIndex(), choices, fields)
    # A structure match may break a tie, but cannot qualify an unrelated paper.
    choices.sort(key=lambda row: (row['status'] != 'direct', -len(row.get('work_sections',[])),
                                  -scores.get(row.get('resource_id'),0)))
    return choices[0]['status'], [row['advice_token'] for row in choices[:3]]


_BROAD_OBJECT = re.compile(r'(?:(?:智能|实时|远程|在线|自动化)?(?:监控|监测|检测|管理|预警|识别|分析|信息|诊断|服务|展示|预测)'
                           r'(?:系统|平台|工具|模块)|系统(?:设计|开发|实现)|设计与实现)')


def _specific_object_hit(check):
    term = check.get('matched_term') or ''
    # A generic tail of a specific object ("监控系统" inside "温室大棚监控系统") is not its subject.
    return not (_BROAD_OBJECT.fullmatch(term) and term != check['condition'])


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
    scores = None
    groups = []
    for paper in papers:
        excerpts = []
        with index.connect() as db:
            cards = chapter_profile(db,paper['resource_id'],paper['sha256'])
        for card in rank_chapter_cards(cards, fields):
            row = index.excerpt(owner,card['citation_id'])
            if (row['resource_id'] != paper['resource_id'] or row['sha256'] != paper['sha256']
                    or card['quote'] not in row['excerpt']):
                raise EvidencePreviewChanged('逐章分析的原文已变化。')
            label = f"第{card['number']}章 {card['title']} · PDF 第{card['page']}页"
            excerpts.append({**row, 'section':label, 'scope': BODY_SOURCE_SCOPE + '核读职能：' + card['role'] + '；' + row['scope'],
                             'excerpt':card['quote'],
                             'excerpt_truncated':card['quote'] != row['excerpt']})
        if len(excerpts)<3:
            if scores is None:
                try:
                    scores = body_relevance_scores(index.database, references, query)
                except (ImportError, OSError, RuntimeError, ValueError):
                    current_app.logger.debug('Local body vectors unavailable; using grounded lexical ranking')
                    scores = {}
            detail = index.get(owner, paper['resource_id'], expected=paper['sha256'])
            for key, excerpt in rank_body_excerpts(paper, detail['chunks'], fields, scores):
                if any(s['citation_id']==key for s in excerpts):
                    continue
                row = index.excerpt(owner, key)
                if row['resource_id'] != paper['resource_id'] or row['sha256'] != paper['sha256'] or excerpt not in row['excerpt']:
                    raise EvidencePreviewChanged('参考论文片段已变化。')
                excerpts.append({**row, 'scope': BODY_SOURCE_SCOPE + row['scope'], 'excerpt': excerpt,
                                 'excerpt_truncated': excerpt != row['excerpt'].strip()})
                if len(excerpts)>=3:
                    break
        if excerpts:
            groups.append(excerpts)
    # Give each selected paper one excerpt before adding a second section from either paper.
    return [group[offset] for offset in range(3) for group in groups if len(group) > offset][:3]

"""Suggest attested local terms; never treat similarity as equivalent evidence."""

import re

from flask import current_app
from services.knowledge_terms import TermKnowledge, search_key
from services.local_paper_embeddings import QUERY_PREFIX, encode_local, encode_reference_texts, load_local_semantics, score_documents
from services.writing_evidence import ACTION_CUE, compact, compile_alias, is_individual_label_goal, passages, supported_alias, tidy
from services.writing_resource_matches import tokens


KEYWORD_LINE = re.compile(r'^\s*(?:关\s*键\s*词|key\s*words)\s*[:：]\s*(.+)$', re.I)
NUMBERED_HEADING = re.compile(r'^(?:第[一二三四五六七八九十0-9]+章|\d+(?:\.\d+)+)\s*')
HAN = re.compile(r'[\u3400-\u9fff]{2,}')
PHRASE = re.compile(r'[\w\u3400-\u9fff][\w\u3400-\u9fff /\-]{1,21}$')
VALIDATION = re.compile(r'实验|验证|测试|环境|平台|评估|评测|误差|准确率|基准|数据集|实机|evaluation|benchmark|test', re.I)
PROTECTED = re.compile(r'\d+(?:\.\d+)?(?:%|[a-zA-Z]+)?|(?<![A-Za-z])[A-Z]{2,}[A-Z0-9-]*')
MIN_TERM_SCORE = .38
TERM_SCORE_MARGIN = .10
MIN_VOCABULARY_SOURCE = .40
MIN_CONDITION_SOURCE = .35
SOURCE_SCORE_MARGIN = .07
SECONDARY_TERM_MARGIN = .05
GENERIC = {'摘要', '目录', '总结', '引言', '绪论', '参考文献', '研究现状', '研究背景', '本章小结', '本文', '本研究',
           '方法', '实验', '系统', '模型', '分析', '验证', '测试', '技术', '问题', '论文', '结果', '实现', '研究',
           '情况', '应用', '设计', '进行', '使用', '任务', '性能', '过程', '表明', '得到', '比较', '提高', '结果与分析',
           '结果分析', '实验结果', '实验设计', '实验设置', '实验验证', '实验结果与分析', '实验验证与分析', '实验设计与实施',
           '机器', '引入', '提出', '指标', '领域', '工作', '水平', '目标', '展望', '对比', '评估', '优化', '模块',
           '机械', '机制', '智能', '人工', '操作', '区域', '距离', '局限', '基准', '实例', '形状', '动作', '技能', '对象', '物体',
           '结论与展望', '国内外研究现状', '研究内容', '技术路线', 'abstract', 'keywords', 'introduction', 'conclusions'}
NON_TERM = re.compile(r'^(?:本文|本研究|提出了|对于|因此|可以|从而|分别|为相关|进一步|展现出|传统基于|主要介绍|本节介绍)|'
                      r'进行了|主要包括|未来工作|界面展示$|结果定性$|(?:介绍|概述|综述)$|[的了及和与或出]$')
PAGE_SUFFIX = re.compile(r'[\u3400-\u9fff]\s+[0-9]+$')
ABSTRACT_SECTION = re.compile(r'^(?:摘\s*要|abstract)\s* · ', re.I)
ACTION_FOCUS = re.compile(ACTION_CUE)
INDIVIDUAL_LABEL_QUERY = '对每个对象分别标注和识别个体'


def _abstract_chunks(detail):
    return [chunk['text'] for chunk in detail['chunks'] if ABSTRACT_SECTION.match(chunk.get('section', ''))][:3]


def _heading_phrases(value):
    heading = NUMBERED_HEADING.sub('', tidy(value)).strip(' ：:')
    for phrase in [heading, *re.split(r'与|及|以及|基于|结合|面向|对于|的', heading)]:
        yield phrase
        yield re.sub(r'(?:任务分析|效果分析|原理分析|结果分析|与分析|方法研究|任务研究|分析|研究|实现)$', '', phrase)


def term_seeds(title, detail, vocabulary, kind, existing=(), identifiers=()):
    sources = {}
    validation = kind == 'validation'
    protected = {part.casefold() for part in PROTECTED.findall(' '.join([*existing, *identifiers]))}
    identifier_patterns = [re.compile(r'(?<![a-z0-9])' + re.escape(part) + r'(?![a-z0-9])') for part in protected]

    def add(value, priority):
        value = tidy(value).strip(' “”：:。；;，,、-')
        key = search_key(value)
        if (key not in GENERIC and PHRASE.fullmatch(value) and not value.isdecimal()
                and not NON_TERM.search(value) and not PAGE_SUFFIX.search(value)
                and (not validation or VALIDATION.search(value))
                and all(pattern.search(key) for pattern in identifier_patterns)):
            current = sources.get(key)
            if current is None or priority > current[0]:
                sources[key] = (priority, value)

    for chunk in detail['chunks']:
        for line in chunk['text'].splitlines():
            match = KEYWORD_LINE.match(line)
            if match:
                for value in re.split(r'[；;、,，]', match.group(1)):
                    add(value, 4)
    headings = [title, *(row['title'] for row in detail.get('headings', []))]
    for heading in headings:
        for phrase in _heading_phrases(heading):
            add(phrase, 2)
    for value, title_term in vocabulary.items():
        if title_term or len(value) >= 3:
            add(value, 3 if title_term else 1)
    for accepted in existing:
        sources.pop(search_key(accepted), None)
    return [value for _, value in sorted(sources.values(), key=lambda item: (-item[0], len(item[1]), item[1]))[:150]]


def lookup_vocabulary(title, headings, store, abstracts=()):
    def ngrams(text):
        for run in HAN.findall(tidy(text)):
            for start in range(len(run)):
                for length in range(2, min(10, len(run) - start) + 1):
                    yield search_key(run[start:start + length])

    title_keys = set(ngrams(title))
    first = title_keys | {key for text in abstracts for key in ngrams(text)}
    ordered = sorted(first) + sorted(set(key for heading in headings for key in ngrams(heading)) - first)
    ordered = ordered[:7000]
    if not store.database.is_file():
        return {}
    result = {}
    with store.connect() as db:
        for at in range(0, len(ordered), 350):
            batch = ordered[at:at + 350]
            binds = ','.join('?' for _ in batch)
            for row in db.execute(f'''SELECT term, search_key FROM terms WHERE search_key COLLATE NOCASE IN ({binds}) AND df>=2
                AND NOT EXISTS (SELECT 1 FROM stopwords WHERE stopwords.term=terms.term)''', batch):
                result[row['term']] = row['search_key'] in title_keys
    return result


def _has_own_boundary(text, value):
    if not HAN.fullmatch(value):
        return True
    left, right = set(), set()
    for match in re.finditer(re.escape(value), text):
        a, b = match.span()
        left.add(text[a - 1] if a and HAN.match(text[a - 1:a + 1]) else '')
        right.add(text[b] if b < len(text) and HAN.match(text[b - 1:b + 1]) else '')
        if ('' in left or len(left) >= 2) and ('' in right or len(right) >= 2):
            return True
    return len(value) >= 5 and bool(left)


def term_sources(detail, candidates, query=''):
    units = [unit for unit in passages(detail['chunks']) if unit.primary]
    body = '。'.join(unit.text for unit in units)
    normalized = [(unit, compact(unit.text)) for unit in units]
    query_tokens = set(tokens(query))
    for value in candidates:
        if not _has_own_boundary(body, value):
            continue
        alias = [(value, *compile_alias(value))]
        pattern = compact(value)
        found = []
        for unit, literal in normalized:
            if pattern not in literal or not supported_alias(unit.text, alias):
                continue
            at = unit.text.find(value.casefold())
            context = unit.text[max(0, at - 80):max(0, at) + len(value) + 80] if at >= 0 else unit.text[:160]
            found.append((len(query_tokens & set(tokens(context))), unit, context))
        if found:
            _, unit, context = max(found, key=lambda row: row[0])
            yield value, unit.citation_id, context


def action_focuses(text):
    action = ACTION_FOCUS.search(text)
    if not action:
        return []
    return list(dict.fromkeys(part for part in (action.group(), text[action.start():][:36]) if part != text))


def individual_label_query(text):
    return INDIVIDUAL_LABEL_QUERY if is_individual_label_goal(text) else None


def rank_vocabulary_sources(combined, topic, condition):
    # Topic similarity alone must not admit a paper for an unrelated condition.
    scored = [(key, .50 * combined[key] + .30 * topic[key] + .20 * score)
              for key, score in condition.items() if score >= MIN_CONDITION_SOURCE]
    if not scored:
        return []
    minimum = max(MIN_VOCABULARY_SOURCE, max(score for _, score in scored) - SOURCE_SCORE_MARGIN)
    return [key for key, score in sorted(scored, key=lambda row: (-row[1], row[0])) if score >= minimum][:2]


def pick_ranked_terms(items, scores, primary_source):
    if not items:
        return []
    ranking = [float(score) + (.08 if compact(item['term']) in compact(item['title']) else 0)
               for item, score in zip(items, scores)]
    lower_bound = max(ranking) - TERM_SCORE_MARGIN
    admitted = [i for i, score in enumerate(scores) if float(score) >= MIN_TERM_SCORE and ranking[i] >= lower_bound]
    best_primary = max((ranking[i] for i in admitted if items[i]['resource_id'] == primary_source), default=None)
    chosen = []
    for i in sorted(admitted, key=lambda i: (-ranking[i], items[i]['term'])):
        term = items[i]['term']
        if (best_primary is not None and items[i]['resource_id'] != primary_source
                and ranking[i] < best_primary - SECONDARY_TERM_MARGIN):
            continue
        if any(term in item['term'] or item['term'] in term for item in chosen):
            continue
        chosen.append(items[i])
        if len(chosen) == 3:
            break
    return chosen


def suggest_terms(index, owner, title, condition):
    documents, vectors, model_dir, stamp = load_local_semantics(index)
    text = condition['text']
    raw = tidy(text)
    topic = tidy(title) or raw
    context = '。'.join(dict.fromkeys((topic, raw)))
    focuses = action_focuses(raw) if condition['kind'] in ('object', 'method') else []
    label_query = individual_label_query(raw) if not focuses and condition['kind'] != 'validation' else None
    label_probe = QUERY_PREFIX + label_query if label_query else None
    queries = [QUERY_PREFIX + context, QUERY_PREFIX + topic, QUERY_PREFIX + raw, raw, topic, *focuses]
    distinct = list(dict.fromkeys(queries + ([label_probe] if label_probe else [])))
    vectors_by_query = dict(zip(distinct, encode_local(model_dir, stamp, distinct)))
    contextual, main_topic, focused_condition, query, topic_query, *action_queries = [vectors_by_query[key] for key in queries]
    contextual_scores = score_documents(documents, contextual @ vectors.T)
    title_scores = score_documents(documents, main_topic @ vectors.T)
    condition_scores = score_documents(documents, focused_condition @ vectors.T)
    shortlist = rank_vocabulary_sources(contextual_scores, title_scores, condition_scores)
    term_db = TermKnowledge(current_app.config.get('KNOWLEDGE_TERM_DIR'))
    found = {}
    snippets = {}
    compound_request = len(compact(raw)) >= 12 and not focuses
    for key in shortlist:
        detail = index.get(owner, key)
        resource = documents[key]
        if detail['sha256'] != resource['sha256']:
            continue
        vocab = lookup_vocabulary(resource['title'], [item['title'] for item in detail.get('headings', [])], term_db,
                                  _abstract_chunks(detail))
        locations = {row['citation_id']: row['section'] for row in detail['chunks']}
        seeds = term_seeds(resource['title'], detail, vocab, condition['kind'], condition['terms'], PROTECTED.findall(raw))
        if compound_request:
            seeds = [term for term in seeds if len(compact(term)) >= 3]
        for term, citation, snippet in term_sources(detail, seeds, text):
            term_key = search_key(term)
            if term_key not in found:
                found[term_key] = {'term': term, 'resource_id': key, 'title': resource['title'], 'citation_id': citation,
                                   'section': locations[citation], 'sha256': resource['sha256']}
                snippets[term_key] = snippet
    if not found:
        return []
    items = list(found.values())
    embeddings = encode_reference_texts(model_dir, stamp, [row['term'] for row in items] +
                                       [row['term'] + '。' + snippets[search_key(row['term'])] for row in items])
    names = embeddings[:len(items)]
    evidence = embeddings[len(items):]
    scores = .60 * (names @ query) + .25 * (evidence @ query) + .15 * (names @ topic_query)
    if action_queries:
        focus = names @ action_queries[0]
        if len(action_queries) > 1:
            focus = .5 * (focus + names @ action_queries[1])
        scores = .55 * scores + .45 * focus
    elif label_probe:
        # Re-rank attested terms inside the original topic shortlist; the probe is not a suggested term.
        vector = vectors_by_query[label_probe]
        scores = .30 * scores + .70 * (.60 * (names @ vector) + .40 * (evidence @ vector))
    return pick_ranked_terms(items, scores, shortlist[0])

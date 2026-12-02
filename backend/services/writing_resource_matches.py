"""Explainable local keyword retrieval, not model advice or thesis-fulltext analysis."""

from math import ceil
import re
import unicodedata

from services.knowledge_catalog import KnowledgeCatalog
from services.writing_requirements import validate_fields
from agent.knowledge_search import search_terms


INPUTS = {'title': '研究主题', 'discipline': '所属专业', 'direction': '研究方向', 'requirements': '写作需求'}
STOP = {'论文', '研究', '写作', '希望', '帮我', '我的', '需要', '相关', '参考', '要求', '如何', '怎么', '进行', '一个',
        '以及', '可以', '内容', '专业', '方法', '技术', '基于', '模型', '分析', '系统', '设计', '应用', '算法',
        'the', 'and', 'for', 'with', 'research', 'paper', 'study', 'based', 'model', 'analysis', 'system', 'design'}
TOPIC_INPUTS = {'title', 'direction'}
TOPIC_SOURCES = {'title', 'description'}
HAN_RUN = re.compile(r'[\u3400-\u9fff]+')
ASCII_WORD = re.compile(r'[a-z0-9]+')
PAPER_CONNECTORS = set('的地得了和与及或并在将把')
PAPER_ENGLISH_FILLER = {'in', 'of', 'to', 'on', 'at', 'an', 'as', 'by', 'it', 'is', 'be', 'or',
                        'into', 'from', 'using', 'used', 'that', 'this', 'over', 'which', 'through', 'results'}


def tokens(value):
    return [term for term in search_terms(value) if term not in STOP and not term.isdecimal()]


def normal(value):
    return unicodedata.normalize('NFKC', value or '').strip().lower()


def paper_topic_clues(value):
    value = normal(value)
    chinese = set()
    for run in HAN_RUN.findall(value):
        for start in range(len(run) - 3):
            phrase = run[start:start + 4]
            if not PAPER_CONNECTORS.intersection(phrase) and len(tokens(phrase)) >= 2:
                chinese.add(phrase)
    if HAN_RUN.fullmatch(value) and 2 <= len(value) <= 8:
        terms = tokens(value)
        if len(terms) >= 2 or (terms and not PAPER_CONNECTORS.intersection(value)):
            chinese.add(value)
    words = ASCII_WORD.findall(value)
    def useful(word):
        return len(word) >= 2 and not word.isdecimal() and word not in STOP and word not in PAPER_ENGLISH_FILLER

    english = {' '.join((a, b)) for a, b in zip(words, words[1:]) if useful(a) and useful(b)}
    if len(words) == 1 and useful(words[0]):
        english.add(words[0])
    return chinese, english


def supports_paper_topic(text, clues):
    chinese, english = clues
    value = normal(text)
    if any(phrase in value for phrase in chinese):
        return True
    if english:
        words = ' ' + ' '.join(ASCII_WORD.findall(value)) + ' '
        return any(' ' + phrase + ' ' in words for phrase in english)
    return False


def validate_match_request(body):
    if not isinstance(body, dict) or set(body) - {'fields', 'pages', 'page_size'}:
        raise ValueError('资料匹配请求格式不正确。')
    raw_fields = body.get('fields')
    if not isinstance(raw_fields, dict) or set(raw_fields) - {'title', 'discipline', 'direction', 'stage', 'requirements', 'outcome_type', 'completed_work'}:
        raise ValueError('写作需求字段不正确。')
    fields = validate_fields(raw_fields)
    pages = body.get('pages', {})
    size = body.get('page_size', 4)
    if not isinstance(pages, dict) or set(pages) - {'papers', 'standards'} or type(size) is not int or not 1 <= size <= 20:
        raise ValueError('资料匹配分页参数不正确。')
    result = {}
    for group in ('papers', 'standards'):
        page = pages.get(group, 1)
        if type(page) is not int or not 1 <= page <= 10000:
            raise ValueError('资料匹配页码不正确。')
        result[group] = page
    return fields, result, size


def _source_fields(resource):
    paper = resource.get('paper') or {}
    return [('title', '题名', resource.get('title', ''), 4),
            ('discipline', '资料专业', paper.get('discipline', ''), 6),
            ('description', '目录说明', resource.get('description', ''), 2),
            ('source', '来源', resource.get('source', ''), 1),
            ('scope', '资料范围', resource.get('scope', ''), 2)]


def _metadata_match(resource, query_fields):
    reasons, score = [], 0
    is_paper = resource['kind'] == 'excellent_paper'
    topic_clues = {name: paper_topic_clues(value) for name, (value, _) in query_fields.items()
                   if is_paper and name in TOPIC_INPUTS}
    for field, label, text, weight in _source_fields(resource):
        if not text:
            continue
        source_tokens = set(tokens(text))
        for input_name, (value, query_tokens) in query_fields.items():
            if is_paper and (field in {'source', 'scope'}
                    or field == 'discipline' and input_name != 'discipline'):
                continue
            matched = sorted(query_tokens & source_tokens)
            exact = len(normal(value)) >= 2 and normal(value) in normal(text) and bool(query_tokens)
            minimum = min(3, max(1, ceil(len(query_tokens) * .35)))
            if not matched or not exact and len(matched) < minimum:
                continue
            if field in TOPIC_SOURCES and input_name in topic_clues and not supports_paper_topic(text, topic_clues[input_name]):
                continue
            score += weight * (2 if exact else 1) * min(len(matched), 8)
            reasons.append({'input_field': input_name, 'input_label': INPUTS[input_name], 'source_field': field,
                'source_label': label, 'text': text[:240], 'text_truncated': len(text) > 240,
                'matched_terms': matched[:12], 'exact_phrase': exact})
    return score, reasons


def _clause_query(query_fields):
    # Bound the existing FTS API query while giving every filled field a share.
    queues = [tokens(value) for value, _ in query_fields.values()]
    selected, seen, size = [], set(), 0
    for index in range(max((len(queue) for queue in queues), default=0)):
        for queue in queues:
            if index >= len(queue) or queue[index] in seen:
                continue
            term = queue[index]
            if size + len(term) + 1 > 190:
                continue
            selected.append(term); seen.add(term); size += len(term) + 1
    total = set().union(*(values for _, values in query_fields.values()))
    return ' '.join(selected), len(seen) < len(total)


def _clause_queries(query_fields):
    # Query fields independently so unrelated topic words cannot dilute a short rule question.
    queries, seen, limited = [], set(), False
    for name in ('requirements', 'title', 'direction'):
        if name not in query_fields:
            continue
        query, clipped = _clause_query({name: query_fields[name]})
        limited |= clipped
        if query and query not in seen:
            queries.append((name, query))
            seen.add(query)
    return queries, limited


def match_writing_resources(owner, fields, pages, page_size, query_vector=None):
    query_fields = {name: (fields[name], set(tokens(fields[name]))) for name in INPUTS if fields[name].strip()}
    meaningful = any(terms for _, terms in query_fields.values())
    has_topic = any(terms for name, (_, terms) in query_fields.items() if name in TOPIC_INPUTS)
    paper_mode = 'topic' if has_topic else 'discipline' if tokens(fields['discipline']) else 'requirements' if meaningful else 'none'
    result = {'method': 'local_metadata_keywords_and_existing_fts', 'model_used': False, 'embedding_used': False,
        'detector_linked': False, 'requirements_saved': False, 'clause_query_limited': False,
        'paper_match_mode': paper_mode, 'groups': {}, 'status': 'no_match' if meaningful else 'needs_details'}
    catalog = KnowledgeCatalog()
    candidates = catalog.writing_resources(owner)
    result['available_sources'] = len(candidates)
    matches = {}
    if meaningful:
        for resource in candidates:
            score, reasons = _metadata_match(resource, query_fields)
            is_paper = resource['kind'] == 'excellent_paper'
            topic_reasons = [reason for reason in reasons if reason['input_field'] in TOPIC_INPUTS
                             and reason['source_field'] in TOPIC_SOURCES]
            # A shared discipline is a scope hint, not evidence for a specified research topic.
            if is_paper and has_topic and not topic_reasons:
                continue
            if score:
                basis = 'topic' if is_paper and has_topic else 'requirements' if is_paper and any(
                    reason['input_field'] == 'requirements' for reason in reasons) else 'discipline' if is_paper else 'metadata'
                focus = sum(len(reason['matched_terms']) * (2 if reason['exact_phrase'] else 1) for reason in topic_reasons) if is_paper and has_topic else 0
                matches[resource['id']] = {'resource': resource, 'reasons': reasons, 'excerpts': [],
                    'match_basis': basis, '_focus': focus, '_score': score}
        queries, limited = _clause_queries(query_fields)
        result['clause_query_limited'] = limited
        visible = {resource['id']: resource for resource in candidates if resource.get('index_status') == 'local_fulltext'}
        for input_name, query in queries if visible else []:
            response = catalog.knowledge.search(query, 8)
            for excerpt in (response.get('data') or {}).get('matches', []):
                resource = visible.get(excerpt['resource_id'])
                if not resource or resource['sha256'] != excerpt['sha256'] or resource['kind'] == 'excellent_paper':
                    continue
                item = matches.setdefault(resource['id'], {'resource': resource, 'reasons': [], 'excerpts': [],
                    'match_basis': 'clause', '_focus': 0, '_score': 0})
                item['match_basis'] = 'clause'
                source_terms = set(tokens(excerpt['section'] + ' ' + excerpt['excerpt']))
                labels = [INPUTS[name] for name, (_, terms) in query_fields.items() if name != 'discipline' and (
                    name == input_name or len(source_terms & terms) >= min(3, max(1, ceil(len(terms) * .35))))]
                existing = next((row for row in item['excerpts'] if row['citation_id'] == excerpt['citation_id']), None)
                if existing:
                    existing['input_labels'] = list(dict.fromkeys([*existing['input_labels'], *labels]))
                elif len(item['excerpts']) < 2:
                    item['excerpts'].append({**excerpt, 'input_labels': labels})
                    item['_score'] += 12
    if has_topic:
        from services.paper_reference_index import PaperReferenceIndex
        for paper in PaperReferenceIndex().search(owner, fields, query_vector):
            resource = paper['resource']
            prior = matches.get(resource['id'])
            matches[resource['id']] = {'resource': resource, 'reasons': (prior or {}).get('reasons', []) + [{
                'input_field': 'title', 'input_label': '研究主题', 'source_field': 'fulltext', 'source_label': '已解析正文',
                'text': '正文检索命中；成果形式：' + {'unspecified': '待明确', 'compatible': '相符或可兼容', 'different': '不同，可参考相关部分'}[paper['outcome_match']], 'text_truncated': False,
                'matched_terms': [], 'exact_phrase': False}],
                'excerpts': [{**row, 'input_labels': ['研究主题']} for row in paper['excerpts']],
                'match_basis': 'fulltext', 'outcome_match': paper['outcome_match'],
                'semantic_score': paper['semantic_score'] if query_vector else None,
                '_focus': paper['topic_overlap'] + (max(0, paper['semantic_score']) * 8 if query_vector else 0) + paper['outcome_preference'],
                '_score': 20 + max(0, paper['semantic_score']) * 10}
    result['embedding_used'] = query_vector is not None
    for group in ('papers', 'standards'):
        values = [item for item in matches.values() if (item['resource']['kind'] == 'excellent_paper') == (group == 'papers')]
        values.sort(key=lambda item: (-item['_focus'], -item['_score'], normal(item['resource']['title']), item['resource']['id']))
        page = min(pages[group], max(1, ceil(len(values) / page_size)))
        result['groups'][group] = {'items': [{key: value for key, value in item.items() if not key.startswith('_')} for item in values[(page - 1) * page_size:page * page_size]],
            'total': len(values), 'page': page, 'page_size': page_size}
    if matches:
        result['status'] = 'matched'
    return result

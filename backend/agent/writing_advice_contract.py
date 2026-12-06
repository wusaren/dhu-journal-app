"""Bounded writing guidance and citation bindings shared by Flask and Core."""

import json
import re
from unicodedata import normalize

from agent.knowledge_search import knowledge_answer_issue
from agent.writing_research import outcome_type


FIELD_LIMITS = {'title': 200, 'discipline': 100, 'direction': 150, 'requirements': 3000}
SOURCE_LIMITS = {'citation_id': 13, 'resource_id': 80, 'sha256': 64, 'title': 200, 'source': 300,
                 'version': 80, 'scope': 300, 'section': 200, 'excerpt': 1600, 'content_kind': 40, 'version_status': 20}
BODY_SOURCE_SCOPE = '论文正文片段；'
WRITING_MODEL_SECONDS = 75
WRITING_REPAIR_SECONDS = 50
WRITING_CORE_SECONDS = 150
WRITING_MODEL_ERROR_STATUSES = {
    'model_timeout': 504,
    'model_connection': 503,
    'model_not_configured': 503,
    'model_auth': 503,
    'model_rate_limited': 429,
    'model_rejected': 503,
}
MAX_OUTLINE_CHAPTERS = 8
_CLOSURE_ZH = re.compile(
    r'(?:全文|论文|工作|研究|主要|总体)?(?:总结|结论|结语)'
    r'(?:(?:与|及|和|、)(?:展望|前景|讨论|局限(?:性)?|未来(?:工作|研究(?:方向)?)|'
    r'(?:研究|工作|后续)展望|(?:研究|工作)局限(?:性)?|后续(?:工作|研究(?:方向)?)))*'
)
_CLOSURE_EN = re.compile(
    r'(?:general |overall |study )?(?:conclusions?|summary|concluding remarks)'
    r'(?: (?:and|&) (?:future work|future research|discussion|limitations))*', re.I
)
_BACK_MATTER = re.compile(r'^(?:参考文献|致谢|附录(?:\s*[A-Z0-9])?|references|bibliography|acknowledg(?:e)?ments?|appendix(?:\s+[A-Z0-9])?)$', re.I)


def is_body_source(row):
    return row['content_kind'] == 'paper_reference' and row['scope'].startswith(BODY_SOURCE_SCOPE)


class AdviceSchemaMismatch(ValueError):
    pass


class EvidenceBasisError(ValueError):
    pass


class OutlineClosureError(ValueError):
    pass


def _closing_title(title):
    title = normalize('NFKC', title).strip()
    return bool(_CLOSURE_ZH.fullmatch(re.sub(r'\s+', '', title)) or _CLOSURE_EN.fullmatch(' '.join(title.split())))


def _closure_scaffold(*, legacy=False):
    return {
        'title': '总结与展望',
        'points': ['围绕研究问题回顾已经完成的工作，只归纳有正文依据的结果。',
                   '区分本研究的已有局限和未来工作，不把尚未验证的设想写成结论。'],
        'citation_ids': [], 'evidence_ids': [],
        'children': [
            {'title': '研究工作总结', 'children': [{'title': '已完成的主要工作'}, {'title': '已有依据的研究结论'}]},
            {'title': '局限与后续方向', 'children': [{'title': '研究局限'}, {'title': '后续研究方向'}]},
        ] if legacy else [
            {'title': '研究工作总结', 'children': []},
            {'title': '局限与后续方向', 'children': []},
        ],
    }


def complete_generated_outline(advice):
    """Complete an already validated three-level body outline, without inventing results."""
    if advice.get('schema_version') != 3:
        return advice, None
    chapters = advice['outline']
    if any(_BACK_MATTER.fullmatch(normalize('NFKC', row['title']).strip()) for row in chapters):
        raise OutlineClosureError('Back matter is not a chapter of the thesis body')
    positions = [i for i, row in enumerate(chapters) if _closing_title(row['title'])]
    if len(positions) == 1:
        i = positions[0]
        if i == len(chapters) - 1:
            return advice, None
        return {**advice, 'outline': chapters[:i] + chapters[i + 1:] + [chapters[i]]}, 'closing_moved'
    if positions or len(chapters) >= MAX_OUTLINE_CHAPTERS:
        raise OutlineClosureError('The closing chapter cannot be completed without rewriting the outline')
    return {**advice, 'outline': [*chapters, _closure_scaffold()]}, 'closing_added'


def valid_outline_completion(value, advice):
    return (advice.get('schema_version') == 3 and
            (value == 'closing_added' and advice['outline'][-1] in (_closure_scaffold(), _closure_scaffold(legacy=True))
             or value == 'closing_moved' and _closing_title(advice['outline'][-1]['title'])))


def _text(value, limit, empty=False):
    if not isinstance(value, str) or len(value) > limit or (not empty and not value.strip()):
        raise ValueError('Invalid writing guidance text')
    return value.strip()


def validate_advice_input(payload):
    if not isinstance(payload, dict) or set(payload) - {'outline_depth', 'reference_structures'} not in (
            {'fields', 'sources'}, {'fields', 'sources', 'confirmed_conditions'}, {'fields', 'sources', 'require_paper_evidence'}):
        raise ValueError('Invalid writing guidance input')
    if 'outline_depth' in payload and (type(payload['outline_depth']) is not int or payload['outline_depth'] != 3):
        raise ValueError('Invalid outline depth')
    if 'reference_structures' in payload:
        structures = payload['reference_structures']
        if payload.get('outline_depth') != 3 or not isinstance(structures,list) or len(structures)>3:
            raise ValueError('Invalid reference structures')
        for row in structures:
            if (not isinstance(row,dict) or set(row) != {'title','headings','notes','truncated'} or
                    type(row['truncated']) is not bool):
                raise ValueError('Invalid paper structure')
            _text(row['title'],200)
            for key,limit,width in [('headings',100,85), ('notes',100,230)]:
                if not isinstance(row[key],list) or len(row[key]) > limit:
                    raise ValueError('Invalid structure list')
                for line in row[key]:
                    _text(line,width)
    fields, sources = payload['fields'], payload['sources']
    if not isinstance(fields, dict) or not set(FIELD_LIMITS) <= set(fields) <= set(FIELD_LIMITS) | {'outcome_type', 'completed_work'}:
        raise ValueError('Invalid writing fields')
    if 'outcome_type' in fields:
        outcome_type(fields['outcome_type'])
    for key, limit in FIELD_LIMITS.items():
        _text(fields[key], limit, empty=True)
    if 'completed_work' in fields:
        _text(fields['completed_work'], 3000, empty=True)
    if not any(fields.get(key, '').strip() for key in ('title', 'direction', 'completed_work')):
        raise ValueError('A research topic is required')
    if not isinstance(sources, list) or len(sources) > 4:
        raise ValueError('Invalid source count')
    identifiers = set()
    for row in sources:
        if not isinstance(row, dict) or set(row) != set(SOURCE_LIMITS) | {'excerpt_truncated'}:
            raise ValueError('Invalid writing source')
        for key, limit in SOURCE_LIMITS.items():
            _text(row[key], limit, empty=key in {'version'})
        if (not re.fullmatch(r'K[0-9a-f]{12}', row['citation_id']) or row['citation_id'] in identifiers
                or not re.fullmatch(r'[0-9a-f]{64}', row['sha256']) or type(row['excerpt_truncated']) is not bool):
            raise ValueError('Invalid source identity')
        identifiers.add(row['citation_id'])
    if sum(len(row['excerpt']) for row in sources) > 6000:
        raise ValueError('Source text budget exceeded')
    if 'require_paper_evidence' in payload and (payload['require_paper_evidence'] is not True
            or not any(row['content_kind'] == 'paper_reference' for row in sources)):
        raise ValueError('Paper-grounded guidance requires actual paper excerpts')
    if 'confirmed_conditions' in payload:
        conditions = payload['confirmed_conditions']
        if sources or not isinstance(conditions, list) or not 1 <= len(conditions) <= 8:
            raise ValueError('Invalid reviewed guidance input')
        for row in conditions:
            if not isinstance(row, dict) or set(row) != {'text', 'mode'} or row['mode'] not in ('required', 'preferred', 'excluded'):
                raise ValueError('Invalid confirmed condition')
            _text(row['text'], 200)
    return payload


def parse_advice(value, payload):
    validate_advice_input(payload)
    if isinstance(value, str):
        if len(value) > 18000:
            raise ValueError('Writing guidance response too long')
        value = json.loads(value)
    base_keys = {'summary', 'outline', 'suggestions', 'questions'}
    version = value.get('schema_version') if isinstance(value, dict) else None
    if version == 3 and 'summary' not in value:
        value = dict(value, summary='')
    separated = type(version) is int and version in (2, 3)
    if (not isinstance(value, dict) or set(value) != base_keys | ({'schema_version', 'evidence'} if separated else set())
            or payload.get('outline_depth') == 3 and version != 3):
        raise ValueError('Invalid writing guidance response')
    allowed = {row['citation_id'] for row in payload['sources']}
    all_text = []

    def text(raw, limit):
        result = _text(raw, limit)
        # Citations are explicit fields, never unvalidated inline links or identifiers.
        if re.search(r'K[0-9a-f]{12}|https?://', result):
            raise ValueError('Unstructured citation in guidance')
        all_text.append(result)
        return result

    def citations(raw):
        if not isinstance(raw, list) or len(raw) > 3 or any(not isinstance(key, str) or key not in allowed for key in raw):
            raise ValueError('Unknown writing guidance citation')
        if len(set(raw)) != len(raw):
            raise ValueError('Duplicate writing guidance citation')
        return list(raw)

    evidence, evidence_ids = [], set()
    if separated:
        if not isinstance(value['evidence'], list) or len(value['evidence']) > 8:
            raise ValueError('Invalid evidence count')
        sources = {row['citation_id']: row for row in payload['sources']}
        seen_quotes = set()
        for row in value['evidence']:
            if not isinstance(row, dict) or set(row) != {'id', 'citation_id', 'quote'}:
                raise ValueError('Invalid evidence item')
            key, source_id = row['id'], row['citation_id']
            if (not isinstance(key, str) or not re.fullmatch(r'E[1-8]', key) or key in evidence_ids
                    or not isinstance(source_id, str) or source_id not in sources):
                raise ValueError('Invalid evidence identity')
            quote = _text(row['quote'], 320)
            excerpt = sources[source_id]['excerpt']
            if len(quote) < min(8, len(excerpt.strip())) or quote not in excerpt:
                raise ValueError('Evidence quote is not verbatim in its source excerpt')
            if (source_id, quote) in seen_quotes:
                raise ValueError('Duplicate evidence quote')
            evidence.append({'id': key, 'citation_id': source_id, 'quote': quote})
            evidence_ids.add(key); seen_quotes.add((source_id, quote))

    def basis(raw):
        if (not isinstance(raw, list) or len(raw) > 3 or any(not isinstance(key, str) or key not in evidence_ids for key in raw)
                or len(set(raw)) != len(raw)):
            raise EvidenceBasisError('Unknown or duplicate evidence basis')
        return list(raw)

    def links(row):
        direct = citations(row['citation_ids'])
        if separated:
            if direct:
                raise ValueError('Model proposals cannot carry direct source citations')
            return {'citation_ids': [], 'evidence_ids': basis(row['evidence_ids'])}
        return {'citation_ids': direct}

    outline, suggestions, questions = value['outline'], value['suggestions'], value['questions']
    if (not isinstance(outline, list) or not 3 <= len(outline) <= MAX_OUTLINE_CHAPTERS or not isinstance(suggestions, list)
            or len(suggestions) > 5 or not isinstance(questions, list) or len(questions) > 3):
        raise ValueError('Invalid writing guidance sections')
    result = {'summary': '' if version == 3 and value['summary'] == '' else text(value['summary'], 500),
              'outline': [], 'suggestions': [], 'questions': []}
    if separated:
        result.update(schema_version=version, evidence=evidence)

    def children(rows, level, closing):
        minimum = 0 if closing and level == 3 else 1
        if not isinstance(rows, list) or not minimum <= len(rows) <= (4 if level == 2 else 3):
            raise AdviceSchemaMismatch('Every chapter and section must have nested headings')
        keys = {'title', 'children'} if level == 2 else {'title'}
        result = []
        for row in rows:
            if not isinstance(row, dict) or set(row) != keys:
                raise AdviceSchemaMismatch('Invalid nested heading')
            title = heading(row['title'])
            item = {'title': title}
            if level == 2:
                item['children'] = children(row['children'], 3, closing)
            result.append(item)
        if len({item['title'] for item in result}) != len(result):
            raise AdviceSchemaMismatch('Duplicate sibling headings')
        return result

    def heading(value):
        value = text(value, 80)
        if '\n' in value or re.match(r'^(?:#+\s*|第\s*[一二三四五六七八九十\d]+\s*[章节]|\d+(?:\.\d+)+(?:\s|[.、]|$)|\d+[.、\s])', value):
            raise AdviceSchemaMismatch('Use unnumbered, single-line headings')
        return value

    extra = {'children'} if version == 3 else set()
    for row in outline:
        if (not isinstance(row, dict) or set(row) != {'title', 'points', 'citation_ids'} | ({'evidence_ids'} if separated else set()) | extra
                or not isinstance(row['points'], list) or not 1 <= len(row['points']) <= 4):
            raise ValueError('Invalid outline item')
        item = {'title': heading(row['title']) if extra else text(row['title'], 80),
                'points': [text(point, 240) for point in row['points']], **links(row)}
        if extra:
            item['children'] = children(row['children'], 2, _closing_title(item['title']))
        result['outline'].append(item)
    if extra and len({row['title'] for row in result['outline']}) != len(result['outline']):
        raise AdviceSchemaMismatch('Duplicate chapter titles')
    for row in suggestions:
        if not isinstance(row, dict) or set(row) != {'text', 'citation_ids'} | ({'evidence_ids'} if separated else set()):
            raise ValueError('Invalid writing suggestion')
        result['suggestions'].append({'text': text(row['text'], 300), **links(row)})
    result['questions'] = [text(question, 150) for question in questions]
    if knowledge_answer_issue('\n'.join(all_text), payload['sources']):
        raise ValueError('Unverified source precedence in guidance')
    if separated and payload.get('require_paper_evidence'):
        papers = {row['citation_id'] for row in payload['sources'] if row['content_kind'] == 'paper_reference'}
        paper_evidence = {row['id'] for row in evidence if row['citation_id'] in papers}
        if not any(paper_evidence.intersection(row['evidence_ids']) for row in result['outline'] + result['suggestions']):
            raise EvidenceBasisError('No paper excerpt linked to any writing recommendation')
    return result


def parse_generated_advice(value, payload):
    """New generations cannot silently fall back to the legacy whole-paragraph citation format."""
    result = parse_advice(value, payload)
    if result.get('schema_version') != (3 if payload.get('outline_depth') == 3 else 2):
        raise AdviceSchemaMismatch('The model service returned an unexpected guidance schema')
    # Only new advice is normalized. Saved advice keeps its original numbering.
    if result.get('schema_version') == 3:
        for chapter in result['outline']:
            if _closing_title(chapter['title']):
                for section in chapter['children']:
                    section['children'] = []
    if payload.get('outline_depth') == 3 and payload.get('require_paper_evidence'):
        body_sources = {row['citation_id'] for row in payload['sources'] if is_body_source(row)}
        body_evidence = {row['id'] for row in result['evidence'] if row['citation_id'] in body_sources}
        if body_sources and not any(body_evidence.intersection(chapter['evidence_ids']) for chapter in result['outline']):
            raise EvidenceBasisError('No verified body excerpt linked to the chapter outline')
    return result

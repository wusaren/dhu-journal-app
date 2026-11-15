"""Bounded writing guidance and citation bindings shared by Flask and Core."""

import json
import re

from agent.knowledge_search import knowledge_answer_issue


FIELD_LIMITS = {'title': 200, 'discipline': 100, 'direction': 150, 'stage': 20, 'requirements': 3000}
STAGES = {'proposal', 'literature', 'draft', 'revision'}
SOURCE_LIMITS = {'citation_id': 13, 'resource_id': 80, 'sha256': 64, 'title': 200, 'source': 300,
                 'version': 80, 'scope': 300, 'section': 200, 'excerpt': 1600, 'content_kind': 40, 'version_status': 20}


def _text(value, limit, empty=False):
    if not isinstance(value, str) or len(value) > limit or (not empty and not value.strip()):
        raise ValueError('Invalid writing guidance text')
    return value.strip()


def validate_advice_input(payload):
    if not isinstance(payload, dict) or set(payload) != {'fields', 'sources'}:
        raise ValueError('Invalid writing guidance input')
    fields, sources = payload['fields'], payload['sources']
    if not isinstance(fields, dict) or set(fields) != set(FIELD_LIMITS):
        raise ValueError('Invalid writing fields')
    for key, limit in FIELD_LIMITS.items():
        _text(fields[key], limit, empty=True)
    if fields['stage'] not in STAGES or not (fields['title'].strip() or fields['direction'].strip()):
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
    return payload


def parse_advice(value, payload):
    validate_advice_input(payload)
    if isinstance(value, str):
        if len(value) > 18000:
            raise ValueError('Writing guidance response too long')
        value = json.loads(value)
    if not isinstance(value, dict) or set(value) != {'summary', 'outline', 'suggestions', 'questions'}:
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

    outline, suggestions, questions = value['outline'], value['suggestions'], value['questions']
    if (not isinstance(outline, list) or not 3 <= len(outline) <= 8 or not isinstance(suggestions, list)
            or len(suggestions) > 5 or not isinstance(questions, list) or len(questions) > 3):
        raise ValueError('Invalid writing guidance sections')
    result = {'summary': text(value['summary'], 500), 'outline': [], 'suggestions': [], 'questions': []}
    for row in outline:
        if (not isinstance(row, dict) or set(row) != {'title', 'points', 'citation_ids'}
                or not isinstance(row['points'], list) or not 1 <= len(row['points']) <= 4):
            raise ValueError('Invalid outline item')
        result['outline'].append({'title': text(row['title'], 80), 'points': [text(point, 240) for point in row['points']],
                                  'citation_ids': citations(row['citation_ids'])})
    for row in suggestions:
        if not isinstance(row, dict) or set(row) != {'text', 'citation_ids'}:
            raise ValueError('Invalid writing suggestion')
        result['suggestions'].append({'text': text(row['text'], 300), 'citation_ids': citations(row['citation_ids'])})
    result['questions'] = [text(question, 150) for question in questions]
    if knowledge_answer_issue('\n'.join(all_text), payload['sources']):
        raise ValueError('Unverified source precedence in guidance')
    return result

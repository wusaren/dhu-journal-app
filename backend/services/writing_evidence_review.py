"""Confirmed evidence checks, separate from drafts and model-generated advice."""

import hashlib
import json
from flask import current_app
from itsdangerous import BadSignature, URLSafeTimedSerializer

from services.local_paper_embeddings import LEXICAL_BONUS, SEMANTIC_MIN, LocalIndexUnavailable, local_semantic_scores
from services.paper_reference_index import PaperReferenceIndex
from services.writing_evidence import check_conditions, compile_alias, passages, propose_conditions, supported_alias, validate_conditions
from services.writing_resource_matches import validate_match_request
from services.writing_term_suggestions import suggest_terms
from services.writing_work_sections import match_work_sections


class EvidencePreviewChanged(ValueError):
    pass


def _stamp(fields):
    return hashlib.sha256(json.dumps(fields, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()


def _signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt='writing-evidence-confirmation-v1')


def _reference_signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt='writing-reviewed-reference-v1')


def reviewed_reference(owner, scope, fields, token):
    message = '本次核对结果已变化、过期或不可用，请重新核对参考论文。'
    if not isinstance(token, str) or not 1 <= len(token) <= 16000:
        raise EvidencePreviewChanged(message)
    try:
        review = _reference_signer().loads(token, max_age=1800)
        if review['owner'] != str(scope) or review['fields'] != _stamp(fields):
            raise ValueError('Wrong account or writing fields')
        paper = review['reference']
        detail = PaperReferenceIndex().get(owner, paper['resource_id'])
        if detail['status'] != 'ready' or detail['sha256'] != paper['sha256'] or detail['revision'] != review['revision']:
            raise ValueError('Reference changed')
    except (BadSignature, KeyError, TypeError, ValueError, OSError):
        raise EvidencePreviewChanged(message) from None
    return paper


def preview_evidence_conditions(scope, payload, saved=None):
    if not isinstance(payload, dict) or set(payload) != {'fields'}:
        raise ValueError('写作条件提议请求格式不正确。')
    fields, _, _ = validate_match_request(payload)
    token = _signer().dumps({'owner': str(scope), 'fields': _stamp(fields)})
    if saved is not None:
        if not any(fields[name].strip() for name in ('title', 'direction', 'requirements')):
            raise ValueError('请先填写当前写作需求，再沿用核对条件。')
        return {'conditions': validate_conditions(saved['conditions']), 'limited': False, 'method': 'saved_conditions',
                'reused_from': {key: saved[key] for key in ('id', 'subject', 'checked_at')}, 'preview_token': token}
    rows, limited = propose_conditions(fields)
    return {'conditions': rows, 'limited': limited, 'method': 'local_draft', 'preview_token': token}


def fused_shortlist(lexical_ids, semantic, limit=4):
    lexical = set(lexical_ids)
    semantic_hits = {key for key, (score, _) in semantic.items() if score >= SEMANTIC_MIN}
    ranked = sorted(semantic_hits, key=lambda key: (-(semantic[key][0] + (LEXICAL_BONUS if key in lexical else 0)), key))
    ranked.extend(key for key in lexical_ids if key not in semantic_hits)
    ranked = ranked[:limit]
    if lexical_ids and lexical_ids[0] not in ranked:
        ranked[-1] = lexical_ids[0]
    return [(key, 'hybrid' if key in lexical and key in semantic_hits else 'semantic' if key in semantic_hits else 'lexical')
            for key in ranked]


def _preview_fields(scope, raw_fields, token):
    fields, _, _ = validate_match_request({'fields': raw_fields})
    if not isinstance(token, str) or not 1 <= len(token) <= 1024:
        raise ValueError('请重新提议并确认核对条件。')
    try:
        stamp = _signer().loads(token, max_age=1800)
    except BadSignature:
        raise EvidencePreviewChanged('条件草稿不可用或已过期，请重新提议。') from None
    if stamp != {'owner': str(scope), 'fields': _stamp(fields)}:
        raise EvidencePreviewChanged('当前写作需求或账号已变化，请重新提议。')
    return fields


def suggest_evidence_terms(owner, scope, payload):
    if not isinstance(payload, dict) or set(payload) != {'fields', 'preview_token', 'condition'}:
        raise ValueError('核对词建议请求格式不正确。')
    fields = _preview_fields(scope, payload['fields'], payload['preview_token'])
    if isinstance(payload['condition'], dict) and payload['condition'].get('mode') == 'excluded':
        raise ValueError('排除项只接受手动填写，不自动扩展核对词。')
    condition = validate_conditions([payload['condition']], allow_empty_terms=True)[0]
    try:
        topic = '。'.join(value.strip() for value in (fields['title'], fields['direction']) if value.strip())
        suggestions = suggest_terms(PaperReferenceIndex(), owner, topic, condition)
    except LocalIndexUnavailable:
        return {'status': 'unavailable', 'suggestions': [], 'external_model_used': False}
    except Exception:
        current_app.logger.warning('Local term suggestions unavailable')
        return {'status': 'unavailable', 'suggestions': [], 'external_model_used': False}
    return {'status': 'available' if suggestions else 'none', 'suggestions': suggestions, 'external_model_used': False}


def verify_evidence_conditions(owner, scope, payload):
    if not isinstance(payload, dict) or set(payload) != {'fields', 'preview_token', 'conditions', 'confirmed'} or payload['confirmed'] is not True:
        raise ValueError('请先明确确认本次核对条件。')
    fields = _preview_fields(scope, payload['fields'], payload['preview_token'])
    conditions = validate_conditions(payload['conditions'])
    return find_evidence(owner, scope, fields, conditions)


def find_evidence(owner, scope, fields, conditions, *, title_terms=(), model_eligible_only=False, candidate_limit=4,
                  work_roles=()):
    # Positive anchors recall candidates; exclusions are verified against original passages.
    positive = [row for row in conditions if row['mode'] != 'excluded']
    order = {'object': 0, 'method': 1, 'validation': 2, 'other': 3}
    anchors = list(dict.fromkeys(term for row in sorted(positive, key=lambda row: (row['mode'] != 'required', order[row['kind']]))
                                 for term in row['terms']))
    store = PaperReferenceIndex()
    lexical, semantic, mode, fallback_reason = local_paper_recall(
        store, owner, fields, anchors, '。'.join(row['text'] for row in positive))
    papers = store.curated_papers()
    blocked = set()
    if model_eligible_only:
        blocked = {key for key, state in store.states(papers).items()
                   if state.get('reference_pdf', {}).get('model_excerpts') is False}
    for key in blocked:
        lexical.pop(key, None)
        semantic.pop(key, None)
    titles = {paper['id']: paper['title'] for paper in papers}
    preferred = []
    if title_terms:
        patterns = [(term, *compile_alias(term)) for term in title_terms]
        exact = {paper['id']: paper for paper in papers if paper['id'] not in blocked and supported_alias(paper['title'].casefold(), patterns)}
        for key, state in store.states(exact.values()).items():
            if state.get('reference_pdf'):
                lexical.setdefault(key, {**exact[key], **state})
                preferred.append(key)
        preferred.sort(key=lambda key: (-semantic.get(key, (-1,))[0], key))
    ranked = fused_shortlist(list(lexical), semantic, limit=candidate_limit)
    if preferred:
        prioritized = [(key, 'hybrid' if semantic.get(key, (-1,))[0] >= SEMANTIC_MIN else 'lexical') for key in preferred[:max(2,candidate_limit//2)]]
        ranked = list(dict(prioritized + ranked).items())[:candidate_limit]
    output = []
    for key, source in ranked:
        if key not in titles:
            raise EvidencePreviewChanged('论文目录已变化，请重新核对。')
        expected = semantic[key][1] if source != 'lexical' else lexical[key]['reference_pdf']['sha256']
        detail = store.get(owner, key)
        if detail['sha256'] != expected:
            raise EvidencePreviewChanged('论文版本已变化，请重新核对。')
        front_pages = 0 if key.startswith('open-cs-') else 3
        state, checks, reason = check_conditions(passages(detail['chunks'], front_pages=front_pages), conditions)
        locations = {row['citation_id']: row['section'] for row in detail['chunks']}
        for item in checks:
            if item.get('citation_id'):
                item['section'] = locations[item['citation_id']]
        reference = {'resource_id': key, 'title': titles[key], 'sha256': detail['sha256'], 'status': state,
                     'reason': reason, 'checks': checks}
        if work_roles and state in ('direct', 'borrow'):
            reference['work_sections'] = match_work_sections(detail, work_roles, fields.get('outcome_type'))
        candidate = {**reference, 'recall_source': source,
                     'unlinked_required': reason in ('core_not_co_located', 'required_not_linked')}
        if state in ('direct', 'borrow') and any(item['status'] == 'supported' for item in checks):
            candidate['advice_token'] = _reference_signer().dumps({'owner': str(scope), 'fields': _stamp(fields),
                'reference': reference, 'revision': detail['revision']})
        output.append(candidate)
    order = {'direct': 0, 'borrow': 1, 'no_match': 2}
    output.sort(key=lambda row: (order[row['status']], row['resource_id'] not in preferred,
                                 -sum(check['mode'] == 'preferred' and check['status'] == 'supported' for check in row['checks'])))
    return {'status': output[0]['status'] if output else 'no_match', 'candidates': output, 'method': 'local_literal_evidence',
            'candidate_limit': candidate_limit, 'recall_terms_limited': len(anchors) > 12, 'retrieval_mode': mode,
            'fallback_reason': fallback_reason, 'model_used': mode == 'local_hybrid', 'external_model_used': False}


def local_paper_recall(store, owner, fields, anchors, query):
    """Shared retrieval only; writing and structure checks qualify the hits independently."""
    hits = store.search(owner, fields, archived_only=True, topic_axes=anchors[:12])
    lexical = {h['resource']['id']: h['resource'] for h in hits if h['resource'].get('reference_pdf')}
    try:
        return lexical, local_semantic_scores(store, query), 'local_hybrid', None
    except LocalIndexUnavailable as exc:
        return lexical, {}, 'local_lexical', str(exc)
    except Exception:
        current_app.logger.warning('Local reference semantic recall unavailable; using lexical recall')
        return lexical, {}, 'local_lexical', 'unavailable'

"""Consent-bound guidance over server-selected clauses; never saves drafts or detector rules."""

from datetime import datetime, timezone
import hashlib
import json
import os
import threading
import time
from urllib import error as urlerror, request as urlrequest
from urllib.parse import urlsplit
from uuid import uuid4

from flask import current_app
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from agent.writing_advice_contract import (
    AdviceSchemaMismatch, EvidenceBasisError, OutlineClosureError, SOURCE_LIMITS, WRITING_CORE_SECONDS,
    WRITING_MODEL_ERROR_STATUSES, complete_generated_outline, parse_generated_advice, valid_outline_completion, validate_advice_input,
)
from services.knowledge_catalog import KnowledgeCatalog
from agent.writing_outline_work import TASKS, WorkOutlineError, outline_placements, explicit_work_plan
from agent.writing_chapter_layout import CHAPTER_MESSAGE, ChapterClaimError, check_chapter_claims, placement_summary
from services.writing_automatic_references import automatic_reference_snapshot, has_writing_topic, paper_evidence_for_generation, select_automatic_references
from services.writing_evidence_review import EvidencePreviewChanged, reviewed_reference
from services.writing_resource_matches import match_writing_resources, tokens
from services.writing_advice_history import issue_save_receipt
from services.writing_cohort_benchmarks import cohort_benchmarks
from services.paper_reference_index import PaperReferenceIndex
from services.reference_structure import for_generation


class AdviceProblem(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


WRITING_MODEL_MESSAGES = {
    'model_timeout': '模型响应超时，本次没有生成建议，也未自动重试。请稍后重新预览并生成。',
    'model_connection': '模型服务暂时无法连接，请检查后端所在电脑的网络或代理，然后重新预览并生成。',
    'model_not_configured': '写作模型未配置 API Key。请检查项目启动配置后重启服务。',
    'model_auth': '模型服务未通过认证或授权，请检查 API Key 和所选模型的访问权限。',
    'model_rate_limited': '模型服务当前限流或额度不足，请检查模型额度，或稍后重新生成。',
    'model_rejected': '模型服务未接受本次请求，请检查配置的模型名称、服务地址和上游服务状态。',
}
OUTLINE_CLOSURE_MESSAGE = '本次未生成完整的论文主体目录和收尾章。请重新预览后生成，无需改写补充说明。'
EVIDENCE_LINK_MESSAGE = '部分章节与参考原文的对应关系未通过核对，本次未保存建议。可点「重新生成」，无需重新填写需求。'


def prepare_payload(owner, fields, query_vector=None):
    if not (tokens(fields['title']) or tokens(fields['direction'])):
        raise AdviceProblem(422, 'topic_required', '请先填写具体研究主题或研究方向。')
    matched = match_writing_resources(owner, fields, {'papers': 1, 'standards': 1}, 4, query_vector=query_vector)
    passages = [row for item in matched['groups']['standards']['items'] for row in item['excerpts']]
    paper_items = [item for item in matched['groups']['papers']['items']
        if item.get('match_basis') == 'fulltext' and not item['resource'].get('reference_pdf')]
    papers = [row for item in paper_items for row in item['excerpts']]
    catalog = KnowledgeCatalog()
    visible = {row['id']: row for row in catalog.writing_resources(owner) if row.get('index_status') in {'local_fulltext', 'paper_fulltext'}}
    if any(row.get('index_status') == 'local_fulltext' for row in visible.values()):
        structure = (catalog.knowledge.search('论文结构', 4).get('data') or {}).get('matches', [])
        passages.extend(structure)
    # Unknown outcomes should not be anchored by a single top-ranked research style.
    paper_budget = 2
    if fields.get('outcome_type', 'unspecified') == 'unspecified':
        diverse = {}
        for item in paper_items:
            outcome = (item['resource'].get('paper_profile') or {}).get('outcome_type', 'unspecified')
            if outcome != 'unspecified' and item['excerpts']:
                diverse.setdefault(outcome, item['excerpts'][0])
        if len(diverse) > 1:
            papers = list(diverse.values())
            paper_budget = 3
    # Reserve at least one slot for an available school clause.
    if papers:
        passages = papers[:paper_budget] + passages
    sources, seen, remaining = [], set(), 6000
    for row in passages:
        resource = visible.get(row['resource_id'])
        if (not resource or resource.get('reference_pdf') or resource['sha256'] != row['sha256'] or row['citation_id'] in seen
                or resource['kind'] == 'excellent_paper' and row.get('content_kind') != 'paper_reference'
                or len(sources) >= 4 or remaining < 100):
            continue
        source = {key: str(row.get(key, ''))[:limit] for key, limit in SOURCE_LIMITS.items()}
        source['excerpt'] = row['excerpt'][:min(1600, remaining)]
        source['excerpt_truncated'] = len(source['excerpt']) < len(row['excerpt'])
        sources.append(source); seen.add(row['citation_id']); remaining -= len(source['excerpt'])
    return validate_advice_input({'fields': dict(fields), 'sources': sources})


def _fingerprint(payload):
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()


def _signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt='writing-guidance-consent-v1')


def _reviewed_payload(owner, scope, fields, evidence_token):
    try:
        reference = reviewed_reference(owner, scope, fields, evidence_token)
    except EvidencePreviewChanged as exc:
        raise AdviceProblem(409, 'review_changed', str(exc)) from None
    # The private reference, citations and matched terms never enter the model request.
    conditions = [{'text': row['condition'], 'mode': row['mode']} for row in reference['checks']]
    return validate_advice_input({'fields': dict(fields), 'sources': [], 'confirmed_conditions': conditions}), reference


def _automatic_snapshot(owner, scope, fields, selection):
    try:
        return automatic_reference_snapshot(owner, scope, fields, *selection)
    except EvidencePreviewChanged:
        raise AdviceProblem(409, 'review_changed', '参考论文版本已变化，请重新生成写作建议。') from None


def _research_payload(owner, scope, fields, selection):
    automatic = _automatic_snapshot(owner, scope, fields, selection)
    payload = {'fields': dict(fields), 'sources': [], 'outline_depth': 3}
    try:
        rows = paper_evidence_for_generation(owner, automatic['papers'], fields)
        if automatic['papers']:
            structures = for_generation(PaperReferenceIndex(), automatic['papers'])
            if structures:
                payload['reference_structures'] = structures
    except (EvidencePreviewChanged, OSError, ValueError):
        raise AdviceProblem(409, 'review_changed', '参考论文片段已变化，请重新预览。') from None
    if rows:
        sources = [{**{key: str(row[key])[:limit] for key, limit in SOURCE_LIMITS.items()},
                    'excerpt_truncated': row['excerpt_truncated']} for row in rows]
        payload = {**payload, 'sources': sources, 'require_paper_evidence': True}
    # Local recommendations are independent of permission to send excerpts to a model.
    return validate_advice_input(payload), automatic


def preview_advice(owner, fields, semantic_consent=False, scope_owner=None, retrieval_mode=None, *, evidence_token=None):
    if retrieval_mode == 'research':
        if evidence_token or semantic_consent:
            raise ValueError('自动论文筛选仅在本地执行。')
        if not has_writing_topic(fields):
            raise AdviceProblem(422, 'topic_detail', '你研究的对象是什么，想解决什么问题？请在“研究内容与关键技术”补充一句，例如“用服务器监控指标识别异常”。已有具体题目或研究方向也可以，不需要先确定算法。')
        selected = select_automatic_references(owner, scope_owner, fields)
        payload, automatic = _research_payload(owner, scope_owner, fields, selected)
        token = _signer().dumps({'owner': str(owner), 'fingerprint': _fingerprint(payload), 'nonce': uuid4().hex,
                                'automatic_selection': selected})
        return {'preview_token': token, **payload, 'automatic_references': automatic, 'expires_in': 600,
                'model_used': False, 'attachment_included': False, 'retrieval_mode': 'research'}
    if not (tokens(fields['title']) or tokens(fields['direction'])):
        raise AdviceProblem(422, 'topic_required', '请先填写具体研究主题或研究方向。')
    if evidence_token is not None:
        if semantic_consent or retrieval_mode not in (None, 'local'):
            raise ValueError('引用本地核对结果时不能启用云端语义匹配。')
        payload, reference = _reviewed_payload(owner, scope_owner, fields, evidence_token)
        token = _signer().dumps({'owner': str(owner), 'fingerprint': _fingerprint(payload), 'nonce': uuid4().hex,
                                'review_key': _fingerprint(evidence_token)})
        return {'preview_token': token, **payload, 'reviewed_reference': reference, 'expires_in': 600,
                'model_used': False, 'embedding_used': False, 'attachment_included': False, 'retrieval_mode': 'reviewed'}
    vector, query_key = None, None
    use_semantic = semantic_consent
    reason = 'semantic_requested' if use_semantic else 'local_requested'
    if retrieval_mode == 'auto':
        from services.paper_embedding_service import has_query_index
        use_semantic = has_query_index(owner)
        reason = 'semantic_index_available' if use_semantic else 'no_semantic_index'
        if use_semantic and not semantic_consent:
            raise AdviceProblem(409, 'semantic_consent_required', '智能匹配需要先确认向模型服务发送当前需求。')
    elif retrieval_mode == 'local':
        use_semantic = False
    elif retrieval_mode is not None:
        raise ValueError('参考资料检索方式不正确。')
    if use_semantic:
        from services.paper_embedding_service import embed_query
        try:
            query_key, vector = embed_query(owner, scope_owner or str(owner), fields)
        except ValueError as exc:
            if retrieval_mode == 'auto':
                raise AdviceProblem(409, 'embedding_index_unavailable', str(exc)) from None
            raise
    payload = prepare_payload(owner, fields, vector)
    token = _signer().dumps({'owner': str(owner), 'fingerprint': _fingerprint(payload), 'nonce': uuid4().hex, 'query_key': query_key})
    return {'preview_token': token, 'fields': payload['fields'], 'sources': payload['sources'],
            'expires_in': 600, 'model_used': False, 'embedding_used': vector is not None, 'attachment_included': False,
            'retrieval_mode': 'hybrid' if vector is not None else 'local', 'retrieval_reason': reason}


class AdviceRuns:
    """Bounded process-local replay protection for a single consent token, not durable task storage."""
    def __init__(self):
        self.lock, self.records = threading.Lock(), {}

    def begin(self, nonce, owner):
        with self.lock:
            now = time.monotonic()
            self.records = {key: row for key, row in self.records.items() if now - row['started'] < 650}
            record = self.records.get(nonce)
            if record:
                if record['owner'] != owner:
                    raise AdviceProblem(409, 'preview_changed', '请重新确认本次生成内容。')
                if record['state'] == 'running':
                    raise AdviceProblem(409, 'advice_running', '本次建议仍在生成，请等待，不要重复提交。')
                if record['state'] == 'failed':
                    raise AdviceProblem(409, 'advice_retry_confirmation', '上次生成未完成。重新生成前请再次确认发送内容。')
                return record['result']
            if len(self.records) >= 64 or any(row['owner'] == owner and row['state'] == 'running' for row in self.records.values()):
                raise AdviceProblem(429, 'advice_busy', '当前已有建议正在生成，或生成请求较多，请稍后重试。')
            self.records[nonce] = {'owner': owner, 'started': now, 'state': 'running'}
            return None

    def finish(self, nonce, result=None):
        with self.lock:
            self.records[nonce].update(state='done' if result is not None else 'failed', result=result)


def call_writing_core(payload):
    base = os.getenv('AGENT_CORE_URL', 'http://127.0.0.1:5055').rstrip('/')
    target = urlsplit(base)
    if (target.scheme != 'http' or target.hostname not in {'localhost', '127.0.0.1', '::1'}
            or target.username or target.password or target.path or target.query or target.fragment):
        raise AdviceProblem(503, 'core_unavailable', '写作建议需要连接本机模型服务，请检查启动配置。')
    req = urlrequest.Request(base + '/writing-advice', data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
        method='POST', headers={'Content-Type': 'application/json',
        'X-Agent-Internal-Token': os.getenv('AGENT_INTERNAL_TOKEN', 'dev-agent-internal-token')})
    try:
        with urlrequest.urlopen(req, timeout=WRITING_CORE_SECONDS) as response:
            raw = response.read(131073)
        if len(raw) > 131072:
            raise ValueError('Response too long')
        return json.loads(raw.decode('utf-8'))
    except urlerror.HTTPError as exc:
        code = exc.code
        reason = None
        with exc:
            if code in (422, 429, 503, 504):
                try:
                    error = json.loads(exc.read(4096))
                    if isinstance(error, dict) and isinstance(error.get('code'), str):
                        reason = error.get('code')
                except (ValueError, OSError):
                    pass
        if reason in WRITING_MODEL_MESSAGES and WRITING_MODEL_ERROR_STATUSES.get(reason) == code:
            raise AdviceProblem(code, reason, WRITING_MODEL_MESSAGES[reason]) from None
        if code == 422:
            if reason == 'advice_work_mismatch':
                def safe_labels(key):
                    labels = error.get(key)
                    return {s for s in labels if isinstance(s, str) and s in TASKS} if isinstance(labels, list) else set()
                detail = str(WorkOutlineError(safe_labels('missing'), safe_labels('extra')))
                raise AdviceProblem(502, reason, '本次目录未通过研究内容核对。' + detail + '。请重新预览后生成。') from None
            if reason == 'advice_outline_closure':
                raise AdviceProblem(502, reason, OUTLINE_CLOSURE_MESSAGE) from None
            if reason == 'advice_chapter_claim':
                raise AdviceProblem(502, reason, CHAPTER_MESSAGE) from None
            if reason == 'advice_evidence_links':
                raise AdviceProblem(502, reason, EVIDENCE_LINK_MESSAGE) from None
            raise AdviceProblem(502, 'advice_invalid', '模型返回内容未通过结构或引用校验，本次未生成可用建议。') from None
        raise AdviceProblem(503, 'core_unavailable', '写作建议暂不可用，请确认模型服务已启动、模型配置可用。') from None
    except (urlerror.URLError, TimeoutError, OSError):
        raise AdviceProblem(503, 'core_unavailable', '未能确认生成结果，请检查模型服务后重试；系统不会重复提交本次请求。') from None
    except (ValueError, UnicodeError):
        raise AdviceProblem(502, 'advice_invalid', '模型返回内容无法校验，本次未生成可用建议。') from None


def generate_advice(owner, fields, preview_token, consent, *, history_owner, evidence_token=None):
    if consent is not True:
        raise AdviceProblem(400, 'consent_required', '请先确认向模型发送本次需求和所列资料片段。')
    if not isinstance(preview_token, str) or not 1 <= len(preview_token) <= 16384:
        raise AdviceProblem(400, 'preview_required', '请先预览并确认本次生成内容。')
    try:
        accepted = _signer().loads(preview_token, max_age=600)
    except (BadSignature, SignatureExpired):
        raise AdviceProblem(409, 'preview_expired', '确认已过期，请重新查看本次发送内容。') from None
    if (not isinstance(accepted, dict) or accepted.get('owner') != str(owner)
            or accepted.get('review_key') != (_fingerprint(evidence_token) if evidence_token is not None else None)):
        raise AdviceProblem(409, 'preview_changed', '本次确认的需求或参考论文已变化，请重新预览。')
    vector = None
    if accepted.get('query_key'):
        from services.paper_embedding_service import query_vectors
        from services.paper_reference_index import ReferenceConflict
        try:
            vector = query_vectors().get(accepted['query_key'], history_owner, fields)
        except ReferenceConflict as exc:
            raise AdviceProblem(409, 'preview_changed', str(exc)) from None
    reference, automatic = None, None
    if evidence_token is not None:
        payload, reference = _reviewed_payload(owner, history_owner, fields, evidence_token)
    elif 'automatic_selection' in accepted:
        payload, automatic = _research_payload(owner, history_owner, fields, accepted['automatic_selection'])
    else:
        payload = prepare_payload(owner, fields, vector)
    if accepted.get('fingerprint') != _fingerprint(payload):
        raise AdviceProblem(409, 'preview_changed', '需求或参考资料已变化，请重新确认后生成。')
    nonce = accepted['nonce']
    cache = current_app.extensions.setdefault('writing_advice_runs', AdviceRuns())
    previous = cache.begin(nonce, str(owner))
    if previous is not None:
        return previous
    try:
        response = call_writing_core(payload)
        if not isinstance(response, dict) or response.get('success') is not True or response.get('executed_by') != 'jiuwen_writing_advice':
            raise ValueError('Invalid model response')
        advice = parse_generated_advice(response.get('advice'), payload)
        advice, completion = complete_generated_outline(advice)
        if completion is None:
            completion = response.get('outline_completion')
        if completion is not None and not valid_outline_completion(completion, advice):
            raise ValueError('Invalid outline completion provenance')
        result = {'advice': advice, 'sources': payload['sources'], 'model_used': True,
            'executed_by': 'jiuwen_writing_advice', 'generated_at': datetime.now(timezone.utc).isoformat(),
            'detector_linked': False, 'requirements_saved': False, 'attachment_included': False}
        if completion is not None:
            result['outline_completion'] = completion
        if payload.get('outline_depth') == 3:
            check_chapter_claims(advice,payload)
            placement = placement_summary(advice,payload['fields'])
            if placement:
                result['chapter_layout'] = placement
            mapping = outline_placements(advice, explicit_work_plan(payload['fields'].get('completed_work')))
            if mapping and any(mapping.values()):
                result['work_placements'] = mapping
        if reference is not None:
            result['reviewed_reference'] = reference
        if automatic is not None:
            result['automatic_references'] = automatic
            if payload.get('reference_structures'):
                result['reference_structures'] = payload['reference_structures']
            result['cohort_scale'] = cohort_benchmarks(payload['fields'].get('outcome_type'))
        identifier = uuid4().hex
        receipt = issue_save_receipt(history_owner, identifier, payload['fields'], result)
        result.update(fields=dict(payload['fields']), generation_id=identifier, save_token=receipt)
        cache.finish(nonce, result)
        return result
    except AdviceProblem:
        cache.finish(nonce)
        raise
    except AdviceSchemaMismatch:
        cache.finish(nonce)
        raise AdviceProblem(502, 'advice_schema_mismatch', '模型服务返回了旧版建议结构，请重启 Core 服务后重新预览生成；本次未自动重试。') from None
    except EvidenceBasisError:
        cache.finish(nonce)
        raise AdviceProblem(502, 'advice_evidence_links', EVIDENCE_LINK_MESSAGE) from None
    except WorkOutlineError as exc:
        cache.finish(nonce)
        raise AdviceProblem(502, 'advice_work_mismatch', f'本次目录未通过研究内容核对。{exc}。请重新预览后生成。') from None
    except OutlineClosureError:
        cache.finish(nonce)
        raise AdviceProblem(502, 'advice_outline_closure', OUTLINE_CLOSURE_MESSAGE) from None
    except ChapterClaimError:
        cache.finish(nonce)
        raise AdviceProblem(502, 'advice_chapter_claim', CHAPTER_MESSAGE) from None
    except Exception:
        cache.finish(nonce)
        raise AdviceProblem(502, 'advice_invalid', '生成结果未通过结构或引用校验，没有生成可用建议。') from None

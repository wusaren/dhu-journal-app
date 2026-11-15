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

from agent.writing_advice_contract import SOURCE_LIMITS, parse_advice, validate_advice_input
from services.knowledge_catalog import KnowledgeCatalog
from services.writing_resource_matches import match_writing_resources, tokens
from services.writing_advice_history import issue_save_receipt


class AdviceProblem(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def prepare_payload(owner, fields):
    if not (tokens(fields['title']) or tokens(fields['direction'])):
        raise AdviceProblem(422, 'topic_required', '请先填写具体研究主题或研究方向。')
    matched = match_writing_resources(owner, fields, {'papers': 1, 'standards': 1}, 4)
    passages = [row for item in matched['groups']['standards']['items'] for row in item['excerpts']]
    catalog = KnowledgeCatalog()
    visible = {row['id']: row for row in catalog.writing_resources(owner) if row.get('index_status') == 'local_fulltext'}
    if visible:
        passages.extend((catalog.knowledge.search('论文结构', 4).get('data') or {}).get('matches', []))
    sources, seen, remaining = [], set(), 6000
    for row in passages:
        resource = visible.get(row['resource_id'])
        if (not resource or resource['sha256'] != row['sha256'] or row['citation_id'] in seen
                or resource['kind'] == 'excellent_paper' or len(sources) >= 4 or remaining < 100):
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


def preview_advice(owner, fields):
    payload = prepare_payload(owner, fields)
    token = _signer().dumps({'owner': str(owner), 'fingerprint': _fingerprint(payload), 'nonce': uuid4().hex})
    return {'preview_token': token, 'fields': payload['fields'], 'sources': payload['sources'],
            'expires_in': 600, 'model_used': False, 'attachment_included': False}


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
        with urlrequest.urlopen(req, timeout=55) as response:
            raw = response.read(131073)
        if len(raw) > 131072:
            raise ValueError('Response too long')
        return json.loads(raw.decode('utf-8'))
    except urlerror.HTTPError as exc:
        code = exc.code
        exc.close()
        if code == 422:
            raise AdviceProblem(502, 'advice_invalid', '模型返回内容未通过结构或引用校验，本次未生成可用建议。') from None
        raise AdviceProblem(503, 'core_unavailable', '写作建议暂不可用，请确认模型服务已启动、模型配置可用。') from None
    except (urlerror.URLError, TimeoutError, OSError):
        raise AdviceProblem(503, 'core_unavailable', '未能确认生成结果，请检查模型服务后重试；本次没有自动重试。') from None
    except (ValueError, UnicodeError):
        raise AdviceProblem(502, 'advice_invalid', '模型返回内容无法校验，本次未生成可用建议。') from None


def generate_advice(owner, fields, preview_token, consent, *, history_owner):
    if consent is not True:
        raise AdviceProblem(400, 'consent_required', '请先确认向模型发送本次需求和所列资料片段。')
    if not isinstance(preview_token, str) or not 1 <= len(preview_token) <= 2048:
        raise AdviceProblem(400, 'preview_required', '请先预览并确认本次生成内容。')
    try:
        accepted = _signer().loads(preview_token, max_age=600)
    except (BadSignature, SignatureExpired):
        raise AdviceProblem(409, 'preview_expired', '确认已过期，请重新查看本次发送内容。') from None
    payload = prepare_payload(owner, fields)
    if (not isinstance(accepted, dict) or accepted.get('owner') != str(owner)
            or accepted.get('fingerprint') != _fingerprint(payload)):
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
        advice = parse_advice(response.get('advice'), payload)
        result = {'advice': advice, 'sources': payload['sources'], 'model_used': True,
            'executed_by': 'jiuwen_writing_advice', 'generated_at': datetime.now(timezone.utc).isoformat(),
            'detector_linked': False, 'requirements_saved': False, 'attachment_included': False}
        identifier = uuid4().hex
        receipt = issue_save_receipt(history_owner, identifier, payload['fields'], result)
        result.update(fields=dict(payload['fields']), generation_id=identifier, save_token=receipt)
        cache.finish(nonce, result)
        return result
    except AdviceProblem:
        cache.finish(nonce)
        raise
    except Exception:
        cache.finish(nonce)
        raise AdviceProblem(502, 'advice_invalid', '生成结果未通过结构或引用校验，没有生成可用建议。') from None

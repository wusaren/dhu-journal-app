"""Consent receipts for corpus indexing and short-lived, private query vectors."""

import hashlib
import json
import os
import threading
import time
from urllib import request as urlrequest
from urllib.parse import urlsplit
from uuid import uuid4

from flask import current_app
from itsdangerous import BadSignature, URLSafeTimedSerializer
from services.paper_reference_index import PaperReferenceIndex, ReferenceConflict, normalized_vector


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def call_embedding_core(texts):
    base = os.getenv('AGENT_CORE_URL', 'http://127.0.0.1:5055').rstrip('/')
    target = urlsplit(base)
    if (target.scheme != 'http' or target.hostname not in {'localhost', '127.0.0.1', '::1'}
            or target.username or target.password or target.path or target.query or target.fragment):
        raise RuntimeError('语义检索需要连接本机模型服务。')
    req = urlrequest.Request(base + '/text-embeddings', method='POST',
        data=json.dumps({'texts': texts}, ensure_ascii=False).encode(), headers={'Content-Type': 'application/json',
        'X-Agent-Internal-Token': os.getenv('AGENT_INTERNAL_TOKEN', 'dev-agent-internal-token')})
    try:
        with urlrequest.urlopen(req, timeout=55) as response:
            raw = response.read(4 * 1024 * 1024 + 1)
        if len(raw) > 4 * 1024 * 1024:
            raise ValueError('Response too long')
        data = json.loads(raw)
        if (not isinstance(data, dict) or data.get('success') is not True or data.get('executed_by') != 'jiuwen_embedding'
                or not isinstance(data.get('model'), str) or not 1 <= len(data['model']) <= 100
                or type(data.get('dimension')) is not int or not 2 <= data['dimension'] <= 4096
                or not isinstance(data.get('vectors'), list) or len(data['vectors']) != len(texts)):
            raise ValueError('Invalid embeddings')
        for vector in data['vectors']:
            normalized_vector(vector, data['dimension'])
        return data
    except Exception:
        raise RuntimeError('语义检索调用未完成或结果无效，本次没有自动重试；请检查模型服务后重新确认。') from None


def signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt='paper-embedding-consent-v1')


def preview_index(owner, scope, resource_id):
    store = PaperReferenceIndex()
    resource, _ = store.source(owner, resource_id)
    if resource['owner'] != str(owner):
        raise PermissionError('只有上传者可建立语义索引。')
    detail, segments, digest = store.embedding_inputs(owner, resource_id)
    token = signer().dumps({'owner': str(scope), 'id': resource_id, 'fingerprint': digest, 'nonce': uuid4().hex})
    return {'preview_token': token, 'segments': segments, 'characters': sum(len(s['text']) for s in segments),
            'revision': detail['revision'], 'expires_in': 600}


def build_index(owner, scope, resource_id, body):
    if not isinstance(body, dict) or set(body) != {'preview_token', 'consent'} or body['consent'] is not True:
        raise ValueError('请先预览并明确同意发送所列论文片段。')
    try:
        accepted = signer().loads(body['preview_token'], max_age=600)
    except (BadSignature, TypeError):
        raise ReferenceConflict('确认已过期，请重新预览。') from None
    store = PaperReferenceIndex()
    resource, _ = store.source(owner, resource_id)
    if resource['owner'] != str(owner):
        raise PermissionError('只有上传者可建立语义索引。')
    detail, segments, digest = store.embedding_inputs(owner, resource_id)
    if (accepted.get('owner') != str(scope) or accepted.get('id') != resource_id or accepted.get('fingerprint') != digest):
        raise ReferenceConflict('论文、画像或账号已变化，请重新确认。')
    with store.connect() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS embedding_requests (
            nonce TEXT PRIMARY KEY, owner TEXT NOT NULL, state TEXT NOT NULL, started REAL NOT NULL)''')
        db.execute('BEGIN IMMEDIATE')
        db.execute('DELETE FROM embedding_requests WHERE started<?', (time.time() - 86400,))
        if db.execute('SELECT 1 FROM embedding_requests WHERE nonce=?', (accepted['nonce'],)).fetchone():
            raise ReferenceConflict('本次请求已提交，未重复发送；请查看索引状态，需要重试时重新预览。')
        if db.execute("SELECT 1 FROM embedding_requests WHERE owner=? AND state='running' AND started>?", (str(scope), time.time() - 90)).fetchone():
            raise ReferenceConflict('当前已有索引请求正在执行，请稍后再试。')
        db.execute('INSERT INTO embedding_requests VALUES(?,?,?,?)', (accepted['nonce'], str(scope), 'running', time.time()))
    state = 'failed'
    try:
        result = call_embedding_core([s['text'] for s in segments])
        store.save_vectors(owner, resource_id, detail['revision'], result['model'], result['vectors'], segments)
        state = 'done'
        return store.get(owner, resource_id)
    finally:
        with store.connect() as db:
            db.execute('UPDATE embedding_requests SET state=? WHERE nonce=?', (state, accepted['nonce']))


class QueryVectors:
    def __init__(self):
        self.lock, self.rows = threading.Lock(), {}

    def put(self, scope, fields, vector):
        with self.lock:
            now = time.monotonic()
            self.rows = {key: row for key, row in self.rows.items() if now - row['time'] < 600}
            if len(self.rows) >= 64:
                self.rows.pop(next(iter(self.rows)))
            key = uuid4().hex
            self.rows[key] = {'scope': str(scope), 'fields': fingerprint(fields), 'vector': vector, 'time': now}
            return key

    def get(self, key, scope, fields):
        with self.lock:
            row = self.rows.get(key)
            if not row or row['scope'] != str(scope) or row['fields'] != fingerprint(fields) or time.monotonic() - row['time'] >= 600:
                raise ReferenceConflict('本次语义匹配已过期，请重新预览。')
            return row['vector']

    def find(self, scope, fields):
        with self.lock:
            now, digest = time.monotonic(), fingerprint(fields)
            for key, row in reversed(list(self.rows.items())):
                if row['scope'] == str(scope) and row['fields'] == digest and now - row['time'] < 600:
                    return key, row['vector']
        return None


def query_vectors():
    return current_app.extensions.setdefault('paper_query_vectors', QueryVectors())


def has_query_index(owner):
    from services.knowledge_catalog import KnowledgeCatalog
    return any(row.get('vector_status') == 'ready' for row in KnowledgeCatalog().writing_resources(owner))


def embed_query(owner, scope, fields):
    from services.knowledge_catalog import KnowledgeCatalog
    visible = KnowledgeCatalog().writing_resources(owner)
    if not any(r.get('vector_status') == 'ready' for r in visible):
        raise ValueError('当前可见参考论文尚未建立语义索引，请重新预览，或选择仅本地检索。')
    # Reuse only the same account's unchanged request, while a compatible index is still visible.
    cached = query_vectors().find(scope, fields)
    if cached and any(r.get('vector_status') == 'ready' and r.get('embedding_model') == cached[1]['model']
            and r.get('embedding_dimension') == len(cached[1]['vector']) for r in visible):
        return cached
    text = '\n'.join([fields['title'], fields['discipline'], fields['direction'], fields['requirements']])[:1800]
    result = call_embedding_core([text])
    if not any(r.get('vector_status') == 'ready' and r.get('embedding_model') == result['model']
            and r.get('embedding_dimension') == result['dimension'] for r in visible):
        raise ValueError('当前语义模型或维度与论文索引不同，请重新建立对应索引，或选择仅本地检索。')
    vector = {'model': result['model'], 'vector': result['vectors'][0]}
    return query_vectors().put(scope, fields, vector), vector

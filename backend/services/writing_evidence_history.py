"""Explicit, account-scoped snapshots of completed local reference checks."""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

from flask import current_app
from itsdangerous import BadData, URLSafeTimedSerializer

from services.writing_evidence import validate_conditions
from services.writing_requirements import validate_fields


IDENTIFIER = re.compile(r'[a-f0-9]{32}')
MAX_RECEIPT = 128 * 1024
RESULT_FIELDS = ('status', 'recall_terms_limited', 'retrieval_mode', 'fallback_reason')
PAPER_FIELDS = ('resource_id', 'title', 'sha256', 'status', 'reason', 'unlinked_required', 'recall_source')
CHECK_FIELDS = ('condition', 'mode', 'status', 'matched_term', 'citation_id', 'section')


class EvidenceHistoryProblem(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _select(source, keys):
    return {key: source[key] for key in keys if key in source}


def _signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt='writing-evidence-save-v1')


def evidence_save_receipt(owner, fields, conditions, result):
    fields = validate_fields(fields)
    checked_at = datetime.now(timezone.utc).isoformat()
    papers = [{**_select(paper, PAPER_FIELDS), 'checks': [_select(row, CHECK_FIELDS) for row in paper['checks']]}
              for paper in result['candidates']]
    snapshot = {'schema_version': 1, 'subject': fields['title'] or fields['direction'], 'checked_at': checked_at,
                'conditions': validate_conditions(conditions), 'result': {**_select(result, RESULT_FIELDS), 'candidates': papers}}
    token = _signer().dumps({'owner': str(owner), 'id': uuid4().hex, 'snapshot': snapshot})
    return {'checked_at': checked_at, 'save_token': token}


def _receipt(owner, token):
    if not isinstance(token, str) or not 1 <= len(token) <= MAX_RECEIPT:
        raise EvidenceHistoryProblem(400, 'invalid_save_receipt', '请提交本次核对结果的保存凭证。')
    try:
        payload = _signer().loads(token, max_age=24 * 60 * 60)
        identifier, snapshot = payload['id'], payload['snapshot']
        if (payload['owner'] != str(owner) or not IDENTIFIER.fullmatch(identifier)
                or snapshot['schema_version'] != 1 or len(snapshot['result']['candidates']) > 4):
            raise ValueError('Wrong account or snapshot')
        return identifier, snapshot
    except (BadData, ValueError, TypeError, KeyError, AttributeError):
        raise EvidenceHistoryProblem(409, 'invalid_save_receipt', '保存凭证无效、过期或不属于当前账号；本次结果仍可下载。') from None


class WritingEvidenceHistory:
    def __init__(self):
        default = Path(__file__).resolve().parents[1] / 'instance' / 'writing_evidence_history.sqlite3'
        self.database = Path(current_app.config.get('WRITING_EVIDENCE_HISTORY_DB', default)).resolve()
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS writing_evidence_history (
                owner TEXT NOT NULL, id TEXT NOT NULL, subject TEXT NOT NULL, saved_at TEXT NOT NULL,
                snapshot_json TEXT, deleted_at TEXT, PRIMARY KEY(owner,id))''')
            db.execute('''CREATE INDEX IF NOT EXISTS writing_evidence_history_owner_time
                ON writing_evidence_history(owner,deleted_at,saved_at DESC,id DESC)''')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.database, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _public(row, detail=False):
        snapshot = json.loads(row['snapshot_json'])
        if detail:
            return {'id': row['id'], 'saved_at': row['saved_at'], **snapshot}
        result = snapshot['result']
        return {'id': row['id'], 'subject': row['subject'], 'checked_at': snapshot['checked_at'], 'saved_at': row['saved_at'],
                'status': result['status'], 'condition_count': len(snapshot['conditions']), 'candidate_count': len(result['candidates'])}

    def save(self, owner, token):
        identifier, snapshot = _receipt(owner, token)
        encoded = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            current = db.execute('SELECT * FROM writing_evidence_history WHERE owner=? AND id=?', (owner, identifier)).fetchone()
            if current:
                if current['deleted_at'] is not None:
                    raise EvidenceHistoryProblem(410, 'history_deleted', '这次核对已从历史删除，旧凭证不能恢复它。')
                if current['snapshot_json'] != encoded:
                    raise EvidenceHistoryProblem(409, 'snapshot_conflict', '这个核对编号已有不同内容，不会覆盖原记录。')
                return self._public(current, True), False
            saved_at = datetime.now(timezone.utc).isoformat()
            db.execute('INSERT INTO writing_evidence_history VALUES(?,?,?,?,?,NULL)',
                       (owner, identifier, snapshot['subject'], saved_at, encoded))
        return {'id': identifier, 'saved_at': saved_at, **snapshot}, True

    def catalog(self, owner, args):
        if set(args) - {'q', 'page', 'page_size'}:
            raise ValueError('核对历史筛选字段不正确。')
        query = args.get('q', '').strip()
        page, size = int(args.get('page', 1)), int(args.get('page_size', 10))
        if len(query) > 200 or not 1 <= page <= 10000 or not 1 <= size <= 50:
            raise ValueError('核对历史筛选参数不正确。')
        where = 'owner=? AND deleted_at IS NULL AND instr(lower(subject),lower(?))>0'
        with self.connect() as db:
            total = db.execute('SELECT count(*) FROM writing_evidence_history WHERE ' + where, (owner, query)).fetchone()[0]
            page = min(page, max(1, (total + size - 1) // size))
            rows = db.execute('SELECT * FROM writing_evidence_history WHERE ' + where +
                              ' ORDER BY saved_at DESC,id DESC LIMIT ? OFFSET ?', (owner, query, size, (page - 1) * size)).fetchall()
        return {'items': [self._public(row) for row in rows], 'total': total, 'page': page, 'page_size': size}

    def get(self, owner, identifier):
        if not IDENTIFIER.fullmatch(identifier):
            return None
        with self.connect() as db:
            row = db.execute('SELECT * FROM writing_evidence_history WHERE owner=? AND id=? AND deleted_at IS NULL',
                             (owner, identifier)).fetchone()
        return self._public(row, True) if row else None

    def remove(self, owner, identifier):
        if not IDENTIFIER.fullmatch(identifier):
            return False
        with self.connect() as db:
            db.execute('PRAGMA secure_delete=ON')
            # Retain only the tombstone needed to reject a delayed save with the same token.
            result = db.execute("UPDATE writing_evidence_history SET subject='',saved_at='',snapshot_json=NULL,"
                                'deleted_at=coalesce(deleted_at,?) WHERE owner=? AND id=?',
                                (datetime.now(timezone.utc).isoformat(), owner, identifier))
            return result.rowcount == 1

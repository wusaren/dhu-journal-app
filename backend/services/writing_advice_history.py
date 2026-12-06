"""Explicit, owner-scoped saves of server-signed writing guidance snapshots."""

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from flask import current_app
from itsdangerous import BadData, URLSafeTimedSerializer

from agent.writing_advice_contract import parse_advice, valid_outline_completion
from services.writing_cohort_benchmarks import cohort_benchmarks
from services.writing_requirements import validate_fields
from agent.writing_outline_work import valid_stored_placements
from agent.writing_chapter_layout import placement_summary


IDENTIFIER = re.compile(r'[a-f0-9]{32}')
MAX_RECEIPT = 256 * 1024


class AdviceHistoryProblem(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def _signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt='writing-advice-save-v1')


def _is_reviewed_reference(reference):
    if (not isinstance(reference, dict) or set(reference) - {'work_sections'} != {
            'resource_id', 'title', 'sha256', 'status', 'reason', 'checks'} or reference['status'] not in ('direct', 'borrow')
            or not isinstance(reference['checks'], list)):
        return False
    sections = reference.get('work_sections', [])
    return isinstance(sections, list) and len(sections) <= 3 and all(
        isinstance(row, dict) and set(row) == {'aspect', 'title', 'location', 'citation_id'}
        and all(isinstance(v, str) and 0 < len(v) <= 200 for v in row.values()) for row in sections)


def _snapshot(raw_fields, result, *, preserve_legacy_stage=False):
    fields = validate_fields(raw_fields)
    required = {'advice', 'sources', 'generated_at', 'model_used', 'executed_by', 'detector_linked',
                'requirements_saved', 'attachment_included'}
    if (not isinstance(result, dict) or set(result) - {'outline_completion', 'work_placements', 'cohort_scale', 'reference_structures','chapter_layout'} not in (
                required, required | {'reviewed_reference'}, required | {'automatic_references'})
            or result['model_used'] is not True or result['executed_by'] != 'jiuwen_writing_advice'
            or any(result[key] is not False for key in ('detector_linked', 'requirements_saved', 'attachment_included'))):
        raise ValueError('Invalid guidance snapshot')
    if 'cohort_scale' in result and ('automatic_references' not in result or
            result['cohort_scale'] != cohort_benchmarks(fields.get('outcome_type'))):
        raise ValueError('Invalid undergraduate benchmark snapshot')
    generated = datetime.fromisoformat(result['generated_at'].replace('Z', '+00:00'))
    if generated.tzinfo is None:
        raise ValueError('Missing guidance timestamp timezone')
    payload = {'fields': fields, 'sources': result['sources']}
    if 'reference_structures' in result:
        if 'automatic_references' not in result:
            raise ValueError('Orphaned reference structures')
        payload.update(outline_depth=3,reference_structures=result['reference_structures'])
    if 'reviewed_reference' in result:
        reference = result['reviewed_reference']
        if not _is_reviewed_reference(reference):
            raise ValueError('Invalid reviewed reference snapshot')
        payload['confirmed_conditions'] = [{'text': row['condition'], 'mode': row['mode']} for row in reference['checks']]
    if 'automatic_references' in result:
        references = result['automatic_references']
        if (not isinstance(references, dict) or set(references) != {'status', 'papers'}
                or not isinstance(references['papers'], list) or len(references['papers']) > 3
                or not all(_is_reviewed_reference(paper) for paper in references['papers'])
                or (references['status'] != references['papers'][0]['status'] if references['papers']
                    else references['status'] not in ('no_match', 'unavailable'))):
            raise ValueError('Invalid automatic reference snapshot')
        if any(source['content_kind'] == 'paper_reference' for source in result['sources']):
            payload['require_paper_evidence'] = True
    advice = parse_advice(result['advice'], payload)
    if 'chapter_layout' in result and (not result['chapter_layout'] or result['chapter_layout'] != placement_summary(advice,fields)):
        raise ValueError('Invalid chapter placement in snapshot')
    if 'work_placements' in result and (not fields.get('completed_work') or
            not valid_stored_placements(result['work_placements'], advice)):
        raise ValueError('Invalid work placements in snapshot')
    if 'outline_completion' in result and not valid_outline_completion(result['outline_completion'], advice):
        raise ValueError('Invalid outline completion snapshot')
    # Keep old signed receipts byte-compatible on replay, without returning or using their stage.
    if preserve_legacy_stage and 'stage' in raw_fields:
        fields = {**fields, 'stage': raw_fields['stage']}
    snapshot = {'schema_version': 1, 'fields': fields, 'result': {**result, 'advice': advice}}
    if len(_json(snapshot).encode('utf-8')) > 128 * 1024:
        raise ValueError('Guidance snapshot too large')
    return snapshot


def issue_save_receipt(owner, generation_id, fields, result):
    if not IDENTIFIER.fullmatch(generation_id):
        raise ValueError('Invalid guidance generation identifier')
    return _signer().dumps({'owner': str(owner), 'id': generation_id, 'snapshot': _snapshot(fields, result)})


def _receipt(owner, token):
    if not isinstance(token, str) or not 1 <= len(token) <= MAX_RECEIPT:
        raise AdviceHistoryProblem(400, 'invalid_save_receipt', '请使用本次生成结果的保存凭证。')
    try:
        value = _signer().loads(token, max_age=24 * 60 * 60)
        if (not isinstance(value, dict) or set(value) != {'owner', 'id', 'snapshot'} or value['owner'] != str(owner)
                or not isinstance(value['id'], str) or not IDENTIFIER.fullmatch(value['id'])):
            raise ValueError('Invalid receipt owner or identifier')
        snapshot = value['snapshot']
        if not isinstance(snapshot, dict) or set(snapshot) != {'schema_version', 'fields', 'result'} or type(snapshot['schema_version']) is not int or snapshot['schema_version'] != 1:
            raise ValueError('Unsupported snapshot')
        return value['id'], _snapshot(snapshot['fields'], snapshot['result'], preserve_legacy_stage=True)
    except (BadData, ValueError, TypeError, KeyError, AttributeError):
        raise AdviceHistoryProblem(409, 'invalid_save_receipt', '保存凭证无效、已过期或不属于当前账号；当前建议仍可复制或下载。') from None


class WritingAdviceHistory:
    def __init__(self):
        backend = Path(__file__).resolve().parents[1]
        self.database = Path(current_app.config.get('WRITING_ADVICE_HISTORY_DB',
            backend / 'instance' / 'writing_advice_history.sqlite3')).resolve()
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as connection:
            connection.execute('''CREATE TABLE IF NOT EXISTS writing_advice_history (
                owner TEXT NOT NULL, id TEXT NOT NULL, title TEXT NOT NULL, discipline TEXT NOT NULL,
                direction TEXT NOT NULL, stage TEXT NOT NULL, generated_at TEXT NOT NULL, saved_at TEXT NOT NULL,
                snapshot_json TEXT, snapshot_sha256 TEXT NOT NULL, deleted_at TEXT,
                PRIMARY KEY(owner,id))''')
            connection.execute('''CREATE INDEX IF NOT EXISTS writing_advice_history_owner_time
                ON writing_advice_history(owner,deleted_at,saved_at DESC,id DESC)''')

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(str(self.database), timeout=15)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def _public(row, detail=False):
        snapshot = json.loads(row['snapshot_json'])
        if detail:
            fields = validate_fields(snapshot['fields'])
            return {'id': row['id'], 'schema_version': snapshot['schema_version'], 'saved_at': row['saved_at'],
                    'fields': fields, 'result': {**snapshot['result'], 'fields': fields, 'generation_id': row['id']}}
        return {'id': row['id'], 'title': row['title'], 'discipline': row['discipline'], 'direction': row['direction'],
                'generated_at': row['generated_at'], 'saved_at': row['saved_at'],
                'source_count': len(snapshot['result']['sources']), 'summary': snapshot['result']['advice']['summary'][:160]}

    def save(self, owner, token):
        identifier, snapshot = _receipt(owner, token)
        encoded = _json(snapshot)
        digest = hashlib.sha256(encoded.encode('utf-8')).hexdigest()
        fields, result = snapshot['fields'], snapshot['result']
        with self.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            row = connection.execute('SELECT * FROM writing_advice_history WHERE owner=? AND id=?',
                                     (str(owner), identifier)).fetchone()
            if row:
                if row['deleted_at'] is not None:
                    raise AdviceHistoryProblem(410, 'history_deleted', '这次建议的历史已删除，旧保存凭证不会重新恢复它。')
                if row['snapshot_sha256'] != digest:
                    raise AdviceHistoryProblem(409, 'snapshot_conflict', '该生成编号已有不同内容，不会覆盖原记录。')
                return self._public(row, True), False
            connection.execute('INSERT INTO writing_advice_history VALUES(?,?,?,?,?,?,?,?,?,?,NULL)',
                (str(owner), identifier, fields['title'] or fields['direction'] or fields.get('completed_work', '').strip()[:48], fields['discipline'], fields['direction'],
                 fields.get('stage', ''), result['generated_at'], datetime.now(timezone.utc).isoformat(), encoded, digest))
            row = connection.execute('SELECT * FROM writing_advice_history WHERE owner=? AND id=?', (str(owner), identifier)).fetchone()
        return self._public(row, True), True

    def catalog(self, owner, args):
        if set(args) - {'q', 'stage', 'page', 'page_size'}:
            raise ValueError('建议历史筛选字段不正确。')
        query, stage = args.get('q', '').strip(), args.get('stage', '')
        page, size = int(args.get('page', 1)), int(args.get('page_size', 10))
        if len(query) > 200 or stage not in ('', 'proposal', 'literature', 'draft', 'revision') or not 1 <= page <= 10000 or not 1 <= size <= 50:
            raise ValueError('建议历史筛选参数不正确。')
        where, values = 'owner=? AND deleted_at IS NULL', [str(owner)]
        if query:
            where += " AND instr(lower(title || ' ' || discipline || ' ' || direction),lower(?))>0"; values.append(query)
        if stage:
            where += ' AND stage=?'; values.append(stage)
        with self.connect() as connection:
            total = connection.execute('SELECT count(*) FROM writing_advice_history WHERE ' + where, values).fetchone()[0]
            page = min(page, max(1, (total + size - 1) // size))
            rows = connection.execute('SELECT * FROM writing_advice_history WHERE ' + where +
                ' ORDER BY saved_at DESC,id DESC LIMIT ? OFFSET ?', (*values, size, (page - 1) * size)).fetchall()
        return {'items': [self._public(row) for row in rows], 'total': total, 'page': page, 'page_size': size}

    def get(self, owner, identifier):
        if not isinstance(identifier, str) or not IDENTIFIER.fullmatch(identifier):
            return None
        with self.connect() as connection:
            row = connection.execute('SELECT * FROM writing_advice_history WHERE owner=? AND id=? AND deleted_at IS NULL',
                                     (str(owner), identifier)).fetchone()
        return self._public(row, True) if row else None

    def remove(self, owner, identifier):
        if not isinstance(identifier, str) or not IDENTIFIER.fullmatch(identifier):
            return False
        with self.connect() as connection:
            row = connection.execute('SELECT deleted_at FROM writing_advice_history WHERE owner=? AND id=?',
                                     (str(owner), identifier)).fetchone()
            if not row:
                return False
            # Keep only a tombstone so a delayed save cannot resurrect deleted content.
            connection.execute('''UPDATE writing_advice_history SET title='',discipline='',direction='',stage='',
                generated_at='',saved_at='',snapshot_json=NULL,snapshot_sha256='',deleted_at=coalesce(deleted_at,?)
                WHERE owner=? AND id=?''', (datetime.now(timezone.utc).isoformat(), str(owner), identifier))
        return True

    def discussion_result(self, owner, identifier, receipt=None):
        """Read a saved or signed unsaved version; a tombstone always takes precedence."""
        if not isinstance(identifier, str) or not IDENTIFIER.fullmatch(identifier):
            return None
        with self.connect() as connection:
            row = connection.execute('SELECT * FROM writing_advice_history WHERE owner=? AND id=?',
                                     (str(owner), identifier)).fetchone()
            if row:
                return None if row['deleted_at'] is not None else self._public(row, True)['result']
        if receipt:
            try:
                actual, snap = _receipt(owner, receipt)
            except AdviceHistoryProblem:
                return None
            if actual == identifier:
                return {**snap['result'], 'fields':snap['fields'], 'generation_id':actual}
        return None

"""Persistent, owner-scoped conversations separate from authentication sessions."""

import json
import time
from pathlib import Path
from uuid import uuid4

from flask import Blueprint, g, jsonify, request, session
from flask_security import auth_required, current_user
from agent.task_store import AgentTaskStore
from agent.role_policy import normalize_role, allowed_intents
from agent.paper_tasks import FOCUS, SELECTED, TASKS, TASK_ATTACHMENT, paper_task_data, project_task
from agent.request_activity import request_activity
from agent.result_context import HISTORY_CHECK_LIMIT
from agent.scope_proposal import SCOPE_LABELS, SCOPE_PROPOSAL, current_scope_proposal

conversation_bp = Blueprint('agent_conversations', __name__, url_prefix='/conversations')

_CONFIRMED_RESULT_ROWS = """FROM agent_conversations c JOIN agent_messages m ON m.conversation=c.id
    JOIN json_each(m.body, '$.result_binding.runs') b
    JOIN agent_tool_runs t ON t.task_id=b.value AND t.action=b.key
        AND t.file_id=json_extract(m.body, '$.result_binding.file_id')
    JOIN agent_requests r ON r.task_id=t.task_id AND r.owner_id=c.owner
    WHERE c.owner=? AND c.role=? AND m.speaker='agent'
        AND t.status='succeeded' AND t.action IN ('format_check','term_check')"""


class ConversationStore(AgentTaskStore):
    def __init__(self, path=None):
        super().__init__(path)
        with self._connect() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS agent_conversations (
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, role TEXT NOT NULL, title TEXT NOT NULL,
                state TEXT NOT NULL, updated REAL NOT NULL, busy TEXT)''')
            db.execute('''CREATE TABLE IF NOT EXISTS agent_messages (
                conversation TEXT NOT NULL, request_id TEXT NOT NULL, speaker TEXT NOT NULL,
                body TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY(conversation,request_id,speaker))''')

    def create(self, owner, role):
        key = uuid4().hex
        with self._connect() as db:
            db.execute('INSERT INTO agent_conversations VALUES (?,?,?,?,?,?,NULL)',
                       (key, str(owner), role, '新对话', '{}', time.time()))
        return key

    def get(self, owner, role, key):
        with self._connect() as db:
            row = db.execute('SELECT * FROM agent_conversations WHERE id=? AND owner=? AND role=?',
                             (key, str(owner), role)).fetchone()
        if not row:
            raise ValueError('对话不存在或不属于当前账号及角色。')
        return dict(row)

    def catalog(self, owner, role):
        with self._connect() as db:
            rows = db.execute('SELECT id,title,updated,busy FROM agent_conversations WHERE owner=? AND role=? ORDER BY updated DESC LIMIT 50',
                              (str(owner), role)).fetchall()
        return [dict(row) for row in rows]

    def messages(self, owner, role, key):
        self.get(owner, role, key)
        with self._connect() as db:
            rows = db.execute('SELECT speaker,body,at,request_id FROM agent_messages WHERE conversation=? ORDER BY at DESC LIMIT 100', (key,)).fetchall()
        return [{**dict(row), 'body': json.loads(row['body'])} for row in reversed(rows)]

    def last_format_page(self, owner, role, key, reference):
        with self._connect() as db:
            row = db.execute("""SELECT a.body, json_extract(u.body, '$.text') AS question
                FROM agent_conversations c JOIN agent_messages a ON a.conversation=c.id
                JOIN agent_messages u ON u.conversation=c.id AND u.request_id=a.request_id AND u.speaker='user'
                WHERE c.owner=? AND c.role=? AND c.id=? AND a.speaker='agent'
                ORDER BY a.at DESC, a.rowid DESC LIMIT 1""", (str(owner), role, key)).fetchone()
        body = json.loads(row['body']) if row else {}
        if (body.get('report_run') == reference and body.get('routed_by') == 'single_report_read'
                and body.get('success') is True and body.get('read_only_reference') is True):
            return {'cursor': body.get('format_page'), 'question': row['question'], 'answer': body.get('answer', '')}

    def last_advice_chapters(self, owner, role, key, version):
        with self._connect() as db:
            row = db.execute("""SELECT json_extract(m.body,'$.advice_focus') FROM agent_messages m
                JOIN agent_conversations c ON c.id=m.conversation
                WHERE c.owner=? AND c.role=? AND c.id=? AND m.speaker='agent'
                ORDER BY m.at DESC, m.rowid DESC LIMIT 1""", (str(owner), role, key)).fetchone()
        focus = json.loads(row[0]) if row and row[0] else {}
        return focus.get('chapters', []) if focus.get('version') == version else []

    def task_turns(self, owner, role, key, paper_task_id):
        self.get(owner, role, key)
        with self._connect() as db:
            rows = db.execute("""SELECT a.request_id,
                    substr(json_extract(u.body, '$.text'), 1, 120) AS user,
                    substr(json_extract(a.body, '$.answer'), 1, 180) AS agent
                FROM agent_conversations c JOIN agent_messages a ON a.conversation=c.id
                JOIN agent_messages u ON u.conversation=a.conversation AND u.request_id=a.request_id
                WHERE c.id=? AND c.owner=? AND c.role=? AND a.speaker='agent' AND u.speaker='user'
                    AND json_extract(a.body, '$.execution.target.paper_task_id')=?
                ORDER BY u.at DESC, u.rowid DESC LIMIT 2""",
                (key, str(owner), role, paper_task_id)).fetchall()
        return [dict(row) for row in reversed(rows)]

    def summary_batch(self, owner, role, key, after_sequence=0):
        from agent.context_summary import ANSWER_LIMIT, MAX_BATCH, USER_LIMIT
        from agent.task_context import MAX_CONTEXT_TURNS

        self.get(owner, role, key)
        with self._connect() as db:
            rows = db.execute("""WITH pairs AS (
                SELECT u.rowid AS sequence, u.request_id,
                    substr(json_extract(u.body, '$.text'), 1, ?) AS user,
                    substr(coalesce(json_extract(a.body, '$.answer'), ''), 1, ?) AS agent,
                    length(json_extract(u.body, '$.text'))>? OR length(json_extract(a.body, '$.answer'))>? AS truncated,
                    json_extract(a.body, '$.execution.target.paper_task_id') AS paper_task_id,
                    CASE WHEN json_extract(a.body, '$.intent')='result_followup' THEN
                        (SELECT CASE WHEN count(DISTINCT json_extract(p.value, '$.file_id'))=1
                            THEN min(json_extract(p.value, '$.file_id')) END
                         FROM json_each(a.body, '$.tool_result.detail_pages') p)
                    ELSE coalesce(json_extract(a.body, '$.execution.target.file_id'),
                        json_extract(a.body, '$.result_binding.file_id'), json_extract(r.file_json, '$.file_id')) END AS file_id
                FROM agent_conversations c JOIN agent_messages u ON u.conversation=c.id
                JOIN agent_messages a ON a.conversation=u.conversation AND a.request_id=u.request_id
                LEFT JOIN agent_requests r ON r.owner_id=c.owner AND r.request_id=u.request_id
                    AND r.task_id=json_extract(a.body, '$.task_id')
                WHERE c.id=? AND c.owner=? AND c.role=? AND u.speaker='user' AND a.speaker='agent'
                ), older AS (SELECT * FROM pairs ORDER BY sequence DESC LIMIT -1 OFFSET ?)
                SELECT * FROM older WHERE sequence>? ORDER BY sequence LIMIT ?""",
                (USER_LIMIT, ANSWER_LIMIT, USER_LIMIT, ANSWER_LIMIT, key, str(owner), role,
                 MAX_CONTEXT_TURNS, after_sequence, MAX_BATCH)).fetchall()
        return [{**dict(row), "truncated": bool(row["truncated"])} for row in rows]

    def summary_sources(self, owner, role, key, summary):
        self.get(owner, role, key)
        ids = sorted({row["request_id"] for item in summary["items"] for row in item["sources"]})
        if not ids:
            return []
        with self._connect() as db:
            rows = db.execute("""SELECT m.request_id,m.speaker,
                    substr(CASE WHEN m.speaker='user' THEN json_extract(m.body, '$.text')
                           ELSE json_extract(m.body, '$.answer') END, 1, 6000) AS text,
                    length(CASE WHEN m.speaker='user' THEN json_extract(m.body, '$.text')
                           ELSE json_extract(m.body, '$.answer') END)>6000 AS truncated
                FROM agent_messages m JOIN agent_conversations c ON c.id=m.conversation
                WHERE c.id=? AND c.owner=? AND c.role=? AND m.request_id IN ("""
                + ','.join('?' for _ in ids) + ") ORDER BY m.at,m.rowid", (key, str(owner), role, *ids)).fetchall()
        return [{**dict(row), "truncated": bool(row["truncated"])} for row in rows]

    def request_conversation(self, owner, role, key, request_id):
        with self._connect() as db:
            rows = db.execute("SELECT DISTINCT c.* FROM agent_messages m JOIN agent_conversations c ON c.id=m.conversation "
                              "WHERE c.owner=? AND m.request_id=? AND m.speaker='user' LIMIT 2",
                              (str(owner), request_id)).fetchall()
        if len(rows) != 1 or rows[0]['id'] != key or rows[0]['role'] != role:
            return None
        return dict(rows[0])

    def read_request_activity(self, owner, role, key, request_id):
        with self._connect() as db:
            db.execute("BEGIN")
            rows = db.execute("""SELECT c.id, c.role, r.task_id, r.status, r.file_json, p.plan_json
                FROM agent_messages m JOIN agent_conversations c ON c.id=m.conversation
                JOIN agent_requests r ON r.owner_id=c.owner AND r.request_id=m.request_id
                LEFT JOIN agent_check_plans p ON p.task_id=r.task_id
                WHERE c.owner=? AND m.request_id=? AND m.speaker='user' LIMIT 2""",
                (str(owner), request_id)).fetchall()
            if len(rows) != 1 or rows[0]['id'] != key or rows[0]['role'] != role:
                return None
            row = rows[0]
            tools = db.execute("SELECT action,file_id,status FROM agent_tool_runs WHERE task_id=? ORDER BY updated_at",
                               (row['task_id'],)).fetchall()
            plan = json.loads(row['plan_json']) if row['plan_json'] else None
            file = json.loads(row['file_json']) if row['file_json'] else None
            return request_activity(row['status'], plan, tools, role, file)

    def result_history(self, owner, role, key, limit=HISTORY_CHECK_LIMIT, run_id=None):
        with self._connect() as db:
            rows = db.execute(f"""SELECT DISTINCT t.task_id, t.file_id, t.action, t.updated_at,
                        json_extract(r.file_json, '$.title') AS title
                {_CONFIRMED_RESULT_ROWS} AND c.id=? AND (? IS NULL OR t.task_id=?)
                ORDER BY r.created_at DESC, r.rowid DESC, t.action
                LIMIT ?""", (str(owner), role, key, run_id, run_id, limit + 1 if limit is not None else -1)).fetchall()
        runs = {}
        for row in rows[:limit]:
            entry = runs.setdefault(row['task_id'], {'run_id': row['task_id'], 'file_id': row['file_id'],
                'title': (row['title'] or '')[:160], 'updated_at': row['updated_at'], 'checks': []})
            entry['checks'].append(row['action'])
        return list(runs.values()), limit is not None and len(rows) > limit

    def reference_results(self, owner, role, key, query, offset, limit=15):
        self.get(owner, role, key)
        with self._connect() as db:
            rows = db.execute(f"""SELECT c.id AS conversation_id, c.title AS conversation_title, t.task_id AS run_id,
                        t.file_id, json_extract(r.file_json, '$.title') AS title,
                        MAX(t.updated_at) AS updated_at, group_concat(DISTINCT t.action) AS checks
                {_CONFIRMED_RESULT_ROWS} AND c.id<>?
                    AND (?='' OR instr(lower(coalesce(json_extract(r.file_json, '$.title'), '')), lower(?))>0
                              OR instr(lower(c.title), lower(?))>0)
                GROUP BY c.id,t.task_id,t.file_id
                ORDER BY r.created_at DESC,r.rowid DESC,c.id
                LIMIT ? OFFSET ?""", (str(owner), role, key, query, query, query, limit + 1, offset)).fetchall()
        return [{**dict(row), 'title': (row['title'] or '')[:160], 'checks': sorted(row['checks'].split(','))}
                for row in rows[:limit]], len(rows) > limit

    def get_reference_result(self, owner, role, key, source, run_id):
        if source == key:
            raise ValueError('请在原对话内直接查询这条记录。')
        self.get(owner, role, key)
        rows, _ = self.result_history(owner, role, source, limit=None, run_id=run_id)
        if len(rows) != 1:
            raise ValueError('引用的检测不存在或不可访问。')
        return {**rows[0], 'conversation_id': source}

    def begin(self, owner, role, key, request_id, message, filenames):
        self.get(owner, role, key)
        with self._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            changed = db.execute('UPDATE agent_conversations SET busy=? WHERE id=? AND owner=? AND role=? AND busy IS NULL',
                                 (request_id, key, str(owner), role)).rowcount
            if not changed:
                raise ValueError('该对话仍有请求在处理，请先查询原请求进度。')
            state = json.loads(db.execute('SELECT state FROM agent_conversations WHERE id=?', (key,)).fetchone()['state'])
            proposal = state.get(SCOPE_PROPOSAL)
            if proposal and proposal['source_request_id'] != request_id:
                state.pop(SCOPE_PROPOSAL)
                db.execute('UPDATE agent_conversations SET state=? WHERE id=?',
                           (json.dumps(state, ensure_ascii=False), key))
            db.execute('INSERT OR IGNORE INTO agent_messages VALUES (?,?,?,?,?)',
                       (key, request_id, 'user', json.dumps({'text': message, 'files': filenames}, ensure_ascii=False), time.time()))
        return state

    def begin_scope_confirmation(self, owner, role, key, confirmation_id, action):
        fingerprint = f'{role}:{key}:{action}'
        with self._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT state,busy FROM agent_conversations WHERE id=? AND owner=? AND role=?',
                             (key, str(owner), role)).fetchone()
            if not row:
                raise ValueError('对话不存在或不属于当前账号及角色。')
            state = json.loads(row['state'])
            prior = db.execute("SELECT task_id,fingerprint FROM agent_requests WHERE owner_id=? AND request_id=?",
                               (str(owner), confirmation_id)).fetchone()
            if prior:
                if prior['fingerprint'] != fingerprint:
                    raise ValueError('这次范围变更已处理或不属于此对话。')
                return state, prior['task_id'], None
            if row['busy']:
                raise ValueError('该对话仍有请求在处理，请先查询原请求进度。')
            proposal = current_scope_proposal(state, state.get(TASKS) or {})
            if not proposal or proposal['id'] != confirmation_id:
                raise ValueError('这次范围变更已失效，请在当前对话重新发起。')
            task_id, _ = self._claim_request(db, owner, confirmation_id, fingerprint)
            state.pop(SCOPE_PROPOSAL)
            body = {'text': SCOPE_LABELS[action], 'files': [proposal['file']['title']] if action == 'accept' else []}
            db.execute('INSERT INTO agent_messages VALUES (?,?,?,?,?)',
                       (key, confirmation_id, 'user', json.dumps(body, ensure_ascii=False), time.time()))
            db.execute('UPDATE agent_conversations SET state=?,busy=? WHERE id=?',
                       (json.dumps(state, ensure_ascii=False), confirmation_id, key))
        return state, task_id, proposal

    def finish(self, owner, role, key, request_id, response, recovered=False):
        with self._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT busy FROM agent_conversations WHERE id=? AND owner=? AND role=?',
                             (key, str(owner), role)).fetchone()
            if not row:
                raise ValueError('对话不存在或不属于当前账号及角色。')
            if row['busy'] != request_id and not recovered:
                return
            user_message = db.execute("SELECT at FROM agent_messages WHERE conversation=? AND request_id=? AND speaker='user'",
                                      (key, request_id)).fetchone()
            if not user_message:
                return
            existing = db.execute("SELECT at FROM agent_messages WHERE conversation=? AND request_id=? AND speaker='agent'",
                                  (key, request_id)).fetchone()
            message_at = time.time()
            if existing:
                message_at = existing['at']
            elif recovered:
                message_at = user_message['at'] + 0.000001
            db.execute('INSERT OR REPLACE INTO agent_messages VALUES (?,?,?,?,?)',
                       (key, request_id, 'agent', json.dumps(response, ensure_ascii=False), message_at))
            if row['busy'] != request_id:
                latest = db.execute("SELECT request_id FROM agent_messages WHERE conversation=? AND speaker='user' ORDER BY at DESC LIMIT 1",
                                    (key,)).fetchone()
                if row['busy'] is None and latest and latest['request_id'] == request_id:
                    db.execute('UPDATE agent_conversations SET state=? WHERE id=?',
                               (json.dumps(capture_state(), ensure_ascii=False), key))
                return
            db.execute('UPDATE agent_conversations SET state=?,busy=NULL,updated=?,title=CASE WHEN title=? THEN ? ELSE title END WHERE id=? AND owner=? AND role=? AND busy=?',
                       (json.dumps(capture_state(), ensure_ascii=False), time.time(), '新对话',
                        response.get('conversation_title', '') or _first_title(key, db), key, str(owner), role, request_id))

    def save_state(self, owner, role, key, previous=None):
        with self._connect() as db:
            return bool(db.execute('UPDATE agent_conversations SET state=?,updated=? '
                                   'WHERE id=? AND owner=? AND role=? AND busy IS NULL AND (? IS NULL OR state=?)',
                                   (json.dumps(capture_state(), ensure_ascii=False), time.time(),
                                    key, str(owner), role, previous, previous)).rowcount)

    def edit_idle_state(self, owner, role, key, edit):
        with self._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT state,busy FROM agent_conversations WHERE id=? AND owner=? AND role=?',
                             (key, str(owner), role)).fetchone()
            if not row:
                raise ValueError('对话不存在或不属于当前账号及角色。')
            if row['busy']:
                raise ValueError('该对话仍有请求在处理，请等待完成后再操作待办。')
            state = json.loads(row['state'])
            edit(state)
            state.pop(SCOPE_PROPOSAL, None)
            db.execute('UPDATE agent_conversations SET state=? WHERE id=? AND owner=? AND role=?',
                       (json.dumps(state, ensure_ascii=False), key, str(owner), role))
        return state

    def delete(self, owner, role, key):
        with self._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT busy FROM agent_conversations WHERE id=? AND owner=? AND role=?',
                             (key, str(owner), role)).fetchone()
            if not row:
                raise ValueError('对话不存在或不属于当前账号及角色。')
            if row['busy']:
                raise ValueError('该对话仍有请求在处理，请等待回复或确认原请求进度后再删除。')
            # Business files, reports and task journals have their own lifecycle.
            db.execute('DELETE FROM agent_messages WHERE conversation=?', (key,))
            db.execute('DELETE FROM agent_conversations WHERE id=? AND owner=? AND role=?',
                       (key, str(owner), role))


def _first_title(key, db):
    row = db.execute("SELECT body FROM agent_messages WHERE conversation=? AND speaker='user' ORDER BY at LIMIT 1", (key,)).fetchone()
    return (json.loads(row['body']).get('text') or '论文对话')[:28] if row else '论文对话'


def capture_state():
    return {key: value for key, value in session.items() if key.startswith('agent_') and key != 'agent_conversation_id'}


def restore_state(state, key):
    for name in list(session):
        if name.startswith('agent_'):
            session.pop(name, None)
    session.update(state)
    session['agent_conversation_id'] = key


def identity():
    role = normalize_role([r.name for r in current_user.roles])
    if not allowed_intents(role):
        raise ValueError('当前角色没有对话访问权限。')
    return current_user.id, role


def _conversation_paper_tasks(store, owner, role, key):
    return paper_task_data(json.loads(store.get(owner, role, key)['state']))


@conversation_bp.get('/<key>/paper-tasks')
@auth_required()
def list_paper_tasks(key):
    try:
        owner, role = identity()
        return jsonify({'success': True, 'data': _conversation_paper_tasks(ConversationStore(), owner, role, key)})
    except ValueError as exc:
        return jsonify({'success': False, 'message': str(exc)}), 409


@conversation_bp.get('/<key>/context-summary')
@auth_required()
def read_context_summary(key):
    from agent.context_summary import SUMMARY_KEY, saved_summary

    try:
        owner, role = identity()
        store = ConversationStore()
        state = json.loads(store.get(owner, role, key)['state'])
        digest = saved_summary(state.get(SUMMARY_KEY), key)
        sources = store.summary_sources(owner, role, key, digest) if digest else []
    except ValueError:
        return jsonify({'success': False, 'message': '当前对话不可访问。'}), 404
    return jsonify({'success': True, 'data': {'summary': digest, 'sources': sources}})


@conversation_bp.get('/<key>/reference-results')
@auth_required()
def list_reference_results(key):
    query = request.args.get('q', '').strip()
    offset = request.args.get('offset', 0, type=int)
    if len(query) > 160 or not 0 <= offset <= 100000:
        return jsonify({'success': False, 'message': '检测记录查询参数不正确。'}), 400
    try:
        owner, role = identity()
        rows, more = ConversationStore().reference_results(owner, role, key, query, offset)
    except ValueError:
        return jsonify({'success': False, 'message': '当前对话不可访问。'}), 404
    return jsonify({'success': True, 'data': {'items': rows, 'next_offset': offset + len(rows) if more else None}})


@conversation_bp.post('/<key>/paper-task-selection')
@auth_required()
def select_paper_task(key):
    data = request.get_json(silent=True)
    if (not isinstance(data, dict) or set(data) != {'task_id'}
            or (data['task_id'] is not None and not isinstance(data['task_id'], str))):
        return jsonify({'success': False, 'message': '待办编号不正确。'}), 400
    task_id = data['task_id']

    def edit(state):
        tasks = state.get(TASKS) or {}
        if task_id is not None:
            if task_id not in tasks:
                raise ValueError('该待办已完成、已取消或不属于此对话。')
            row = tasks[task_id]
            if row['file']:
                from models import FormatCheckFile, db
                record = db.session.get(FormatCheckFile, row['file']['file_id'])
                if not record or not record.temp_file_path or not Path(record.temp_file_path).is_file():
                    pending = row['pending']
                    pending['missing_slots'] = list(dict.fromkeys(['file', *pending.get('missing_slots', [])]))
                    row.update(file=None, status='awaiting_input', unfinished_id=None)
            project_task(state, task_id, row)
            state[SELECTED] = task_id
            state.pop('agent_active_pdf', None)
        else:
            selected = state.pop(SELECTED, None)
            if selected is not None and state.get(FOCUS) == selected:
                project_task(state, None, None)
        state.pop(TASK_ATTACHMENT, None)
        state.pop('agent_latest_task_id', None)
        state['agent_file_selection_changed'] = True

    try:
        owner, role = identity()
        state = ConversationStore().edit_idle_state(owner, role, key, edit)
        restore_state(state, key)
        return jsonify({'success': True, 'data': paper_task_data(state)})
    except ValueError as exc:
        return jsonify({'success': False, 'message': str(exc)}), 409


@conversation_bp.delete('/<key>/paper-tasks/<task_id>')
@auth_required()
def cancel_paper_task(key, task_id):
    def edit(state):
        tasks = state.get(TASKS) or {}
        if task_id not in tasks:
            raise ValueError('该待办已完成、已取消或不属于此对话。')
        tasks.pop(task_id)
        if state.get(SELECTED) == task_id:
            state.pop(SELECTED, None)
        if (state.get(TASK_ATTACHMENT) or {}).get('task_id') == task_id:
            state.pop(TASK_ATTACHMENT, None)
        if state.get(FOCUS) == task_id:
            project_task(state, None, None)
            state.pop('agent_latest_task_id', None)
            state['agent_file_selection_changed'] = True

    try:
        owner, role = identity()
        state = ConversationStore().edit_idle_state(owner, role, key, edit)
        restore_state(state, key)
        return jsonify({'success': True, 'data': paper_task_data(state)})
    except ValueError as exc:
        return jsonify({'success': False, 'message': str(exc)}), 409


@conversation_bp.route('', methods=['GET', 'POST'])
@auth_required()
def conversations():
    try:
        owner, role = identity()
        store = ConversationStore()
        current = session.get('agent_conversation_id')
        if request.method == 'GET' and request.args.get('active_id'):
            current = request.args['active_id']
            target = store.get(owner, role, current)
            restore_state(json.loads(target['state']), current)
        if request.method == 'POST':
            if current and store.get(owner, role, current)['busy']:
                raise ValueError('当前对话仍在处理，暂不能切换。')
            current = store.create(owner, role)
            restore_state({}, current)
        rows = store.catalog(owner, role)
        if not current or not any(r['id'] == current for r in rows):
            current = rows[0]['id'] if rows else store.create(owner, role)
            restore_state(json.loads(store.get(owner, role, current)['state']), current)
            rows = store.catalog(owner, role)
        return jsonify({'success': True, 'data': {'active_id': current, 'conversations': rows,
                                                 **_conversation_paper_tasks(store, owner, role, current),
                                                 'messages': store.messages(owner, role, current)}})
    except ValueError as exc:
        return jsonify({'success': False, 'message': str(exc)}), 409


@conversation_bp.route('/<key>/activate', methods=['POST'])
@auth_required()
def activate_conversation(key):
    try:
        owner, role = identity()
        store = ConversationStore()
        current = session.get('agent_conversation_id')
        if current and store.get(owner, role, current)['busy']:
            raise ValueError('当前对话仍在处理，暂不能切换。')
        target = store.get(owner, role, key)
        restore_state(json.loads(target['state']), key)
        return jsonify({'success': True, 'data': {'active_id': key, 'messages': store.messages(owner, role, key),
                                                 **paper_task_data(json.loads(target['state']))}})
    except ValueError as exc:
        return jsonify({'success': False, 'message': str(exc)}), 409


@conversation_bp.route('/<key>', methods=['DELETE'])
@auth_required()
def delete_conversation(key):
    try:
        owner, role = identity()
        store = ConversationStore()
        current = request.headers.get('X-Agent-Conversation') or session.get('agent_conversation_id')
        store.delete(owner, role, key)
        rows = store.catalog(owner, role)
        if not current or current == key:
            current = rows[0]['id'] if rows else store.create(owner, role)
            restore_state(json.loads(store.get(owner, role, current)['state']), current)
        else:
            try:
                store.get(owner, role, current)
            except ValueError:
                current = rows[0]['id'] if rows else store.create(owner, role)
                restore_state(json.loads(store.get(owner, role, current)['state']), current)
        return jsonify({'success': True, 'data': {'active_id': current,
            **_conversation_paper_tasks(store, owner, role, current),
            'conversations': store.catalog(owner, role), 'messages': store.messages(owner, role, current)}})
    except ValueError as exc:
        return jsonify({'success': False, 'message': str(exc)}), 409


@conversation_bp.before_app_request
def explicit_file_context():
    if not request.path.startswith('/api/agent/') or not request.headers.get('X-Agent-Conversation'):
        return None
    if not current_user.is_authenticated:
        return None
    try:
        owner, role = identity()
        key = request.headers['X-Agent-Conversation']
        target = ConversationStore().get(owner, role, key)
        if request.path.endswith('/current-file'):
            if target['busy'] and request.method in {'PUT', 'DELETE'}:
                raise ValueError('该对话仍在处理，暂不能切换论文。')
            restore_state(json.loads(target['state']), key)
            g.agent_file_previous_state = target['state']
        elif request.endpoint in {'agent.request_status', 'agent.task_status'}:
            restore_state(json.loads(target['state']), key)
    except ValueError as exc:
        return jsonify({'success': False, 'message': str(exc)}), 409

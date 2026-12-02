"""Owner-scoped staged uploads and durable asynchronous work references."""

import json
import time
from uuid import uuid4

from agent.task_store import AgentTaskStore


class WorkStore(AgentTaskStore):
    def __init__(self, path=None):
        super().__init__(path)
        with self._connect() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS agent_work (
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, kind TEXT NOT NULL,
                files TEXT NOT NULL, consent INTEGER NOT NULL DEFAULT 0,
                state TEXT NOT NULL, batch_id INTEGER, result TEXT,
                created REAL NOT NULL, updated REAL NOT NULL)''')
            db.execute('''CREATE TABLE IF NOT EXISTS agent_pdf_remote (
                job_id TEXT PRIMARY KEY, owner TEXT NOT NULL, remote_id TEXT NOT NULL,
                service_id TEXT NOT NULL, content_list TEXT)''')

    def stage(self, owner, kind, files, consent=False):
        token, now = uuid4().hex, time.time()
        with self._connect() as db:
            db.execute('INSERT INTO agent_work VALUES (?,?,?,?,?,?,NULL,NULL,?,?)',
                       (token, str(owner), kind, json.dumps(files, ensure_ascii=False), int(consent), 'staged', now, now))
        return self.get(token, owner)

    def get(self, token, owner):
        with self._connect() as db:
            row = db.execute('SELECT * FROM agent_work WHERE id=? AND owner=?', (token, str(owner))).fetchone()
        if not row:
            raise ValueError('未找到当前账号的附件或任务。')
        result = dict(row)
        result['files'] = json.loads(result['files'])
        result['result'] = json.loads(result['result']) if result['result'] else None
        return result

    def claim(self, token, owner):
        with self._connect() as db:
            count = db.execute("UPDATE agent_work SET state='starting', updated=? WHERE id=? AND owner=? AND state='staged'",
                               (time.time(), token, str(owner))).rowcount
        return count == 1

    def update(self, token, owner, state, result=None, batch_id=None):
        with self._connect() as db:
            db.execute('UPDATE agent_work SET state=?, result=?, batch_id=COALESCE(?,batch_id), updated=? WHERE id=? AND owner=?',
                       (state, json.dumps(result, ensure_ascii=False) if result is not None else None,
                        batch_id, time.time(), token, str(owner)))

    def public(self, token, owner):
        work = self.get(token, owner)
        return {'job_id': work['id'], 'kind': work['kind'], 'status': work['state'], 'batch_id': work['batch_id'],
                'files': [f['name'] for f in work['files']], 'extraction_consent': bool(work['consent']),
                'result': work['result'], 'updated_at': work['updated']}

    def bind_pdf_remote(self, token, owner, remote_id, service_id):
        with self._connect() as db:
            db.execute('''INSERT INTO agent_pdf_remote (job_id, owner, remote_id, service_id)
                          SELECT id, owner, ?, ? FROM agent_work
                          WHERE id=? AND owner=? AND kind='pdf_extract' AND consent=1 AND state='running' ''',
                       (remote_id, service_id, token, str(owner)))
            if not db.execute('SELECT changes()').fetchone()[0]:
                raise ValueError('PDF extraction is not authorized.')

    def pdf_remote(self, token, owner):
        with self._connect() as db:
            row = db.execute('SELECT * FROM agent_pdf_remote WHERE job_id=? AND owner=?', (token, str(owner))).fetchone()
        return dict(row) if row else None

    def save_pdf_content(self, token, owner, relative_path):
        with self._connect() as db:
            db.execute('UPDATE agent_pdf_remote SET content_list=? WHERE job_id=? AND owner=?',
                       (relative_path, token, str(owner)))

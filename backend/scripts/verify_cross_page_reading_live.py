"""Follow one existing student chat across three real, immutable reading fixtures."""
import hashlib
import json
import os
import socket
import sqlite3
import subprocess
import threading
import time
from contextlib import closing
from pathlib import Path
from tempfile import mkdtemp
from urllib.request import urlopen

from serve_agent_acceptance import BACKEND, create_app


def readonly(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True))


def backup(source, destination):
    with readonly(source) as src, closing(sqlite3.connect(destination)) as dst:
        src.backup(dst)


def main():
    from flask import abort, request
    from blueprints.paper_checks import paper_checks_bp
    from blueprints.writing_requirements import writing_requirements_bp
    from models import User
    from services.knowledge_papers import DEFAULT_ROOT
    from services.writing_advice_history import WritingAdviceHistory
    from werkzeug.serving import make_server

    history = BACKEND / 'temp/single_report_live_20261115_5f81a730'
    report = next(r['id'] for r in json.loads((history / 'rounds.json').read_text(encoding='utf-8'))['evidence']
                  if r['source'] == 'first-history' and r['kind'] == 'format')
    version = '1b44ecab0e834c39af640360337dbb14'
    paper = 'dhu-master-2025-shenzijian'
    question = '这份的依据是什么？'
    root = Path(mkdtemp(dir=BACKEND / 'temp', prefix='cross_page_reading_'))
    print('Artifacts:', root, flush=True)
    with closing(socket.socket()) as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    base = f'http://127.0.0.1:{port}'
    app = create_app(root, base)
    app.register_blueprint(paper_checks_bp)
    app.register_blueprint(writing_requirements_bp)
    app.config.update(KNOWLEDGE_PAPER_DIR=str(DEFAULT_ROOT), WRITING_DRAFT_DB=str(root / 'draft.sqlite3'),
                      WRITING_EVIDENCE_HISTORY_DB=str(root / 'evidence.sqlite3'))
    backup(history / 'tasks.sqlite3', root / 'tasks.sqlite3')
    backup(BACKEND / 'instance/paper_references.sqlite3', root / 'paper_references.sqlite3')
    with readonly(BACKEND / 'instance/writing_advice_history.sqlite3') as conn:
        advice = conn.execute('SELECT id,title,discipline,direction,stage,generated_at,saved_at,snapshot_json,snapshot_sha256 '
                              'FROM writing_advice_history WHERE id=? AND deleted_at IS NULL', (version,)).fetchone()
    assert advice and advice[1] == '基于时序预测的运维指标异常检测' and json.loads(advice[-2])['fields']['outcome_type'] == 'hybrid'
    assert hashlib.sha256(advice[-2].encode()).hexdigest() == advice[-1]
    with app.app_context():
        student = User.query.filter_by(username='acceptance_student').one()
        with readonly(root / 'tasks.sqlite3') as conn:
            [(conversation,)] = conn.execute('SELECT id FROM agent_conversations WHERE owner=? AND role=?', (str(student.id), 'student')).fetchall()
        with WritingAdviceHistory().connect() as conn:
            conn.execute('INSERT INTO writing_advice_history VALUES(?,?,?,?,?,?,?,?,?,?,NULL)', (student.fs_uniquifier, *advice))

    def state():
        with readonly(root / 'tasks.sqlite3') as conn:
            runs = conn.execute('SELECT * FROM agent_tool_runs ORDER BY task_id,action,file_id').fetchall()
            chats = conn.execute('SELECT id FROM agent_conversations ORDER BY id').fetchall()
            messages = conn.execute('SELECT speaker,body FROM agent_messages WHERE conversation=? ORDER BY rowid', (conversation,)).fetchall()
        with readonly(root / 'writing_advice_history.sqlite3') as conn:
            saved = conn.execute('SELECT id,snapshot_json,snapshot_sha256 FROM writing_advice_history ORDER BY id').fetchall()
        return runs, chats, messages, saved

    before = state()
    assert before[2] and before[0]
    attempts, targets = [], []
    @app.before_request
    def read_only_guard():
        if request.method in ('GET', 'HEAD', 'OPTIONS') or request.path in ('/api/login', '/login'):
            return
        if request.path == '/api/agent/chat' and request.method == 'POST':
            data = request.form if request.form else (request.get_json(silent=True) or {})
            ctx = data.get('page_context', {})
            ws = (json.loads(ctx) if isinstance(ctx, str) else ctx).get('workspace') or {}
            candidates = [ws[k] for k in ('advice_id','knowledge_paper','report_run') if k in ws]
            target = candidates[0] if len(candidates) == 1 else None
            if isinstance(target, dict):
                target = target.get('resource_id')
            if (data.get('message') == question and data.get('conversation_id') == conversation and not request.files
                    and len(targets) < 3 and target == [version, paper, report][len(targets)]):
                targets.append(target)
                return
        attempts.append([request.method, request.path])
        abort(409)

    server = make_server('127.0.0.1', 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    front = BACKEND.parent / 'front/dhu-Journal-app'
    env = dict(os.environ, WORKSPACE_LIVE_FRONT_PORT=str(port), WORKSPACE_LIVE_BACK_PORT=str(server.server_port),
               WORKSPACE_LIVE_BASE=base, WORKSPACE_LIVE_OUTPUT=str(root), REPORT_RUN=report, ADVICE_VERSION=version)
    try:
        with (root / 'vite.log').open('w', encoding='utf-8') as log:
            vite = subprocess.Popen(['node','scripts/serve_workspace_live.cjs'], cwd=front, env=env, stdout=log, stderr=log,
                                    creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            try:
                for _ in range(80):
                    try:
                        with urlopen(base + '/acceptance/health', timeout=1) as response:
                            if json.load(response).get('database') == str(root / 'acceptance.sqlite3'):
                                break
                    except OSError:
                        pass
                    time.sleep(.25)
                else:
                    raise RuntimeError('Isolated frontend not ready')
                subprocess.run(['node','scripts/test_cross_page_reading.cjs'], cwd=front, env=env, check=True, timeout=190)
            finally:
                vite.terminate()
                vite.wait(timeout=15)
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
        after = state()
        audit = dict(conversation=conversation, targets=targets, blocked=attempts, conversations_unchanged=before[1]==after[1],
                     old_messages_unchanged=after[2][:len(before[2])]==before[2], messages=[len(before[2]),len(after[2])],
                     tool_records=[len(before[0]),len(after[0])], tool_records_unchanged=before[0]==after[0],
                     advice_snapshot_unchanged=before[3]==after[3])
        (root / 'audit.json').write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(audit, ensure_ascii=False), flush=True)
    assert not attempts and targets == [version, paper, report] and before[0:2] == after[0:2] and before[3] == after[3]
    assert before[2] == after[2][:-6] and [r[0] for r in after[2][-6:]] == ['user','agent']*3
    assert all(json.loads(body)['text'] == question for _, body in after[2][-6::2])


if __name__ == '__main__':
    main()

"""Exercise the browser and live Core with a read-only copy of the saved hybrid operations example."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import threading
import time
from urllib.request import urlopen

from serve_agent_acceptance import BACKEND, create_app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', required=True)
    parser.add_argument('--front-port', default=5188, type=int)
    parser.add_argument('--screenshot', type=Path)
    parser.add_argument('--navigation-only', action='store_true', help='Exercise the chapter and evidence links without a model call.')
    args = parser.parse_args()
    from blueprints.writing_requirements import writing_requirements_bp
    from flask import abort, request
    from models import User, db as orm
    from services.writing_advice_history import WritingAdviceHistory
    from werkzeug.serving import make_server

    front = BACKEND.parent / 'front' / 'dhu-Journal-app'
    origin = f'http://127.0.0.1:{args.front_port}'
    source = (BACKEND / 'instance' / 'writing_advice_history.sqlite3').as_uri() + '?mode=ro'
    with sqlite3.connect(source, uri=True) as db:
        row = db.execute('SELECT id,title,discipline,direction,stage,generated_at,saved_at,snapshot_json,snapshot_sha256 '
                         'FROM writing_advice_history WHERE id=? AND deleted_at IS NULL', (args.version,)).fetchone()
    assert row and row[1] == '基于时序预测的运维指标异常检测' and json.loads(row[-2])['fields']['outcome_type'] == 'hybrid'
    assert hashlib.sha256(row[-2].encode('utf-8')).hexdigest() == row[-1]
    (BACKEND / 'temp').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=BACKEND / 'temp', prefix='writing_discussion_') as tmp:
        root = Path(tmp)
        app = create_app(root, origin)
        app.config.update(WRITING_DRAFT_DB=str(root / 'draft.sqlite3'), WRITING_ATTACHMENT_FOLDER=str(root / 'attachments'),
                          WRITING_EVIDENCE_HISTORY_DB=str(root / 'evidence.sqlite3'))
        app.register_blueprint(writing_requirements_bp)
        with app.app_context():
            owner = User.query.filter_by(username='acceptance_student').one().fs_uniquifier
            store = WritingAdviceHistory()
            with store.connect() as db:
                db.execute('INSERT INTO writing_advice_history VALUES(?,?,?,?,?,?,?,?,?,?,NULL)', (owner, *row))
        writes = []

        @app.before_request
        def guard():
            if request.method not in ('GET', 'HEAD', 'OPTIONS') and request.path.startswith('/api/writing-requirements/advice/'):
                writes.append(request.path)
                abort(409)

        server = make_server('127.0.0.1', 0, app, threaded=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        env = dict(os.environ, WORKSPACE_LIVE_FRONT_PORT=str(args.front_port), WORKSPACE_LIVE_BACK_PORT=str(server.server_port),
                   WORKSPACE_LIVE_BASE=origin, ADVICE_VERSION=args.version,
                   ADVICE_NAVIGATION_ONLY='1' if args.navigation_only else '0')
        if args.screenshot:
            args.screenshot.parent.mkdir(parents=True, exist_ok=True)
            env['ADVICE_SCREENSHOT'] = str(args.screenshot.resolve())
        try:
            with subprocess.Popen(['node', 'scripts/serve_workspace_live.cjs'], cwd=front, env=env,
                                  creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as vite:
                try:
                    for _ in range(60):
                        if vite.poll() is not None:
                            raise RuntimeError('Isolated frontend exited')
                        try:
                            with urlopen(origin + '/acceptance/health', timeout=1) as r:
                                if json.load(r).get('database') == str(root / 'acceptance.sqlite3'):
                                    break
                        except OSError:
                            pass
                        time.sleep(.25)
                    else:
                        raise RuntimeError('Isolated frontend did not become ready')
                    subprocess.run(['node', 'scripts/test_writing_discussion_live.cjs'], cwd=front, env=env,
                                   check=True, timeout=175)
                finally:
                    vite.terminate()
        finally:
            server.shutdown()
            thread.join()
            server.server_close()
            with app.app_context():
                orm.session.remove()
                orm.engine.dispose()
        assert not writes, writes
        with store.connect() as db:
            assert [tuple(r) for r in db.execute('SELECT id,snapshot_sha256 FROM writing_advice_history')] == [(row[0], row[-1])]
        print('PASS: no advice preview/generation/save requests; original snapshot checksum unchanged in isolated history.')


if __name__ == '__main__':
    main()

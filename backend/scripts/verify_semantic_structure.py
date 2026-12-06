"""Run the paired draft test through the configured Core. Synthetic materials only."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from http.client import HTTPConnection

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.test_structure_semantic_review import example
from services.structure_semantic_review import evaluate


def main():
    ok = True
    for measured in (True, False):
        reader, advice = example(measured)
        report = evaluate(reader, advice)
        rows = report['findings']
        def supported(row, status, required):
            return row['status'] == status and required <= {p['id'] for p in row['evidence']}
        platform = any(r['axis'] == 'arrangement' and supported(r, 'supported', {'P11'}) and '平台' in (r['topic'] + r['reason']) for r in rows)
        target = any(supported(r, 'supported' if measured else 'gap', {'P3', 'P14'})
                     and r['axis'] == 'validation' and '误报' in (r['topic'] + r['reason']) for r in rows)
        print(json.dumps({'case': '含误报验证' if measured else '未提供误报验证', 'platform_ok': platform,
                          'goal_ok': target, 'report': report}, ensure_ascii=False), flush=True)
        ok &= platform and target
    return 0 if ok else 1


def local_pair():
    from compare_fulltext_outlines import server
    backend = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as tmp, server(Path(tmp) / 'model.log') as model_port, socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
        sock.close()
        os.environ.update(AGENT_CORE_URL=f'http://127.0.0.1:{port}', AGENT_INTERNAL_TOKEN='local-synthetic-only',
                          NO_PROXY='localhost,127.0.0.1', STRUCTURE_REVIEW_SECONDS='150')
        deps = Path.home() / 'Downloads/setup_scripts_windows/setup_scripts_windows/agent-studio/backend/.venv/Lib/site-packages'
        env = dict(os.environ, MODEL_NAME='local-outline', MODEL_PROVIDER='OpenAI', DASHSCOPE_API_KEY='local-only',
                   API_BASE=f'http://127.0.0.1:{model_port}/v1', AGENT_CORE_PORT=str(port), PYTHONPATH=str(deps))
        proc = subprocess.Popen([str(backend.parent / '.venv-agent-tests/Scripts/python.exe'),
                                 str(backend / 'agent_core_service.py')], env=env,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            for _ in range(40):
                with closing(HTTPConnection('127.0.0.1', port, timeout=1)) as conn:
                    try:
                        conn.request('GET', '/health')
                        if conn.getresponse().status == 200:
                            return main()
                    except OSError:
                        pass
                time.sleep(.25)
            raise RuntimeError('Isolated Core did not start')
        finally:
            proc.terminate()
            proc.wait(timeout=15)


if __name__ == '__main__':
    sys.exit(local_pair() if '--local' in sys.argv else main())

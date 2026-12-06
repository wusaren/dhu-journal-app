"""Shared worker adapter for existing standalone and combined numeric checks."""

import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Lock

MAX_PAPER_CHARS = 160000
WORKER = Path(__file__).resolve().parents[2] / 'quinex-tester' / 'numeric_worker.py'
_worker_lock = Lock()


def configured_key():
    return os.getenv('DASHSCOPE_API_KEY') or os.getenv('BAILIAN_API_KEY')


def run_numeric(data):
    if not _worker_lock.acquire(blocking=False):
        return {'success': False, 'message': '已有数值检测在运行，请稍后复检。', 'status': 429}
    try:
        return _run(data)
    finally:
        _worker_lock.release()


def _run(data):
    env = dict(os.environ, PYTHONUTF8='1', PYTHONIOENCODING='utf-8')
    for name in ('PYTHONPATH', 'DASHSCOPE_API_KEY', 'BAILIAN_API_KEY', 'API_KEY'):
        env.pop(name, None)
    if data.get('useLLM'):
        key = configured_key()
        if not key:
            return {'success': False, 'message': '云端语义匹配暂不可用。', 'status': 422}
        env['DASHSCOPE_API_KEY'] = key
    input_keys = ('paperText',) if 'paperText' in data else ('textA', 'textB')
    payload = {name: data[name] for name in (*input_keys, 'language')}
    payload['useLLM'] = data.get('useLLM', False)
    if 'paperText' in payload:
        payload.update({name: data[name] for name in ('chapterOffsets', 'headingOffsets', 'wordTables') if name in data})
    try:
        proc = subprocess.run(
            [sys.executable, str(WORKER)], input=json.dumps(payload, ensure_ascii=False),
            encoding='utf-8', capture_output=True, cwd=str(WORKER.parent), env=env, timeout=280,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        if proc.returncode:
            raise ValueError('Worker failed')
        result = json.loads(proc.stdout)
        if not isinstance(result, dict) or type(result.get('success')) is not bool:
            raise ValueError('Invalid response')
        return result
    except subprocess.TimeoutExpired:
        return {'success': False, 'message': '数值检测超时，请稍后复检。', 'status': 504}
    except (OSError, ValueError):
        return {'success': False, 'message': '无法启动数值检测，请检查本地运行环境。', 'status': 503}

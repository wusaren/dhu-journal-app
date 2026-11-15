"""Local startup only: no database initialization, migrations, or resets."""

import argparse
from datetime import datetime
import getpass
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
import webbrowser
from urllib.request import urlopen
from urllib.error import HTTPError, URLError

from local_service_processes import (action_lock, capture_service, latest_state,
    require_process_support, service_status, stop_service, write_state)
from local_model_credentials import forget_dashscope_key, read_dashscope_key, save_dashscope_key

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / 'backend'
FRONTEND = ROOT / 'front/dhu-Journal-app'
CORE = ROOT / '.uv-python/cpython-3.11.15-windows-x86_64-none/python.exe'
PACKAGES = Path.home() / 'Downloads/setup_scripts_windows/setup_scripts_windows/agent-studio/backend/.venv/Lib/site-packages'
PORTS = {'Backend': 5000, 'Core': 5055, 'Frontend': 5173}
MODEL_KEY_NAMES = ('DASHSCOPE_API_KEY', 'BAILIAN_API_KEY', 'API_KEY')
DASHSCOPE_BASE = 'https://dashscope.aliyuncs.com/compatible-mode/v1'


def listening(port):
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=1):
            return True
    except OSError:
        return False


def probe(python, code, env):
    result = subprocess.run([str(python), '-c', code], cwd=str(BACKEND), env=env,
                            capture_output=True, timeout=45)
    if result.returncode:
        raise RuntimeError('Preflight failed. Check dependencies, database configuration and Redis; no services started. Private subprocess output was withheld.')
    return result.stdout.decode('utf-8').strip()


def ready(url):
    try:
        with urlopen(url, timeout=2) as response:
            return response.status < 500
    except HTTPError as exc:
        return exc.code < 500
    except (URLError, OSError):
        return False


def occupied_ports():
    return [f'{name}: {port}' for name, port in PORTS.items() if listening(port)]


def open_browser(args):
    if not args.no_browser:
        try:
            webbrowser.open('http://127.0.0.1:5173')
        except Exception:
            print('Could not open the browser automatically; open http://127.0.0.1:5173 manually.')


def show_status():
    folder, state = latest_state(ROOT)
    if state:
        for record in state['services']:
            row = service_status(record)
            print(row['name'] + ': ' + row['status'].upper() + '; recorded PID ' + str(row['pid']))
        print('Logs: ' + str(folder))
    else:
        print('No saved project startup record.')
    occupied = occupied_ports()
    print('Listening: ' + (', '.join(occupied) if occupied else 'none of 5000, 5055, 5173'))
    print('Start: start_agent_system.bat | Stop: stop_agent_system.bat')
    return 0


def stop_current():
    folder, state = latest_state(ROOT)
    if not state:
        print('No saved project startup record; no process was stopped.')
        return 1 if occupied_ports() else 0
    results = [stop_service(record) for record in reversed(state['services'])]
    if not all(results):
        print('Some processes could not be verified or stopped. No unrelated service was stopped.')
        return 1
    if state.get('version') == 2:
        state.update(status='stopped', stopped_at=datetime.now().isoformat())
        write_state(folder, state)
    occupied = occupied_ports()
    if occupied:
        print('Other/untracked listeners were left untouched: ' + ', '.join(occupied))
        return 1
    print('Project stopped. MySQL, Redis and other applications were not stopped.')
    return 0


def prompt_and_save_key():
    if not sys.stdin.isatty():
        raise RuntimeError('Use an interactive PowerShell window and run start_agent_system.bat --save-key.')
    key = getpass.getpass('DashScope API Key (hidden; saved in Windows Credential Manager): ').strip()
    save_dashscope_key(ROOT, key)
    return key


def start(args):
    require_process_support()
    if not args.check:
        _, previous = latest_state(ROOT)
        rows = [service_status(record) for record in previous['services']] if previous else []
        occupied = occupied_ports()
        if occupied:
            if len(rows) == 3 and {row['name'] for row in rows} == {'backend', 'core', 'frontend'} and all(row['status'] == 'running' for row in rows) and len(occupied) == 3:
                print('This project is already running. No duplicate services started.')
                print('Open: http://127.0.0.1:5173')
                open_browser(args)
                return 0
            print('Ports occupied: ' + ', '.join(occupied))
            print('Existing services will NOT be killed. Use stop_agent_system.bat for verified project services.')
            return 1
        if previous and previous.get('version') == 2 and any(row['status'] in {'running', 'partial', 'unverified'} for row in rows):
            print('A previous project process is still active or unverified. Run stop_agent_system.bat first.')
            return 1
    env = os.environ.copy()
    env.pop('PYTHONPATH', None)
    provided_keys = {name: env.pop(name, '') for name in MODEL_KEY_NAMES}
    key = next((provided_keys[name] for name in MODEL_KEY_NAMES if provided_keys[name]), None)
    key_source = 'environment' if key else None
    env['PYTHONIOENCODING'] = 'utf-8'
    npm = shutil.which('npm.cmd')
    if not CORE.is_file() or not PACKAGES.is_dir() or not npm or not (FRONTEND / 'node_modules').is_dir():
        raise RuntimeError('Python/Core/Node/frontend dependencies missing. No automatic installation performed.')
    core_env = dict(env, PYTHONPATH=str(PACKAGES))
    for name, value in [('MODEL_PROVIDER', 'OpenAI'), ('MODEL_NAME', 'qwen-plus'), ('API_BASE', DASHSCOPE_BASE)]:
        core_env.setdefault(name, value)
    if probe(sys.executable, "from docx import Document;print(hasattr(Document(),'add_comment'))", env) != 'True':
        raise RuntimeError('Backend requires python-docx 1.2.0 for actual review comments. Run scripts/setup_backend_env.ps1 to prepare the project-local environment; nothing started.')
    dotenv_has_key = probe(CORE, "from dotenv import dotenv_values;import importlib.util;"
                          "assert importlib.util.find_spec('openjiuwen');config=dotenv_values('.env');"
                          "print(bool(config.get('DASHSCOPE_API_KEY') or config.get('BAILIAN_API_KEY') or config.get('API_KEY')))",
                          core_env) == 'True'
    if key_source is None:
        key = read_dashscope_key(ROOT)
        if key:
            key_source = 'Windows Credential Manager'
        elif dotenv_has_key:
            key_source = 'backend/.env (legacy)'
    saved_key_allowed = core_env['API_BASE'].rstrip('/') == DASHSCOPE_BASE and core_env['MODEL_PROVIDER'].casefold() == 'openai'
    if key_source in {None, 'Windows Credential Manager'} and not saved_key_allowed:
        raise RuntimeError('The saved DashScope key is only for the official DashScope endpoint. '
                           'Use an explicit environment key for a different endpoint; nothing started.')
    probe(sys.executable,
          "import flask,flask_security,flask_session,redis;from sqlalchemy import create_engine,inspect,text;"
          "from config.config import current_config;from models import Journal,Paper,FileUpload;"
          "e=create_engine(current_config.SQLALCHEMY_DATABASE_URI);c=e.connect();c.execute(text('SELECT 1'));"
          "assert all(set(m.__table__.columns.keys()).issubset({x['name'] for x in inspect(e).get_columns(m.__tablename__)}) for m in [Journal,Paper,FileUpload]);"
          "c.close();e.dispose();redis.Redis(host='localhost',port=6379,socket_connect_timeout=2,socket_timeout=2).ping();print('ok')", env)
    occupied = occupied_ports()
    print('Read-only database/schema, Redis and dependency checks passed.')
    print('Model key: ' + (key_source + ' (not provider-validated)' if key_source else 'one-time setup required'))
    if occupied:
        print('Ports occupied: ' + ', '.join(occupied))
        print('Existing services will NOT be killed or replaced. Close them before using this launcher.')
    if args.check:
        return 0
    if occupied:
        return 1
    if key_source is None:
        key = prompt_and_save_key()
    if key:
        core_env = dict(core_env, DASHSCOPE_API_KEY=key)
    shared = {'AGENT_MODE': 'react', 'AGENT_CORE_URL': 'http://127.0.0.1:5055',
              'AGENT_INTERNAL_TOKEN': env.get('AGENT_INTERNAL_TOKEN', 'dev-agent-internal-token'), 'FLASK_DEBUG': '0'}
    env.update(shared)
    core_env.update(shared)
    core_env.update(AGENT_CORE_HOST='127.0.0.1', AGENT_CORE_PORT='5055')
    logs = ROOT / 'logs' / ('startup_' + datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
    logs.mkdir(parents=True, exist_ok=False)
    state = {'version': 2, 'project_root': str(ROOT.resolve()), 'url': 'http://127.0.0.1:5173',
             'status': 'starting', 'created_at': datetime.now().isoformat(), 'services': []}
    write_state(logs, state)
    commands = [
        ('backend', [sys.executable, '-m', 'flask', '--app', 'app', 'run', '--host', '127.0.0.1', '--port', '5000', '--no-debugger', '--no-reload'], BACKEND, env, 'http://127.0.0.1:5000/api/me'),
        ('core', [str(CORE), '-c', "from dotenv import load_dotenv;load_dotenv();import runpy;runpy.run_path('agent_core_service.py',run_name='__main__')"], BACKEND, core_env, 'http://127.0.0.1:5055/health'),
        ('frontend', [os.environ.get('COMSPEC', 'cmd.exe'), '/d', '/c', npm, 'run', 'dev', '--', '--host', '127.0.0.1', '--port', '5173', '--strictPort'], FRONTEND, env, 'http://127.0.0.1:5173'),
    ]
    processes = []
    try:
        for name, command, cwd, child_env, url in commands:
            with (logs / (name + '.log')).open('wb') as output:
                child = subprocess.Popen(command, cwd=str(cwd), env=child_env, stdin=subprocess.DEVNULL,
                                         stdout=output, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
            processes.append((name, child))
            state['services'].append(capture_service(name, child.pid))
            write_state(logs, state)
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                if child.poll() is not None:
                    raise RuntimeError(name + ' exited. See ' + str(logs / (name + '.log')))
                if ready(url):
                    break
                time.sleep(1)
            else:
                raise RuntimeError(name + ' timed out. See ' + str(logs))
            state['services'][-1] = capture_service(name, child.pid)
            write_state(logs, state)
            print(name + ' ready; PID ' + str(child.pid))
    except BaseException:
        # Only clean up processes created by this invocation, not pre-existing port owners.
        for _, child in reversed(processes):
            if child.poll() is None:
                subprocess.run(['taskkill', '/PID', str(child.pid), '/T', '/F'], capture_output=True)
        state['status'] = 'failed'
        write_state(logs, state)
        raise
    state['status'] = 'running'
    write_state(logs, state)
    print('Open: http://127.0.0.1:5173')
    print('Logs and process IDs: ' + str(logs))
    print('Closing this window does not stop services. Local development only, not a production deployment.')
    print('Stop: double-click stop_agent_system.bat')
    print('Status: double-click status_agent_system.bat')
    open_browser(args)
    return 0


def main():
    parser = argparse.ArgumentParser()
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument('--check', action='store_true', help='Read-only checks; do not start services.')
    actions.add_argument('--stop', action='store_true', help='Stop verified project-owned process trees.')
    actions.add_argument('--status', action='store_true', help='Read-only service status; no database or model requests.')
    actions.add_argument('--logs', action='store_true', help='Open the latest project log directory.')
    actions.add_argument('--save-key', action='store_true', help='Enter or replace the project DashScope key in Windows Credential Manager.')
    actions.add_argument('--forget-key', action='store_true', help='Remove the stored project DashScope key without stopping services.')
    parser.add_argument('--no-browser', action='store_true', help='Do not open the browser after starting.')
    args = parser.parse_args()
    if args.save_key:
        prompt_and_save_key()
        print('Project key saved in Windows Credential Manager. No services started.')
        return 0
    if args.forget_key:
        removed = forget_dashscope_key(ROOT)
        print('Stored project key removed.' if removed else 'No stored project key.')
        return 0
    if args.status:
        return show_status()
    if args.logs:
        folder, _ = latest_state(ROOT)
        if not folder:
            print('No saved project log directory.')
            return 0
        os.startfile(str(folder))
        return 0
    if args.check:
        return start(args)
    with action_lock(ROOT):
        return stop_current() if args.stop else start(args)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as exc:
        print('Project control failed: ' + str(exc), file=sys.stderr)
        sys.exit(1)

"""Identity-checked control of launcher-owned processes, never port-based killing."""

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
from uuid import uuid4

try:
    import psutil
except ImportError:
    psutil = None


def require_process_support():
    if psutil is None:
        raise RuntimeError('Process control requires psutil. Run scripts/setup_backend_env.ps1; nothing was stopped.')


def fingerprint(process):
    require_process_support()
    with process.oneshot():
        command = json.dumps(process.cmdline(), ensure_ascii=True).encode('utf-8')
        return {'pid': process.pid, 'create_time': process.create_time(),
                'executable': os.path.normcase(os.path.normpath(process.exe())),
                'command_sha256': hashlib.sha256(command).hexdigest()}


def capture_service(name, pid):
    require_process_support()
    process = psutil.Process(pid)
    root = fingerprint(process)
    descendants = []
    for child in process.children(recursive=True):
        try:
            descendants.append(fingerprint(child))
        except psutil.NoSuchProcess:
            pass
    return {'name': name, 'pid': pid, 'identity': root, 'descendants': descendants}


def verified_process(expected):
    require_process_support()
    pid = expected.get('pid')
    if type(pid) is not int or pid <= 0:
        return None, 'unverified'
    try:
        process = psutil.Process(pid)
        if not process.is_running():
            return None, 'stopped'
        if not {'create_time', 'executable', 'command_sha256'}.issubset(expected):
            return None, 'unverified'
        # Reused system PIDs may allow creation-time queries but deny command-line reads.
        if process.create_time() != expected['create_time']:
            return None, 'different'
        actual = fingerprint(process)
        if actual != expected:
            return None, 'different'
        return process, 'running'
    except psutil.NoSuchProcess:
        return None, 'stopped'
    except psutil.AccessDenied:
        return None, 'unverified'


def service_status(record):
    expected = [record.get('identity', {'pid': record['pid']})] + record.get('descendants', [])
    states = [verified_process(item)[1] for item in expected]
    status = 'running' if states[0] == 'running' else 'partial' if 'running' in states else 'unverified' if 'unverified' in states else 'stopped'
    return {'name': record['name'], 'pid': record['pid'], 'status': status}


def stop_service(record, emit=print):
    require_process_support()
    # Guard the controller and its ancestors even if a state file was edited.
    protected = {os.getpid(), *(p.pid for p in psutil.Process().parents())}
    targets, problems = {}, []
    expected = [record.get('identity', {'pid': record['pid']})] + record.get('descendants', [])
    for item in expected:
        process, status = verified_process(item)
        if status == 'unverified':
            problems.append('cannot verify PID ' + str(item.get('pid')))
        if status == 'different':
            emit('  Recorded PID ' + str(item.get('pid')) + ' now belongs to a different process; left untouched.')
        if process is None:
            continue
        if process.pid in protected:
            problems.append('refusing controller/ancestor PID ' + str(process.pid))
            continue
        targets[process.pid] = (process, item)
        try:
            for child in process.children(recursive=True):
                if child.pid in protected:
                    continue
                try:
                    targets[child.pid] = (child, fingerprint(child))
                except psutil.NoSuchProcess:
                    pass
        except psutil.NoSuchProcess:
            pass
        except psutil.AccessDenied:
            problems.append('cannot inspect children of PID ' + str(process.pid))
    ordered = sorted(targets.values(), key=lambda pair: pair[1]['create_time'], reverse=True)
    stopped = []
    for process, identity in ordered:
        current, status = verified_process(identity)
        if status == 'unverified':
            problems.append('cannot recheck PID ' + str(process.pid))
        if current is None:
            continue
        try:
            # psutil also checks creation time before terminate/kill on Windows.
            process.terminate()
            stopped.append(process)
        except psutil.NoSuchProcess:
            pass
        except psutil.AccessDenied:
            problems.append('access denied for PID ' + str(process.pid))
    _, alive = psutil.wait_procs(stopped, timeout=5)
    for process in alive:
        try:
            process.kill()
        except psutil.NoSuchProcess:
            pass
        except psutil.AccessDenied:
            problems.append('could not stop PID ' + str(process.pid))
    _, alive = psutil.wait_procs(alive, timeout=3)
    problems.extend('still running PID ' + str(process.pid) for process in alive)
    emit(record['name'] + ': ' + ('STOP INCOMPLETE' if problems else 'stopped (' + str(len(stopped)) + ' processes)' if stopped else 'already stopped'))
    for message in problems:
        emit('  ' + message + '; no unverified process was killed.')
    return not problems


def write_state(folder, state):
    temporary = Path(folder) / ('services-' + uuid4().hex + '.tmp')
    try:
        temporary.write_text(json.dumps(state, indent=2), encoding='utf-8')
        os.replace(temporary, Path(folder) / 'services.json')
    finally:
        temporary.unlink(missing_ok=True)


def latest_state(root):
    logs = Path(root) / 'logs'
    for folder in sorted(logs.glob('startup_*'), reverse=True):
        path = folder / 'services.json'
        if path.is_file():
            if not folder.resolve().is_relative_to(logs.resolve()):
                raise RuntimeError('Startup record is outside the project logs directory.')
            state = json.loads(path.read_text(encoding='utf-8'))
            if state.get('version') == 2:
                if Path(state.get('project_root', '')).resolve() != Path(root).resolve():
                    raise RuntimeError('Startup record belongs to a different project; nothing stopped.')
            elif set(state) != {'url', 'services'}:
                raise RuntimeError('Unrecognized startup record; nothing stopped.')
            if not isinstance(state.get('services'), list) or any(
                not isinstance(row, dict) or row.get('name') not in {'backend', 'core', 'frontend'}
                or type(row.get('pid')) is not int or row['pid'] <= 0 for row in state['services']):
                raise RuntimeError('Invalid startup process record; nothing stopped.')
            return folder, state
    return None, None


@contextmanager
def action_lock(root):
    import msvcrt
    path = Path(root) / 'logs' / '.launcher.lock'
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as lock:
        if not path.stat().st_size:
            lock.write(b'0')
            lock.flush()
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError('Another start/stop operation is running. Please wait and try again.') from exc
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)

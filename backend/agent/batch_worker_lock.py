"""Local, cross-process ownership of an Agent batch worker."""

import errno
import os
import re
import threading


def worker_lock_path(store, job_id, *, kind='batch'):
    if not re.fullmatch(r'[0-9a-f]{32}', job_id):
        raise ValueError('无效的后台任务编号。')
    return store.path.with_name(store.path.name + f'.{kind}-workers') / (job_id + '.lock')


def acquire_worker(path, *, create=False):
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
    try:
        handle = path.open('a+b' if create else 'r+b')
    except FileNotFoundError:
        if create:
            raise
        return None
    try:
        if os.name == 'nt':
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        handle.close()
        if exc.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
            return None
        raise
    return BatchWorkerLock(handle)


class BatchWorkerLock:
    def __init__(self, handle):
        self.handle = handle
        self.transferred = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        if not self.transferred:
            self.release()

    def release(self):
        self.handle.close()

    def start(self, target, *args):
        def run():
            try:
                target(*args)
            finally:
                self.release()

        self.transferred = True
        try:
            threading.Thread(target=run, daemon=True).start()
        except BaseException:
            self.transferred = False
            raise

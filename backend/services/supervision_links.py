"""Explicit, revocable student-to-advisor grants; no ownership changes to papers."""

from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import sqlite3

from flask import current_app


class LinkConflict(Exception):
    pass


class SupervisionLinks:
    def __init__(self):
        backend = Path(__file__).resolve().parents[1]
        self.path = Path(current_app.config.get('SUPERVISION_DB', backend / 'instance' / 'supervision.sqlite3')).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as conn:
            conn.execute('''CREATE TABLE IF NOT EXISTS supervision_links (
                student_uid TEXT PRIMARY KEY, student_id INTEGER NOT NULL,
                advisor_uid TEXT, revision INTEGER NOT NULL, updated_at TEXT NOT NULL)''')
            conn.execute('CREATE INDEX IF NOT EXISTS idx_supervision_advisor ON supervision_links(advisor_uid)')

    @contextmanager
    def connection(self):
        conn = sqlite3.connect(self.path, timeout=15)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def get(self, student_uid):
        with self.connection() as conn:
            row = conn.execute('SELECT * FROM supervision_links WHERE student_uid=?', (student_uid,)).fetchone()
        return dict(row) if row else None

    def change(self, student_uid, student_id, advisor_uid, expected):
        if type(expected) is not int or not 0 <= expected < 2147483647:
            raise ValueError('关联版本不正确，请重新读取。')
        with self.connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute('SELECT revision FROM supervision_links WHERE student_uid=?', (student_uid,)).fetchone()
            if (row['revision'] if row else 0) != expected:
                raise LinkConflict()
            now = datetime.now(timezone.utc).isoformat()
            # Keep a tombstone/version on unlink, so a stale tab cannot restore an old grant.
            conn.execute('''INSERT INTO supervision_links VALUES (?,?,?,?,?)
                ON CONFLICT(student_uid) DO UPDATE SET student_id=excluded.student_id,
                advisor_uid=excluded.advisor_uid, revision=excluded.revision, updated_at=excluded.updated_at''',
                (student_uid, student_id, advisor_uid, expected + 1, now))
        return self.get(student_uid)

    def students(self, advisor_uid):
        with self.connection() as conn:
            return [row['student_uid'] for row in conn.execute(
                'SELECT student_uid FROM supervision_links WHERE advisor_uid=?', (advisor_uid,))]

    def allows(self, student, advisor_uid):
        row = self.get(str(student.fs_uniquifier))
        return bool(row and row['student_id'] == student.id and row['advisor_uid'] == advisor_uid)

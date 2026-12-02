"""Validate private recovered rows against current ORM in a disposable SQLite DB."""

import argparse
from datetime import date, datetime
import json
from pathlib import Path
import sqlite3
import sys

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))


def main():
    from sqlalchemy import Boolean, Date, DateTime, Enum, create_engine, select
    from sqlalchemy.orm import Session
    from models import FileUpload, Journal, Paper
    parser = argparse.ArgumentParser()
    parser.add_argument('backup', type=Path)
    args = parser.parse_args()
    backup = args.backup.resolve()
    if not backup.is_relative_to((BACKEND / 'backups' / 'database_recovery').resolve()):
        raise ValueError('Only private backup directories are accepted.')
    private = backup / 'offline_analysis'
    rows = json.loads((private / 'candidate_rows.json').read_text(encoding='utf-8'))
    candidate = private / ('candidate_' + datetime.now().strftime('%Y%m%d_%H%M%S_%f') + '.sqlite3')
    engine = create_engine('sqlite:///' + candidate.as_posix())
    owners = sorted({j['created_by'] for j in rows['journals'] if j['created_by'] is not None})
    # Identity-only placeholders validate owner foreign keys without copying credentials or claiming user recovery.
    with engine.begin() as connection:
        connection.exec_driver_sql('PRAGMA foreign_keys=ON')
        connection.exec_driver_sql('CREATE TABLE users (id INTEGER PRIMARY KEY)')
        for owner in owners:
            connection.exec_driver_sql('INSERT INTO users(id) VALUES (?)', (owner,))
        for model in (Journal, Paper, FileUpload):
            model.__table__.create(connection)
            converted = []
            for source in rows[model.__tablename__]:
                record = dict(source)
                for column in model.__table__.columns:
                    value = record[column.name]
                    if value is None:
                        continue
                    if isinstance(column.type, DateTime):
                        record[column.name] = datetime.fromisoformat(value)
                    elif isinstance(column.type, Date):
                        record[column.name] = (datetime.strptime(value, '%Y:%m:%d').date()
                                               if ':' in value else date.fromisoformat(value))
                    elif isinstance(column.type, Enum):
                        if not isinstance(value, int) or not 1 <= value <= len(column.type.enums):
                            raise ValueError('Unknown MySQL enum ordinal.')
                        record[column.name] = column.type.enums[value - 1]
                    elif isinstance(column.type, Boolean):
                        if value not in (0, 1):
                            raise ValueError('Unknown boolean value.')
                        record[column.name] = bool(value)
                converted.append(record)
            connection.execute(model.__table__.insert(), converted)
    with Session(engine) as session:
        papers = session.execute(select(Paper)).scalars().all()
        journals = session.execute(select(Journal)).scalars().all()
        uploads = session.execute(select(FileUpload)).scalars().all()
        if len(papers) != 15 or len(journals) != 2 or len(uploads) != 5:
            raise ValueError('Unexpected candidate coverage.')
        for journal in journals:
            children = [p for p in papers if p.journal_id == journal.id]
            if len(children) != journal.paper_count:
                raise ValueError('Historical journal count does not match recovered papers.')
            if any(p.issue != journal.issue for p in children):
                raise ValueError('Paper issue does not match parent journal.')
        required = ['title', 'authors', 'manuscript_id', 'first_author', 'issue']
        if any(not getattr(p, key) for p in papers for key in required):
            raise ValueError('A required paper field is empty.')
        if any(p.page_start < 1 or p.pdf_pages < 1 or (p.page_end is not None and p.page_end < p.page_start)
               for p in papers):
            raise ValueError('Invalid paper pagination.')
    with sqlite3.connect(str(candidate)) as connection:
        if connection.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
            raise ValueError('SQLite integrity check failed.')
        if connection.execute('PRAGMA foreign_key_check').fetchall():
            raise ValueError('Candidate foreign key check failed.')
    paths = []
    for table, field in [('papers', 'file_path'), ('file_uploads', 'upload_path')]:
        for row in rows[table]:
            value = row[field]
            if not value:
                paths.append({'table': table, 'id': row['id'], 'status': 'empty'})
                continue
            source = Path(value)
            options = [source] if source.is_absolute() else [BACKEND / source, BACKEND.parent / source]
            # Do not follow stored network paths or inspect arbitrary directories outside this project.
            safe = [p.resolve() for p in options if p.resolve().is_relative_to(BACKEND.parent.resolve())]
            status = 'exists' if any(p.is_file() for p in safe) else ('missing' if safe else 'not_checked_outside_project')
            paths.append({'table': table, 'id': row['id'], 'status': status})
    engine.dispose()
    report = {'candidate': str(candidate), 'counts': {table: len(values) for table, values in rows.items()},
              'orm_full_column_reads': 'passed', 'integrity_check': 'ok', 'foreign_key_check': 'passed',
              'historical_journal_counts': 'matched', 'paper_issue_and_required_fields': 'passed',
              'file_checks': paths, 'identity_only_owner_placeholders': owners,
              'limits': ['Not a complete historical backup: no author or paper-author row events survived.',
                         'SQLite validation does not prove MySQL migration or live frontend acceptance.',
                         'Original PDFs, image assets and MinerU folders are not restored by binlogs.',
                         'Owner IDs are preserved; placeholder rows are not recovered accounts.'],
              'production_writes_performed': False}
    (private / 'validation.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    main()

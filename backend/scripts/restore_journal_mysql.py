"""Rehearse in a separate MySQL schema, then explicitly apply verified recovery."""

import argparse
from datetime import date, datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str, ensure_ascii=False).encode()).hexdigest()


def fingerprint(engine):
    from sqlalchemy import inspect, text
    result = {}
    with engine.connect() as c:
        for table in sorted(inspect(engine).get_table_names()):
            if not re.fullmatch('[a-z_]+', table):
                raise ValueError('Unexpected table name.')
            values = [dict(r) for r in c.execute(text('SELECT * FROM `' + table + '`')).mappings()]
            result[table] = {'count': len(values), 'hash': digest(sorted(values, key=lambda r: json.dumps(r, sort_keys=True, default=str)))}
    return result


def convert(rows, model):
    from sqlalchemy import Boolean, Date, DateTime, Enum
    result = []
    for source in rows:
        row = dict(source)
        for col in model.__table__.columns:
            value = row[col.name]
            if value is None:
                continue
            if isinstance(col.type, DateTime):
                row[col.name] = datetime.fromisoformat(value)
            elif isinstance(col.type, Date):
                row[col.name] = datetime.strptime(value, '%Y:%m:%d').date() if ':' in value else date.fromisoformat(value)
            elif isinstance(col.type, Enum):
                if not isinstance(value, int) or not 1 <= value <= len(col.type.enums):
                    raise ValueError('Invalid enum ordinal.')
                row[col.name] = col.type.enums[value - 1]
            elif isinstance(col.type, Boolean):
                if value not in (0, 1):
                    raise ValueError('Invalid boolean.')
                row[col.name] = bool(value)
        result.append(row)
    return result


def restore(engine, rows):
    from sqlalchemy import inspect, select, text, UniqueConstraint
    from sqlalchemy.schema import CreateColumn, CreateIndex, AddConstraint
    from models import Journal, Paper, FileUpload
    models = (Journal, Paper, FileUpload)
    for model in models:
        with engine.connect() as c:
            if c.execute(select(model.__table__.c.id)).first() is not None:
                raise ValueError('Recovery target tables must be empty; refusing merge or overwrite.')
    expected_missing = {'journals': {'paper_count'}, 'papers': {'citation', 'chinese_title', 'chinese_authors',
                        'first_image_url', 'second_image_url', 'mineru_folder'}, 'file_uploads': set()}
    for model in models:
        table = model.__table__
        columns = {col['name'] for col in inspect(engine).get_columns(table.name)}
        missing = set(table.columns.keys()) - columns
        if missing - expected_missing[table.name] or columns - set(table.columns.keys()):
            raise ValueError('Unexpected target schema drift.')
        for column in table.columns:
            if column.name in missing:
                definition = str(CreateColumn(column).compile(dialect=engine.dialect))
                with engine.begin() as c:
                    c.exec_driver_sql('ALTER TABLE `' + table.name + '` ADD COLUMN ' + definition)
        existing = {i['name'] for i in inspect(engine).get_indexes(table.name)}
        existing |= {u['name'] for u in inspect(engine).get_unique_constraints(table.name)}
        for index in sorted(table.indexes, key=lambda i: i.name):
            if index.name not in existing:
                with engine.begin() as c:
                    c.execute(CreateIndex(index))
        for constraint in sorted([x for x in table.constraints if isinstance(x, UniqueConstraint)], key=lambda x: x.name):
            if constraint.name not in existing:
                with engine.begin() as c:
                    c.execute(AddConstraint(constraint))
    with engine.begin() as c:
        for model in models:
            c.execute(model.__table__.insert(), convert(rows[model.__tablename__], model))
        for model in models:
            actual = c.execute(select(model.__table__).order_by(model.__table__.c.id)).mappings().all()
            expected = sorted(convert(rows[model.__tablename__], model), key=lambda r: r['id'])
            if [dict(r) for r in actual] != expected:
                raise ValueError('MySQL full-field roundtrip mismatch; insertion transaction rolled back.')
        orphans = c.execute(text('SELECT COUNT(*) FROM papers p LEFT JOIN journals j ON p.journal_id=j.id WHERE j.id IS NULL')).scalar()
        owners = c.execute(text('SELECT COUNT(*) FROM journals j LEFT JOIN users u ON j.created_by=u.id WHERE j.created_by IS NOT NULL AND u.id IS NULL')).scalar()
        if orphans or owners:
            raise ValueError('Broken parent or owner relationship.')
        for j in c.execute(text('SELECT id,paper_count FROM journals')).mappings():
            count = c.execute(text('SELECT COUNT(*) FROM papers WHERE journal_id=:id'), {'id': j['id']}).scalar()
            if count != j['paper_count']:
                raise ValueError('Journal count mismatch.')


def main():
    from sqlalchemy import create_engine, text
    from config.config import current_config
    from backup_journal_recovery import require_local_journal, snapshot
    parser = argparse.ArgumentParser()
    parser.add_argument('backup', type=Path)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    backup = args.backup.resolve()
    root = (BACKEND / 'backups' / 'database_recovery').resolve()
    if not backup.is_relative_to(root):
        raise ValueError('Invalid backup path.')
    private = backup / 'offline_analysis'
    candidate_path = private / 'candidate_rows.json'
    rows = json.loads(candidate_path.read_text(encoding='utf-8'))
    if {k: len(v) for k, v in rows.items()} != {'papers': 15, 'journals': 2, 'file_uploads': 5}:
        raise ValueError('Unexpected recovery coverage.')
    validation = json.loads((private / 'validation.json').read_text(encoding='utf-8'))
    if validation['orm_full_column_reads'] != 'passed':
        raise ValueError('Offline validation missing.')
    manifest = json.loads((backup / 'manifest.json').read_text(encoding='utf-8'))
    for a in manifest['artifacts']:
        path = (backup / a['file']).resolve()
        if not path.is_relative_to(backup) or hashlib.sha256(path.read_bytes()).hexdigest() != a['sha256']:
            raise ValueError('Backup integrity failure.')
    live = create_engine(current_config.SQLALCHEMY_DATABASE_URI, echo=False)
    require_local_journal(live.url)
    before = fingerprint(live)
    schema_before = snapshot(live)
    if schema_before != manifest['after']:
        raise ValueError('Live schema/counts differ from this backup; take a fresh backup first.')
    rehearsal_path = private / 'mysql_rehearsal.json'
    report = {'status': 'started', 'apply': args.apply, 'before': before,
              'candidate_sha256': hashlib.sha256(candidate_path.read_bytes()).hexdigest()}
    output = private / ('mysql_apply.json' if args.apply else 'mysql_rehearsal.json')
    if args.apply:
        rehearsed = json.loads(rehearsal_path.read_text(encoding='utf-8'))
        if (rehearsed['status'] != 'passed' or rehearsed['candidate_sha256'] != report['candidate_sha256']
                or rehearsed['before'] != before):
            raise ValueError('Successful matching rehearsal required.')
        target = live
    else:
        schema = 'journal_recovery_' + datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        report['isolated_schema'] = schema
        with live.begin() as c:
            c.exec_driver_sql('CREATE DATABASE `' + schema + '` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci')
        dump = backup / 'journal_current.sql'
        raw = dump.read_bytes()
        if re.search(rb'(?im)^\s*(?:USE\s|CREATE\s+DATABASE|DROP\s+DATABASE)', raw) or b'`journal`.' in raw:
            raise ValueError('Dump contains database-qualified commands; refusing import.')
        environment = os.environ.copy()
        environment['MYSQL_PWD'] = live.url.password or ''
        result = subprocess.run([r'C:\Program Files\MySQL\MySQL Server 9.2\bin\mysql.exe',
                                 '--host=' + live.url.host, '--port=3306', '--user=' + live.url.username,
                                 '--default-character-set=utf8mb4', '--database=' + schema],
                                input=raw, env=environment, capture_output=True, timeout=120)
        if result.returncode:
            raise RuntimeError('Isolated backup import failed; output withheld to protect private data.')
        target = create_engine(live.url.set(database=schema), echo=False)
        if fingerprint(target) != before:
            raise ValueError('Isolated dump does not match current live data.')
    output.write_text(json.dumps(report, indent=2), encoding='utf-8')
    try:
        restore(target, rows)
        after = fingerprint(target)
        untouched = set(before) - {'journals', 'papers', 'file_uploads'}
        if any(before[t] != after[t] for t in untouched):
            raise ValueError('An unrelated table differs; manual investigation required.')
        if not args.apply and (fingerprint(live) != before or snapshot(live) != schema_before):
            raise ValueError('Live data changed during rehearsal.')
        report.update(status='passed', after=after, unrelated_tables_unchanged=True,
                      target_counts={t: after[t]['count'] for t in ['journals', 'papers', 'file_uploads']})
    except Exception as exc:
        report.update(status='failed', error_type=type(exc).__name__,
                      note='No tables were dropped. DDL may already have added columns/indexes. Inspect before retrying.')
        raise
    finally:
        output.write_text(json.dumps(report, indent=2), encoding='utf-8')
        if target is not live:
            target.dispose()
        live.dispose()
    print(json.dumps({k: report[k] for k in ['status', 'apply', 'target_counts', 'unrelated_tables_unchanged']}))


if __name__ == '__main__':
    main()

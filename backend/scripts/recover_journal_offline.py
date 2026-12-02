"""Reconstruct committed pre-drop rows from private binlog copies, never a server."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import subprocess
from datetime import datetime

import sqlglot

TARGETS = {'papers', 'journals', 'file_uploads', 'authors', 'paper_authors'}
JOURNAL_COLUMNS = 'id title issue publish_date status description paper_count created_at updated_at created_by'.split()
UPLOAD_COLUMNS = 'id journal_id original_filename stored_filename file_type file_size upload_path upload_status created_at updated_at'.split()
HEADER = re.compile(rb'### (INSERT INTO|UPDATE|DELETE FROM) `journal`.`([a-z_]+)`$')
VALUE = re.compile(rb'###   @(\d+)=(.*) /\* (.*) \*/$')


def parse_value(raw):
    # mysqlbinlog emits doubled backslashes. Refuse other escapes until explicitly tested.
    if re.search(rb'(?<!\\)(?:\\\\)*\\[^\\]', raw):
        raise ValueError('Untested binlog escape; refusing lossy conversion.')
    node = sqlglot.parse_one(raw.decode('utf-8'), read='mysql')
    if not isinstance(node, (sqlglot.exp.Literal, sqlglot.exp.Null, sqlglot.exp.Neg)):
        raise ValueError('Unexpected row literal expression.')
    return node.to_py()


def read_committed(paths):
    committed, pending = [], []
    row = None
    section = None
    position = 0
    active = False
    stopped = False
    mysqlbinlog = r'C:\Program Files\MySQL\MySQL Server 9.2\bin\mysqlbinlog.exe'

    def flush():
        nonlocal row
        if row is not None:
            if not active:
                raise ValueError('Row outside an explicit transaction.')
            pending.append(row)
            row = None

    for path in paths:
        result = subprocess.run([mysqlbinlog, '--base64-output=DECODE-ROWS', '-vv', str(path)],
                                capture_output=True, check=True, timeout=30)
        for line in result.stdout.splitlines():
            if line.startswith(b'# at '):
                flush()
                position = int(line[5:])
            if line == b'BEGIN':
                if active or pending:
                    raise ValueError('Nested or incomplete transaction.')
                active = True
            if line.startswith(b'DROP TABLE'):
                flush()
                if active or pending:
                    raise ValueError('Uncommitted rows before schema reset.')
                stopped = True
                break
            match = HEADER.fullmatch(line)
            if match:
                flush()
                table = match[2].decode('ascii')
                if table in TARGETS:
                    row = {'table': table, 'operation': match[1].decode('ascii').split()[0],
                           'before': {}, 'after': {}, 'log': path.name, 'position': position}
                    section = None
            elif row is not None and line in (b'### WHERE', b'### SET'):
                section = 'before' if line == b'### WHERE' else 'after'
            elif row is not None and line.startswith(b'###   @'):
                match = VALUE.fullmatch(line)
                if not match or section is None:
                    raise ValueError('Unexpected row encoding.')
                row[section][int(match[1])] = parse_value(match[2])
            if line.startswith(b'COMMIT'):
                flush()
                if not active:
                    raise ValueError('Commit without a transaction.')
                committed.extend(pending)
                pending = []
                active = False
            if line.startswith(b'ROLLBACK'):
                flush()
                pending = []
                active = False
        if stopped:
            break
    if active or pending or row is not None:
        raise ValueError('Incomplete final transaction.')
    return committed


def infer_paper_mapping(events, snapshot):
    records = {record['id']: record for record in snapshot['before']}
    comparisons = [(event['before'], records[event['before'].get(1)]) for event in events
                   if event['table'] == 'papers' and event['operation'] == 'UPDATE'
                   and event['before'].get(1) in records]
    if len(comparisons) != len(records) or len(records) != 6:
        raise ValueError('Expected six independent historical before-image matches.')
    def comparable(value):
        if isinstance(value, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(?:\.\d+)?', value):
            return datetime.fromisoformat(value)
        return value

    candidates = {}
    for ordinal in range(1, 25):
        candidates[ordinal] = [key for key in next(iter(records.values()))
                               if all(comparable(image[ordinal]) == comparable(record[key])
                                      for image, record in comparisons)]
    return candidates


def reconstruct(events, mappings):
    rows = {table: {} for table in mappings}
    deleted = {table: set() for table in mappings}
    seeded = {table: set() for table in mappings}
    for event in events:
        table = event['table']
        if table not in mappings:
            raise ValueError('No reviewed mapping for table.')
        mapping = mappings[table]
        images = {}
        for section in ('before', 'after'):
            image = event[section]
            if image and set(image) != set(range(1, len(mapping) + 1)):
                raise ValueError('Partial or mismatched row image.')
            images[section] = {mapping[i - 1]: value for i, value in image.items()}
        before, after = images['before'], images['after']
        identifier = (before or after)['id']
        existing = rows[table].get(identifier)
        if before and existing is not None and existing != before:
            raise ValueError('Historical transaction continuity mismatch.')
        if before and existing is None:
            if identifier in deleted[table]:
                raise ValueError('Unexpected update of a deleted record.')
            seeded[table].add(identifier)
        if event['operation'] == 'DELETE':
            rows[table].pop(identifier, None)
            deleted[table].add(identifier)
        elif event['operation'] == 'INSERT':
            if existing is not None:
                raise ValueError('Duplicate insertion.')
            rows[table][identifier] = after
            deleted[table].discard(identifier)
        elif event['operation'] == 'UPDATE':
            if before['id'] != after['id']:
                raise ValueError('Primary key mutation requires manual review.')
            rows[table][identifier] = after
        else:
            raise ValueError('Unexpected operation.')
    return rows, deleted, seeded


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('backup', type=Path)
    args = parser.parse_args()
    root = (Path(__file__).resolve().parents[1] / 'backups' / 'database_recovery').resolve()
    backup = args.backup.resolve()
    if not backup.is_relative_to(root):
        raise ValueError('Only approved private backup directories are accepted.')
    manifest = json.loads((backup / 'manifest.json').read_text(encoding='utf-8'))
    for artifact in manifest['artifacts']:
        path = (backup / artifact['file']).resolve()
        if not path.is_relative_to(backup):
            raise ValueError('Invalid artifact path.')
        if hashlib.sha256(path.read_bytes()).hexdigest() != artifact['sha256']:
            raise ValueError('Backup artifact hash mismatch.')
    events = read_committed(sorted((backup / 'binlogs').glob('ZS-bin.*')))
    snapshot_path = root.parent / 'metadata_repairs' / 'journal_37_20261005_033247_603825.json'
    snapshot = json.loads(snapshot_path.read_text(encoding='utf-8'))
    candidates = infer_paper_mapping(events, snapshot)
    updates = [e for e in events if e['table'] == 'papers' and e['operation'] == 'UPDATE']
    if (candidates[23] == ['created_at', 'updated_at'] and candidates[24] == ['created_at', 'updated_at']
            and all(e['before'][23] == e['after'][23] for e in updates)
            and all(e['before'][24] != e['after'][24] for e in updates)):
        candidates[23], candidates[24] = ['created_at'], ['updated_at']
    if any(len(names) != 1 for names in candidates.values()):
        raise ValueError('Ambiguous paper column mapping.')
    mappings = {'papers': [candidates[i][0] for i in range(1, 25)],
                'journals': JOURNAL_COLUMNS, 'file_uploads': UPLOAD_COLUMNS}
    rows, deleted, seeded = reconstruct(events, mappings)
    private = backup / 'offline_analysis'
    private.mkdir(exist_ok=True)
    (private / 'committed_events.json').write_text(json.dumps(events, ensure_ascii=False, indent=2), encoding='utf-8')
    (private / 'mapping_candidates.json').write_text(json.dumps(candidates, indent=2), encoding='utf-8')
    (private / 'candidate_rows.json').write_text(json.dumps({t: list(r.values()) for t, r in rows.items()},
                                                          ensure_ascii=False, indent=2), encoding='utf-8')
    paper_counts = Counter(p['journal_id'] for p in rows['papers'].values())
    summary = {'committed_operations': dict(Counter(e['table'] for e in events)),
               'candidate_counts': {t: len(r) for t, r in rows.items()},
               'deleted_ids_excluded': {t: sorted(ids) for t, ids in deleted.items()},
               'seeded_from_update_before_image': {t: sorted(ids) for t, ids in seeded.items()},
               'paper_mapping': '22 columns uniquely matched across six snapshots; timestamps distinguished by six updates',
               'journal_coverage': [{'journal_id': j['id'], 'historical_paper_count': j['paper_count'],
                                     'recoverable_papers': paper_counts[j['id']]} for j in rows['journals'].values()],
               'production_writes_performed': False}
    (private / 'summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == '__main__':
    main()

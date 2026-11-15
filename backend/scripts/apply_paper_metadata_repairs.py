"""Apply reviewed DOI-specific metadata corrections with a backup and transaction."""
import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from dotenv import dotenv_values


BACKEND = Path(__file__).resolve().parents[1]
EDITABLE_FIELDS = {
    'title', 'authors', 'first_author', 'corresponding', 'issue', 'chinese_title',
    'chinese_authors', 'citation', 'abstract', 'keywords',
}
SNAPSHOT_FIELDS = [
    'id', 'journal_id', 'title', 'authors', 'first_author', 'corresponding', 'issue',
    'chinese_title', 'chinese_authors', 'citation', 'abstract', 'keywords', 'doi',
    'page_start', 'page_end', 'pdf_pages', 'manuscript_id', 'is_dhu', 'file_path',
    'first_image_url', 'second_image_url', 'mineru_folder', 'created_at', 'updated_at',
]


def sql_value(value):
    if value is None:
        return 'NULL'
    if isinstance(value, bool):
        return '1' if value else '0'
    if isinstance(value, (int, float)):
        return str(value)
    encoded = str(value).encode('utf-8').hex()
    return f"CONVERT(X'{encoded}' USING utf8mb4)"


def row_condition(row, ignore_updated_at=False):
    fields = [field for field in SNAPSHOT_FIELDS if not (ignore_updated_at and field == 'updated_at')]
    return '(' + ' AND '.join(f'`{field}` <=> {sql_value(row[field])}' for field in fields) + ')'


def run_mysql(executable, settings, query):
    env = os.environ.copy()
    env['MYSQL_PWD'] = settings.get('DB_PASSWORD', '')
    result = subprocess.run([
        executable, '--host=' + settings.get('DB_HOST', 'localhost'),
        '--port=' + settings.get('DB_PORT', '3306'),
        '--user=' + settings.get('DB_USER', 'root'),
        '--database=' + settings.get('DB_NAME', 'journal'),
        '--default-character-set=utf8mb4', '--batch', '--raw', '--skip-column-names',
    ], input=query, env=env, capture_output=True, encoding='utf-8', timeout=60)
    if result.returncode:
        raise RuntimeError(result.stderr.strip())
    return result.stdout


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--journal-id', type=int, required=True)
    parser.add_argument('--changes-file', type=Path, required=True)
    parser.add_argument('--mysql', default=shutil.which('mysql'))
    parser.add_argument('--apply', action='store_true', help='Default is a read-only preview.')
    args = parser.parse_args()
    executable = args.mysql
    if not executable or args.journal_id <= 0:
        parser.error('A mysql executable and positive journal ID are required.')
    settings = dict(dotenv_values(BACKEND / '.env'))
    settings.update({key: os.environ[key] for key in settings if key in os.environ})
    if settings.get('DB_TYPE') != 'mysql':
        parser.error('This repair script requires the configured MySQL database.')
    repairs = json.loads(args.changes_file.read_text(encoding='utf-8'))
    if not isinstance(repairs, list) or not repairs:
        parser.error('The changes file must contain a nonempty list.')
    dois = set()
    for repair in repairs:
        doi, fields = repair['doi'], repair['fields']
        if not isinstance(doi, str) or not doi or doi in dois or not fields:
            parser.error('Each repair needs a distinct DOI and nonempty fields.')
        if set(fields) - EDITABLE_FIELDS or any(not isinstance(value, str) for value in fields.values()):
            parser.error('Repairs can only set text metadata fields.')
        dois.add(doi)
    scope = f"journal_id = {args.journal_id} AND doi IN ({','.join(sql_value(doi) for doi in sorted(dois))})"
    object_fields = ','.join(f"'{field}', `{field}`" for field in SNAPSHOT_FIELDS)
    query = f'SELECT JSON_OBJECT({object_fields}) FROM papers WHERE {scope} ORDER BY page_start;'
    before = [json.loads(line) for line in run_mysql(executable, settings, query).splitlines() if line]
    if len(before) != len(repairs) or {row['doi'] for row in before} != dois:
        raise RuntimeError('Expected exactly one existing paper per DOI in the selected journal.')
    existing = {row['doi']: row for row in before}
    planned, expected = [], []
    for repair in repairs:
        row = existing[repair['doi']]
        changes = {field: value for field, value in repair['fields'].items() if row[field] != value}
        if changes:
            planned.append({'id': row['id'], 'doi': row['doi'], 'fields': changes})
            expected.append(dict(row, **changes))
    print(json.dumps({'journal_id': args.journal_id, 'changed_papers': len(planned), 'changes': [
        {'doi': repair['doi'], 'fields': {
            field: {'before': existing[repair['doi']][field], 'after': value}
            for field, value in repair['fields'].items()
        }} for repair in planned
    ]}, ensure_ascii=False, indent=2))
    if not args.apply or not planned:
        return
    engine = run_mysql(executable, settings,
                       "SELECT ENGINE FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='papers';").strip()
    if engine.lower() != 'innodb':
        raise RuntimeError('Refusing to update a nontransactional table.')
    backup_dir = BACKEND / 'backups' / 'metadata_repairs'
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_path = backup_dir / f'journal_{args.journal_id}_{datetime.now():%Y%m%d_%H%M%S_%f}.json'
    with backup_path.open('x', encoding='utf-8') as stream:
        json.dump({'journal_id': args.journal_id, 'before': before, 'changes': planned},
                  stream, ensure_ascii=False, indent=2)
    selected = [existing[repair['doi']] for repair in planned]
    ids = ','.join(str(row['id']) for row in selected)
    count = len(selected)
    # CHECK guards abort the mysql batch before COMMIT if either snapshot differs.
    statements = [
        'CREATE TEMPORARY TABLE metadata_repair_guard (ok INT NOT NULL CHECK (ok=1));',
        'START TRANSACTION;',
        f'SELECT id FROM papers WHERE id IN ({ids}) ORDER BY id FOR UPDATE;',
        'INSERT INTO metadata_repair_guard SELECT COUNT(*) = ' + str(count)
        + ' FROM papers WHERE ' + ' OR '.join(row_condition(row) for row in selected) + ';',
    ]
    for repair in planned:
        assignments = ','.join(f'`{field}`={sql_value(value)}' for field, value in repair['fields'].items())
        statements.append(f"UPDATE papers SET {assignments}, updated_at=UTC_TIMESTAMP(6) WHERE id={repair['id']};")
    statements.extend([
        'INSERT INTO metadata_repair_guard SELECT COUNT(*) = ' + str(count)
        + ' FROM papers WHERE ' + ' OR '.join(row_condition(row, ignore_updated_at=True) for row in expected) + ';',
        'COMMIT;',
        "SELECT 'METADATA_REPAIR_COMMITTED';",
    ])
    run_mysql(executable, settings, '\n'.join(statements))
    after = [json.loads(line) for line in run_mysql(executable, settings, query).splitlines() if line]
    after_by_id = {row['id']: row for row in after}
    expected_by_id = {row['id']: row for row in expected}
    for old in before:
        desired = expected_by_id.get(old['id'], old)
        actual = after_by_id[old['id']]
        for field in SNAPSHOT_FIELDS:
            if field != 'updated_at' and actual[field] != desired[field]:
                raise RuntimeError(f"Post-update verification failed: paper={old['id']}, field={field}")
    print(json.dumps({'committed': True, 'changed_papers': len(planned), 'backup': str(backup_path),
                      'verification': 'All edited and preserved fields match the expected records.'}, ensure_ascii=False))


if __name__ == '__main__':
    main()

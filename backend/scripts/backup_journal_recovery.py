"""Back up the configured local journal database and binlogs; never restore SQL."""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from datetime import datetime

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))


def sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def require_local_journal(url):
    if (url.get_backend_name() != 'mysql' or url.host not in {'localhost', '127.0.0.1'}
            or url.database != 'journal' or (url.port or 3306) != 3306):
        raise ValueError('Refusing to access a target outside the approved localhost:3306/journal.')


def run_tool(arguments, password):
    environment = os.environ.copy()
    environment['MYSQL_PWD'] = password
    result = subprocess.run(arguments, env=environment, capture_output=True, timeout=120,
                            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    if result.returncode:
        error = result.stderr.decode('utf-8', errors='replace')
        if password:
            error = error.replace(password, '[REDACTED]')
        raise RuntimeError('Backup tool failed: ' + error[:800])


def snapshot(engine):
    from sqlalchemy import inspect, text
    inspector = inspect(engine)
    counts = {}
    definitions = {}
    with engine.connect() as connection:
        for name in sorted(inspector.get_table_names()):
            if not re.fullmatch(r'[A-Za-z0-9_]+', name):
                raise ValueError('Unsupported table identifier.')
            counts[name] = connection.execute(text('SELECT COUNT(*) FROM `' + name + '`')).scalar()
            definitions[name] = connection.execute(text('SHOW CREATE TABLE `' + name + '`')).one()[1]
        server_uuid = connection.execute(text('SELECT @@server_uuid')).scalar()
    return {'counts': counts, 'definitions': definitions, 'server_uuid': server_uuid}


def main():
    from config.config import current_config
    from sqlalchemy import create_engine, text
    engine = create_engine(current_config.SQLALCHEMY_DATABASE_URI, echo=False)
    require_local_journal(engine.url)
    root = (BACKEND / 'backups' / 'database_recovery').resolve()
    output = root / datetime.now().strftime('%Y%m%d_%H%M%S_%f')
    if not output.resolve().is_relative_to(root):
        raise ValueError('Backup output is outside its private root.')
    output.mkdir(parents=True, exist_ok=False)
    binary_directory = output / 'binlogs'
    binary_directory.mkdir()
    manifest_path = output / 'manifest.json'
    manifest = {'status': 'incomplete', 'created_at': datetime.now().isoformat(),
                'target': {'host': engine.url.host, 'port': engine.url.port, 'database': engine.url.database},
                'production_writes_performed': False}
    try:
        manifest['before'] = snapshot(engine)
        with engine.connect() as connection:
            logs = [dict(row) for row in connection.execute(text('SHOW BINARY LOGS')).mappings()]
        if not logs or any(not re.fullmatch(r'[A-Za-z0-9_.-]+', row['Log_name']) for row in logs):
            raise ValueError('Unexpected binary log inventory.')
        manifest['server_log_inventory'] = logs
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
        tools = Path(r'C:\Program Files\MySQL\MySQL Server 9.2\bin')
        connection_args = ['--host=' + engine.url.host, '--port=' + str(engine.url.port or 3306),
                           '--user=' + engine.url.username]
        password = engine.url.password or ''
        dump = output / 'journal_current.sql'
        run_tool([str(tools / 'mysqldump.exe'), *connection_args, '--single-transaction', '--skip-lock-tables',
                  '--routines', '--events', '--triggers', '--hex-blob', '--no-tablespaces',
                  '--set-gtid-purged=OFF', '--default-character-set=utf8mb4', '--result-file=' + str(dump), 'journal'], password)
        if dump.stat().st_size == 0:
            raise RuntimeError('Database backup is empty.')
        run_tool([str(tools / 'mysqlbinlog.exe'), *connection_args, '--read-from-remote-server', '--raw',
                  '--result-file=' + str(binary_directory) + os.sep,
                  *[row['Log_name'] for row in logs]], password)
        artifacts = []
        for path in [dump, *[binary_directory / row['Log_name'] for row in logs]]:
            if not path.is_file():
                raise RuntimeError('Backup file is missing: ' + path.name)
            if path.parent == binary_directory:
                with path.open('rb') as stream:
                    if stream.read(4) != b'\xfebin':
                        raise RuntimeError('Invalid binary log header: ' + path.name)
                expected = next(row['File_size'] for row in logs if row['Log_name'] == path.name)
                if path.stat().st_size < expected:
                    raise RuntimeError('Binary log copy is shorter than its initial inventory: ' + path.name)
            artifacts.append({'file': path.relative_to(output).as_posix(), 'bytes': path.stat().st_size,
                              'sha256': sha256(path)})
        manifest['artifacts'] = artifacts
        manifest['after'] = snapshot(engine)
        manifest['production_snapshot_unchanged'] = manifest['before'] == manifest['after']
        manifest['status'] = 'backed_up'
        manifest['limits'] = ['The dump and raw binlogs are private data; do not share or commit them.',
                              'Count/schema comparison does not prove every row value was unchanged by other clients.']
    finally:
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
        engine.dispose()
    print(json.dumps({'status': manifest['status'], 'output': str(output),
                      'production_snapshot_unchanged': manifest.get('production_snapshot_unchanged'),
                      'artifact_count': len(manifest.get('artifacts', []))}, ensure_ascii=False))


if __name__ == '__main__':
    main()

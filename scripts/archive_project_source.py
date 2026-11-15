"""Create and verify an explicit local code snapshot without changing the worktree."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOTS = ('backend', 'front/dhu-Journal-app', 'scripts', 'docs', 'quinex-tester', 'paper-format-checking-front')
SKIP = {'node_modules', 'dist', '.git', '__pycache__', '.pytest_cache', '.uv-cache', 'instance', 'uploads',
        'temp', 'logs', 'backups', 'mineru_output', 'extracted_figures', 'temp_images', 'tmp_annotations', 'user_configs'}
EXTENSIONS = {'.py', '.ts', '.js', '.cjs', '.mjs', '.vue', '.css', '.html', '.json', '.toml', '.txt', '.md', '.bat', '.ps1', '.yml', '.yaml', '.svg', '.png'}


def candidates():
    for name in SOURCE_ROOTS:
        folder = ROOT / name
        if not folder.is_dir():
            continue
        for parent, directories, files in os.walk(folder, followlinks=False):
            directories[:] = sorted(name for name in directories if name not in SKIP and not name.startswith(('.venv', '.uv-'))
                                    and not (Path(parent) / name).is_symlink())
            for filename in sorted(files):
                yield Path(parent) / filename
    yield from (path for path in ROOT.iterdir() if path.is_file())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--label', required=True)
    args = parser.parse_args()
    if not re.fullmatch(r'[a-zA-Z0-9_-]{1,80}', args.label):
        parser.error('Use a short ASCII label, not a path.')
    created = datetime.now(timezone.utc).isoformat()
    folder = ROOT / 'backend/backups/source_archives' / (args.label + '_' + uuid4().hex[:8])
    folder.mkdir(parents=True, exist_ok=False)
    target = folder / 'source.zip'
    records, skipped = [], []
    with ZipFile(target, 'x', ZIP_DEFLATED) as archive:
        for path in sorted(set(candidates())):
            relative = path.relative_to(ROOT).as_posix()
            if (path.is_symlink() or not path.resolve().is_relative_to(ROOT) or path.name.startswith('.env')
                    or path.name == '大模型key.txt' or path.suffix.lower() not in EXTENSIONS
                    or path.stat().st_size > 3 * 1024 * 1024):
                skipped.append(relative)
                continue
            raw = path.read_bytes()
            archive.writestr(relative, raw)
            records.append({'path': relative, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()})
    with ZipFile(target) as archive:
        assert archive.testzip() is None
        assert sorted(archive.namelist()) == sorted(row['path'] for row in records)
        assert all(hashlib.sha256(archive.read(row['path'])).hexdigest() == row['sha256'] for row in records)
    head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    manifest = {'schema_version': 1, 'label': args.label, 'created_at_utc': created, 'base_commit': head,
                'scope': 'selected current local source at archive time; not a historical pre-redesign version',
                'private_local_only': True, 'includes_database_or_runtime_files': False,
                'note': 'Environment/credential files and data folders are excluded. Legacy source may still contain hardcoded local settings; do not publish this archive.',
                'archive_sha256': hashlib.sha256(target.read_bytes()).hexdigest(), 'files': records, 'skipped': skipped}
    (folder / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'archive': str(target), 'manifest': str(folder / 'manifest.json'), 'files': len(records),
                      'verified': True, 'historical_pre_redesign': False}, ensure_ascii=False))


if __name__ == '__main__':
    main()

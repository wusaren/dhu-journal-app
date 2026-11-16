"""Audit and commit a source-only snapshot without switching branches or touching the index."""

import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from archive_project_source import ROOT, EXTENSIONS, SKIP, candidates


PRIVATE_PREFIXES = ('backend/backups/', 'backend/images/', 'backend/backen/',
                    'backend/configs/paper_cache/', 'quinex-tester/.uie-cache/')
PRIVATE_NAMES = {'users.json', '\u5927\u6a21\u578bkey.txt'}
ROOT_DOC_PREFIXES = ('agent_', 'writing_', 'knowledge_', 'paper_', 'check_', 'student_',
                     'degree_', 'batch_', 'format_', 'workspace_', 'ui_', 'english_', 'openjiuwen_')
SECRET_ENV = re.compile(r'PASSWORD|SECRET|TOKEN|API_KEY|ACCESS_KEY', re.I)
SENSITIVE = re.compile(r'\bsk-[A-Za-z0-9]{24,}\b|\bhf_[A-Za-z0-9]{24,}\b|\bAKIA[0-9A-Z]{16}\b|'
                       r'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----')


def included(relative):
    path = Path(relative)
    if any(part in SKIP or part.startswith(('.venv', '.uv-')) for part in path.parts[:-1]):
        return False
    if relative.startswith(PRIVATE_PREFIXES) or path.name in PRIVATE_NAMES:
        return False
    if path.name.startswith('.env'):
        return path.name in {'.env.example', '.env.sample'}
    if '/' not in relative and path.suffix == '.md':
        return path.name == 'README_AGENT.md' or path.name.startswith(ROOT_DOC_PREFIXES) or relative == '\u672c\u5730\u5b89\u5168\u542f\u52a8.md'
    return path.suffix.lower() in EXTENSIONS or path.name in {'.gitignore', 'LICENSE', 'Dockerfile'}


def decoded(raw):
    if raw.startswith((b'\xff\xfe', b'\xfe\xff')):
        return raw.decode('utf-16')
    try:
        return raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        return raw.decode('gb18030')


def prepared_content(relative, raw):
    """Only the snapshot loses literal environment-secret defaults; local files stay untouched."""
    if not relative.endswith('.py') or '/tests/' in relative or Path(relative).name.startswith('test_'):
        return raw, []
    source = decoded(raw)
    tree = ast.parse(source, filename=relative)
    lines = source.encode('utf-8').splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    changes, replacements = [], []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or len(node.args) < 2 or not isinstance(node.func, ast.Attribute):
            continue
        function = ast.unparse(node.func)
        if function not in {'os.getenv', 'os.environ.get'}:
            continue
        key, default = node.args[:2]
        if (isinstance(key, ast.Constant) and isinstance(key.value, str) and SECRET_ENV.search(key.value)
                and isinstance(default, ast.Constant) and isinstance(default.value, str) and default.value
                and not default.value.startswith(('dev-', 'offline-', 'test-', 'fake-'))):
            start = offsets[default.lineno - 1] + default.col_offset
            end = offsets[default.end_lineno - 1] + default.end_col_offset
            replacements.append((start, end, b"''"))
            changes.append({'path': relative, 'line': default.lineno, 'environment_key': key.value})
    content = source.encode('utf-8')
    for start, end, value in sorted(replacements, reverse=True):
        content = content[:start] + value + content[end:]
    if replacements:
        ast.parse(content, filename=relative)
        return content, changes
    return raw, changes


def collect():
    selected, sanitized, findings = {}, [], []
    extra = [ROOT / '.gitignore', ROOT / 'backend/.env.example']
    for path in sorted(set(candidates()) | set(extra)):
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(ROOT):
            continue
        relative = path.relative_to(ROOT).as_posix()
        if not included(relative) or path.stat().st_size > 3 * 1024 * 1024:
            continue
        raw, changes = prepared_content(relative, path.read_bytes())
        sanitized.extend(changes)
        if path.suffix.lower() not in {'.png'}:
            text = decoded(raw)
            for number, line in enumerate(text.splitlines(), 1):
                if SENSITIVE.search(line):
                    findings.append({'path': relative, 'line': number, 'kind': 'credential-shaped literal'})
        selected[relative] = raw
    return selected, sanitized, findings


def git(*args, data=None, env=None):
    return subprocess.check_output(['git', *args], cwd=ROOT, input=data, env=env).decode('utf-8').strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--branch', required=True)
    parser.add_argument('--commit', action='store_true', help='Create/update only this local snapshot ref; never push')
    args = parser.parse_args()
    if not re.fullmatch(r'codex/[a-z0-9][a-z0-9_-]{0,70}', args.branch):
        parser.error('Use a simple codex/ source snapshot branch name.')
    selected, sanitized, findings = collect()
    report = {'branch': args.branch, 'files': len(selected), 'snapshot_only_sanitized': sanitized,
              'credential_findings': findings, 'changes_worktree_or_normal_index': False,
              'contains_production_data': False, 'commit': None}
    if findings:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        raise SystemExit(1)
    if args.commit:
        ref = 'refs/heads/' + args.branch
        prior = subprocess.run(['git', 'rev-parse', '--verify', ref], cwd=ROOT,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        parent = prior.stdout.strip() if prior.returncode == 0 else None
        folder = ROOT / 'backend/temp'
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='source_index_', dir=folder) as temporary:
            environment = {**os.environ, 'GIT_INDEX_FILE': str(Path(temporary) / 'index')}
            git('read-tree', '--empty', env=environment)
            records = []
            for name, raw in sorted(selected.items()):
                blob = git('hash-object', '-w', '--stdin', data=raw)
                records.append(f'100644 {blob}\t{name}'.encode('utf-8') + b'\0')
            git('update-index', '-z', '--index-info', data=b''.join(records), env=environment)
            tree = git('write-tree', env=environment)
            parents = ['-p', parent] if parent else []
            commit = git('commit-tree', tree, *parents, data=b'Checkpoint current application source without runtime data\n')
            git('update-ref', ref, commit, parent or '0' * 40)
            report.update(commit=commit, tree=tree, parent=parent,
                          content_sha256=hashlib.sha256(b''.join(selected[k] for k in sorted(selected))).hexdigest())
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

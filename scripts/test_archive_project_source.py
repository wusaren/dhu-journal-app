"""Exercise local source archives using artificial files, never project credentials."""

from contextlib import redirect_stdout
import hashlib
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import archive_project_source as snapshot


class SourceArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def put(self, relative, content=b'artificial test content'):
        target = self.root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return target

    def archive(self, label='unit_test'):
        output = StringIO()
        with patch.object(snapshot, 'ROOT', self.root), \
                patch.object(snapshot.subprocess, 'check_output', return_value='test-commit\n'), \
                patch('sys.argv', ['archive_project_source.py', '--label', label]), \
                redirect_stdout(output):
            snapshot.main()
        return json.loads(output.getvalue())

    def test_archive_preserves_source_and_verifies_content_hashes(self):
        source = self.put('backend/example.py', b'print("test")\n')
        self.put('front/dhu-Journal-app/src/test.ts')
        self.put('front/dhu-Journal-app/scripts/test_example.cjs')
        self.put('docs/README.md')
        result = self.archive()
        manifest = json.loads(Path(result['manifest']).read_text(encoding='utf-8'))
        self.assertTrue(result['verified'])
        self.assertFalse(result['historical_pre_redesign'])
        self.assertTrue(manifest['private_local_only'])
        self.assertIn('at archive time', manifest['scope'])
        self.assertEqual(source.read_bytes(), b'print("test")\n')
        archive = Path(result['archive'])
        self.assertEqual(manifest['archive_sha256'], hashlib.sha256(archive.read_bytes()).hexdigest())
        with ZipFile(archive) as opened:
            self.assertIsNone(opened.testzip())
            self.assertEqual(len(opened.namelist()), 4)
            for row in manifest['files']:
                content = opened.read(row['path'])
                self.assertEqual(row['sha256'], hashlib.sha256(content).hexdigest())
                self.assertEqual(row['bytes'], len(content))

    def test_environment_data_dependencies_and_large_files_are_excluded(self):
        for name in ('backend/.env', 'backend/.env.local', '.env',
                     '\u5927\u6a21\u578bkey.txt', 'backend/uploads/paper.md',
                     'backend/instance/app.json', 'backend/backups/previous.py',
                     'backend/temp/generated.py', 'backend/logs/a.txt',
                     'backend/.venv/secret.py', 'backend/__pycache__/test.py',
                     'front/dhu-Journal-app/node_modules/test.js', 'backend/local.sqlite3'):
            self.put(name)
        self.put('backend/oversized.json', b'x' * (3 * 1024 * 1024 + 1))
        self.put('backend/kept.py')
        with ZipFile(self.archive()['archive']) as archive:
            self.assertEqual(archive.namelist(), ['backend/kept.py'])

    def test_repeated_label_creates_new_archive_not_overwrite(self):
        self.put('backend/kept.py')
        first = self.archive()
        second = self.archive()
        self.assertNotEqual(first['archive'], second['archive'])
        self.assertTrue(Path(first['archive']).is_file())

    def test_invalid_label_cannot_escape_archive_directory(self):
        with redirect_stdout(StringIO()), patch('sys.stderr', StringIO()):
            with self.assertRaises(SystemExit):
                self.archive('../outside')
        self.assertFalse((self.root / 'backend/backups').exists())


if __name__ == '__main__':
    unittest.main()

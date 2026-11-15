"""Offline safety regression tests; no server access."""

from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from recover_journal_offline import parse_value, read_committed, reconstruct


class RecoveryTests(unittest.TestCase):
    def test_literals(self):
        self.assertEqual(parse_value(b"'a\\\\b'"), 'a\\b')
        self.assertEqual(parse_value(b'NULL'), None)
        self.assertEqual(parse_value(b'-5'), -5)
        self.assertEqual(parse_value("'中文'".encode()), '中文')

    def test_untested_escape_rejected(self):
        with self.assertRaises(ValueError):
            parse_value(b"'a\\x0ab'")

    def test_expression_rejected(self):
        with self.assertRaises(ValueError):
            parse_value(b'CURRENT_TIMESTAMP()')

    def test_deleted_record_not_resurrected(self):
        events = [{'table': 'papers', 'operation': 'DELETE', 'before': {1: 215}, 'after': {}}]
        rows, deleted, _ = reconstruct(events, {'papers': ['id']})
        self.assertEqual(rows['papers'], {})
        self.assertEqual(deleted['papers'], {215})

    def test_inconsistent_before_image_rejected(self):
        events = [{'table': 'papers', 'operation': 'INSERT', 'before': {}, 'after': {1: 1, 2: 'a'}},
                  {'table': 'papers', 'operation': 'UPDATE', 'before': {1: 1, 2: 'b'}, 'after': {1: 1, 2: 'c'}}]
        with self.assertRaises(ValueError):
            reconstruct(events, {'papers': ['id', 'title']})

    def test_partial_image_rejected(self):
        with self.assertRaises(ValueError):
            reconstruct([{'table': 'papers', 'operation': 'INSERT', 'before': {}, 'after': {1: 1}}],
                        {'papers': ['id', 'title']})

    def parse(self, body):
        with patch('recover_journal_offline.subprocess.run', return_value=SimpleNamespace(stdout=body)):
            return read_committed([Path('private.bin')])

    def test_uncommitted_rows_rejected(self):
        with self.assertRaises(ValueError):
            self.parse(b'BEGIN\n### INSERT INTO `journal`.`papers`\n### SET\n###   @1=1 /* INT meta=0 */\n')

    def test_committed_rows_accepted(self):
        rows = self.parse(b'BEGIN\n### INSERT INTO `journal`.`papers`\n### SET\n###   @1=1 /* INT meta=0 */\nCOMMIT/*!*/;\n')
        self.assertEqual(len(rows), 1)

    def test_rollback_discarded(self):
        rows = self.parse(b'BEGIN\n### INSERT INTO `journal`.`papers`\n### SET\n###   @1=1 /* INT meta=0 */\nROLLBACK;\n')
        self.assertEqual(rows, [])

    def test_drop_never_replayed(self):
        self.assertEqual(self.parse(b'DROP TABLE papers;\nBEGIN\n'), [])


if __name__ == '__main__':
    unittest.main()

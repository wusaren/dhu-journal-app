"""The public snapshot policy is independent of project credentials and Git mutations."""

import unittest

from publish_source_snapshot import included, prepared_content, SENSITIVE


class SnapshotPolicyTests(unittest.TestCase):
    def test_private_paths_are_never_selected(self):
        for path in ('backend/.env', '.env.local', 'backend/config/users.json',
                     'backend/images/paper.png', 'backend/configs/paper_cache/user_2.json',
                     'backend/backups/old.py', 'quinex-tester/.uie-cache/model.json',
                     'backend/instance/data.json', 'backend/uploads/paper.md', 'backend/temp/artifact.py'):
            self.assertFalse(included(path), path)
        self.assertTrue(included('backend/.env.example'))
        self.assertTrue(included('front/dhu-Journal-app/src/App.vue'))

    def test_secret_defaults_are_removed_only_from_published_bytes(self):
        original = "# 人工配置测试\nDB_PASSWORD = os.getenv('DB_PASSWORD', 'artificial-private-value')\n".encode()
        result, changes = prepared_content('backend/config/config.py', original)
        self.assertIn(b"os.getenv('DB_PASSWORD', '')", result)
        self.assertNotIn(b'artificial-private-value', result)
        self.assertIn(b'artificial-private-value', original)
        self.assertEqual(changes[0]['environment_key'], 'DB_PASSWORD')

    def test_nonsecret_and_offline_fixture_defaults_are_preserved(self):
        raw = b"MODEL_NAME = os.getenv('MODEL_NAME', 'qwen-plus')\nTOKEN = os.getenv('AGENT_INTERNAL_TOKEN', 'offline-fake-token')\n"
        self.assertEqual(prepared_content('backend/example.py', raw), (raw, []))

    def test_real_shaped_credentials_are_flagged_without_printing_them(self):
        self.assertTrue(SENSITIVE.search('sk-' + 'a' * 32))
        self.assertFalse(SENSITIVE.search('sk-offline-test-key'))


if __name__ == '__main__':
    unittest.main()

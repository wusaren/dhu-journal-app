"""Real Windows parent/child smoke tests; no application, database or model startup."""

from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import local_service_processes as manager
import start_local_system as launcher


@unittest.skipUnless(os.name == 'nt', 'Windows local launcher')
class ProcessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=launcher.ROOT / 'backend/temp')
        self.root = Path(self.temp.name)
        self.parents = []

    def tearDown(self):
        for process, record in self.parents:
            manager.stop_service(record, emit=lambda line: None)
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)
            if process.stdout:
                process.stdout.close()
        self.temp.cleanup()

    def child_tree(self):
        code = "import subprocess,sys,time; p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(90)'],stdout=subprocess.DEVNULL); print(p.pid,flush=True); time.sleep(90)"
        process = subprocess.Popen([sys.executable, '-c', code], stdout=subprocess.PIPE,
                                   text=True, creationflags=subprocess.CREATE_NO_WINDOW)
        child_pid = int(process.stdout.readline().strip())
        record = manager.capture_service('backend', process.pid)
        self.parents.append((process, record))
        self.assertIn(child_pid, [item['pid'] for item in record['descendants']])
        return process, record

    def test_real_parent_child_tree_is_stopped_and_repeated_stop_is_harmless(self):
        process, record = self.child_tree()
        self.assertEqual(manager.service_status(record)['status'], 'running')
        self.assertTrue(manager.stop_service(record))
        process.wait(timeout=5)
        self.assertEqual(manager.service_status(record)['status'], 'stopped')
        self.assertTrue(manager.stop_service(record))

    def test_creation_time_mismatch_does_not_stop_a_live_process(self):
        process, record = self.child_tree()
        changed = deepcopy(record)
        changed['identity']['create_time'] += 1
        changed['descendants'] = []
        self.assertTrue(manager.stop_service(changed))
        self.assertIsNone(process.poll())
        self.assertEqual(manager.verified_process(changed['identity'])[1], 'different')

    def test_reused_pid_is_skipped_before_restricted_command_line_is_read(self):
        process, record = self.child_tree()
        changed = deepcopy(record)
        changed['identity']['create_time'] -= 60
        changed['descendants'] = []
        with patch.object(manager, 'fingerprint', side_effect=manager.psutil.AccessDenied(process.pid)) as identity:
            self.assertEqual(manager.verified_process(changed['identity'])[1], 'different')
            self.assertEqual(manager.service_status(changed)['status'], 'stopped')
            self.assertTrue(manager.stop_service(changed))
            identity.assert_not_called()
        self.assertIsNone(process.poll())

    def test_matching_creation_time_with_unreadable_identity_is_still_protected(self):
        process, record = self.child_tree()
        with patch.object(manager, 'fingerprint', side_effect=manager.psutil.AccessDenied(process.pid)):
            self.assertEqual(manager.verified_process(record['identity'])[1], 'unverified')
            self.assertFalse(manager.stop_service(record, emit=lambda line: None))
        self.assertIsNone(process.poll())

    def test_command_or_executable_mismatch_never_matches(self):
        process, record = self.child_tree()
        for key in ('executable', 'command_sha256'):
            expected = {**record['identity'], key: 'not-the-same-process'}
            self.assertEqual(manager.verified_process(expected)[1], 'different')
            self.assertIsNone(process.poll())

    def test_live_legacy_pid_without_identity_is_never_stopped(self):
        process, _ = self.child_tree()
        self.assertFalse(manager.stop_service({'name': 'backend', 'pid': process.pid}))
        self.assertIsNone(process.poll())

    def test_saved_descendants_can_be_stopped_when_the_parent_exited(self):
        process, record = self.child_tree()
        process.terminate()
        process.wait(timeout=5)
        self.assertEqual(manager.service_status(record)['status'], 'partial')
        self.assertTrue(manager.stop_service(record))
        self.assertEqual(manager.service_status(record)['status'], 'stopped')

    def test_atomic_state_and_project_boundary(self):
        folder = self.root / 'logs/startup_test'
        folder.mkdir(parents=True)
        state = {'version': 2, 'project_root': str(self.root), 'services': []}
        manager.write_state(folder, state)
        self.assertEqual(manager.latest_state(self.root), (folder, state))
        self.assertEqual(list(folder.glob('*.tmp')), [])
        state['project_root'] = str(self.root / 'another-project')
        manager.write_state(folder, state)
        with self.assertRaisesRegex(RuntimeError, 'different project'):
            manager.latest_state(self.root)

    def test_action_lock_refuses_a_concurrent_action(self):
        with manager.action_lock(self.root):
            with self.assertRaisesRegex(RuntimeError, 'Another start/stop'):
                with manager.action_lock(self.root):
                    self.fail('A second controller acquired the lock.')

    def test_no_state_read_is_readonly(self):
        self.assertEqual(manager.latest_state(self.root), (None, None))
        self.assertFalse((self.root / 'logs').exists())

    def test_legacy_record_is_read_but_not_upgraded_from_live_pid(self):
        process, _ = self.child_tree()
        folder = self.root / 'logs/startup_test'
        folder.mkdir(parents=True)
        state = {'url': 'http://127.0.0.1:5173', 'services': [{'name': 'backend', 'pid': process.pid}]}
        (folder / 'services.json').write_text(json.dumps(state), encoding='utf-8')
        self.assertEqual(manager.latest_state(self.root), (folder, state))
        self.assertEqual(manager.service_status(state['services'][0])['status'], 'unverified')

    def test_stop_action_updates_state_and_can_repeat_without_starting_the_app(self):
        process, record = self.child_tree()
        folder = self.root / 'logs/startup_test'
        folder.mkdir(parents=True)
        state = {'version': 2, 'project_root': str(self.root), 'status': 'running', 'services': [record]}
        manager.write_state(folder, state)
        with patch.object(launcher, 'ROOT', self.root), \
                patch.object(launcher.sys, 'argv', ['launcher', '--stop']), \
                patch.object(launcher, 'occupied_ports', return_value=[]), \
                patch.object(launcher, 'probe', side_effect=AssertionError('No dependency/database probe is permitted.')):
            self.assertEqual(launcher.main(), 0)
            process.wait(timeout=5)
            self.assertEqual(manager.latest_state(self.root)[1]['status'], 'stopped')
            self.assertEqual(launcher.main(), 0)

    def test_controller_process_is_protected_even_if_its_identity_was_saved(self):
        identity = manager.fingerprint(manager.psutil.Process())
        self.assertFalse(manager.stop_service({'name': 'backend', 'pid': os.getpid(),
                                              'identity': identity, 'descendants': []}))
        self.assertTrue(manager.psutil.pid_exists(os.getpid()))


if __name__ == '__main__':
    unittest.main()

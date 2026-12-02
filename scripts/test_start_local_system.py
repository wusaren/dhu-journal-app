import os
from contextlib import ExitStack, nullcontext
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

import start_local_system as launcher


class LauncherTests(unittest.TestCase):
    def test_probe_does_not_expose_private_errors(self):
        with patch.object(launcher.subprocess, 'run', return_value=SimpleNamespace(returncode=1, stderr=b'private-key')):
            with self.assertRaises(RuntimeError) as caught:
                launcher.probe('python', '', {})
        self.assertNotIn('private-key', str(caught.exception))

    def run_main(self, args, occupied):
        with patch.object(launcher.sys, 'argv', ['launcher'] + args), \
                patch.object(launcher, 'action_lock', return_value=nullcontext()), \
                patch.object(launcher, 'latest_state', return_value=(None, None)), \
                patch.object(Path, 'is_file', return_value=True), \
                patch.object(Path, 'is_dir', return_value=True), \
                patch.object(launcher.shutil, 'which', return_value='npm.cmd'), \
                patch.object(launcher, 'probe', return_value='True'), \
                patch.object(launcher, 'read_dashscope_key', return_value=None), \
                patch.object(launcher, 'listening', return_value=occupied), \
                patch.object(launcher.subprocess, 'Popen') as spawn, \
                patch.object(launcher.getpass, 'getpass') as prompt:
            result = launcher.main()
            spawn.assert_not_called()
            prompt.assert_not_called()
            return result

    def test_check_only_never_launches(self):
        self.assertEqual(self.run_main(['--check'], False), 0)

    def test_occupied_ports_never_launch(self):
        self.assertEqual(self.run_main([], True), 1)

    def test_check_can_report_occupied_ports(self):
        self.assertEqual(self.run_main(['--check'], True), 0)

    def test_dependency_probe_failure_never_launches(self):
        with patch.object(launcher.sys, 'argv', ['launcher']), \
                patch.object(launcher, 'action_lock', return_value=nullcontext()), \
                patch.object(launcher, 'latest_state', return_value=(None, None)), \
                patch.object(launcher, 'listening', return_value=False), \
                patch.object(Path, 'is_file', return_value=True), \
                patch.object(Path, 'is_dir', return_value=True), \
                patch.object(launcher.shutil, 'which', return_value='npm.cmd'), \
                patch.object(launcher, 'probe', side_effect=RuntimeError('unavailable')), \
                patch.object(launcher.subprocess, 'Popen') as spawn:
            with self.assertRaises(RuntimeError):
                launcher.main()
            spawn.assert_not_called()

    def test_stop_and_status_never_probe_database_or_model_or_prompt_for_key(self):
        for flag, function in (('--stop', 'stop_current'), ('--status', 'show_status')):
            with patch.object(launcher.sys, 'argv', ['launcher', flag]), \
                    patch.object(launcher, 'action_lock', return_value=nullcontext()), \
                    patch.object(launcher, function, return_value=0) as action, \
                    patch.object(launcher, 'probe') as probe, \
                    patch.object(launcher.subprocess, 'Popen') as spawn, \
                    patch.object(launcher.getpass, 'getpass') as prompt:
                self.assertEqual(launcher.main(), 0)
                action.assert_called_once()
                probe.assert_not_called()
                spawn.assert_not_called()
                prompt.assert_not_called()

    def test_already_running_is_idempotent_and_does_not_probe_or_spawn(self):
        previous = {'version': 2, 'services': [{'name': name, 'pid': number} for number, name in
                    enumerate(('backend', 'core', 'frontend'), 1001)]}
        with patch.object(launcher.sys, 'argv', ['launcher', '--no-browser']), \
                patch.object(launcher, 'action_lock', return_value=nullcontext()), \
                patch.object(launcher, 'latest_state', return_value=(Path('logs/test'), previous)), \
                patch.object(launcher, 'service_status', side_effect=lambda row: {**row, 'status': 'running'}), \
                patch.object(launcher, 'occupied_ports', return_value=['backend', 'core', 'frontend']), \
                patch.object(launcher, 'probe') as probe, \
                patch.object(launcher.subprocess, 'Popen') as spawn:
            self.assertEqual(launcher.main(), 0)
            probe.assert_not_called()
            spawn.assert_not_called()

    def test_check_does_not_acquire_a_writing_action_lock(self):
        with patch.object(launcher.sys, 'argv', ['launcher', '--check']), \
                patch.object(launcher, 'start', return_value=0), \
                patch.object(launcher, 'action_lock') as lock:
            self.assertEqual(launcher.main(), 0)
            lock.assert_not_called()

    def test_save_and_forget_key_do_not_start_or_stop_services(self):
        for flag, function in (('--save-key', 'prompt_and_save_key'), ('--forget-key', 'forget_dashscope_key')):
            with patch.object(launcher.sys, 'argv', ['launcher', flag]), \
                    patch.object(launcher, function, return_value=True) as credential, \
                    patch.object(launcher, 'start') as start, patch.object(launcher, 'stop_current') as stop, \
                    patch.object(launcher, 'probe') as probe:
                self.assertEqual(launcher.main(), 0)
                credential.assert_called_once()
                start.assert_not_called()
                stop.assert_not_called()
                probe.assert_not_called()

    def test_key_prompt_cannot_fall_back_to_visible_input(self):
        with patch.object(launcher.sys.stdin, 'isatty', return_value=False), \
                patch.object(launcher.getpass, 'getpass') as prompt:
            with self.assertRaisesRegex(RuntimeError, 'interactive'):
                launcher.prompt_and_save_key()
            prompt.assert_not_called()

    def start_in_temporary_root(self, fail=False, *, override=False, custom_endpoint=False, first_start=False):
        children = [SimpleNamespace(pid=number, poll=lambda: None) for number in (1001, 1002, 1003)]
        with tempfile.TemporaryDirectory(dir=launcher.ROOT / 'backend/temp') as temporary, ExitStack() as key_fixtures:
            root = Path(temporary)
            snapshots = []
            def save(folder, state):
                snapshots.append(deepcopy(state))
            def capture(name, pid):
                return {'name': name, 'pid': pid, 'identity': {'pid': pid, 'create_time': 1,
                        'executable': 'fixture', 'command_sha256': 'fixture'}, 'descendants': []}
            values = {name: '' for name in launcher.MODEL_KEY_NAMES}
            values.update(API_BASE='https://example.invalid' if custom_endpoint else launcher.DASHSCOPE_BASE,
                          MODEL_PROVIDER='OpenAI')
            if override:
                values['BAILIAN_API_KEY'] = 'explicit-fixture-key'
            key = 'first-start-fixture-key' if first_start else 'vault-fixture-key'
            key_fixtures.enter_context(patch.dict(os.environ, values))
            read = key_fixtures.enter_context(patch.object(launcher, 'read_dashscope_key', return_value=None if first_start else key))
            prompt = key_fixtures.enter_context(patch.object(launcher.getpass, 'getpass', return_value=key))
            key_fixtures.enter_context(patch.object(launcher.sys.stdin, 'isatty', return_value=True))
            save_key = key_fixtures.enter_context(patch.object(launcher, 'save_dashscope_key'))
            with patch.object(launcher, 'ROOT', root), \
                    patch.object(launcher.sys, 'argv', ['launcher', '--no-browser']), \
                    patch.object(launcher, 'action_lock', return_value=nullcontext()), \
                    patch.object(launcher, 'latest_state', return_value=(None, None)), \
                    patch.object(launcher, 'occupied_ports', return_value=[]), \
                    patch.object(Path, 'is_file', return_value=True), \
                    patch.object(Path, 'is_dir', return_value=True), \
                    patch.object(launcher.shutil, 'which', return_value='npm.cmd'), \
                    patch.object(launcher, 'probe', side_effect=['True', 'False', 'ok']) as probe, \
                    patch.object(launcher, 'ready', return_value=True), \
                    patch.object(launcher, 'capture_service', side_effect=capture), \
                    patch.object(launcher, 'write_state', side_effect=save), \
                    patch.object(launcher.subprocess, 'Popen', side_effect=[children[0], RuntimeError('fixture failure')] if fail else children) as spawn, \
                    patch.object(launcher.subprocess, 'run') as cleanup, \
                    patch.object(launcher.webbrowser, 'open') as browser:
                if custom_endpoint and not override:
                    with self.assertRaisesRegex(RuntimeError, 'official DashScope endpoint'):
                        launcher.main()
                    spawn.assert_not_called()
                    prompt.assert_not_called()
                elif fail:
                    with self.assertRaisesRegex(RuntimeError, 'fixture failure'):
                        launcher.main()
                    cleanup.assert_called_once_with(['taskkill', '/PID', '1001', '/T', '/F'], capture_output=True)
                    self.assertEqual(snapshots[-1]['status'], 'failed')
                else:
                    self.assertEqual(launcher.main(), 0)
                    self.assertEqual(spawn.call_count, 3)
                    self.assertEqual(snapshots[-1]['status'], 'running')
                    self.assertEqual(len(snapshots[-1]['services']), 3)
                    self.assertEqual(snapshots[-1]['project_root'], str(root.resolve()))
                    self.assertTrue(any(len(state['services']) == 1 for state in snapshots))
                    cleanup.assert_not_called()
                    for call in probe.call_args_list:
                        self.assertFalse(set(launcher.MODEL_KEY_NAMES) & call.args[2].keys())
                    environments = [call.kwargs['env'] for call in spawn.call_args_list]
                    self.assertFalse(set(launcher.MODEL_KEY_NAMES) & environments[0].keys())
                    self.assertFalse(set(launcher.MODEL_KEY_NAMES) & environments[2].keys())
                    expected_key = 'explicit-fixture-key' if override else key
                    self.assertEqual(environments[1]['DASHSCOPE_API_KEY'], expected_key)
                    self.assertNotIn(expected_key, str(snapshots))
                    self.assertNotIn(expected_key, str(spawn.call_args_list[1].args[0]))
                    if override:
                        read.assert_not_called()
                    if first_start:
                        prompt.assert_called_once()
                        save_key.assert_called_once_with(root, key)
                    else:
                        prompt.assert_not_called()
                        save_key.assert_not_called()
                browser.assert_not_called()

    def test_start_records_identities_before_readiness_and_saves_each_service(self):
        self.start_in_temporary_root()

    def test_start_failure_only_cleans_processes_spawned_by_this_invocation(self):
        self.start_in_temporary_root(fail=True)

    def test_first_start_saves_hidden_input_for_later_launches(self):
        self.start_in_temporary_root(first_start=True)

    def test_saved_key_is_not_sent_to_custom_endpoint(self):
        self.start_in_temporary_root(custom_endpoint=True)

    def test_explicit_environment_key_can_override_saved_key_for_custom_endpoint(self):
        self.start_in_temporary_root(override=True, custom_endpoint=True)

    def test_stop_checks_all_services_even_if_one_stop_fails(self):
        previous = {'version': 2, 'services': [{'name': name, 'pid': number} for number, name in
                    enumerate(('backend', 'core', 'frontend'), 1001)]}
        with patch.object(launcher, 'latest_state', return_value=(Path('logs/test'), previous)), \
                patch.object(launcher, 'stop_service', side_effect=[False, True, True]) as stop, \
                patch.object(launcher, 'write_state') as save:
            self.assertEqual(launcher.stop_current(), 1)
            self.assertEqual(stop.call_count, 3)
            save.assert_not_called()

    def test_stop_without_saved_record_never_uses_port_based_killing(self):
        with patch.object(launcher, 'latest_state', return_value=(None, None)), \
                patch.object(launcher, 'occupied_ports', return_value=['Backend: 5000']), \
                patch.object(launcher, 'stop_service') as stop:
            self.assertEqual(launcher.stop_current(), 1)
            stop.assert_not_called()


if __name__ == '__main__':
    unittest.main()

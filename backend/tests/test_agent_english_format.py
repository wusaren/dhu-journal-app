"""Profile intent continuity, real English tool routing and isolated web integration."""

import asyncio
from io import BytesIO
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from docx import Document
from agent.dynamic_core import DynamicRun, compact_observation
from agent.format_profiles import FileFormatProfiles
from agent.turn_state import InvalidTurnState, parse_turn_state
from agent.paper_knowledge import get_format_rules
from agent.dynamic_access import issue_tool_grant
from agent.task_store import AgentTaskStore
from models import FormatCheckFile, db


def check_frame(**extra):
    return {'kind': 'check', 'goal': '检查论文格式', 'scope_source': 'current_message',
            'scope_quote': '检查格式', 'requested_checks': ['format_check'], **extra}


class EnglishTurnTests(unittest.IsolatedAsyncioTestCase):
    def payload(self, **extra):
        return {'role': 'student', 'message': '请按英文期刊规则检查格式', 'allowed_checks': ['format_check', 'term_check'],
                'available_files': [{'file_id': 7, 'title': '人工论文'}], 'context': {}, **extra}

    def test_profile_selection_needs_current_quote_or_matching_pending_task(self):
        state = check_frame(format_profile='english_journal', format_profile_source='current_message', format_profile_quote='英文期刊规则')
        self.assertEqual(parse_turn_state(state, '请按英文期刊规则检查格式', None)['format_profile'], 'english_journal')
        for quote in ('上次的英文期刊要求', ' '):
            with self.assertRaises(InvalidTurnState):
                parse_turn_state({**state, 'format_profile_quote': quote}, '请按英文期刊规则检查格式', None)
        continued = check_frame(scope_source='pending_task', scope_quote='', format_profile='english_journal',
            format_profile_source='pending_task', format_profile_quote='')
        with self.assertRaises(InvalidTurnState):
            parse_turn_state(continued, '传好了', {'requested_checks': ['format_check']})

    def test_profile_persists_across_missing_file_and_upload_followup(self):
        first = DynamicRun(self.payload(available_files=[]))
        first.apply_turn_state(check_frame(format_profile='english_journal'))
        self.assertTrue(first.ask_user('请上传DOCX。', ['file'], ['format_check'])['success'])
        pending = first.response()['pending_task']
        self.assertEqual(pending['format_profile'], 'english_journal')
        following = DynamicRun(self.payload(context={'pending_task': pending}))
        following.apply_turn_state(check_frame(scope_source='pending_task', scope_quote=''))
        self.assertEqual(following.active_format_profile, 'english_journal')
        self.assertEqual(following.context['pending_task']['format_profile'], 'english_journal')

    def test_english_abstract_does_not_itself_switch_the_detector(self):
        run = DynamicRun(self.payload(message='帮我检查硕士论文的英文摘要格式'))
        run.apply_turn_state(check_frame())
        self.assertEqual(run.active_format_profile, 'master_thesis')
        self.assertIn('Chinese_paper_detect_templates', run.format_rules('Abstract')['data']['source']['path'])

    def test_page_and_file_context_choose_english_and_can_be_explicitly_changed(self):
        run = DynamicRun(self.payload(format_profile='english_journal'))
        run.apply_turn_state(check_frame())
        self.assertEqual(run.active_format_profile, 'english_journal')
        run.apply_turn_state(check_frame(format_profile='master_thesis'))
        self.assertEqual(run.active_format_profile, 'master_thesis')

    async def test_profile_is_forwarded_to_existing_format_tool(self):
        run = DynamicRun(self.payload(format_profile='english_journal'))
        run.apply_turn_state(check_frame())
        captured = []
        class Reply:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self): return json.dumps({'success': True, 'data': {'format_profile': 'english_journal', 'summary': {}}}).encode()
        def open_request(request, **kwargs):
            captured.append(json.loads(request.data)); return Reply()
        with patch('agent.dynamic_core.urlrequest.urlopen', side_effect=open_request):
            self.assertTrue((await run.check('format_check', 7))['success'])
        self.assertEqual(captured[0]['format_profile'], 'english_journal')

    async def test_old_chinese_results_are_not_reused_for_an_english_check(self):
        old = {'success': True, 'data': {'summary': {'total_checks': 99}}}
        called = []
        def tool(action, file_id):
            called.append(action); return {'success': True, 'data': {'format_profile': 'english_journal', 'summary': {}}}
        run = DynamicRun(self.payload(format_profile='english_journal', previous_file_id=7,
            previous_results={'format_check': old}, context={'completed_checks': ['format_check']}), tool_caller=tool)
        run.apply_turn_state(check_frame())
        await run.check('format_check', 7)
        self.assertEqual(called, ['format_check'])
        self.assertEqual(run.context['completed_checks'], [])

    async def test_unsupported_english_operations_do_not_invoke_chinese_tools(self):
        calls = []
        run = DynamicRun(self.payload(format_profile='english_journal'), tool_caller=lambda *args: calls.append(args))
        run.apply_turn_state(check_frame(requested_checks=['term_check'], format_profile='english_journal'))
        self.assertFalse((await run.check('term_check', 7))['success'])
        self.assertFalse((await run.work_tool('start_batch_format'))['success'])
        self.assertEqual(calls, [])

    def test_english_rules_and_execution_warnings_are_visible_to_agent(self):
        rules = get_format_rules('Abstract', format_profile='english_journal')
        self.assertEqual(rules['data']['source']['path'], 'services/paper_detect_templates/Abstract.json')
        self.assertNotIn('References', get_format_rules(format_profile='english_journal')['data']['available_modules'])
        observation = compact_observation({'success': True, 'data': {'summary': {}, 'format_profile': 'english_journal',
            'warnings': ['Title-case fallback'], 'incomplete': True, 'module_errors': ['Table']}})
        self.assertEqual(observation['warnings'], ['Title-case fallback'])
        self.assertTrue(observation['incomplete'])


class EnglishRoutesTests(unittest.TestCase):
    def setUp(self):
        from tests.test_agent_files import AgentFilesTests
        AgentFilesTests.setUp(self)
        self.app.config.update(FORMAT_CHECK_REPORTS_FOLDER=str(self.root / 'reports'),
            FORMAT_CHECK_ANNOTATE_FOLDER=str(self.root / 'annotations'), FORMAT_CHECK_CONTENT_FOLDER=str(self.root / 'details'))

    def tearDown(self):
        from tests.test_agent_files import AgentFilesTests
        AgentFilesTests.tearDown(self)

    def upload(self, profile='english_journal'):
        document = Document()
        document.add_paragraph('Reliable Agents for Journal Review')
        document.add_paragraph('ZHANG San')
        document.add_paragraph('College of Computer Science, Artificial University, Shanghai, China')
        document.add_paragraph('Abstract: This is an artificial local test of document formatting with reliable rules and clear results.')
        document.add_paragraph('Keywords: agent; software; review')
        document.add_paragraph('0 Introduction')
        document.add_paragraph('This is an artificial local introduction.')
        stream = BytesIO(); document.save(stream); stream.seek(0)
        return self.client.post('/api/paper-format/save-temp', data={'file': (stream, 'artificial.docx'),
            'format_profile': profile, 'title': 'Artificial English paper'}).json['data']['file_id']

    def test_english_upload_has_its_own_page_and_agent_catalog(self):
        english = self.upload()
        master = self.upload('master_thesis')
        english_rows = self.client.get('/api/paper-format/files?format_profile=english_journal').json['data']
        master_rows = self.client.get('/api/paper-format/files').json['data']
        self.assertEqual([row['id'] for row in english_rows], [english])
        self.assertEqual([row['id'] for row in master_rows], [master])
        selected = self.client.put('/api/agent/current-file', json={'file_id': english}).json['data']['current_file']
        self.assertEqual(selected['format_profile'], 'english_journal')
        self.assertEqual([row['id'] for row in self.client.get('/api/agent/files?file_type=docx&catalog=english').json['data']['items']], [english])

    def test_real_page_and_internal_agent_share_the_english_service(self):
        ident = self.upload()
        with patch('requests.sessions.Session.request', side_effect=AssertionError('No external API permitted')):
            result = self.client.post('/api/english-paper-format/check-all', json={'file_id': ident, 'modules': ['Abstract']})
        self.assertEqual(result.status_code, 200, result.json)
        self.assertEqual(result.json['data']['format_profile'], 'english_journal')
        record = db.session.get(FormatCheckFile, ident)
        self.assertTrue(Path(record.report_path).is_file())
        self.assertTrue(Path(record.content_details_path).is_file())
        task, _ = AgentTaskStore().claim_request(1, 'english-agent-tool', 'artificial')
        grant = issue_tool_grant(1, 'student', [ident], task_id=task)
        seen = []
        def fake_tool(record, profile):
            seen.append((record.id, profile)); return {'success': True, 'data': {}}
        with patch('blueprints.agent.run_format_check', side_effect=fake_tool):
            response = self.client.post('/api/agent/internal/dynamic-tool', json={'action': 'format_check',
                'file_id': ident, 'format_profile': 'english_journal', 'grant': grant},
                headers={'X-Agent-Internal-Token': 'dev-agent-internal-token'})
        self.assertTrue(response.json['success'])
        self.assertEqual(seen, [(ident, 'english_journal')])

    def test_bad_profiles_paths_and_unavailable_operations_fail_before_execution(self):
        ident = self.upload()
        with patch('blueprints.english_format.run_format_check') as tool:
            for data in ({'file_id': ident, 'temp_file_path': 'C:/unrelated.docx'},
                         {'file_id': ident, 'enableFigureApi': True}, {'file_id': '1'}, {'file_id': ident, 'extra': True}):
                self.assertEqual(self.client.post('/api/english-paper-format/check-all', json=data).status_code, 400)
            tool.assert_not_called()
        self.assertEqual(self.client.post('/api/paper-format/save-temp', data={
            'file': (BytesIO(b'artificial'), 'bad.docx'), 'format_profile': '../../wrong'}).status_code, 400)
        self.assertEqual(self.app.test_client().post('/api/english-paper-format/check-all', json={'file_id': ident}).status_code, 401)
        for route in ('files', 'comprehensive-report'):
            self.assertEqual(self.client.get('/api/paper-format/' + route + '?format_profile=wrong').status_code, 400)

    def test_agent_upload_uses_page_profile_without_calling_chinese_checker(self):
        self.upload()
        fake = {'success': True, 'status': 'completed', 'intent': 'general_chat', 'answer': '人工验收回复',
                'routed_by': 'jiuwen_react_agent', 'tool_result': {}}
        with patch('agent.dynamic_service.call_dynamic_core', return_value=fake) as core:
            response = self.client.post('/api/agent/chat', json={'message': '检查格式', 'file_selection': {'file_id': 1},
                'request_id': 'english-page-context', 'page_context': {'format_profile': 'english_journal'}})
        self.assertTrue(response.json['success'])
        self.assertEqual(core.call_args.args[0]['format_profile'], 'english_journal')
        self.assertEqual(FileFormatProfiles().get(1), 'english_journal')

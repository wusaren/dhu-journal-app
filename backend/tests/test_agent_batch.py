"""Existing-batch analysis/export integration, isolated DB and synthetic records only."""

from datetime import datetime
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flask import Flask, g
from flask_security import Security
from flask_security.utils import login_user
from agent.batch_analysis import analyze_batch, module_checks
from agent.dynamic_access import authorize_tool, issue_tool_grant
from agent.dynamic_core import DynamicRun, build_react_agent, run_dynamic_agent
from agent.task_store import AgentTaskStore
from agent.turn_state import InvalidTurnState, parse_turn_state
from blueprints.agent import agent_bp
from models import BatchJob, PaperCheckResult, Role, User, db, user_datastore
from services.agent_batch_service import export_reports, get_analysis


class AnalysisTests(unittest.TestCase):
    def test_zero_rate_failures_missing_and_denominators(self):
        rows = [{'paper_id': i, 'check_status': status, 'pass_rate': rate, 'module_checks': details}
                for i, status, rate, details in [(1, 'completed', 95, {'Title': [True, False]}),
                    (2, 'completed', 0, None), (3, 'failed', None, None), (4, 'pending', None, None),
                    (5, 'completed', float('nan'), None)]]
        result = analyze_batch({'batch_id': 1, 'status': 'completed', 'declared_total': 5, 'pass_threshold': 85}, rows)
        self.assertEqual(result['counts']['threshold_passed'], 1)
        self.assertEqual(result['counts']['needs_revision'], 1)
        self.assertEqual(result['counts']['failed'], 1)
        self.assertEqual(result['counts']['unknown_pass_rate'], 1)
        self.assertEqual(result['average_pass_rate'], 47.5)
        self.assertEqual(result['average_sample_count'], 2)
        self.assertEqual(result['details_coverage'], {'readable': 1, 'completed': 3})
        self.assertEqual(result['module_statistics'][0]['failed_checks'], 1)

    def test_summary_and_corrupt_details_are_not_complete_evidence(self):
        for raw in [None, {'total_checks': 25}, {'Title': {'checks': {'a': {'ok': 'false'}}}}]:
            self.assertIsNone(module_checks(raw))
        self.assertEqual(module_checks({'Title': {'checks': {'a': {'ok': False}}}}), {'Title': [False]})

    def test_empty_batch_and_running_snapshot(self):
        data = analyze_batch({'batch_id': 1, 'status': 'running', 'declared_total': 2, 'pass_threshold': 85}, [])
        self.assertIsNone(data['average_pass_rate'])
        self.assertEqual(data['counts']['records'], 0)
        self.assertTrue(any('阶段性' in x for x in data['limitations']))
        self.assertTrue(any('不一致' in x for x in data['limitations']))


class BatchRoutesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / 'temp')
        self.root = Path(self.temp.name)
        self.environment = patch.dict(os.environ, {'AGENT_INTERNAL_TOKEN': 'batch-test-token',
                                                 'AGENT_TASK_DB': str(self.root / 'tasks.sqlite3')})
        self.environment.start()
        self.app = Flask(__name__)
        self.app.config.update(TESTING=True, SECRET_KEY='test', SECURITY_PASSWORD_SALT='test',
                               SQLALCHEMY_DATABASE_URI='sqlite://', WTF_CSRF_ENABLED=False,
                               BATCH_ARTIFACT_ROOT=str(self.root / 'batch_files'),
                               AGENT_BATCH_REPORT_FOLDER=str(self.root / 'reports'))
        db.init_app(self.app); Security(self.app, user_datastore); self.app.register_blueprint(agent_bp)
        @self.app.before_request
        def reset_identity():
            g.pop('_login_user', None)
        @self.app.get('/test-login/<int:user_id>')
        def login(user_id):
            login_user(db.session.get(User, user_id)); return 'ok'
        self.context = self.app.app_context(); self.context.push(); db.create_all()
        secretary = Role(name='secretary'); student = Role(name='student')
        for i in (1, 2, 3):
            db.session.add(User(id=i, username='fixture' + str(i), password='not-used',
                                fs_uniquifier='fixture' + str(i), active=True, roles=[student if i == 3 else secretary]))
        self.folder = self.root / 'batch_files' / 'batch_1'; self.folder.mkdir(parents=True)
        db.session.add_all([BatchJob(id=1, operator_id=1, total_papers=3, passed=3, status='completed', pass_threshold=85,
                                    output_path=str(self.folder), created_at=datetime(2026, 10, 24)),
                            BatchJob(id=2, operator_id=2, total_papers=0, status='completed'),
                            BatchJob(id=3, operator_id=None, total_papers=0, status='completed')])
        self.report = self.folder / 'sample_检查报告.txt'; self.report.write_text('Synthetic format report', encoding='utf-8')
        details = self.folder / 'sample_result.json'
        details.write_text(json.dumps({'Title': {'checks': {'alignment': {'ok': False}, 'font': {'ok': True}}}}), encoding='utf-8')
        db.session.add_all([PaperCheckResult(id=1, batch_job_id=1, original_filename='Synthetic paper.docx',
                            check_status='completed', pass_rate=95, details_json={'total_checks': 25}, report_path=str(self.report)),
                           PaperCheckResult(id=2, batch_job_id=1, original_filename='=Unsafe formula.docx',
                            check_status='completed', pass_rate=0),
                           PaperCheckResult(id=3, batch_job_id=1, original_filename='Failed paper.docx', check_status='failed')])
        db.session.commit(); self.client = self.app.test_client(); self.client.get('/test-login/1')

    def tearDown(self):
        db.session.remove(); db.drop_all(); self.context.pop(); self.environment.stop(); self.temp.cleanup()

    def invoke(self, action, batch_id=None, user_id=1, role='secretary', permitted=(1,)):
        task, _ = AgentTaskStore().claim_request(user_id, 'batch-fixture-' + str(user_id), 'fixture')
        grant = issue_tool_grant(user_id, role, [], task_id=task, batch_ids=list(permitted))
        return self.client.post('/api/agent/internal/batch-tool', json={'action': action, 'batch_id': batch_id, 'grant': grant},
                                headers={'X-Agent-Internal-Token': 'batch-test-token'})

    def test_catalog_is_owner_only_and_students_cannot_read(self):
        self.assertEqual([r['batch_id'] for r in self.client.get('/api/agent/batches').json['data']['batches']], [1])
        self.client.get('/test-login/3'); self.assertEqual(self.client.get('/api/agent/batches').status_code, 403)

    def test_chat_grant_remembers_batch_and_clears_only_batch_clarification(self):
        with self.client.session_transaction() as state:
            state['agent_dynamic_user_id'] = '1'
            state['agent_dynamic_pending_task'] = {'goal': '批次分析', 'requested_checks': [], 'missing_slots': ['batch_id']}
        response = {'success': True, 'intent': 'batch_report', 'answer': '读取完成', 'status': 'completed',
                    'routed_by': 'jiuwen_react_agent', 'pending_task': None,
                    'tool_result': {'batch_reference': {'batch_id': 1}}}
        with patch('agent.dynamic_service.call_dynamic_core', return_value=response) as core:
            result = self.client.post('/api/agent/chat', json={'message': '分析批次 #1'})
        self.assertTrue(result.json['success'])
        payload = core.call_args.args[0]
        self.assertTrue(payload['can_query_batches'])
        self.assertEqual(authorize_tool(payload['tool_grant'], 'get_batch_analysis', 1)['batch_ids'], [1])
        with self.client.session_transaction() as state:
            self.assertEqual(state['agent_batch_reference'], {'batch_id': 1})
            self.assertNotIn('agent_dynamic_pending_task', state)

    def test_old_task_query_does_not_replace_new_batch_context(self):
        store = AgentTaskStore(); task, _ = store.claim_request(1, 'old-batch-request', 'fixture')
        store.finish_request(task, 1, {'success': True, 'status': 'completed', 'intent': 'batch_report',
            'answer': '旧批次', 'tool_result': {'batch_reference': {'batch_id': 1}}})
        with self.client.session_transaction() as state:
            state['agent_dynamic_user_id'] = '1'; state['agent_latest_task_id'] = 'newer-request'
            state['agent_batch_reference'] = {'batch_id': 99}
        self.assertEqual(self.client.get('/api/agent/tasks/' + task).status_code, 200)
        with self.client.session_transaction() as state:
            self.assertEqual(state['agent_batch_reference'], {'batch_id': 99})

    def test_lost_export_reply_restores_original_snapshot_and_never_reexports(self):
        original = []
        request_id = 'lost-batch-export'
        conversation = self.client.get('/api/agent/conversations').json['data']['active_id']

        def lost_reply(payload):
            response = self.app.test_client().post('/api/agent/internal/batch-tool', json={
                'action': 'export_batch_report', 'batch_id': 1, 'grant': payload['tool_grant'],
            }, headers={'X-Agent-Internal-Token': 'batch-test-token'})
            self.assertTrue(response.json['success'])
            original.append(response.json['data'])
            raise TimeoutError('reply lost after report commit')

        with patch('agent.dynamic_service.call_dynamic_core', side_effect=lost_reply) as core:
            initial = self.client.post('/api/agent/chat', json={'message': '导出批次 #1 的报告',
                'request_id': request_id, 'conversation_id': conversation}).json
            self.assertEqual(initial['status'], 'uncertain')
            core.assert_called_once()

        paper = db.session.get(PaperCheckResult, 1)
        paper.pass_rate = 65
        db.session.commit()
        self.assertNotEqual(get_analysis(1, 1)['data']['snapshot_sha256'], original[0]['snapshot_sha256'])
        with patch('services.agent_batch_service.export_reports') as export:
            recovered = self.client.get('/api/agent/requests/' + request_id).json
            self.assertEqual(recovered['execution_diagnostic']['code'], 'batch_report_restored')
            self.assertEqual(recovered['recovery']['source'], 'batch_export_journal')
            self.assertEqual(recovered['tool_result']['batch_artifacts'], original[0]['artifacts'])
            self.assertEqual(recovered['tool_result']['batch_analysis']['snapshot_sha256'], original[0]['snapshot_sha256'])
            history = self.client.get('/api/agent/conversations').json['data']['messages']
            self.assertEqual(history[-1]['body']['tool_result']['batch_artifacts'], original[0]['artifacts'])
            for artifact in original[0]['artifacts']:
                with self.client.get(artifact['url']) as downloaded:
                    self.assertEqual(downloaded.status_code, 200)
            export.assert_not_called()
        self.client.get('/test-login/2')
        self.assertEqual(self.client.get('/api/agent/requests/' + request_id).status_code, 404)

    def test_role_change_cannot_replay_a_secretary_batch_catalog(self):
        store = AgentTaskStore(); task, _ = store.claim_request(1, 'catalog-before-role-change', 'fixture')
        store.finish_request(task, 1, {'success': True, 'status': 'awaiting_input', 'intent': 'clarification',
             'answer': '选择批次', 'tool_result': {'batch_choices': [{'batch_id': 1, 'declared_total': 3}]}})
        user = db.session.get(User, 1); user.roles = list(db.session.get(User, 3).roles); db.session.commit()
        response = self.client.get('/api/agent/tasks/' + task).json
        self.assertFalse(response['success'])
        self.assertNotIn('batch_choices', response.get('tool_result') or {})

    def test_grants_are_separate_from_paper_ids_and_enforce_role(self):
        for action in ['get_batch_analysis', 'export_batch_report']:
            with self.assertRaises(ValueError):
                authorize_tool(issue_tool_grant(1, 'secretary', [1]), action, 1)
            self.assertEqual(self.invoke(action, 1, role='student').status_code, 403)
        self.assertEqual(self.invoke('get_batch_analysis', 2, permitted=(2,)).status_code, 403)

    def test_analysis_ignores_legacy_passed_and_recovers_saved_details(self):
        response = self.invoke('get_batch_analysis', 1)
        self.assertEqual(response.status_code, 200)
        data = response.json['data']
        self.assertEqual(data['counts']['completed'], 2)
        self.assertEqual(data['counts']['threshold_passed'], 1)
        self.assertEqual(data['counts']['needs_revision'], 1)
        self.assertEqual(data['counts']['failed'], 1)
        self.assertEqual(data['details_coverage'], {'readable': 1, 'completed': 2})
        self.assertEqual(data['module_statistics'][0]['failed_checks'], 1)
        self.assertEqual(PaperCheckResult.query.count(), 3)

    def test_export_download_and_replay_without_detection(self):
        before = [(p.id, p.check_status, p.pass_rate) for p in PaperCheckResult.query.all()]
        result = self.invoke('export_batch_report', 1).json
        again = self.invoke('export_batch_report', 1).json
        self.assertEqual(result, again)
        self.assertTrue(result['success'])
        for artifact in result['data']['artifacts']:
            response = self.client.get(artifact['url'])
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.data.startswith(b'PK'))
            response.close()
        self.assertEqual(before, [(p.id, p.check_status, p.pass_rate) for p in PaperCheckResult.query.all()])

    def test_download_rechecks_owner_and_student_role(self):
        result = self.invoke('export_batch_report', 1).json
        url = result['data']['artifacts'][0]['url']
        self.client.get('/test-login/2'); self.assertEqual(self.client.get(url).status_code, 403)
        self.client.get('/test-login/3'); self.assertEqual(self.client.get(url).status_code, 403)

    def test_file_path_cannot_escape_batch_root(self):
        outside = self.root / 'private.txt'; outside.write_text('not a batch artifact')
        paper = db.session.get(PaperCheckResult, 1); paper.report_path = str(outside); db.session.commit()
        self.assertEqual(self.client.get('/api/agent/batches/1/papers/1/report').status_code, 404)
        data = get_analysis(1, 1)['data']
        self.assertFalse(data['papers'][0]['report_available'])

    def test_excel_filename_cannot_be_formula(self):
        from openpyxl import load_workbook
        from services.agent_batch_service import report_artifact
        data = export_reports(1, 1)['data']
        path = report_artifact(1, 1, data['snapshot_sha256'], 'excel')
        workbook = load_workbook(path)
        self.assertTrue(workbook.active['B3'].value.startswith("'="))
        self.assertNotEqual(workbook.active['B3'].data_type, 'f')
        workbook.close()


class BatchCoreTests(unittest.IsolatedAsyncioTestCase):
    async def test_repair_keeps_catalog_clarification_and_cites_only_observed_tool(self):
        from openjiuwen.core.foundation.llm import AssistantMessage
        from agent.dynamic_core import repair_final_decision
        from agent.decision import InvalidAgentDecision, parse_agent_decision
        run = self.run_for(caller=lambda *args: {'success': True, 'data': {
            'batches': [{'batch_id': 1, 'status': 'completed', 'declared_total': 2}]}})
        await run.batch_tool('list_batches', None)
        case = self

        class Model:
            async def invoke(self, **kwargs):
                case.assertIsNone(kwargs['tools'])
                schema = json.loads(kwargs['messages'][0]['content'].split('JSON：', 1)[1])
                case.assertEqual(schema['properties']['action'], {'const': 'clarify'})
                case.assertEqual(schema['properties']['missing_slots'], {'const': ['batch_id']})
                case.assertEqual(schema['properties']['evidence_tools'], {'const': ['list_batches']})
                return AssistantMessage(content=json.dumps({'action': 'clarify', 'answer': '查到一个已有批次，请选择。',
                    'reply_kind': 'tool_result', 'evidence_tools': ['list_batches'],
                    'missing_slots': ['batch_id'], 'requested_checks': []}))

        run.llm = Model()
        response = await repair_final_decision(run, 'invalid', InvalidAgentDecision('Invalid decision fields: evidence_tools'))
        run.apply_decision(parse_agent_decision(response['output']))
        self.assertEqual(run.response(response)['status'], 'awaiting_input')
        self.assertEqual(run.waiting['missing_slots'], ['batch_id'])
        self.assertEqual(list(run.batch_observations), [('list_batches', None)])

    async def test_actual_react_queries_then_exports_existing_batch_without_detection(self):
        from openjiuwen.core.foundation.llm import AssistantMessage, ToolCall
        import agent.dynamic_core as core
        calls = []
        data = {'message': '生成批次 #1 的分析报告', 'role': 'secretary', 'can_query_batches': True,
                'allowed_checks': ['format_check', 'term_check'], 'available_files': [], 'context': {}}

        class Model:
            round = 0
            async def invoke(self, **kwargs):
                self.round += 1
                if self.round == 1:
                    return AssistantMessage(content=json.dumps({'kind': 'batch', 'goal': '生成批次报告',
                        'scope_source': 'unspecified', 'scope_quote': '', 'requested_checks': [],
                        'batch_id': 1, 'batch_quote': '#1'}))
                if self.round in (2, 3):
                    name = 'get_batch_analysis' if self.round == 2 else 'export_batch_report'
                    return AssistantMessage(content='', tool_calls=[ToolCall(id='batch' + str(self.round),
                         type='function', name=name, arguments='{"batch_id":1}')])
                return AssistantMessage(content=json.dumps({'action': 'reply', 'answer': '已有批次报告已生成，没有重新检测。',
                    'reply_kind': 'tool_result', 'evidence_tools': ['export_batch_report'], 'requested_checks': [], 'missing_slots': []}))

        def build(run, key):
            agent, ids = build_react_agent(run, key)
            model = Model(); run.llm = model; agent.set_llm(model)
            return agent, ids

        def read(action, batch_id):
            calls.append((action, batch_id))
            result = {'batch_id': 1, 'counts': {'completed': 2}, 'papers': [],
                      'source': {'kind': 'batch_records', 'batch_id': 1}}
            if action == 'export_batch_report':
                result['artifacts'] = [{'label': '批量分析报告 Word', 'url': '/api/agent/batches/1/reports/' + 'a' * 64 + '/word'}]
            return {'success': True, 'data': result}

        with patch.dict(os.environ, {'DASHSCOPE_API_KEY': 'offline-test-key'}), patch.object(core, 'build_react_agent', side_effect=build):
            response = await run_dynamic_agent(data, tool_caller=lambda *a: self.fail('must not detect'), batch_caller=read)
        self.assertEqual(response['status'], 'completed')
        self.assertEqual(response['intent'], 'batch_report')
        self.assertEqual(calls, [('get_batch_analysis', 1), ('export_batch_report', 1)])
        self.assertEqual(len(response['tool_result']['batch_artifacts']), 1)
        self.assertNotIn('format_check', response['tool_result'])

    def run_for(self, selected=None, role='secretary', caller=None):
        payload = {'message': '读取批次 #1', 'role': role, 'can_query_batches': role == 'secretary',
                   'allowed_checks': ['format_check', 'term_check'], 'available_files': [], 'context': {}}
        run = DynamicRun(payload, batch_caller=caller or (lambda *args: {'success': True, 'data': {'batch_id': 1,
                         'source': {'kind': 'batch_records', 'batch_id': 1}, 'counts': {'completed': 2}}}))
        run.apply_turn_state({'kind': 'batch', 'goal': '读取批次', 'scope_source': 'unspecified', 'scope_quote': '',
                              'requested_checks': [], 'batch_id': selected, 'batch_quote': ''})
        return run

    async def test_batch_transport_errors_are_unconfirmed_and_not_retried(self):
        from agent.dynamic_core import urlrequest

        work = DynamicRun({'role': 'secretary', 'available_work': {'job_id': 'fixture-work'}})
        work.turn_state = {'kind': 'work', 'work_action': 'start_batch_format'}
        with patch.object(urlrequest, 'urlopen', side_effect=TimeoutError) as launch:
            for _ in range(2):
                self.assertEqual((await work.work_tool('start_batch_format'))['status'], 'uncertain')
            launch.assert_called_once()
        self.assertEqual(work.response(error='agent_timeout')['status'], 'uncertain')

        calls = []
        def lost_export(*args):
            calls.append(args)
            raise TimeoutError

        report = self.run_for(1, caller=lost_export)
        for _ in range(2):
            self.assertEqual((await report.batch_tool('export_batch_report', 1))['status'], 'uncertain')
        self.assertEqual(calls, [('export_batch_report', 1)])
        self.assertEqual(report.response(error='invalid_agent_decision')['status'], 'uncertain')

    async def test_unselected_batch_cannot_be_guessed(self):
        calls = []
        run = self.run_for(caller=lambda *a: calls.append(a))
        self.assertFalse((await run.batch_tool('get_batch_analysis', 1))['success'])
        self.assertEqual(calls, [])

    async def test_student_blocked_and_successful_read_is_cached(self):
        run = self.run_for(1, role='student')
        self.assertFalse((await run.batch_tool('get_batch_analysis', 1))['success'])
        calls = []
        def read(*args):
            calls.append(args); return {'success': True, 'data': {'batch_id': 1, 'papers': [],
                              'source': {'kind': 'batch_records', 'batch_id': 1}}}
        run = self.run_for(1, caller=read)
        for _ in range(2):
            self.assertTrue((await run.batch_tool('get_batch_analysis', 1))['success'])
        self.assertEqual(len(calls), 1)
        self.assertEqual(run.response({'output': 'done'})['tool_result']['batch_reference'], {'batch_id': 1})
        self.assertFalse(run.results)

    def test_batch_selection_requires_current_quote_or_saved_reference(self):
        value = {'kind': 'batch', 'goal': '分析已有批次', 'scope_source': 'unspecified', 'scope_quote': '',
                 'requested_checks': [], 'batch_id': 12, 'batch_quote': '#12'}
        self.assertEqual(parse_turn_state(value, '分析批次 #12', None)['batch_id'], 12)
        with self.assertRaises(InvalidTurnState):
            parse_turn_state(value, '分析最新的', None)
        with self.assertRaises(InvalidTurnState):
            parse_turn_state({**value, 'batch_quote': '#123'}, '分析批次 #123', None)
        value['batch_quote'] = ''
        self.assertEqual(parse_turn_state(value, '继续看这个批次', None, {'batch_id': 12})['batch_id'], 12)


if __name__ == '__main__':
    unittest.main()

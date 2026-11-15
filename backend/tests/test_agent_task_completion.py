"""Task-specific clarification and typed existing PDF selection; no external calls."""

from datetime import date
import io
from pathlib import Path
import unittest
from unittest.mock import patch

from agent.dynamic_core import DynamicRun
from agent.decision import parse_agent_decision
from agent.work_store import WorkStore
from models import FileUpload, FormatCheckFile, Journal, Paper, db


class ClarificationScopeTests(unittest.TestCase):
    def work_run(self, pending=None):
        run = DynamicRun({'role': 'secretary', 'allowed_checks': ['format_check', 'term_check'],
            'available_files': [{'file_id': 7, 'title': 'Old Word'}], 'context': {'pending_task': pending}})
        run.apply_turn_state({'kind': 'work', 'goal': '提取期刊论文信息', 'work_action': 'start_pdf_extract',
                              'scope_source': 'unspecified', 'requested_checks': []})
        return run

    def test_missing_pdf_does_not_request_check_type_or_reuse_a_word_file(self):
        run = self.work_run()
        result = run.ask_user('请选择PDF原件。', ['file'], [])
        self.assertTrue(result['success'])
        self.assertEqual(result['missing_slots'], ['file'])
        self.assertEqual(run.response()['pending_task']['task_kind'], 'work')
        value = {'action': 'clarify', 'answer': '请选择PDF原件。', 'reply_kind': 'conversation',
                 'evidence_tools': [], 'missing_slots': ['file'], 'requested_checks': []}
        self.assertEqual(parse_agent_decision(value), value)

    def test_work_rejects_check_options_and_replaces_the_active_old_check_clarification(self):
        run = self.work_run({'task_kind': 'paper_check', 'requested_checks': ['format_check'], 'missing_slots': ['file']})
        self.assertFalse(run.ask_user('选择类型', ['task_type'], [])['success'])
        self.assertFalse(run.ask_user('上传论文', ['file'], ['format_check'])['success'])
        self.assertTrue(run.ask_user('选择PDF', ['file'], [])['success'])
        self.assertEqual(run.response()['pending_task']['work_action'], 'start_pdf_extract')

    def test_old_work_state_drops_polluted_check_type_without_treating_word_as_pdf(self):
        run = self.work_run({'task_kind': 'work', 'work_action': 'start_pdf_extract',
                             'missing_slots': ['file', 'task_type'], 'requested_checks': []})
        self.assertEqual(run.context['pending_task']['missing_slots'], ['file'])


class ExistingPdfTests(unittest.TestCase):
    def setUp(self):
        from tests.test_agent_batch import BatchRoutesTests
        BatchRoutesTests.setUp(self)
        self.app.config.update(UPLOAD_FOLDER=str(self.root / 'pdf_originals'),
                               AGENT_WORK_FOLDER=str(self.root / 'staged'))
        folder = Path(self.app.config['UPLOAD_FOLDER'])
        folder.mkdir()
        self.pdf = folder / 'owned.pdf'
        self.pdf.write_bytes(b'%PDF-1.4\nArtificial PDF fixture only')
        foreign = folder / 'foreign.pdf'; foreign.write_bytes(self.pdf.read_bytes())
        orphan = folder / 'orphan.pdf'; orphan.write_bytes(self.pdf.read_bytes())
        outside = self.root / 'outside.pdf'; outside.write_bytes(self.pdf.read_bytes())
        word = self.root / 'word.docx'; word.write_bytes(b'artificial picker entry')
        db.session.add_all([Journal(id=1, title='人工期刊', issue='fixture-1', created_by=1),
                            Journal(id=2, title='其他账号期刊', issue='fixture-2', created_by=2)])
        db.session.flush()
        for i, journal, path in ((1, 1, self.pdf), (2, 2, foreign), (3, None, orphan), (4, 1, outside)):
            db.session.add(FileUpload(id=i, journal_id=journal, original_filename=path.name,
                stored_filename=path.name, file_type='pdf', upload_path=str(path), upload_status='completed'))
        db.session.add(Paper(id=1, journal_id=1, title='同一PDF论文条目', authors='人工作者', page_start=1,
            manuscript_id='fixture-paper', pdf_pages=1, first_author='人工作者', issue='fixture-1', file_path=str(self.pdf)))
        db.session.add(FormatCheckFile(id=1, title='Word编号相同', submit_date=date.today(), temp_file_path=str(word)))
        db.session.commit()
        self.mode = patch.dict(__import__('os').environ, {'AGENT_MODE': 'react'})
        self.mode.start()

    def tearDown(self):
        self.mode.stop()
        from tests.test_agent_batch import BatchRoutesTests
        BatchRoutesTests.tearDown(self)

    def test_catalog_is_typed_owned_deduplicated_and_does_not_expose_paths(self):
        result = self.client.get('/api/agent/files?file_type=pdf').json['data']
        self.assertEqual([(r['id'], r['selection_source']) for r in result['items']], [(1, 'pdf_upload')])
        self.assertNotIn(str(self.root), str(result))
        self.assertTrue(result['can_select_pdf'])
        self.assertEqual(self.client.get('/api/agent/files?file_type=docx').json['data']['items'][0]['selection_source'], 'format_check')
        self.assertEqual(self.client.get('/api/agent/files?file_type=pdf&q=no-match').json['data']['items'], [])
        self.assertEqual(self.client.get('/api/agent/files?file_type=exe').status_code, 400)

    def test_select_pdf_only_records_reference_no_model_or_remote_submission(self):
        with patch('agent.dynamic_service.call_dynamic_core') as core, patch('services.agent_work_service.stage_uploads') as stage:
            result = self.client.put('/api/agent/current-file', json={'file_id': 1, 'source': 'pdf_upload'})
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json['data']['current_file']['file_type'], 'pdf')
            self.assertEqual(self.client.get('/api/agent/current-file').json['data']['current_file']['selection_source'], 'pdf_upload')
            core.assert_not_called(); stage.assert_not_called()
        self.assertIsNone(self.client.delete('/api/agent/current-file').json['data']['current_file'])

    def test_pdf_submission_is_staged_once_with_explicit_consent_and_not_a_word_id(self):
        before = self.pdf.read_bytes()
        seen = []
        def core(payload):
            seen.append(payload)
            pending = {'task_kind': 'work', 'work_action': 'start_pdf_extract', 'missing_slots': ['external_processing'], 'requested_checks': []}
            return {'success': True, 'status': 'awaiting_input', 'intent': 'clarification',
                'answer': '请授权PDF提取', 'routed_by': 'jiuwen_react_agent', 'pending_task': pending,
                'clarification': pending, 'turn_state': {'kind': 'work', 'work_action': 'start_pdf_extract'},
                'tool_result': {'missing_slots': ['external_processing'], 'clarification_options': [{'intent': 'format_check'}]}}
        with patch('agent.dynamic_service.call_dynamic_core', side_effect=core):
            for index, consent in enumerate((False, True)):
                response = self.client.post('/api/agent/chat', json={'message': '继续提取期刊论文信息',
                    'request_id': 'pdf-selection-' + str(index), 'file_selection': {'file_id': 1, 'source': 'pdf_upload'},
                    'page_context': {'pdf_extraction_consent': consent}})
                self.assertTrue(response.json['success'])
                self.assertNotIn('clarification_options', response.json['tool_result'])
                self.assertEqual(seen[-1]['available_files'], [])
                self.assertEqual(seen[-1]['available_work']['extraction_consent'], consent)
        self.assertEqual(seen[0]['available_work']['job_id'], seen[1]['available_work']['job_id'])
        self.assertEqual(self.pdf.read_bytes(), before)
        work = WorkStore().get(seen[0]['available_work']['job_id'], 1)
        self.assertNotEqual(Path(work['files'][0]['path']), self.pdf)
        self.assertEqual(Path(work['files'][0]['path']).read_bytes(), before)

    def test_pdf_role_owner_path_and_typed_selection_are_validated(self):
        for file_id in (2, 3, 4, 999):
            self.assertEqual(self.client.put('/api/agent/current-file', json={'file_id': file_id, 'source': 'pdf_upload'}).status_code, 404)
        self.assertEqual(self.client.put('/api/agent/current-file', json={'file_id': 1, 'source': 'pdf_upload', 'path': str(self.pdf)}).status_code, 400)
        self.client.get('/test-login/3')
        self.assertEqual(self.client.get('/api/agent/files?file_type=pdf').status_code, 403)
        self.assertEqual(self.client.put('/api/agent/current-file', json={'file_id': 1, 'source': 'pdf_upload'}).status_code, 403)
        self.assertNotEqual(self.app.test_client().get('/api/agent/files?file_type=pdf').status_code, 200)

    def test_existing_pdf_followups_keep_the_same_job_across_worker_states(self):
        from contextlib import nullcontext
        from agent.batch_worker_lock import acquire_worker, worker_lock_path

        self.client.put('/api/agent/current-file', json={'file_id': 1, 'source': 'pdf_upload'})
        seen = []
        def core(payload):
            seen.append(payload)
            return {'success': True, 'status': 'completed', 'intent': 'general_chat',
                    'answer': '已读取任务状态。', 'routed_by': 'jiuwen_react_agent', 'tool_result': {}}
        with patch('agent.dynamic_service.call_dynamic_core', side_effect=core):
            first = self.client.post('/api/agent/chat', json={'message': '提取论文信息', 'request_id': 'pdf-followup-start'})
            self.assertTrue(first.json['success'])
            job_id = seen[-1]['available_work']['job_id']
            store = WorkStore()
            for persisted, observed in [('running', 'running'), ('running', 'submission_unknown'), ('completed', 'completed')]:
                store.update(job_id, 1, persisted)
                lock = acquire_worker(worker_lock_path(store, job_id, kind='pdf'), create=True) if observed == 'running' else nullcontext()
                with lock:
                    result = self.client.post('/api/agent/chat', json={'message': '查看提取进度',
                        'request_id': 'pdf-followup-' + observed, 'file_selection': {'file_id': 1, 'source': 'pdf_upload'}})
                self.assertTrue(result.json['success'])
                self.assertEqual(seen[-1]['available_work']['job_id'], job_id)
                self.assertEqual(seen[-1]['available_work']['status'], observed)

    def test_new_upload_supersedes_saved_pdf_even_if_its_original_was_removed(self):
        self.client.put('/api/agent/current-file', json={'file_id': 1, 'source': 'pdf_upload'})
        self.pdf.unlink()
        with patch('agent.dynamic_service.call_dynamic_core', return_value={
            'success': True, 'status': 'completed', 'intent': 'general_chat', 'answer': '新PDF已收到。',
            'routed_by': 'jiuwen_react_agent', 'tool_result': {}}) as core:
            response = self.client.post('/api/agent/chat', data={'message': '使用这份新PDF',
                'request_id': 'pdf-replace-original',
                'files': (io.BytesIO(b'%PDF-1.4\nNew artificial PDF'), 'new.pdf')})
        self.assertTrue(response.json['success'])
        self.assertEqual(core.call_args.args[0]['available_work']['files'], ['new.pdf'])

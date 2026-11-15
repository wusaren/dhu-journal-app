"""Upgrade acceptance: real Flask/SQLite, local files; never paid model or MinerU calls."""

from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

from docx import Document
from agent.conversations import ConversationStore
from agent.dynamic_access import authorize_tool, issue_tool_grant
from agent.work_store import WorkStore
from services.agent_work_service import get_work, stage_uploads, start_work
from models import BatchJob, PaperCheckResult, db
from werkzeug.datastructures import FileStorage


class FixtureMinerU:
    enabled = True
    token = 'fixture-only'
    base_url = 'https://mineru.invalid/api/v4'

    def get_default_params(self):
        return {}

    def apply_upload_url(self, filename, data_id, **kwargs):
        return {'success': True, 'batch_id': 'fixture-remote', 'upload_url': 'https://upload.invalid'}

    def upload_file(self, url, path):
        return {'success': True}

    def wait_for_completion(self, batch_id, *, data_id, single_poll=False):
        return {'success': True, 'state': 'done', 'data_id': data_id, 'zip_url': 'https://download.invalid'}

    def download_and_extract(self, url, batch_id, *, data_id):
        folder = Path(self.output_dir)
        folder.mkdir(parents=True, exist_ok=True)
        content = folder / 'sample_content_list.json'
        content.write_text('[]', encoding='utf-8')
        return {'success': True, 'content_list_json_path': str(content)}


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        from tests.test_agent_batch import BatchRoutesTests
        BatchRoutesTests.setUp(self)
        self.app.config['AGENT_WORK_FOLDER'] = str(self.root / 'staged')
        self.threads = []

    def tearDown(self):
        for thread in self.threads:
            thread.join(timeout=30)
            self.assertFalse(thread.is_alive(), 'The test must not leave a worker running.')
        from tests.test_agent_batch import BatchRoutesTests
        BatchRoutesTests.tearDown(self)

    def paper(self, name='sample.docx'):
        doc = Document()
        doc.add_paragraph('人工论文示例标题')
        doc.add_paragraph('摘 要')
        doc.add_paragraph('本段仅用于测试，不含真实论文内容。' * 25)
        data = BytesIO()
        doc.save(data)
        data.seek(0)
        return FileStorage(data, filename=name)

    def tracked_thread(self, *args, **kwargs):
        # Capture only our workers so teardown always waits before deleting the DB.
        thread = self.real_thread(*args, **kwargs)
        self.threads.append(thread)
        return thread

    def test_real_detector_batch_submission_idempotence_progress_and_files(self):
        staged = stage_uploads(1, [self.paper('A.docx'), self.paper('B.docx')])
        self.real_thread = threading.Thread
        with patch('services.batch_check_service.threading.Thread', side_effect=self.tracked_thread):
            result = start_work(1, staged['job_id'])
            same = start_work(1, staged['job_id'])
        self.assertEqual(result['data']['batch_id'], same['data']['batch_id'])
        for thread in self.threads:
            thread.join(timeout=30)
        db.session.expire_all()
        final = get_work(1, staged['job_id'])
        self.assertEqual(final['status'], 'completed')
        self.assertEqual((final['processed'], final['completed'], final['failed']), (2, 2, 0))
        papers = PaperCheckResult.query.filter_by(batch_job_id=final['batch_id']).all()
        self.assertEqual(len(papers), 2)
        for paper in papers:
            self.assertTrue(Path(paper.report_path).is_file())
            self.assertTrue(Path(paper.annotated_path).is_file())
            self.assertIn('template_snapshot', paper.details_json)
        batch = db.session.get(BatchJob, final['batch_id'])
        self.assertEqual(batch.operator_id, 1)
        from services.agent_batch_service import export_reports
        self.assertEqual(len(export_reports(1, batch.id)['data']['artifacts']), 2)
        from services.agent_batch_service import get_analysis
        analysis = get_analysis(1, batch.id)['data']
        self.assertTrue(all(row['original_available'] for row in analysis['papers']))

    def test_stage_validation_and_owner_scope(self):
        with self.assertRaises(ValueError):
            stage_uploads(1, [FileStorage(BytesIO(b'not-word'), filename='bad.docx')])
        work = stage_uploads(1, [self.paper()])
        self.client.get('/test-login/2')
        self.assertEqual(self.client.get('/api/agent/jobs/' + work['job_id']).status_code, 404)
        grant = issue_tool_grant(1, 'secretary', [], work_ids=[work['job_id']])
        self.assertEqual(authorize_tool(grant, 'start_batch_format', work['job_id'])['user_id'], '1')
        with self.assertRaises(ValueError):
            authorize_tool(grant, 'start_batch_format', 'another-job')
        self.client.get('/test-login/3')
        self.assertEqual(self.client.get('/api/agent/jobs/' + work['job_id']).status_code, 403)

    def test_lost_batch_launch_reply_restores_exact_batch_after_refresh(self):
        from services.batch_check_service import BatchCheckService

        conversation = self.client.get('/api/agent/conversations').json['data']['active_id']
        request_id = 'lost-batch-launch'
        callbacks = []

        def lost_reply(payload):
            job_id = payload['available_work']['job_id']
            internal = self.app.test_client()
            result = internal.post('/api/agent/internal/work-tool', json={
                'action': 'start_batch_format', 'grant': payload['tool_grant'], 'job_id': job_id,
            }, headers={'X-Agent-Internal-Token': 'batch-test-token'}).json
            self.assertTrue(result['success'])
            callbacks.append((job_id, result['data']['batch_id']))
            raise TimeoutError('reply lost after batch commit')

        papers = [(BytesIO(self.paper(name).stream.read()), name) for name in ['A.docx', 'B.docx']]
        with patch('agent.dynamic_service.call_dynamic_core', side_effect=lost_reply) as core, \
                patch.object(BatchCheckService, '_run_batch_check'):
            initial = self.client.post('/api/agent/chat', data={
                'message': '批量检查这两篇论文的格式', 'conversation_id': conversation,
                'request_id': request_id, 'files': papers,
            }).json
            self.assertEqual(initial['status'], 'uncertain')
            job_id, batch_id = callbacks[0]
            batch = db.session.get(BatchJob, batch_id)
            batch.status, batch.processed, batch.passed = 'completed', 2, 2
            db.session.commit()
            self.client.get('/api/agent/conversations')
            restored = self.client.get('/api/agent/requests/' + request_id).json
            self.assertEqual(restored['recovery']['source'], 'batch_launch_journal')
            self.assertEqual(restored['execution_diagnostic']['code'], 'batch_restored')
            job = restored['tool_result']['background_job']
            self.assertEqual((job['job_id'], job['batch_id'], job['status'], job['processed']), (job_id, batch_id, 'completed', 2))
            self.assertTrue(restored['conversation_context_applied'])
            history = self.client.get('/api/agent/conversations').json['data']['messages']
            self.assertEqual(history[-1]['body']['tool_result']['background_job']['batch_id'], batch_id)
            next_conversation = self.client.post('/api/agent/conversations', json={}).json['data']['active_id']
            read_only = self.client.get('/api/agent/requests/' + request_id).json
            self.assertFalse(read_only['conversation_context_applied'])
            self.assertEqual(ConversationStore().messages(1, 'secretary', next_conversation), [])
            with self.client.session_transaction() as session:
                self.assertNotIn('agent_work_id', session)
            self.client.get('/test-login/2')
            self.assertEqual(self.client.get('/api/agent/requests/' + request_id).status_code, 404)
            self.assertEqual(self.client.get('/api/agent/jobs/' + job_id).status_code, 404)
            core.assert_called_once()
        self.assertEqual(BatchJob.query.filter_by(operator_id=1).count(), 2)

    def test_batch_commit_can_be_found_before_work_link_without_launching_again(self):
        from services.batch_check_service import BatchCheckService
        from agent.task_store import AgentTaskStore

        work = stage_uploads(1, [self.paper('A.docx'), self.paper('B.docx')])
        request_id = 'batch-commit-no-link'
        task, _ = AgentTaskStore().claim_request(1, request_id, 'fixture')
        grant = issue_tool_grant(1, 'secretary', [], task_id=task, work_ids=[work['job_id']])
        with patch.object(WorkStore, 'update', side_effect=RuntimeError('simulated link write failure')), \
                patch.object(BatchCheckService, '_run_batch_check'):
            result = self.client.post('/api/agent/internal/work-tool', json={
                'action': 'start_batch_format', 'grant': grant, 'job_id': work['job_id'],
            }, headers={'X-Agent-Internal-Token': 'batch-test-token'}).json
        self.assertEqual(result['status'], 'uncertain')
        self.assertIsNone(WorkStore().get(work['job_id'], 1)['batch_id'])
        recovered = self.client.get('/api/agent/requests/' + request_id).json
        self.assertEqual(recovered['recovery']['source'], 'batch_launch_journal')
        self.assertEqual(recovered['tool_result']['background_job']['job_id'], work['job_id'])
        self.assertEqual(recovered['tool_result']['background_job']['total'], 2)
        self.assertEqual(BatchJob.query.filter_by(operator_id=1).count(), 2)

    def test_batch_without_committed_records_stays_unconfirmed(self):
        from agent.task_store import AgentTaskStore

        work = stage_uploads(1, [self.paper('A.docx'), self.paper('B.docx')])
        request_id = 'unconfirmed-batch'
        store = AgentTaskStore()
        task, _ = store.claim_request(1, request_id, 'fixture')
        grant = issue_tool_grant(1, 'secretary', [], task_id=task, work_ids=[work['job_id']])
        with patch('services.batch_check_service.shutil.copy2', side_effect=OSError('fixture disk error')):
            response = self.client.post('/api/agent/internal/work-tool', json={
                'action': 'start_batch_format', 'grant': grant, 'job_id': work['job_id'],
            }, headers={'X-Agent-Internal-Token': 'batch-test-token'})
            self.assertEqual(response.json['status'], 'uncertain')
        store.finish_request(task, 1, {'status': 'uncertain'})
        progress = self.client.get('/api/agent/requests/' + request_id).json
        self.assertEqual(progress['status'], 'uncertain')
        self.assertNotIn('batch_reference', progress['tool_result'])
        self.assertEqual(BatchJob.query.filter_by(operator_id=1).count(), 1)
        self.assertEqual(PaperCheckResult.query.count(), 3)

    def recovery_fixture(self):
        from services.batch_check_service import BatchCheckService
        store = WorkStore()
        work = stage_uploads(1, [self.paper(name) for name in ('Done.docx', 'Failed.docx', 'Pending.docx')])
        staged = store.get(work['job_id'], 1)
        files = [{**file, 'filename': file['name'], 'student_id': str(index), 'student_name': 'Paper'}
                 for index, file in enumerate(staged['files'], 1)]
        result = BatchCheckService().start_batch_check_from_files(files, str(Path(files[0]['path']).parent),
                                                                  operator_id=1, launch_worker=lambda *args: None)
        self.assertTrue(result['success'])
        batch_id = result['batch_id']
        store.update(work['job_id'], 1, 'running', batch_id=batch_id)
        papers = PaperCheckResult.query.filter_by(batch_job_id=batch_id).order_by(PaperCheckResult.id).all()
        done, failed, pending = papers
        done.check_status, done.pass_rate, done.details_json = 'completed', 60, {'original_result': True}
        report = Path(done.original_path).with_name('saved_report.txt')
        report.write_text('unchanged', encoding='utf-8')
        done.report_path = str(report)
        failed.check_status, failed.error_message = 'failed', 'recorded failure'
        batch = db.session.get(BatchJob, batch_id)
        batch.processed, batch.passed, batch.failed = 2, 1, 1
        db.session.commit()
        return work['job_id'], batch_id, [p.id for p in papers], report

    def test_dead_worker_recovery_processes_only_pending_once(self):
        from agent.batch_worker_lock import worker_lock_path
        from agent.task_store import AgentTaskStore
        from services.batch_check_service import BatchCheckService
        self.steps = []
        job, batch_id, (done, failed, pending), report = self.recovery_fixture()
        path = worker_lock_path(WorkStore(), job)
        endpoint = '/api/agent/jobs/' + job
        self.assertEqual(self.client.post(endpoint + '/resume').status_code, 400)
        self.assertEqual(self.client.post(endpoint + '/retry').status_code, 400)
        self.assertFalse(path.exists(), 'Untracked legacy runs must not be adopted.')

        script = ('import sys; from pathlib import Path; from agent.batch_worker_lock import acquire_worker; '
                  'lock = acquire_worker(Path(sys.argv[1]), create=True); '
                  'assert lock is not None; print("locked", flush=True); sys.stdin.read(1)')
        with subprocess.Popen([sys.executable, '-B', '-c', script, str(path)], cwd=Path(__file__).resolve().parents[1],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0) as worker:
            try:
                self.assertEqual(worker.stdout.readline().strip(), 'locked')
                self.assertEqual(self.client.get(endpoint).json['data']['status'], 'running')
                self.assertEqual(self.client.post(endpoint + '/resume').status_code, 400)
                self.steps.append({'event': 'worker_alive', 'status': 'running', 'resume_rejected': True})
            finally:
                worker.kill()
                worker.wait(timeout=10)

        interrupted = self.client.get(endpoint).json['data']
        self.assertEqual((interrupted['status'], interrupted['processed'], interrupted['remaining']), ('interrupted', 2, 1))
        self.assertTrue(interrupted['can_resume'])
        self.steps.append({'event': 'worker_terminated', 'status': interrupted['status'],
                           'processed': interrupted['processed'], 'remaining': interrupted['remaining']})
        self.client.get('/test-login/2')
        self.assertNotEqual(self.client.post(endpoint + '/resume').status_code, 200)
        self.client.get('/test-login/3')
        self.assertEqual(self.client.post(endpoint + '/resume').status_code, 403)
        self.client.get('/test-login/1')
        export_id, _ = AgentTaskStore().claim_request(1, 'batch-resume-export', 'fixture')
        grant = issue_tool_grant(1, 'secretary', [], task_id=export_id, batch_ids=[batch_id])
        exported = self.client.post('/api/agent/internal/batch-tool', json={
            'action': 'export_batch_report', 'batch_id': batch_id, 'grant': grant,
        }, headers={'X-Agent-Internal-Token': 'batch-test-token'}).json
        self.assertTrue(exported['success'])
        actions = [row['action'] for row in AgentTaskStore().get_task(export_id, 1)['tools']]
        self.assertEqual(actions, ['export_batch_report'])
        artifacts = exported['data']['artifacts']
        self.assertEqual(len(artifacts), 2)
        original_bytes = {}
        for artifact in artifacts:
            with self.client.get(artifact['url']) as download:
                self.assertEqual(download.status_code, 200)
                original_bytes[artifact['url']] = download.data
                self.assertTrue(original_bytes[artifact['url']])
        self.steps.append({'event': 'original_export', 'source': 'scoped_internal_tool',
                           'tool_actions': actions, 'artifacts': len(original_bytes)})
        calls = []
        release = threading.Event()

        def detector(_service, batch, paper, modules=None):
            calls.append((batch.id, paper.id))
            release.wait(10)
            paper.check_status = 'completed'
            return {'success': True}

        self.real_thread = threading.Thread
        with patch.object(BatchCheckService, 'process_single_paper', detector), \
                patch('agent.batch_worker_lock.threading.Thread', side_effect=self.tracked_thread):
            try:
                resumed = self.client.post(endpoint + '/resume')
                self.assertEqual(resumed.status_code, 200)
                self.assertEqual(resumed.json['data']['status'], 'running')
                self.assertEqual(self.client.post(endpoint + '/resume').status_code, 400)
            finally:
                release.set()
                for thread in self.threads:
                    thread.join(timeout=15)
        self.assertEqual(calls, [(batch_id, pending)])
        status_reply = self.client.get(endpoint).json
        final = status_reply['data']
        self.assertEqual((final['status'], final['processed'], final['failed']), ('completed', 3, 1))
        self.assertEqual(status_reply['execution']['state'], 'partial')
        db.session.expire_all()
        self.assertEqual(db.session.get(PaperCheckResult, done).details_json, {'original_result': True})
        self.assertEqual(db.session.get(PaperCheckResult, failed).error_message, 'recorded failure')
        self.assertEqual(report.read_text(encoding='utf-8'), 'unchanged')
        for url, saved in original_bytes.items():
            with self.client.get(url) as download:
                self.assertEqual(download.status_code, 200)
                self.assertEqual(download.data, saved)
        self.steps.append({'event': 'confirmed_resume', 'source': 'explicit_http_action',
                           'detector_calls': len(calls), 'completed': final['completed'], 'failed': final['failed'],
                           'status': final['status'], 'original_artifacts_unchanged': len(original_bytes)})

    def test_interrupted_batch_respects_a_stop_request_and_missing_original(self):
        from agent.batch_worker_lock import acquire_worker, worker_lock_path
        job, batch_id, (_, _, pending), _ = self.recovery_fixture()
        with acquire_worker(worker_lock_path(WorkStore(), job), create=True):
            pass
        endpoint = '/api/agent/jobs/' + job
        Path(db.session.get(PaperCheckResult, pending).original_path).unlink()
        result = self.client.get(endpoint).json['data']
        self.assertEqual(result['status'], 'interrupted')
        self.assertFalse(result['can_resume'])
        self.assertIn('原件', result['resume_block_reason'])
        self.assertEqual(self.client.post(endpoint + '/resume').status_code, 400)

        batch = db.session.get(BatchJob, batch_id)
        batch.status = 'cancelling'
        db.session.commit()
        result = self.client.get(endpoint).json['data']
        self.assertTrue(result['stop_pending'])
        self.assertFalse(result['can_resume'])
        self.assertEqual(self.client.post(endpoint + '/resume').status_code, 400)
        self.assertEqual(self.client.post(endpoint + '/cancel').json['data']['status'], 'cancelled')
        self.assertEqual(db.session.get(PaperCheckResult, pending).check_status, 'pending')

    def test_interrupted_batch_with_all_results_only_finalizes(self):
        from agent.batch_worker_lock import acquire_worker, worker_lock_path
        from services.batch_check_service import BatchCheckService
        job, batch_id, (_, _, pending), _ = self.recovery_fixture()
        with acquire_worker(worker_lock_path(WorkStore(), job), create=True):
            pass
        db.session.get(PaperCheckResult, pending).check_status = 'completed'
        db.session.commit()
        endpoint = '/api/agent/jobs/' + job
        result = self.client.get(endpoint).json['data']
        self.assertTrue(result['can_resume'])
        self.assertEqual(result['remaining'], 0)
        self.real_thread = threading.Thread
        with patch.object(BatchCheckService, 'process_single_paper') as detector, \
                patch('agent.batch_worker_lock.threading.Thread', side_effect=self.tracked_thread):
            self.assertEqual(self.client.post(endpoint + '/resume').status_code, 200)
            for thread in self.threads:
                thread.join(timeout=15)
            detector.assert_not_called()
        final = self.client.get(endpoint).json['data']
        self.assertEqual((final['status'], final['processed'], final['failed']), ('completed', 3, 1))
        batch = db.session.get(BatchJob, batch_id)
        self.assertTrue(Path(batch.output_path, 'batch_summary.txt').is_file())

    def test_pdf_adapter_creates_reviewable_export_without_database_paper_writes(self):
        work = stage_uploads(1, [FileStorage(BytesIO(b'%PDF-1.4\nfixture'), filename='sample.pdf')], consent=True)
        self.real_thread = threading.Thread
        before = PaperCheckResult.query.count()
        with patch('services.mineru_service.MinerUService', FixtureMinerU), patch('services.pdf_parser.parse_pdf_from_mineru_json',
                return_value=[{'title': 'Artificial title', 'authors': 'Fixture author', 'abstract': 'Fixture abstract'}]), \
                patch('agent.batch_worker_lock.threading.Thread', side_effect=self.tracked_thread):
            start_work(1, work['job_id'])
            for thread in self.threads:
                thread.join(timeout=15)
        result = get_work(1, work['job_id'])
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['result']['metadata'][0]['title'], 'Artificial title')
        with self.client.get('/api/agent/jobs/' + work['job_id'] + '/metadata') as response:
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.is_json)
        self.assertEqual(PaperCheckResult.query.count(), before)

    def test_pdf_lost_upload_and_chat_replies_recover_one_original_remote_job(self):
        from agent.task_store import AgentTaskStore

        self.steps = []
        conversation = self.client.get('/api/agent/conversations').json['data']['active_id']
        request_id = 'lost-pdf-launch'
        self.real_thread = threading.Thread
        calls, ids = [], []

        def lost_chat_reply(payload):
            job_id = payload['available_work']['job_id']
            ids.append(job_id)
            response = self.app.test_client().post('/api/agent/internal/work-tool', json={
                'action': 'start_pdf_extract', 'grant': payload['tool_grant'], 'job_id': job_id,
            }, headers={'X-Agent-Internal-Token': 'batch-test-token'})
            self.assertTrue(response.json['success'])
            self.assertNotIn('fixture-remote', response.get_data(as_text=True))
            raise TimeoutError('fixture lost launch receipt')

        class MinerU(FixtureMinerU):
            def apply_upload_url(self, filename, data_id, **kwargs):
                calls.append(('allocate', data_id))
                return super().apply_upload_url(filename, data_id)

            def upload_file(self, url, path):
                remote = WorkStore().pdf_remote(ids[0], 1)
                if remote['remote_id'] != 'fixture-remote':
                    raise AssertionError('Remote ID must commit before upload.')
                calls.append(('upload', remote['remote_id']))
                return {'success': False}

            def wait_for_completion(self, batch_id, *, data_id, single_poll=False):
                calls.append(('query', batch_id, data_id, single_poll))
                return super().wait_for_completion(batch_id, data_id=data_id, single_poll=single_poll)

        with patch('services.mineru_service.MinerUService', MinerU), \
                patch('agent.dynamic_service.call_dynamic_core', side_effect=lost_chat_reply) as core, \
                patch('services.pdf_parser.parse_pdf_from_mineru_json', return_value=[{'title': 'Recovered title'}]), \
                patch('agent.batch_worker_lock.threading.Thread', side_effect=self.tracked_thread):
            response = self.client.post('/api/agent/chat', data={
                'conversation_id': conversation, 'request_id': request_id,
                'message': '提取 PDF 论文信息', 'page_context': json.dumps({'pdf_extraction_consent': True}),
                'files': (BytesIO(b'%PDF-1.4\nfixture'), 'paper.pdf'),
            })
            self.assertEqual(response.json['status'], 'uncertain')
            actions = [row['action'] for row in AgentTaskStore().get_request(request_id, 1)['tools']]
            self.assertEqual(actions, ['start_pdf_extract'])
            self.steps.append({'event': 'launch_reply_lost', 'source': 'fault_injected_core_bridge',
                               'tool_actions': actions, 'status': response.json['status']})
            for thread in self.threads:
                thread.join(timeout=15)
            restored = self.client.get('/api/agent/requests/' + request_id)
            self.assertEqual(restored.json['recovery']['source'], 'pdf_launch_journal')
            job = restored.json['tool_result']['background_job']
            self.assertEqual(job['status'], 'recovery_required')
            self.assertTrue(job['can_recover_pdf'])
            self.assertEqual(restored.json['execution']['state'], 'unconfirmed')
            self.assertNotIn('fixture-remote', restored.get_data(as_text=True))
            self.assertEqual(calls, [('allocate', ids[0]), ('upload', 'fixture-remote')])
            self.steps.append({'event': 'original_job_restored', 'source': restored.json['recovery']['source'],
                               'status': job['status'], 'remote_calls_so_far': [name for name, *_ in calls]})
            endpoint = '/api/agent/jobs/' + ids[0]
            self.client.get('/test-login/2')
            self.assertNotEqual(self.client.post(endpoint + '/recover-pdf').status_code, 200)
            self.client.get('/test-login/1')
            self.assertEqual(self.client.post(endpoint + '/recover-pdf').status_code, 200)
            for thread in self.threads:
                thread.join(timeout=15)
            core.assert_called_once()
        self.assertEqual(calls, [('allocate', ids[0]), ('upload', 'fixture-remote'),
                                 ('query', 'fixture-remote', ids[0], True)])
        status_reply = self.client.get(endpoint).json
        self.assertEqual(status_reply['data']['status'], 'completed')
        self.assertEqual(status_reply['execution']['state'], 'completed')
        with self.client.get(endpoint + '/metadata') as response:
            self.assertEqual(response.json[0]['title'], 'Recovered title')
        self.assertNotIn('Recovered title', self.client.get('/api/agent/requests/' + request_id).get_data(as_text=True))
        self.steps.append({'event': 'recovered_metadata', 'source': 'explicit_http_action', 'status': 'completed',
                           'remote_actions': [name for name, *_ in calls], 'recovery_uploads': 0,
                           'downloadable_json': True})

    def test_pdf_without_remote_id_never_reallocates_or_uploads(self):
        work = stage_uploads(1, [FileStorage(BytesIO(b'%PDF-1.4\nfixture'), filename='unknown.pdf')], consent=True)
        token = work['job_id']
        self.real_thread = threading.Thread
        with patch('services.mineru_service.MinerUService', FixtureMinerU), \
                patch.object(FixtureMinerU, 'apply_upload_url', return_value={'success': False}) as allocate, \
                patch.object(FixtureMinerU, 'upload_file') as upload, \
                patch('agent.batch_worker_lock.threading.Thread', side_effect=self.tracked_thread):
            start_work(1, token)
            for thread in self.threads:
                thread.join(timeout=15)
            self.assertEqual(start_work(1, token)['data']['status'], 'submission_unknown')
            endpoint = '/api/agent/jobs/' + token
            self.assertEqual(self.client.post(endpoint + '/recover-pdf').status_code, 400)
            self.assertFalse(self.client.get(endpoint).json['data']['can_recover_pdf'])
            allocate.assert_called_once()
            upload.assert_not_called()

    def test_pdf_local_export_recovers_without_contacting_remote(self):
        work = stage_uploads(1, [FileStorage(BytesIO(b'%PDF-1.4\nfixture'), filename='saved.pdf')], consent=True)
        store, token = WorkStore(), work['job_id']
        store.update(token, 1, 'running')
        export = Path(store.get(token, 1)['files'][0]['path']).parent / 'extracted.json'
        export.write_text('[{"title":"Saved locally"}]', encoding='utf-8')
        endpoint = '/api/agent/jobs/' + token
        self.real_thread = threading.Thread
        with patch('services.mineru_service.MinerUService') as remote, \
                patch('agent.batch_worker_lock.threading.Thread', side_effect=self.tracked_thread):
            self.assertTrue(self.client.get(endpoint).json['data']['can_recover_pdf'])
            self.assertEqual(self.client.post(endpoint + '/recover-pdf').status_code, 200)
            for thread in self.threads:
                thread.join(timeout=15)
            remote.assert_not_called()
        with self.client.get(endpoint + '/metadata') as response:
            self.assertEqual(response.json[0]['title'], 'Saved locally')

    def test_pdf_remote_lookup_rejects_wrong_data_id_and_reports_waiting(self):
        from services.mineru_service import MinerUService
        service = MinerUService.__new__(MinerUService)
        with patch.object(service, 'get_batch_results', return_value={'success': True,
                'results': [{'state': 'done', 'data_id': 'other', 'full_zip_url': 'https://wrong.invalid'}]}):
            result = service.wait_for_completion('original', data_id='expected', single_poll=True)
        self.assertEqual(result['state'], 'unverified')
        self.assertNotIn('zip_url', result)
        with patch.object(service, 'get_batch_results', return_value={'success': True,
                'results': [{'state': 'waiting-file', 'data_id': 'expected'}]}) as read:
            result = service.wait_for_completion('original', data_id='expected', single_poll=True)
            read.assert_called_once_with('original')
        self.assertEqual(result['state'], 'waiting-file')

    def test_retry_only_failed_records_and_cancel_between_papers(self):
        from services.agent_work_service import retry_failed, cancel_work
        from services.batch_check_service import BatchCheckService
        work = WorkStore().stage(1, 'batch_format', [])
        WorkStore().update(work['id'], 1, 'running', batch_id=1)
        calls = []
        def detector(service, batch, paper, modules=None):
            calls.append(paper.id)
            paper.check_status = 'completed'
            return {'success': True}
        self.real_thread = threading.Thread
        with patch.object(BatchCheckService, 'process_single_paper', detector), \
                patch('services.agent_work_service.threading.Thread', side_effect=self.tracked_thread):
            retry_failed(1, work['id'])
            for thread in self.threads:
                thread.join(timeout=15)
        self.assertEqual(calls, [3])
        db.session.expire_all()
        batch = db.session.get(BatchJob, 1)
        batch.status = 'running'
        paper = db.session.get(PaperCheckResult, 3)
        paper.check_status = 'pending'
        db.session.commit()
        cancel_work(1, work['id'])
        with patch.object(BatchCheckService, 'process_single_paper') as detect:
            BatchCheckService()._run_batch_check(1)
            detect.assert_not_called()
        db.session.expire_all()
        self.assertEqual(db.session.get(BatchJob, 1).status, 'cancelled')

    def test_actual_core_sdk_can_read_scoped_background_status(self):
        import asyncio
        import os
        from openjiuwen.core.foundation.llm import AssistantMessage, ToolCall
        import agent.dynamic_core as core
        work = stage_uploads(1, [self.paper()])
        token = work['job_id']
        payload = {'message': '查询当前任务进度', 'role': 'secretary', 'can_query_batches': True,
                   'available_files': [], 'allowed_checks': ['format_check', 'term_check'], 'context': {},
                   'available_work': work, 'tool_grant': issue_tool_grant(1, 'secretary', [], work_ids=[token])}

        class Model:
            turn = 0
            async def invoke(self, **kwargs):
                self.turn += 1
                if self.turn == 1:
                    return AssistantMessage(content=json.dumps({'kind': 'work', 'goal': '查询进度',
                        'scope_source': 'unspecified', 'scope_quote': '', 'requested_checks': [],
                        'work_action': 'get_work_status', 'work_quote': '查询当前任务进度', 'work_source': 'current_message'}))
                if self.turn == 2:
                    return AssistantMessage(content='', tool_calls=[ToolCall(id='fixture-work', type='function',
                        name='get_work_status', arguments='{}')])
                return AssistantMessage(content=json.dumps({'action': 'reply', 'answer': '附件已保存，尚未启动。',
                    'reply_kind': 'tool_result', 'evidence_tools': ['get_work_status'], 'missing_slots': [], 'requested_checks': []}))

        original = core.build_react_agent
        def build(run, key):
            agent, ids = original(run, key)
            run.llm = Model()
            agent.set_llm(run.llm)
            return agent, ids
        client = self.client
        class Reply:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self): return self.body
        def callback(request, **kwargs):
            response = client.post('/api/agent/internal/work-tool', json=json.loads(request.data),
                                   headers={'X-Agent-Internal-Token': 'batch-test-token'})
            reply = Reply()
            reply.body = response.data
            return reply
        with patch.dict(os.environ, {'DASHSCOPE_API_KEY': 'offline-only'}), \
                patch.object(core, 'build_react_agent', side_effect=build), patch.object(core.urlrequest, 'urlopen', side_effect=callback):
            result = asyncio.run(core.run_dynamic_agent(payload))
        self.assertTrue(result['success'])
        self.assertEqual(result['tool_result']['background_job']['status'], 'staged')
        self.assertEqual(WorkStore().get(token, 1)['state'], 'staged')

    def test_pdf_consent_required_and_metadata_stays_out_of_model_tool_result(self):
        work = stage_uploads(1, [FileStorage(BytesIO(b'%PDF-1.4\nfixture'), filename='sample.pdf')])
        with self.assertRaises(ValueError):
            start_work(1, work['job_id'])
        self.assertEqual(WorkStore().get(work['job_id'], 1)['state'], 'staged')
        allowed = self.client.post('/api/agent/jobs/' + work['job_id'] + '/consent')
        self.assertEqual(allowed.status_code, 200)
        self.assertTrue(WorkStore().get(work['job_id'], 1)['consent'])
        WorkStore().update(work['job_id'], 1, 'completed', {'metadata': [{'title': 'Private extracted title'}]})
        grant = issue_tool_grant(1, 'secretary', [], work_ids=[work['job_id']])
        response = self.client.post('/api/agent/internal/work-tool', json={'grant': grant,
            'action': 'get_work_status', 'job_id': work['job_id']}, headers={'X-Agent-Internal-Token': 'batch-test-token'})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('metadata', response.get_data(as_text=True))
        self.assertNotIn('Private extracted title', response.get_data(as_text=True))

    def test_conversation_refresh_switching_and_cross_account_isolation(self):
        first = self.client.get('/api/agent/conversations').json['data']['active_id']
        fake = {'success': True, 'intent': 'clarification', 'answer': '请上传Word。', 'status': 'awaiting_input',
                'routed_by': 'jiuwen_react_agent', 'pending_task': {'goal': '只查格式',
                    'requested_checks': ['format_check'], 'missing_slots': ['file']}, 'tool_result': {}}
        with patch('agent.dynamic_service.call_dynamic_core', return_value=fake):
            response = self.client.post('/api/agent/chat', json={'message': '只检查格式',
                'conversation_id': first, 'request_id': 'conversation-test-1'})
        self.assertTrue(response.json['success'])
        refreshed = self.client.get('/api/agent/conversations').json['data']
        self.assertEqual(len(refreshed['messages']), 2)
        second = self.client.post('/api/agent/conversations', json={}).json['data']['active_id']
        self.assertNotEqual(first, second)
        with self.client.session_transaction() as state:
            self.assertNotIn('agent_dynamic_pending_task', state)
        self.client.post('/api/agent/conversations/' + first + '/activate', json={})
        with self.client.session_transaction() as state:
            self.assertEqual(state['agent_dynamic_pending_task']['requested_checks'], ['format_check'])
        self.client.get('/test-login/2')
        self.assertEqual(self.client.post('/api/agent/conversations/' + first + '/activate', json={}).status_code, 409)
        with self.assertRaises(ValueError):
            ConversationStore().get(1, 'student', first)

    def test_concurrent_turns_do_not_share_one_conversation_state(self):
        conversation = ConversationStore().create(1, 'secretary')
        ConversationStore().begin(1, 'secretary', conversation, 'busy-request', 'hello', [])
        with self.assertRaises(ValueError):
            ConversationStore().begin(1, 'secretary', conversation, 'other-request', 'another', [])

    def test_malformed_request_id_is_rejected_before_opening_conversation(self):
        conversation = ConversationStore().create(1, 'secretary')
        for bad_id in ({'not': 'a string'}, ['bad'], ' ' * 2, 'a' * 129):
            response = self.client.post('/api/agent/chat', json={'message': 'hello',
                'conversation_id': conversation, 'request_id': bad_id})
            self.assertEqual(response.status_code, 400)
        self.assertEqual(ConversationStore().messages(1, 'secretary', conversation), [])
        self.assertIsNone(ConversationStore().get(1, 'secretary', conversation)['busy'])

    def test_upload_followup_cannot_invent_a_pending_background_operation(self):
        from agent.turn_state import parse_turn_state, InvalidTurnState
        value = {'kind': 'work', 'goal': '继续批量检查', 'work_action': 'start_batch_format',
                 'work_quote': '上传好了', 'work_source': 'pending_task',
                 'scope_source': 'unspecified', 'scope_quote': '', 'requested_checks': []}
        for pending in (None, {'task_kind': 'paper_check'}, {'task_kind': 'work', 'work_action': 'start_pdf_extract'}):
            with self.assertRaises(InvalidTurnState):
                parse_turn_state(value, '上传好了', pending)
        self.assertEqual(parse_turn_state(value, '上传好了',
            {'task_kind': 'work', 'work_action': 'start_batch_format'})['work_action'], 'start_batch_format')

    def test_single_report_preview_reads_saved_file_and_is_scoped(self):
        from datetime import date
        from agent.task_store import AgentTaskStore
        from models import FormatCheckFile
        folder = self.root / 'single_reports'; folder.mkdir()
        self.app.config['FORMAT_CHECK_REPORTS_FOLDER'] = str(folder)
        path = folder / 'report.txt'; path.write_text('人工报告：通过率 50.00%', encoding='utf-8')
        record = FormatCheckFile(title='人工报告样例', submit_date=date(2026, 10, 25), temp_file_path='not-read.docx',
            report_path=str(path), check_status='completed', total_checks=2, passed_checks=1, failed_checks=1, pass_rate=50)
        db.session.add(record); db.session.commit()
        url = f'/api/agent/files/{record.id}/format-report'
        self.assertEqual(self.client.get(url).status_code, 403)
        store = AgentTaskStore()
        task, _ = store.claim_request(1, 'report-preview-fixture', 'fixture')
        store.execute_tool_once(task, 1, 'format_check', record.id, lambda: {'success': True, 'data': {}})
        preview = self.client.get(url)
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.json['data']['summary']['total_checks'], 2)
        self.assertIn('50.00%', preview.json['data']['report_text'])
        downloaded = self.client.get(url + '?download=1')
        self.assertEqual(downloaded.data, path.read_bytes()); downloaded.close()
        self.client.get('/test-login/2')
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_multiple_files_reach_model_as_owned_staged_attachments(self):
        fake = {'success': True, 'intent': 'general_chat', 'answer': '附件已保存，尚未检测。', 'status': 'completed',
                'routed_by': 'jiuwen_react_agent', 'tool_result': {}}
        with patch('agent.dynamic_service.call_dynamic_core', return_value=fake) as core:
            response = self.client.post('/api/agent/chat', data={'message': '先存文件不要检测',
                'files': [(self.paper('A.docx').stream, 'A.docx'), (self.paper('B.docx').stream, 'B.docx')]},
                content_type='multipart/form-data')
        self.assertTrue(response.json['file_received'])
        payload = core.call_args.args[0]
        work = payload['available_work']
        self.assertEqual(work['status'], 'staged')
        self.assertEqual(len(work['files']), 2)
        self.assertNotIn('path', json.dumps(work))
        self.assertEqual(WorkStore().get(work['job_id'], 1)['state'], 'staged')


if __name__ == '__main__':
    unittest.main()

"""Business history integration with isolated databases and synthetic detectors."""

from io import BytesIO
import json
import os
from pathlib import Path
from uuid import uuid4
import tempfile
import unittest
from unittest.mock import patch

from flask import Flask, g
from flask_security import Security
from flask_security.utils import login_user
from werkzeug.datastructures import FileStorage

from agent.task_store import AgentTaskStore
from blueprints.agent import agent_bp
from blueprints.paper_checks import paper_checks_bp
from models import FormatCheckFile, Role, User, db, user_datastore
from services.word_file_service import save_word_file


class PaperCheckHistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / 'temp')
        self.root = Path(self.temp.name)
        env = patch.dict(os.environ, {'AGENT_TASK_DB': str(self.root / 'tasks.sqlite3')})
        env.start(); self.addCleanup(env.stop)
        self.app = Flask(__name__)
        self.app.config.update(TESTING=True, SECRET_KEY='offline-history', SECURITY_PASSWORD_SALT='offline-history',
            SQLALCHEMY_DATABASE_URI='sqlite://', WTF_CSRF_ENABLED=False,
            FORMAT_CHECK_TEMP_FOLDER=str(self.root / 'uploads'), FORMAT_CHECK_REPORTS_FOLDER=str(self.root / 'reports'),
            WRITING_ADVICE_HISTORY_DB=str(self.root / 'writing_advice.sqlite3'),
            FORMAT_CHECK_ANNOTATE_FOLDER=str(self.root / 'annotated'), FORMAT_CHECK_TERM_FOLDER=str(self.root / 'terms'))
        for folder in ('reports', 'annotated', 'terms'):
            (self.root / folder).mkdir()
        db.init_app(self.app); Security(self.app, user_datastore)
        self.app.register_blueprint(paper_checks_bp); self.app.register_blueprint(agent_bp)

        @self.app.before_request
        def fresh_identity():
            g.pop('_login_user', None)

        @self.app.get('/offline-login/<int:owner>')
        def login(owner):
            login_user(db.session.get(User, owner)); return 'ok'

        self.context = self.app.app_context(); self.context.push()
        db.create_all()
        student = Role(name='student')
        for owner in (1, 2):
            db.session.add(User(id=owner, username=f'offline-{owner}', password='not-a-real-password',
                fs_uniquifier=f'offline-user-{owner}', active=True, roles=[student]))
        db.session.commit()
        self.client = self.app.test_client(); self.client.get('/offline-login/1')
        record = save_word_file(FileStorage(BytesIO(b'artificial document'), filename='history.docx'), title='Original paper')
        self.file_id = record.id
        self.calls = []
        self.detector = patch('blueprints.paper_checks.run_format_check', side_effect=self.detect)
        self.detector.start(); self.addCleanup(self.detector.stop)

    def tearDown(self):
        db.session.remove(); db.drop_all(); db.engine.dispose(); self.context.pop(); self.temp.cleanup()

    def detect(self, record, profile, modules):
        from agent.tools import _update_format_record

        self.calls.append((record.id, list(modules)))
        label = f'run-{len(self.calls)}'
        (self.root / 'reports' / f'{label}.txt').write_text(label, encoding='utf-8')
        (self.root / 'annotated' / f'{label}.docx').write_bytes(label.encode())
        result = {'success': True, 'data': {'format_profile': profile,
            'summary': {'total_checks': len(modules), 'passed_checks': 0, 'failed_checks': len(modules)},
            'results': {module: {'checks': {'[格式]': {'ok': False, 'messages': [label]}}} for module in modules},
            'report_saved': True, 'report_filename': f'{label}.txt', 'annotated_saved': True, 'annotated_filename': f'{label}.docx'}}
        _update_format_record(record, result)
        return result

    def submit(self, request_id='history-request-1', **fields):
        return self.client.post('/api/paper-checks/runs', json={
            'request_id': request_id, 'file_id': self.file_id, 'kind': 'format',
            'format_profile': 'master_thesis', 'modules': ['Formula'], **fields})

    def catalog(self, **params):
        return self.client.get('/api/paper-checks/runs', query_string=params)

    def save_advice(self, owner=1, title='人工写作主题', requirements='生成时的原始需求'):
        from services.writing_advice_history import WritingAdviceHistory, issue_save_receipt
        from services.writing_requirements import empty_fields
        from tests.test_writing_advice import fake_model
        fields = {**empty_fields(), 'title': title, 'requirements': requirements}
        result = {'advice': fake_model({'sources': []})['advice'], 'sources': [],
                  'generated_at': '2026-11-15T00:00:00+00:00', 'model_used': True,
                  'executed_by': 'jiuwen_writing_advice', 'detector_linked': False,
                  'requirements_saved': False, 'attachment_included': False}
        token = issue_save_receipt(f'offline-user-{owner}', uuid4().hex, fields, result)
        return WritingAdviceHistory().save(f'offline-user-{owner}', token)[0]

    def test_writing_link_uses_saved_generation_and_keeps_snapshot_after_advice_removal(self):
        from services.writing_advice_history import WritingAdviceHistory
        saved = self.save_advice()
        row = self.submit(writing_advice_id=saved['id']).json['data']['record']
        origin = row['writingOrigin']
        self.assertEqual(origin['adviceId'], saved['id'])
        self.assertEqual(origin['fields'], saved['fields'])
        self.assertEqual(origin['generatedAt'], saved['result']['generated_at'])
        self.assertEqual(row['title'], 'Original paper')
        WritingAdviceHistory().remove('offline-user-1', saved['id'])
        restored = self.client.get('/api/paper-checks/runs/' + row['id']).json['data']['record']
        self.assertEqual(restored['writingOrigin'], origin)
        self.assertIsNone(WritingAdviceHistory().get('offline-user-1', saved['id']))
        self.assertEqual(self.catalog(writing_advice_id=saved['id']).json['data']['total'], 1)

    def test_no_automatic_writing_link_by_title_paper_or_previous_run(self):
        saved = self.save_advice(title='Original paper')
        first = self.submit(writing_advice_id=saved['id']).json['data']['record']
        second = self.submit('independent-no-link').json['data']['record']
        self.assertIsNone(second['writingOrigin'])
        self.assertEqual(first['fileId'], second['fileId'])
        self.assertEqual(self.catalog(writing_advice_id=saved['id']).json['data']['total'], 1)

    def test_combined_request_preserves_both_run_ids_and_does_not_replay_either_check(self):
        terms = {'success': True, 'data': {'total_terms': 2, 'all_candidate_terms': ['alpha', 'beta']}}
        with patch('blueprints.paper_checks.run_term_check', return_value=terms) as term:
            reply = self.submit('combined-success-1', kind='combined')
            self.assertEqual(reply.status_code, 200)
            saved = reply.json['data']
            self.assertEqual((saved['checkKind'], saved['status']), ('combined', 'completed'))
            self.assertEqual([x['record']['kind'] for x in saved['checks']], ['format', 'terms'])
            self.assertEqual(saved['checks'][1]['record']['modules'], [])
            self.assertEqual(saved['checks'][1]['result']['data']['total_terms'], 2)
            self.assertTrue(saved['checks'][0]['record']['reportUrl'])
            self.assertEqual(saved['checks'][0]['record']['id'].split('-')[0], saved['checks'][1]['record']['id'].split('-')[0])
            check = self.client.get('/api/paper-checks/requests/combined-success-1')
            self.assertEqual(check.json['data'], saved)
            repeated = self.submit('combined-success-1', kind='combined')
            self.assertTrue(repeated.json['replayed'])
            self.assertEqual(len(self.calls), 1)
            term.assert_called_once()
        self.assertEqual(self.catalog().json['data']['total'], 2)
        self.assertEqual(self.submit(kind='combined', modules=[]).status_code, 400)

    def test_combined_failure_keeps_successful_format_artifacts(self):
        with patch('blueprints.paper_checks.run_term_check', return_value={'success': False, 'message': 'offline terminology failure'}):
            saved = self.submit('combined-partial-1', kind='combined').json['data']
        self.assertEqual(saved['status'], 'partial')
        self.assertEqual([x['record']['status'] for x in saved['checks']], ['completed', 'failed'])
        self.assertTrue(saved['checks'][0]['record']['annotatedUrl'])

    def test_selected_checks_keep_partial_outcomes_and_do_not_rerun(self):
        from tests.test_numeric_document import paper_docx
        file_id = save_word_file(FileStorage(BytesIO(paper_docx()), filename='check.docx'), owner='offline-user-1').id
        args = {'kind': 'selection', 'checks': ['numeric', 'structure', 'format'], 'file_id': file_id,
                'numeric_language': 'zh'}
        with patch('blueprints.paper_checks.run_numeric', return_value={'success': False, 'message': '缺少结果章节'}) as numeric:
            saved = self.submit('four-types-partial', **args).json['data']
            self.assertEqual(saved['requestedKinds'], ['format', 'numeric', 'structure'])
            self.assertEqual([part['record']['status'] for part in saved['checks']], ['completed', 'failed', 'completed'])
            self.assertEqual(saved['checks'][2]['result']['data']['state'], 'needs_review')
            self.assertEqual(saved['checks'][2]['result']['data']['reasonableness']['state'], 'no_obvious_issue')
            self.assertEqual(saved['status'], 'partial')
            repeated = self.submit('four-types-partial', **{**args, 'checks': list(reversed(args['checks']))})
            self.assertTrue(repeated.json['replayed'])
            self.assertEqual(repeated.json['data'], saved)
            self.assertEqual(self.submit('four-types-partial', **{**args, 'numeric_language': 'en'}).status_code, 409)
            numeric.assert_called_once()
        self.assertEqual(self.catalog(kind='structure').json['data']['total'], 1)
        self.client.get('/offline-login/2')
        reference = saved['checks'][2]['record']['id']
        self.assertEqual(self.client.get('/api/paper-checks/runs/' + reference).status_code, 404)
        foreign = self.submit('foreign-structure', kind='structure', file_id=file_id, modules=[]).json['data']
        self.assertFalse(foreign['result']['success'])
        self.assertNotIn('data', foreign['result'])

    def test_other_account_and_unavailable_advice_are_rejected_before_task_claim(self):
        from services.writing_advice_history import WritingAdviceHistory
        foreign, deleted = self.save_advice(owner=2), self.save_advice()
        WritingAdviceHistory().remove('offline-user-1', deleted['id'])
        for identifier in (foreign['id'], deleted['id'], 'f' * 32):
            response = self.submit('unavailable-source-' + identifier[:8], writing_advice_id=identifier)
            self.assertEqual(response.status_code, 409)
            self.assertIs(response.json['data']['accepted'], False)
        self.assertEqual(len(self.calls), 0)
        with AgentTaskStore()._connect() as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM agent_requests').fetchone()[0], 0)

    def test_structure_findings_are_saved_with_heading_locations(self):
        from docx import Document
        from tests.test_paper_structure_check import add_toc

        doc = Document()
        rows = [(1, '第一章 绪论'), (1, '第二章 方法'), (2, '1.2 算法流程'), (1, '第三章 总结')]
        add_toc(doc, rows)
        for level, title in rows:
            doc.add_heading(title, level)
            if level == 1 and not title.endswith('方法'):
                doc.add_paragraph('人工测试正文。')
        stream = BytesIO()
        doc.save(stream)
        stream.seek(0)
        file_id = save_word_file(FileStorage(stream, filename='structure.docx'), owner='offline-user-1').id
        reply = self.submit('structure-findings-1', file_id=file_id, kind='structure', modules=[])
        self.assertEqual(reply.status_code, 200)
        saved = reply.json['data']
        self.assertEqual(saved['status'], 'partial')
        result = saved['result']['data']
        self.assertEqual(result['state'], 'consistent')
        findings = {row['code']: row for row in result['reasonableness']['findings']}
        self.assertEqual(findings['number_parent_mismatch']['related_title'], '第二章 方法')
        self.assertEqual(findings['empty_chapter']['title'], '第二章 方法')
        self.assertEqual(findings['number_parent_mismatch']['related_paragraph'], findings['empty_chapter']['paragraph'])
        detail = self.client.get('/api/paper-checks/runs/' + saved['record']['id'])
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json['data']['result']['data']['reasonableness'], result['reasonableness'])
        self.assertTrue(result['content_alignment']['chapters'][0]['role_checks'])
        self.assertEqual(detail.json['data']['result']['data']['content_alignment'], result['content_alignment'])
        url = f"/api/paper-checks/runs/{saved['record']['id']}/report"
        self.assertEqual(detail.json['data']['record']['reportUrl'], url)
        self.assertEqual(self.catalog(kind='structure').json['data']['items'][0]['reportUrl'], url)
        with self.client.get(url) as download:
            self.assertEqual(download.status_code, 200)
            self.assertTrue(download.headers['Content-Disposition'].startswith('attachment;'))
            self.assertEqual(download.headers['Cache-Control'], 'private, no-store')
            report = download.data.decode('utf-8-sig')
        self.assertIn('论文结构复核报告', report)
        self.assertIn('小节编号与所属上级的编号不一致', report)
        self.assertIn('相关标题：第二章 方法', report)
        self.assertIn('三、标题与正文匹配', report)
        self.client.get('/offline-login/2')
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_structure_report_uses_its_own_snapshot_after_recheck_and_original_removal(self):
        from docx import Document
        from tests.test_paper_structure_check import add_toc

        def paper(toc_title):
            doc = Document()
            add_toc(doc, [(1, toc_title)], r'TOC \o "1-1"')
            doc.add_heading('第一章 绪论', 1)
            return doc

        buf = BytesIO()
        paper('第二章 绪论').save(buf)
        buf.seek(0)
        record = save_word_file(FileStorage(buf, filename='review.docx'), owner='offline-user-1')
        first = self.submit('structure-report-original', file_id=record.id, kind='structure', modules=[]).json['data']['record']
        with self.client.get(first['reportUrl']) as download:
            self.assertEqual(download.status_code, 200)
            original_bytes = download.data
        self.assertIn('编号不一致', original_bytes.decode('utf-8-sig'))
        original_path = Path(record.temp_file_path)
        paper('第一章 绪论').save(str(original_path))
        second = self.submit('structure-report-rechecked', file_id=record.id, kind='structure', modules=[]).json['data']['record']
        with self.client.get(second['reportUrl']) as download:
            self.assertEqual(download.status_code, 200)
            self.assertNotIn('编号不一致', download.data.decode('utf-8-sig'))
        original_path.unlink()
        with patch('blueprints.paper_checks.inspect_structure', side_effect=AssertionError('Report must not rerun detection')):
            with self.client.get(first['reportUrl']) as download:
                self.assertEqual(download.status_code, 200)
                self.assertEqual(download.data, original_bytes)
        fmt = self.submit('structure-report-wrong-kind').json['data']['record']
        self.assertEqual(self.client.get(f"/api/paper-checks/runs/{fmt['id']}/report").status_code, 404)

    def test_replay_keeps_original_link_after_source_deleted_and_conflicts_on_link_change(self):
        from services.writing_advice_history import WritingAdviceHistory
        first, second = self.save_advice(), self.save_advice()
        row = self.submit(writing_advice_id=first['id']).json['data']['record']
        self.assertEqual(self.submit(writing_advice_id=second['id']).status_code, 409)
        self.assertEqual(self.submit().status_code, 409)
        WritingAdviceHistory().remove('offline-user-1', first['id'])
        with patch('blueprints.paper_checks.WritingAdviceHistory', side_effect=AssertionError('Replay cannot need current advice')):
            replay = self.submit(writing_advice_id=first['id'])
        self.assertTrue(replay.json['replayed'])
        self.assertEqual(replay.json['data']['record'], row)
        self.assertEqual(self.client.get('/api/paper-checks/requests/history-request-1').json['data']['record'], row)
        self.assertEqual(len(self.calls), 1)

    def test_advice_filter_is_paginated_and_account_scoped(self):
        first, second = self.save_advice(), self.save_advice()
        self.submit(writing_advice_id=first['id'])
        self.submit('second-linked-run', writing_advice_id=first['id'])
        self.submit('other-linked-run', writing_advice_id=second['id'])
        listing = self.catalog(writing_advice_id=first['id'], page_size=1).json['data']
        self.assertEqual(listing['total'], 2)
        self.assertEqual(len(listing['items']), 1)
        self.assertEqual(listing['items'][0]['writingOrigin']['adviceId'], first['id'])
        other_page = self.catalog(writing_advice_id=first['id'], page_size=1, page=2).json['data']
        self.assertNotEqual(other_page['items'][0]['id'], listing['items'][0]['id'])
        self.client = self.app.test_client(); self.client.get('/offline-login/2')
        self.assertEqual(self.catalog(writing_advice_id=first['id']).json['data']['total'], 0)

    def test_writing_link_contract_rejects_injected_snapshots_bad_ids_and_english_profile(self):
        for fields in ({'writing_advice_id': None}, {'writing_advice_id': 'bad-id'}, {'writing_advice_id': True},
                       {'writing_advice_id': 'a' * 32, 'writing_origin': {'fields': {'title': 'forged'}}},
                       {'writing_advice_id': 'a' * 32, 'format_profile': 'english_journal', 'modules': ['Title']}):
            self.assertEqual(self.submit('invalid-source', **fields).status_code, 400)
        for value in ('bad-id', '', '../file'):
            self.assertEqual(self.catalog(writing_advice_id=value).status_code, 400)
        self.assertEqual(len(self.calls), 0)

    def test_source_lookup_failure_is_explicit_and_does_not_start_detection(self):
        with patch('blueprints.paper_checks.WritingAdviceHistory', side_effect=RuntimeError('artificial storage failure')):
            response = self.submit(writing_advice_id='a' * 32)
        self.assertEqual(response.status_code, 503)
        self.assertIs(response.json['data']['accepted'], False)
        self.assertEqual(len(self.calls), 0)

    def test_linked_failed_and_term_runs_keep_source_without_changing_detector_inputs(self):
        saved = self.save_advice()
        with patch('blueprints.paper_checks.run_format_check', return_value={'success': False, 'message': 'artificial failure'}):
            failed = self.submit(writing_advice_id=saved['id']).json['data']['record']
        self.assertEqual(failed['status'], 'failed')
        self.assertEqual(failed['writingOrigin']['fields'], saved['fields'])
        with patch('blueprints.paper_checks.run_term_check', return_value={'success': True, 'data': {'total_terms': 2}}) as terms:
            result = self.submit('linked-term-run', kind='terms', modules=[], writing_advice_id=saved['id']).json['data']['record']
        self.assertEqual(result['writingOrigin']['adviceId'], saved['id'])
        self.assertEqual(len(terms.call_args.args), 1)

    def test_each_run_keeps_its_result_and_artifact_after_recheck_and_fresh_login(self):
        first = self.submit().json['data']['record']
        second = self.submit('history-request-2', modules=['Figure']).json['data']['record']
        self.assertNotEqual(first['id'], second['id'])
        self.assertEqual(db.session.get(FormatCheckFile, self.file_id).report_path, str(self.root / 'reports' / 'run-2.txt'))
        self.client = self.app.test_client(); self.client.get('/offline-login/1')
        page = self.catalog().json['data']
        self.assertEqual(page['total'], 2)
        old = self.client.get('/api/paper-checks/runs/' + first['id']).json['data']
        self.assertEqual(old['result']['data']['results']['Formula']['checks']['[格式]']['messages'], ['run-1'])
        self.assertEqual(old['record']['modules'], ['Formula'])
        report = self.client.get(first['reportUrl'])
        self.assertEqual(report.get_data(as_text=True), 'run-1'); report.close()
        self.assertEqual(len(self.calls), 2)
        (self.root / 'reports' / 'run-1.txt').unlink()
        missing = self.client.get(first['reportUrl'])
        self.assertEqual(missing.status_code, 404)
        self.assertNotIn('run-2', missing.get_data(as_text=True))

    def test_idempotent_replay_and_conflicting_payload_never_repeat_detection(self):
        first = self.submit().json
        replay = self.submit().json
        self.assertTrue(replay['replayed'])
        self.assertEqual(first['data']['record']['id'], replay['data']['record']['id'])
        self.assertEqual(self.submit(modules=['Figure']).status_code, 409)
        self.assertEqual(len(self.calls), 1)
        status = self.client.get('/api/paper-checks/requests/history-request-1')
        self.assertEqual(status.json['data']['record']['id'], first['data']['record']['id'])

    def test_other_owner_cannot_read_list_result_request_or_artifact(self):
        record = self.submit().json['data']['record']
        self.client = self.app.test_client(); self.client.get('/offline-login/2')
        self.assertEqual(self.catalog().json['data']['total'], 0)
        for path in ('/api/paper-checks/runs/' + record['id'], '/api/paper-checks/requests/history-request-1', record['reportUrl']):
            self.assertEqual(self.client.get(path).status_code, 404)

    def test_missing_paper_does_not_destroy_old_snapshot_or_force_replay_to_rerun(self):
        record = self.submit().json['data']['record']
        db.session.delete(db.session.get(FormatCheckFile, self.file_id)); db.session.commit()
        self.assertEqual(self.client.get('/api/paper-checks/runs/' + record['id']).status_code, 200)
        self.assertTrue(self.submit().json['replayed'])
        self.assertEqual(self.submit('new-request-after-delete').status_code, 404)
        self.assertEqual(len(self.calls), 1)

    def test_known_old_journal_results_are_included_but_unowned_legacy_rows_are_not_claimed(self):
        store = AgentTaskStore()
        task, _ = store.claim_request(1, 'old-agent-run', 'old-fingerprint')
        store.bind_file(task, 1, {'file_id': self.file_id, 'title': 'Archived title'})
        store.execute_tool_once(task, 1, 'format_check', self.file_id, lambda: {
            'success': True, 'data': {'summary': {'total_checks': 1, 'passed_checks': 1, 'failed_checks': 0},
                'results': {'Title': {'checks': {'[格式]': {'ok': True, 'messages': []}}}}}})
        store.finish_request(task, 1, {'status': 'completed'})
        self.assertEqual(self.catalog().json['data']['total'], 1)
        row = self.catalog().json['data']['items'][0]
        self.assertEqual(row['source'], 'agent')
        self.assertEqual(row['title'], 'Archived title')
        self.assertIsNone(row['modules'])
        self.assertEqual(self.catalog(source='workspace').json['data']['total'], 0)
        self.assertEqual(FormatCheckFile.query.count(), 1)

    def test_failed_and_uncertain_results_are_not_recorded_as_success(self):
        with patch('blueprints.paper_checks.run_format_check', return_value={'success': False, 'message': 'synthetic failure'}):
            result = self.submit().json['data']
        self.assertEqual(result['record']['status'], 'failed')
        self.assertFalse(result['result']['success'])
        with patch('blueprints.paper_checks.run_format_check', side_effect=RuntimeError('synthetic interruption')):
            result = self.submit('interrupted-request').json['data']
        self.assertEqual(result['record']['status'], 'uncertain')
        self.assertFalse(result['result']['success'])
        self.assertEqual(len(self.calls), 0)

    def test_filters_pagination_profile_and_invalid_inputs(self):
        self.submit(); self.submit('history-request-2', modules=['Figure'])
        self.assertEqual(len(self.catalog(page=1, page_size=1).json['data']['items']), 1)
        self.assertEqual(self.catalog(q='Original').json['data']['total'], 2)
        self.assertEqual(self.catalog(kind='terms').json['data']['total'], 0)
        self.assertEqual(self.catalog(format_profile='english_journal').json['data']['total'], 0)
        for params in ({'page': 0}, {'page_size': 101}, {'kind': 'unknown'}, {'source': 'other-user'},
                       {'from_date': 'not-a-date'}, {'from_date': '2026-11-16', 'to_date': '2026-11-15'}):
            self.assertEqual(self.catalog(**params).status_code, 400, params)
        for fields in ({'file_id': True}, {'modules': []}, {'modules': ['../../file']}, {'modules': ['Formula', 'Formula']}, {'modules': ['Chinese_section']},
                       {'file_id': 2 ** 100}, {'kind': 'other'}, {'role': 'secretary'}, {'temp_file_path': 'C:/private.docx'}):
            self.assertEqual(self.submit('invalid-request', **fields).status_code, 400, fields)

    def test_running_queries_and_duplicate_submission_do_not_restart_the_detector(self):
        def during(record, profile, modules):
            status = self.client.get('/api/paper-checks/requests/history-request-1').json['data']
            self.assertEqual(status['record']['status'], 'running')
            self.assertIsNone(status['result'])
            self.assertFalse(status['record']['hasResult'])
            self.assertEqual(self.catalog().json['data']['total'], 1)
            replay = self.submit().json
            self.assertTrue(replay['replayed'])
            self.assertEqual(replay['data']['record']['status'], 'running')
            return self.detect(record, profile, modules)
        with patch('blueprints.paper_checks.run_format_check', side_effect=during):
            result = self.submit().json
        self.assertEqual(result['data']['record']['status'], 'completed')
        self.assertEqual(len(self.calls), 1)

    def test_uncertain_execution_blocks_a_second_run_instead_of_silently_repeating_it(self):
        with patch('blueprints.paper_checks.run_format_check', side_effect=RuntimeError('synthetic interruption')):
            self.submit()
        next_request = self.submit('do-not-repeat-uncertain').json['data']
        self.assertEqual(next_request['status'], 'blocked')
        self.assertIsNone(next_request['record'])
        self.assertFalse(next_request['accepted'])
        self.assertEqual(len(self.calls), 0)
        self.assertEqual(self.catalog().json['data']['total'], 1)

    def test_date_boundaries_and_partial_result_status(self):
        from datetime import datetime, timezone
        first = self.submit().json['data']['record']
        with AgentTaskStore()._connect() as connection:
            connection.execute('UPDATE agent_requests SET created_at=? WHERE task_id=?',
                (datetime(2026, 11, 14, 16, tzinfo=timezone.utc).timestamp(), first['id'].split('-')[0]))
        self.assertEqual(self.catalog(from_date='2026-11-15', to_date='2026-11-15').json['data']['total'], 1)
        self.assertEqual(self.catalog(to_date='2026-11-14').json['data']['total'], 0)
        with patch('blueprints.paper_checks.run_format_check', return_value={'success': True, 'data': {
            'summary': {'total_checks': 1, 'passed_checks': 0, 'failed_checks': 1}, 'results': {}}}):
            partial = self.submit('partial-result-request').json['data']['record']
        self.assertEqual(partial['status'], 'partial')
        self.assertTrue(partial['incomplete'])
        self.assertIsNone(partial['reportUrl'])

    def test_page_modules_match_actual_master_detector_defaults(self):
        import ast
        from services.paper_check_history import MASTER_MODULES, validate_submission
        source = Path(__file__).resolve().parents[1] / 'services' / 'Chinese_paper_format_detector.py'
        tree = ast.parse(source.read_text(encoding='utf-8'))
        method = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == 'detect_all')
        defaults = next(ast.literal_eval(node.value) for node in ast.walk(method)
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.List)
            and any(isinstance(target, ast.Name) and target.id == 'modules' for target in node.targets))
        self.assertEqual(tuple(defaults), MASTER_MODULES)
        english = validate_submission({'request_id': 'english-chinese-part', 'file_id': 1, 'kind': 'format',
            'format_profile': 'english_journal', 'modules': ['Chinese_section']})
        self.assertEqual(english['modules'], ['Chinese_section'])

    def test_recovery_query_before_tool_claim_is_readonly_and_echoes_exact_request(self):
        store = AgentTaskStore()
        store.claim_request(1, 'workspace-before-tool-claim', 'artificial fingerprint')
        response = self.client.get('/api/paper-checks/requests/before-tool-claim')
        self.assertEqual(response.status_code, 200)
        data = response.json['data']
        self.assertEqual(data['requestId'], 'before-tool-claim')
        self.assertEqual(data['status'], 'running')
        self.assertIsNone(data['record'])
        self.assertIsNone(data['result'])
        self.assertTrue(data['accepted'])
        self.assertEqual(self.calls, [])
        self.assertEqual(response.headers['Cache-Control'], 'private, no-store')
        self.client.get('/offline-login/2')
        self.assertEqual(self.client.get('/api/paper-checks/requests/before-tool-claim').status_code, 404)

    def test_recovery_reads_completed_and_failed_requests_without_repeating_tools(self):
        first = self.submit().json['data']
        with patch('blueprints.paper_checks.run_format_check', return_value={'success': False, 'message': 'artificial failed run'}):
            failed = self.submit('recovery-failed-request').json['data']
        for request_id, saved in (('history-request-1', first), ('recovery-failed-request', failed)):
            for _ in range(2):
                result = self.client.get('/api/paper-checks/requests/' + request_id).json['data']
                self.assertEqual(result['requestId'], request_id)
                self.assertEqual(result['record'], saved['record'])
        self.assertEqual(len(self.calls), 1)

    def test_unknown_recovery_request_returns_no_other_round_or_owner(self):
        self.submit()
        for request_id in ('unknown-request-id', 'short', 'a' * 65):
            response = self.client.get('/api/paper-checks/requests/' + request_id)
            self.assertEqual(response.status_code, 404)
            self.assertNotIn('data', response.json)
        self.assertEqual(len(self.calls), 1)

    def test_no_existing_schema_is_changed(self):
        store = AgentTaskStore()
        with store._connect() as connection:
            before = [tuple(row) for row in connection.execute("SELECT name,sql FROM sqlite_master WHERE type='table' ORDER BY name")]
        self.submit(); self.catalog()
        with store._connect() as connection:
            after = [tuple(row) for row in connection.execute("SELECT name,sql FROM sqlite_master WHERE type='table' ORDER BY name")]
        self.assertEqual(before, after)

    def test_requires_login_and_term_history_uses_original_snapshot(self):
        anonymous = self.app.test_client()
        self.assertEqual(anonymous.get('/api/paper-checks/runs', headers={'Accept': 'application/json'}).status_code, 401)
        with patch('blueprints.paper_checks.run_term_check', return_value={'success': True, 'data': {
            'total_terms': 2, 'all_candidate_terms': ['synthetic-a', 'synthetic-b'], 'term_result_path': 'C:/private/path.json'}}):
            row = self.submit('term-history-request', kind='terms', modules=[]).json['data']['record']
        result = self.client.get('/api/paper-checks/runs/' + row['id']).json['data']['result']
        self.assertEqual(result['data']['all_candidate_terms'], ['synthetic-a', 'synthetic-b'])
        self.assertNotIn('term_result_path', result['data'])
        self.assertEqual(self.catalog(kind='terms').json['data']['total'], 1)

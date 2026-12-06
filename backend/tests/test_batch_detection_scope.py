import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import openpyxl
from flask import Flask, g
from flask_security import Security
from flask_security.utils import login_user

from blueprints.operator import operator_bp
from models import BatchJob, PaperCheckResult, Role, User, db, user_datastore
from services.batch_check_service import BatchCheckService
from services.batch_excel_export_service import BatchExcelExportService


class BatchScopeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / 'temp')
        self.root = Path(self.tmp.name)
        self.app = Flask(__name__)
        self.app.config.update(TESTING=True, SECRET_KEY='offline-fixture', SECURITY_PASSWORD_SALT='offline-fixture',
            SQLALCHEMY_DATABASE_URI='sqlite://', WTF_CSRF_ENABLED=False, BATCH_ARTIFACT_ROOT=str(self.root / 'batch'))
        db.init_app(self.app)
        Security(self.app, user_datastore)
        self.app.register_blueprint(operator_bp)

        @self.app.before_request
        def fresh_identity():
            g.pop('_login_user', None)

        @self.app.get('/test-login')
        def login():
            login_user(db.session.get(User, 1))
            return 'ok'

        self.context = self.app.app_context(); self.context.push(); db.create_all()
        db.session.add(User(id=1, username='offline-secretary', password='unused', fs_uniquifier='fixture',
                            active=True, roles=[Role(name='secretary')]))
        db.session.commit()
        self.client = self.app.test_client(); self.client.get('/test-login')
        self.source = self.root / 'source'; self.source.mkdir()
        self.paper = self.source / '01_Test_Paper.docx'; self.paper.write_bytes(b'artificial document')
        self.term = Mock(return_value={'success': True, 'data': {'total_terms': 2, 'all_candidate_terms': ['optic sensor', 'control sample'],
            'new_terms': [{'term': 'optic sensor'}], 'similar_pairs': [{'term1': 'optic sensor', 'term2': 'optical sensor'}]}})
        self.addCleanup(self.tmp.cleanup)

    def tearDown(self):
        db.session.remove(); db.drop_all(); db.engine.dispose(); self.context.pop()

    def start(self, modules, *, terms, directory=False, structure=False):
        def sync_thread(*, target, args, daemon):
            return SimpleNamespace(start=lambda: target(*args))
        with patch('services.batch_check_service.threading.Thread', side_effect=sync_thread), patch.dict(
                sys.modules, {'services.term_detector': SimpleNamespace(detect_terms_from_file=self.term)}):
            if directory:
                reply = self.client.post('/api/operator/batch/start', json={
                    'directory_path': str(self.source), 'modules': modules, 'check_terms': terms, 'check_structure': structure})
                self.assertEqual(reply.status_code, 200, reply.json)
                return reply.json['data']['batch_id']
            reply = self.client.post('/api/operator/batch/start-from-upload', json={
                'temp_dir': str(self.source), 'modules': modules, 'check_terms': terms, 'check_structure': structure,
                'files': [{'filename': self.paper.name, 'student_id': '01', 'student_name': 'Test', 'path': str(self.paper)}]})
            self.assertEqual(reply.status_code, 200, reply.json)
            return reply.json['batch_id']

    def test_directory_term_only_has_no_format_grade_and_exports_summary(self):
        with patch('services.batch_check_service.ChinesePaperFormatService.check_all') as format_check:
            batch = self.start([], terms=True, directory=True)
            format_check.assert_not_called()
        self.term.assert_called_once()
        paper = PaperCheckResult.query.filter_by(batch_job_id=batch).one()
        self.assertEqual((paper.check_status, paper.review_status, paper.pass_rate), ('completed', 'not_applicable', None))
        self.assertEqual(paper.details_json['term_check']['new_count'], 1)
        job = BatchCheckService().get_batch_job_detail(batch)
        self.assertEqual(job['papers'][0]['term_check']['similar_pairs'][0]['term2'], 'optical sensor')
        exported = BatchExcelExportService().export_batch_excel(batch)
        self.assertTrue(exported['success'], exported)
        workbook = openpyxl.load_workbook(exported['file_path'])
        try:
            sheet = workbook.active
            self.assertEqual([sheet.cell(2, col).value for col in range(12, 16)], ['已完成', 2, 1, 1])
        finally:
            workbook.close()

    def test_structure_runs_per_paper_without_grade_and_retains_partial_snapshot(self):
        from docx import Document
        doc = Document()
        doc.add_heading('第一章 绪论', 1); doc.add_paragraph('人工测试正文')
        doc.save(self.paper)
        doc.save(self.source / '02_Test_Second.docx')
        with patch('services.paper_structure_check.assess_knowledge', return_value={'state': 'insufficient', 'message': '', 'references': [], 'findings': []}), patch(
                'services.structure_semantic_review.evaluate', side_effect=[
                    {'state': 'reviewed', 'findings': []}, {'state': 'unavailable', 'findings': []}]) as evaluate, patch(
                'services.batch_check_service.ChinesePaperFormatService.check_all') as format_check:
            batch = self.start([], terms=False, structure=True, directory=True)
            self.assertEqual(evaluate.call_count, 2)
            self.assertIsNot(evaluate.call_args_list[0].args[0], evaluate.call_args_list[1].args[0])
            format_check.assert_not_called(); self.term.assert_not_called()
        rows = BatchCheckService().get_batch_job_detail(batch)['papers']
        self.assertCountEqual([r['check_status'] for r in rows], ['completed', 'partial'])
        for row in rows:
            self.assertIsNone(row['pass_rate'])
            self.assertEqual(row['review_status'], 'not_applicable')
            self.assertNotIn('data', row['structure_check'])
            detail = self.client.get(f"/api/operator/batch/papers/{row['id']}").json['paper']
            self.assertIn('reasonableness', detail['details_json']['structure_check']['data'])

    def test_uploaded_combined_scope_preserves_independent_results(self):
        data = {'success': True, 'data': {'summary': {'pass_rate': 92}, 'results': {'Title': {}}}}
        with patch('services.batch_check_service.ChinesePaperFormatService.check_all', return_value=data), patch.object(
                BatchCheckService, '_process_structure', return_value={'status':'failed', 'message':'fixture'}) as structure:
            batch = self.start(['Title'], terms=True, structure=True)
        structure.assert_called_once(); self.term.assert_called_once()
        row = PaperCheckResult.query.filter_by(batch_job_id=batch).one()
        self.assertEqual((row.check_status, row.pass_rate), ('partial', 92))
        self.assertIn('Title', row.details_json['results'])
        self.assertEqual(row.details_json['term_check']['status'], 'completed')

    def test_uploaded_paper_keeps_format_results_when_term_check_fails(self):
        self.term.return_value = {'success': False, 'message': 'fixture failure'}
        data = {'success': True, 'data': {'summary': {'pass_rate': 90}, 'results': {'Title': {}}}}
        with patch('services.batch_check_service.ChinesePaperFormatService.check_all', return_value=data) as format_check:
            batch = self.start(['Title'], terms=True)
        self.assertEqual(format_check.call_args.kwargs['modules'], ['Title'])
        self.term.assert_called_once()
        paper = PaperCheckResult.query.filter_by(batch_job_id=batch).one()
        self.assertEqual((paper.check_status, paper.review_status, paper.pass_rate), ('partial', 'reviewed', 90))
        self.assertEqual(paper.details_json['term_check']['status'], 'failed')
        self.assertIn('Title', paper.details_json['results'])
        job = db.session.get(BatchJob, batch)
        self.assertEqual((job.processed, job.passed, job.failed), (1, 0, 1))

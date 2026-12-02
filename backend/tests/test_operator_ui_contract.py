"""Existing operator API envelopes, isolated DB/files and a synthetic batch service."""

from io import BytesIO
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from flask import Flask, g
from flask_security import Security
from flask_security.utils import login_user
from blueprints.operator import operator_bp
from models import BatchJob, PaperCheckResult, Role, User, db, user_datastore


class OperatorUiContractTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / 'temp')
        self.previous_cwd = Path.cwd(); os.chdir(self.temp.name)
        self.app = Flask(__name__)
        self.app.config.update(TESTING=True, SECRET_KEY='offline-contract', SECURITY_PASSWORD_SALT='offline-contract',
                               SQLALCHEMY_DATABASE_URI='sqlite://', WTF_CSRF_ENABLED=False)
        db.init_app(self.app); Security(self.app, user_datastore); self.app.register_blueprint(operator_bp)

        @self.app.before_request
        def fresh_identity():
            g.pop('_login_user', None)

        @self.app.get('/offline-login')
        def login():
            login_user(db.session.get(User, 1)); return 'ok'

        self.context = self.app.app_context(); self.context.push(); db.create_all()
        db.session.add(User(id=1, username='offline-secretary', password='not-used', active=True,
                            fs_uniquifier='offline-secretary', roles=[Role(name='secretary')]))
        db.session.commit()
        self.client = self.app.test_client(); self.client.get('/offline-login')
        self.patcher = patch('blueprints.operator.BatchCheckService')
        self.service = self.patcher.start().return_value
        self.addCleanup(self.patcher.stop)
        self.files = [{'filename': '01_student_paper.docx', 'student_id': '01', 'student_name': 'student', 'path': '/synthetic/paper.docx'}]

    def tearDown(self):
        db.session.remove(); db.drop_all(); db.engine.dispose(); self.context.pop()
        os.chdir(self.previous_cwd); self.temp.cleanup()

    def test_scan_uses_root_files_and_never_starts_a_worker(self):
        self.service.scan_directory.return_value = {'success': True, 'files': self.files, 'total': 1, 'message': 'synthetic'}
        response = self.client.post('/api/operator/directories/scan', json={'directory_path': '/synthetic'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json['files'], self.files)
        self.assertNotIn('data', response.json)
        self.service.start_batch_check.assert_not_called()

    def test_directory_and_upload_start_keep_their_actual_response_shapes(self):
        result = {'success': True, 'batch_id': 42, 'total_papers': 1, 'output_dir': '/synthetic/output'}
        self.service.start_batch_check.return_value = result
        self.service.start_batch_check_from_files.return_value = result
        directory = self.client.post('/api/operator/batch/start', json={'directory_path': '/synthetic', 'pass_threshold': 70, 'modules': ['Formula']})
        uploaded = self.client.post('/api/operator/batch/start-from-upload', json={'files': self.files, 'temp_dir': '/synthetic', 'pass_threshold': 70, 'modules': ['Formula']})
        self.assertEqual(directory.json['data']['batch_id'], 42)
        self.assertEqual(uploaded.json['batch_id'], 42)
        self.assertNotIn('data', uploaded.json)
        self.service.start_batch_check_from_files.assert_called_once_with(files=self.files, temp_dir='/synthetic', pass_threshold=70, modules=['Formula'])

    def test_upload_is_staging_only_and_reports_only_accepted_files(self):
        self.service.parse_filename.side_effect = lambda name: {'student_id': '01', 'student_name': 'student'} if name.startswith('01_') else None
        response = self.client.post('/api/operator/batch/upload-and-check', data={'files': [
            (BytesIO(b'Artificial paper'), '01_student_paper.docx'),
            (BytesIO(b'Artificial paper'), 'invalid.docx'), (BytesIO(b'Artificial PDF'), 'unsupported.pdf')]})
        self.assertTrue(response.json['success'])
        self.assertIsNone(response.json['data']['batch_id'])
        self.assertEqual(response.json['data']['total'], 1)
        self.assertEqual(response.json['data']['files'][0]['filename'], '01_student_paper.docx')
        self.assertTrue(Path(response.json['data']['files'][0]['path']).is_file())
        self.service.start_batch_check_from_files.assert_not_called()

    def test_history_detail_progress_and_auth_contracts(self):
        self.service.get_batch_jobs.return_value = [{'id': 42, 'status': 'running'}]
        self.service.get_batch_job_detail.return_value = {'id': 42, 'papers': []}
        self.service.get_batch_progress.return_value = {'batch_id': 42, 'passed': 2, 'failed': 0, 'processed': 2}
        self.assertEqual(self.client.get('/api/operator/batch/jobs').json['data']['jobs'][0]['id'], 42)
        self.assertEqual(self.client.get('/api/operator/batch/jobs/42').json['data']['job']['id'], 42)
        self.assertEqual(self.client.get('/api/operator/batch/jobs/42/progress').json['progress']['passed'], 2)
        anonymous = self.app.test_client()
        self.assertEqual(anonymous.get('/api/operator/batch/jobs', headers={'Accept': 'application/json'}).status_code, 401)

    def test_upload_names_do_not_overwrite_after_sanitizing_or_within_the_same_second(self):
        self.service.parse_filename.return_value = {'student_id': '01', 'student_name': 'student'}
        with patch('blueprints.operator.datetime') as clock:
            clock.now.return_value.strftime.return_value = 'same-second'
            first = self.client.post('/api/operator/batch/upload-and-check', data={'files': [
                (BytesIO(b'Artificial first paper'), '01_甲_论文.docx'),
                (BytesIO(b'Artificial second paper'), '01_乙_论文.docx')]}).json['data']
            second = self.client.post('/api/operator/batch/upload-and-check', data={'files': [
                (BytesIO(b'Artificial next upload'), '01_甲_论文.docx')]}).json['data']
        first_paths = [Path(file['path']) for file in first['files']]
        self.assertNotEqual(first_paths[0], first_paths[1])
        self.assertEqual(first_paths[0].read_bytes(), b'Artificial first paper')
        self.assertEqual(first_paths[1].read_bytes(), b'Artificial second paper')
        self.assertNotEqual(first['temp_dir'], second['temp_dir'])
        self.assertEqual(Path(second['files'][0]['path']).read_bytes(), b'Artificial next upload')
        self.service.start_batch_check_from_files.assert_not_called()

    def test_excel_separates_successful_execution_from_review_approval(self):
        from openpyxl import load_workbook
        folder = Path(self.temp.name) / 'reports'; folder.mkdir()
        batch = BatchJob(id=42, status='completed', total_papers=2, processed=2, passed=2, failed=0,
                         pass_threshold=85, output_path=str(folder), directory_path='synthetic')
        db.session.add(batch)
        for index, rate in enumerate((95, 0), 1):
            db.session.add(PaperCheckResult(batch_job=batch, student_id=str(index), student_name='Artificial',
                original_filename=f'{index}_student_paper.docx', check_status='completed',
                review_status='reviewed' if rate >= 85 else 'needs_revision', pass_rate=rate))
        db.session.commit()
        response = self.client.get('/api/operator/batch/export-excel/42')
        self.assertEqual(response.status_code, 200)
        book = load_workbook(BytesIO(response.data), read_only=True, data_only=True)
        values = [value for row in book['论文审核汇总'].values for value in row if isinstance(value, str)]
        self.assertIn('检测执行成功: 2', values)
        self.assertIn('审核通过: 1', values)
        self.assertIn('需修改: 1', values)
        self.assertIn('0.0%', values)
        self.assertFalse(any(value.startswith('通过:') for value in values))
        book.close(); response.close()
        from services.batch_check_service import BatchCheckService
        service = BatchCheckService(self.app)
        self.assertTrue(service._job_to_dict(batch)['created_at'].endswith('+00:00'))
        service._generate_batch_summary(batch)
        summary = (folder / 'batch_summary.txt').read_text(encoding='utf-8')
        self.assertIn('检测执行成功: 2', summary)
        self.assertIn('审核通过: 1', summary)
        self.assertIn('通过率: 0.0%', summary)


if __name__ == '__main__':
    unittest.main()

"""Word picker metadata against isolated databases and artificial files."""

from datetime import datetime
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from flask import Flask, g
from flask_security import Security
from flask_security.utils import login_user
from werkzeug.datastructures import FileStorage
from blueprints.paper_checks import paper_checks_bp
from models import FormatCheckFile, Role, User, db, user_datastore
from services.word_file_service import save_word_file


class PaperFileCatalogTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / 'temp')
        self.root = Path(self.temp.name)
        env = patch.dict(os.environ, {'AGENT_TASK_DB': str(self.root / 'tasks.sqlite3')})
        env.start(); self.addCleanup(env.stop)
        self.app = Flask(__name__)
        self.app.config.update(TESTING=True, SECRET_KEY='offline-picker', SECURITY_PASSWORD_SALT='offline-picker',
            SQLALCHEMY_DATABASE_URI='sqlite://', WTF_CSRF_ENABLED=False, FORMAT_CHECK_TEMP_FOLDER=str(self.root / 'words'))
        db.init_app(self.app); Security(self.app, user_datastore); self.app.register_blueprint(paper_checks_bp)
        @self.app.before_request
        def fresh_identity():
            g.pop('_login_user', None)
        @self.app.get('/offline-login')
        def login():
            login_user(db.session.get(User, 1)); return 'ok'
        self.context = self.app.app_context(); self.context.push(); db.create_all()
        db.session.add(User(id=1, username='offline-picker', password='not-used', fs_uniquifier='offline-picker', active=True, roles=[Role(name='student')]))
        db.session.commit()
        self.client = self.app.test_client(); self.client.get('/offline-login')
        self.records = []
        for index in range(13):
            record = save_word_file(FileStorage(BytesIO(b'Artificial document'), filename=f'paper-{index}.docx'), title=f'Paper {index}')
            record.created_at = datetime(2026, 11, 15, 2, index)
            self.records.append(record)
        self.records[0].title = 'Literal 100%_title'
        self.records[0].check_status = 'completed'; self.records[0].total_checks = 2
        self.records[0].passed_checks = 0; self.records[0].failed_checks = 2; self.records[0].pass_rate = 0
        self.english = save_word_file(FileStorage(BytesIO(b'Artificial English paper'), filename='english.docx'), title='English only', format_profile='english_journal')
        db.session.commit()

    def tearDown(self):
        db.session.remove(); db.drop_all(); db.engine.dispose(); self.context.pop(); self.temp.cleanup()

    def catalog(self, **params):
        return self.client.get('/api/paper-checks/files', query_string=params)

    def test_pagination_and_profile_are_explicit_and_do_not_truncate_the_library(self):
        first = self.catalog().json['data']; second = self.catalog(page=2).json['data']
        self.assertEqual(first['total'], 13)
        self.assertEqual(len(first['items']), 10); self.assertEqual(len(second['items']), 3)
        self.assertFalse(set(row['id'] for row in first['items']) & set(row['id'] for row in second['items']))
        english = self.catalog(format_profile='english_journal').json['data']
        self.assertEqual(english['total'], 1); self.assertEqual(english['items'][0]['id'], self.english.id)

    def test_metadata_is_actual_zero_rates_are_preserved_and_paths_are_not_exposed(self):
        row = self.catalog(q='#' + str(self.records[0].id)).json['data']['items'][0]
        self.assertTrue(row['available']); self.assertEqual(row['fileType'], 'docx')
        self.assertEqual(row['passRate'], 0); self.assertEqual(row['failedChecks'], 2)
        self.assertEqual(row['createdAt'], '2026-11-15T02:00:00Z')
        self.assertEqual(row['byteSize'], len(b'Artificial document'))
        self.assertNotIn(str(self.root), json.dumps(row))
        self.assertNotIn('tempFilePath', row)

    def test_missing_empty_and_wrong_originals_cannot_be_selected_as_word(self):
        Path(self.records[0].temp_file_path).unlink()
        Path(self.records[1].temp_file_path).write_bytes(b'')
        self.records[2].temp_file_path = str(self.root / 'artificial.pdf'); db.session.commit()
        for index in range(3):
            row = self.catalog(q='#' + str(self.records[index].id)).json['data']['items'][0]
            self.assertFalse(row['available']); self.assertTrue(row['unavailableReason'])
        self.assertEqual(self.catalog(q='#' + str(self.records[2].id)).json['data']['items'][0]['fileType'], 'pdf')

    def test_search_escapes_wildcards_and_status_filters_original_format_status(self):
        self.assertEqual(self.catalog(q='100%_').json['data']['total'], 1)
        self.assertEqual(self.catalog(status='completed').json['data']['total'], 1)
        self.assertEqual(self.catalog(status='pending').json['data']['total'], 12)
        self.assertEqual(self.catalog(q='#2147483647').json['data']['total'], 0)

    def test_invalid_queries_login_and_no_detector_calls(self):
        for params in ({'page': 0}, {'page_size': 51}, {'status': 'running'}, {'format_profile': 'pdf'}, {'q': '#' + str(2 ** 100)}, {'page': 'x'}):
            self.assertEqual(self.catalog(**params).status_code, 400, params)
        with patch('blueprints.paper_checks.run_format_check') as detector:
            self.catalog(); self.catalog(q='Paper'); detector.assert_not_called()
        self.assertEqual(self.app.test_client().get('/api/paper-checks/files', headers={'Accept': 'application/json'}).status_code, 401)

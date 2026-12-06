import io
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from flask import Flask

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from blueprints.files import files_bp
from config.config import current_config
from models import FileUpload, Journal, Paper, db


class UploadParseCountTests(unittest.TestCase):
    def test_count_belongs_to_upload_and_empty_result_reports_failure(self):
        app = Flask(__name__)
        app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///:memory:'
        db.init_app(app)
        app.register_blueprint(files_bp)
        with app.app_context(), tempfile.TemporaryDirectory() as folder:
            for model in (Journal, Paper, FileUpload):
                model.__table__.create(db.engine)
            journal = Journal(id=7, title='东华学报', issue='2026, 43(6)', created_by=1,
                              publish_date=date.today(), paper_count=1)
            db.session.add(journal)
            db.session.add(Paper(journal_id=7, manuscript_id='old', title='Earlier paper',
                                 authors='LI Ming', page_start=1, pdf_pages=9, first_author='LI Ming', issue=journal.issue))
            db.session.commit()
            parsed = dict(title='New paper', authors='YAN Wei', manuscript_id='new',
                          page_start=114, page_end=125, pdf_pages=12, issue=journal.issue)
            result = dict(success=True, content_list_json_path=__file__, extract_dir=folder)
            with patch.object(current_config, 'USE_MINERU', True), patch(
                'services.file_service.ensure_upload_directory', return_value=folder
            ), patch('blueprints.files._process_file_with_mineru_internal', return_value=result), patch(
                'services.pdf_parser.parse_pdf_from_mineru_json', side_effect=[[parsed], []]
            ):
                client = app.test_client()
                ok = client.post('/api/upload', data={'file': (io.BytesIO(b'fixture'), 'success.pdf')})
                self.assertEqual(ok.status_code, 200, ok.json)
                self.assertEqual(ok.json['papersCount'], 1)
                failed = client.post('/api/upload', data={'file': (io.BytesIO(b'fixture'), 'empty.pdf')})
                self.assertEqual(failed.status_code, 422, failed.json)
                self.assertIn('未解析出', failed.json['message'])
            self.assertEqual(Paper.query.count(), 2)
            self.assertEqual(journal.paper_count, 2)
            upload = FileUpload.query.filter_by(original_filename='empty.pdf').one()
            self.assertEqual(upload.upload_status, 'failed')
            self.assertIsNone(upload.journal_id)

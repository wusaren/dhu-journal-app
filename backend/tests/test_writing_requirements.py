"""Artificial documents and private drafts on isolated SQLite; no app.py or model calls."""

from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from docx import Document
from flask import Flask, g
from flask_security import Security
from flask_security.utils import login_user
from reportlab.pdfgen.canvas import Canvas

from blueprints.writing_requirements import writing_requirements_bp
from models import User, db, user_datastore
from services.writing_requirements import WritingRequirements, empty_fields


def word():
    output = BytesIO(); document = Document()
    document.add_paragraph('人工需求：研究章节结构')
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = '研究对象'; table.cell(0, 1).text = '图书预约'
    document.add_paragraph('最后：参考文献组织')
    document.save(output)
    return output.getvalue()


def pdf(text='Artificial writing requirements'):
    output = BytesIO(); canvas = Canvas(output)
    if text:
        canvas.drawString(50, 750, text)
    canvas.showPage(); canvas.save()
    return output.getvalue()


class WritingRequirementsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / 'temp')
        self.root = Path(self.temp.name)
        self.app = Flask(__name__)
        self.app.config.update(TESTING=True, SECRET_KEY='offline-writing', SECURITY_PASSWORD_SALT='offline-writing',
            SQLALCHEMY_DATABASE_URI='sqlite://', WTF_CSRF_ENABLED=False,
            WRITING_DRAFT_DB=str(self.root / 'drafts.sqlite3'), WRITING_ATTACHMENT_FOLDER=str(self.root / 'attachments'))
        db.init_app(self.app); Security(self.app, user_datastore); self.app.register_blueprint(writing_requirements_bp)
        @self.app.before_request
        def fresh_identity():
            g.pop('_login_user', None)
        @self.app.get('/offline-login/<int:ident>')
        def login(ident):
            login_user(db.session.get(User, ident)); return 'ok'
        self.context = self.app.app_context(); self.context.push(); db.create_all()
        for ident in (1, 2):
            db.session.add(User(id=ident, username=f'artificial-{ident}', password='not-used', active=True, fs_uniquifier=f'private-owner-{ident}'))
        db.session.commit()
        self.client = self.app.test_client(); self.client.get('/offline-login/1')
        self.other = self.app.test_client(); self.other.get('/offline-login/2')
        self.url = '/api/writing-requirements/draft'

    def tearDown(self):
        db.session.remove(); db.drop_all(); db.engine.dispose(); self.context.pop(); self.temp.cleanup()

    def upload(self, data=None, name='requirements.docx', revision=0, client=None):
        return (client or self.client).post(self.url + '/attachment', data={'revision': str(revision), 'file': (BytesIO(word() if data is None else data), name)})

    def save(self, revision=0, **fields):
        return self.client.put(self.url, json={'revision': revision, 'fields': {**empty_fields(), **fields}})

    def files(self):
        return list((self.root / 'attachments').rglob('*.*'))

    def test_login_empty_private_cache_and_input_validation(self):
        self.assertEqual(self.app.test_client().get(self.url, headers={'Accept': 'application/json'}).status_code, 401)
        response = self.client.get(self.url)
        self.assertEqual(response.json['data']['revision'], 0)
        self.assertEqual(response.headers['Cache-Control'], 'private, no-store')
        for body in (None, [], {}, {'revision': True, 'fields': empty_fields()}, {'revision': 0, 'fields': None}, {'revision': 0, 'fields': {**empty_fields(), 'stage': 'unknown'}}):
            self.assertEqual(self.client.put(self.url, json=body).status_code, 400, body)
        self.assertEqual(self.save(title='x' * 201).status_code, 400)
        self.assertEqual(self.save(requirements='x' * 3001).status_code, 400)

    def test_saved_fields_persist_without_exposing_private_paths(self):
        response = self.save(title='人工选题', requirements='不要被附件覆盖')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get(self.url).json['data']['fields']['title'], '人工选题')
        self.assertNotIn(str(self.root), json.dumps(response.json))

    def test_legacy_draft_opens_and_saves_without_the_retired_field(self):
        fields = {**empty_fields(), 'title': '旧版人工需求', 'requirements': '已有初稿，请修改摘要。'}
        store = WritingRequirements()
        with store.connection() as conn:
            conn.execute('INSERT INTO writing_drafts VALUES (?, ?, ?, ?, ?)',
                         ('private-owner-1', 1, json.dumps({**fields, 'stage': 'revision'}), None, '2026-11-01T00:00:00Z'))
        self.assertEqual(self.client.get(self.url).json['data']['fields'], fields)
        self.assertEqual(self.save(revision=1, **fields).json['data']['fields'], fields)
        with store.connection() as conn:
            self.assertEqual(json.loads(conn.execute('SELECT fields_json FROM writing_drafts').fetchone()[0]), fields)

    def test_docx_paragraph_table_order_and_original_download(self):
        self.save(title='人工选题', requirements='手动填写需求')
        original = word(); response = self.upload(original, revision=1)
        self.assertEqual(response.status_code, 200, response.json)
        data = response.json['data']; attachment = data['attachment']
        self.assertEqual(data['fields']['requirements'], '手动填写需求')
        self.assertNotIn('text', attachment); self.assertNotIn('stored_name', attachment)
        text = self.client.get(self.url + '/attachment/text').json['data']['text']
        self.assertEqual(text, '人工需求：研究章节结构\n研究对象\t图书预约\n最后：参考文献组织')
        self.assertEqual(attachment['textLength'], len(text))
        self.assertEqual(self.client.get(self.url + '/attachment/download').data, original)

    def test_accounts_cannot_read_replace_or_remove_each_others_attachment(self):
        first = self.upload().json['data']['attachment']['id']
        self.assertEqual(self.other.get(self.url).json['data']['revision'], 0)
        for tail in ('/attachment/text', '/attachment/download'):
            self.assertEqual(self.other.get(self.url + tail).status_code, 404)
        self.assertEqual(self.upload(b'Other account', 'other.txt', client=self.other).status_code, 200)
        self.other.delete(self.url, json={'revision': 1})
        self.assertEqual(self.client.get(self.url).json['data']['attachment']['id'], first)
        self.assertEqual(len(self.files()), 1)

    def test_text_encodings_and_markdown_are_plain_content(self):
        for index, (raw, name) in enumerate(((b'\xef\xbb\xbfUTF-8 requirements', 'note.txt'), ('中文研究需求'.encode('gb18030'), 'note.txt'), (b'<script>alert(1)</script>', 'note.md'))):
            response = self.upload(raw, name, index)
            self.assertEqual(response.status_code, 200, response.json)
            self.assertTrue(self.client.get(self.url + '/attachment/text').json['data']['text'])
        self.assertEqual(len(self.files()), 1)

    def test_actual_text_pdf_and_scan_only_rejection(self):
        response = self.upload(pdf(), 'note.pdf')
        self.assertEqual(response.status_code, 200, response.json)
        self.assertIn('Artificial writing', self.client.get(self.url + '/attachment/text').json['data']['text'])
        self.assertEqual(self.upload(pdf(''), 'scan.pdf', 1).status_code, 400)
        self.assertEqual(self.client.get(self.url).json['data']['revision'], 1)

    def test_invalid_replacement_never_removes_current_attachment(self):
        ident = self.upload().json['data']['attachment']['id']
        for raw, name in ((b'', 'empty.txt'), (b'broken zip', 'broken.docx'), (b'\x00binary', 'binary.txt'), (b'word', 'old.doc'), (b'bad', '~$temp.docx'), (b'bad', 'script.exe')):
            response = self.upload(raw, name, 1)
            self.assertEqual(response.status_code, 400, response.json)
            self.assertEqual(self.client.get(self.url).json['data']['attachment']['id'], ident)
            self.assertEqual(len(self.files()), 1)

    def test_size_text_and_zip_limits_are_explicit(self):
        with patch('services.writing_requirements.MAX_BYTES', 10):
            self.assertEqual(self.upload(b'x' * 11, 'large.txt').status_code, 400)
        self.assertEqual(self.upload(b'x' * 100001, 'long.txt').status_code, 400)
        output = BytesIO()
        with ZipFile(output, 'w') as archive:
            for index in range(2001):
                archive.writestr(str(index), '')
        self.assertEqual(self.upload(output.getvalue(), 'many.docx').status_code, 400)
        self.assertEqual(self.files(), [])

    def test_stale_revision_cannot_overwrite_clear_or_upload(self):
        self.save(title='Latest')
        for response in (self.save(title='Stale'), self.upload(), self.client.delete(self.url, json={'revision': 0}), self.client.delete(self.url + '/attachment', json={'revision': 0})):
            self.assertEqual(response.status_code, 409)
            self.assertEqual(response.json['code'], 'draft_conflict')
        self.assertEqual(self.client.get(self.url).json['data']['fields']['title'], 'Latest')
        self.assertEqual(self.files(), [])

    def test_race_during_parse_cleans_new_file_only(self):
        self.upload(b'Original', 'original.txt')
        def racing_parse(*args):
            WritingRequirements().update('private-owner-1', 1, fields={**empty_fields(), 'title': 'Concurrent edit'})
            return 'New contents'
        with patch('services.writing_requirements.extract_text', side_effect=racing_parse):
            self.assertEqual(self.upload(b'New', 'new.txt', 1).status_code, 409)
        self.assertEqual(len(self.files()), 1)
        self.assertEqual(self.client.get(self.url + '/attachment/text').json['data']['text'], 'Original')

    def test_remove_and_clear_keep_monotonic_revision(self):
        self.save(title='Keep this')
        self.upload(revision=1)
        removed = self.client.delete(self.url + '/attachment', json={'revision': 2}).json['data']
        self.assertEqual(removed['fields']['title'], 'Keep this'); self.assertIsNone(removed['attachment'])
        self.assertEqual(self.files(), [])
        cleared = self.client.delete(self.url, json={'revision': 3}).json['data']
        self.assertEqual(cleared['revision'], 4); self.assertEqual(cleared['fields'], empty_fields())
        self.assertEqual(self.save(title='Stale initial page').status_code, 409)

    def test_client_filename_is_not_used_as_a_disk_path(self):
        response = self.upload(b'Private writing text', '../../outside.txt')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json['data']['attachment']['filename'], 'outside.txt')
        self.assertEqual(len(self.files()), 1)
        self.assertFalse((self.root / 'outside.txt').exists())


if __name__ == '__main__':
    unittest.main()

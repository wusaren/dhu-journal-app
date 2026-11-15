"""Shared business lists and physically scoped single-paper PDFs; no external APIs."""

import hashlib
from pathlib import Path
import unittest
from unittest.mock import patch

from PyPDF2 import PdfReader
from reportlab.pdfgen.canvas import Canvas
from agent.existing_files import get_pdf_reference
from agent.paper_pdf import selected_pdf_stream
from agent.work_store import WorkStore
from models import FileUpload, FormatCheckFile, Journal, Paper, db


class PaperCatalogTests(unittest.TestCase):
    def setUp(self):
        from tests.test_agent_batch import BatchRoutesTests
        BatchRoutesTests.setUp(self)
        folder = self.root / 'originals'; folder.mkdir()
        self.app.config.update(UPLOAD_FOLDER=str(folder), AGENT_WORK_FOLDER=str(self.root / 'work'))
        self.pdf = folder / 'issue.pdf'
        self.titles = ['Artificial Journal Paper About Reliable Agents', 'Artificial Journal Paper About Local Testing']
        self.make_pdf(self.pdf, [self.titles[0], 'First paper continuation', self.titles[1]])
        single = folder / 'single.pdf'; self.make_pdf(single, ['Artificial Standalone Journal Paper'])
        db.session.add_all([Journal(id=1, title='Test journal', issue='test-1', created_by=1),
                            Journal(id=2, title='Other journal', issue='test-2', created_by=2)])
        db.session.flush()
        for ident, title, start, end, pages, path, journal in (
                (1, self.titles[0], 101, 102, 2, self.pdf, 1),
                (2, self.titles[1], 103, 103, 1, self.pdf, 1),
                (3, 'Artificial Standalone Journal Paper', 315, 315, 1, single, 1),
                (4, 'Missing original paper', 1, 1, 1, folder / 'missing.pdf', 1),
                (5, 'Other account paper', 1, 1, 1, single, 2)):
            db.session.add(Paper(id=ident, journal_id=journal, title=title, authors='Artificial author',
                first_author='Artificial', manuscript_id=f'catalog-{ident}', page_start=start, page_end=end,
                pdf_pages=pages, issue=f'test-{journal}', file_path=str(path)))
        db.session.add(FileUpload(id=1, journal_id=1, original_filename='Entire issue.pdf',
            stored_filename=self.pdf.name, file_type='pdf', upload_path=str(self.pdf)))
        word = self.root / 'master.docx'; word.write_bytes(b'Artificial catalog entry')
        from datetime import date
        for ident, title, path in ((1, 'Existing master thesis', word), (2, 'Missing master thesis', self.root / 'missing.docx')):
            db.session.add(FormatCheckFile(id=ident, title=title, submit_date=date.today(), temp_file_path=str(path)))
        db.session.commit()
        self.mode = patch.dict(__import__('os').environ, {'AGENT_MODE': 'react'}); self.mode.start()

    def tearDown(self):
        self.mode.stop()
        from tests.test_agent_batch import BatchRoutesTests
        BatchRoutesTests.tearDown(self)

    @staticmethod
    def make_pdf(path, lines):
        canvas = Canvas(str(path))
        for line in lines:
            canvas.drawString(40, 760, line)
            canvas.showPage()
        canvas.save()

    def catalog(self, kind, query=''):
        return self.client.get('/api/agent/files', query_string={'catalog': kind,
            'file_type': 'docx' if kind == 'masters' else 'pdf', 'q': query})

    def test_journal_list_keeps_each_paper_and_missing_originals_without_exposing_paths(self):
        data = self.catalog('journals').json['data']
        self.assertEqual({r['id'] for r in data['items']}, {1, 2, 3, 4})
        self.assertEqual(sum(r['available'] for r in data['items']), 3)
        self.assertEqual({r['selection_source'] for r in data['items']}, {'pdf_paper'})
        self.assertNotIn(str(self.root), str(data))
        self.assertEqual([r['id'] for r in self.catalog('journals', 'Local Testing').json['data']['items']], [2])

    def test_masters_reuse_format_records_and_deletions_are_reflected(self):
        rows = self.catalog('masters').json['data']['items']
        self.assertEqual({r['id'] for r in rows}, {1, 2})
        self.assertFalse(next(r for r in rows if r['id'] == 2)['available'])
        db.session.delete(db.session.get(FormatCheckFile, 1)); db.session.delete(db.session.get(Paper, 2)); db.session.commit()
        self.assertEqual([r['id'] for r in self.catalog('masters').json['data']['items']], [2])
        self.assertNotIn(2, [r['id'] for r in self.catalog('journals').json['data']['items']])

    def test_original_uploads_are_separate_and_scope_parameters_are_guarded(self):
        rows = self.catalog('originals').json['data']['items']
        self.assertEqual([(r['id'], r['selection_source']) for r in rows], [(1, 'pdf_upload')])
        self.assertEqual(self.client.get('/api/agent/files?file_type=docx&catalog=journals').status_code, 400)
        self.assertEqual(self.client.get('/api/agent/files?file_type=pdf&catalog=unknown').status_code, 400)
        self.client.get('/test-login/3')
        self.assertEqual(self.catalog('journals').status_code, 403)
        self.assertEqual(self.catalog('masters').status_code, 200)

    def test_paper_selection_does_not_stage_or_call_model_and_disappearing_original_is_rejected(self):
        with patch('agent.dynamic_service.call_dynamic_core') as model, patch('services.agent_work_service.stage_uploads') as stage:
            result = self.client.put('/api/agent/current-file', json={'file_id': 2, 'source': 'pdf_paper'})
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json['data']['current_file']['page_start'], 103)
            model.assert_not_called(); stage.assert_not_called()
        self.assertEqual(self.client.put('/api/agent/current-file', json={'file_id': 4, 'source': 'pdf_paper'}).status_code, 404)
        self.assertEqual(self.client.put('/api/agent/current-file', json={'file_id': 5, 'source': 'pdf_paper'}).status_code, 404)
        db.session.delete(db.session.get(Paper, 2)); db.session.commit()
        self.assertIsNone(self.client.get('/api/agent/current-file').json['data']['current_file'])

    def test_single_paper_is_staged_without_other_pages_or_mutating_original(self):
        digest = hashlib.sha256(self.pdf.read_bytes()).hexdigest()
        captured = []
        def model(payload):
            captured.append(payload)
            return {'success': True, 'status': 'completed', 'intent': 'general_chat',
                'answer': '人工验收回复', 'routed_by': 'jiuwen_react_agent', 'tool_result': {}}
        with patch('agent.dynamic_service.call_dynamic_core', side_effect=model):
            result = self.client.post('/api/agent/chat', json={'message': '提取这篇论文信息',
                'request_id': 'catalog-single-paper', 'file_selection': {'file_id': 2, 'source': 'pdf_paper'}})
        self.assertTrue(result.json['success'], result.json)
        self.assertEqual(captured[0]['available_files'], [])
        job = WorkStore().get(captured[0]['available_work']['job_id'], 1)
        self.assertFalse(job['consent'])
        reader = PdfReader(job['files'][0]['path'])
        self.assertEqual(len(reader.pages), 1)
        self.assertIn(self.titles[1], reader.pages[0].extract_text())
        self.assertNotIn(self.titles[0], reader.pages[0].extract_text())
        self.assertEqual(hashlib.sha256(self.pdf.read_bytes()).hexdigest(), digest)

    def test_multipage_paper_and_standalone_printed_page_offset(self):
        for ident, expected in ((1, 2), (3, 1)):
            reference, path = get_pdf_reference(1, ident, 'pdf_paper')
            with selected_pdf_stream(1, reference, path) as stream:
                self.assertEqual(len(PdfReader(stream).pages), expected)

    def test_unverified_cover_offsets_and_wrong_titles_do_not_fall_back_to_entire_issue(self):
        reference, path = get_pdf_reference(1, 2, 'pdf_paper')
        for lines in (['Cover', self.titles[0], 'Continuation', self.titles[1]],
                      [self.titles[0], 'Continuation', 'Unrelated paper title']):
            self.make_pdf(self.pdf, lines)
            with self.assertRaisesRegex(ValueError, '不会提交整期'):
                with selected_pdf_stream(1, reference, path):
                    self.fail('Unverified paper must not yield a PDF.')

    def test_client_page_ranges_cannot_override_database_scope(self):
        self.assertEqual(self.client.put('/api/agent/current-file', json={
            'file_id': 2, 'source': 'pdf_paper', 'page_start': 1, 'page_end': 3}).status_code, 400)

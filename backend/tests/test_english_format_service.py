"""English checker integration, artificial DOCX and no external API calls."""

from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from docx import Document
from docx.shared import Pt
from services.english_paper_format_service import EnglishPaperFormatService


class EnglishFormatServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / 'temp')
        self.root = Path(self.temp.name)
        self.docx = self.root / 'artificial-english-journal.docx'
        document = Document()
        for text in ('Reliable Agents for Journal Paper Review', 'ZHANG San',
            'College of Computer Science, Artificial University, Shanghai 200000, China',
            'Abstract: This artificial example describes a local method for reliable document review. '
            'It evaluates a simple synthetic document and reports reproducible results for software testing.',
            'Keywords: agent; document review; software testing', 'CLC number: TP391',
            '0 Introduction', 'This artificial introduction is used only for a local software test.',
            '1 Materials and Methods', 'This paragraph describes an artificial local test method.',
            'Table 1 Artificial evaluation results'):
            paragraph = document.add_paragraph(text)
            for run in paragraph.runs:
                run.font.name = 'Times New Roman'; run.font.size = Pt(11)
        table = document.add_table(rows=2, cols=2)
        table.cell(0, 0).text = 'Method'; table.cell(0, 1).text = 'Score'
        table.cell(1, 0).text = 'Artificial'; table.cell(1, 1).text = '1'
        document.save(self.docx)

    def tearDown(self):
        self.temp.cleanup()

    def test_actual_english_modules_report_and_original_preservation(self):
        before = sha256(self.docx.read_bytes()).hexdigest()
        service = EnglishPaperFormatService()
        self.assertEqual(service.detector.modules['Abstract'].__name__, 'services.paper_detect.Abstract_detect')
        with patch('requests.sessions.Session.request', side_effect=AssertionError('No network permitted')):
            result = service.check_all(str(self.docx), reports_dir=str(self.root / 'reports'), annotate_dir=str(self.root / 'annotations'))
        self.assertTrue(result['success'], result)
        data = result['data']
        self.assertEqual(data['format_profile'], 'english_journal')
        self.assertEqual(set(data['results']), {'Title', 'Abstract', 'Keywords', 'Content', 'Formula', 'Figure', 'Table'})
        self.assertEqual(data['module_errors'], [])
        if not service.detector.modules['Title'].SPACY_AVAILABLE:
            self.assertTrue(data['incomplete'])
            self.assertIn('Title.title_case', data['unavailable_checks'])
            self.assertIn('不代表论文标题错误', ' '.join(data['warnings']))
        self.assertTrue(data['summary']['total_checks'] > 0)
        abstract_checks = data['results']['Abstract']['checks']
        self.assertFalse(any('未找到Abstract' in str(item) for item in abstract_checks.values()))
        self.assertTrue((self.root / 'reports' / data['report_filename']).is_file())
        self.assertTrue(all('paper_detect_templates/' in path and 'Chinese_paper_detect_templates' not in path
                            for path in data['template_snapshot']['files']))
        self.assertEqual(sha256(self.docx.read_bytes()).hexdigest(), before)
        self.assertTrue(data['annotated_saved'], data.get('annotation_warning'))
        self.assertGreater(data['annotation_info']['added_comment_count'], 0)
        self.assertTrue((self.root / 'annotations' / data['annotated_filename']).is_file())

    def test_table_caption_and_alignment_failures_are_not_lost(self):
        service = EnglishPaperFormatService()
        raw = {'numbering': {'ok': True, 'messages': []}, 'tables': [{
            'caption_format': {'ok': False, 'messages': ['Wrong caption font']},
            'table_style': {'ok': True, 'messages': []},
            'table_alignment': {'ok': False, 'messages': ['Wrong cell alignment']}}], 'summary': []}
        normalized = service._normalize_report(raw, 'Table')
        failures = [check for check in normalized['checks'].values() if not check['ok']]
        self.assertEqual(len(failures), 1)
        self.assertIn('Wrong caption font', str(failures))
        self.assertIn('Wrong cell alignment', str(failures))

    def test_figure_missing_content_does_not_become_a_false_pass(self):
        normalized = EnglishPaperFormatService()._normalize_report(
            {'overall': {'ok': False, 'messages': ['No picture found']}, 'figures': [],
             'numbering': {'ok': True, 'messages': []}, 'summary': {'figure_count': 0}}, 'Figure')
        self.assertFalse(normalized['checks']['整体检查']['ok'])

    def test_pdf_unsupported_modules_and_paid_options_are_rejected(self):
        service = EnglishPaperFormatService()
        for options in ({'modules': ['References']}, {'modules': []}, {'enable_figure_api': True},
                        {'enable_classification_api': True}):
            self.assertFalse(service.check_all(str(self.docx), **options)['success'])
        pdf = self.root / 'paper.pdf'; pdf.write_bytes(b'%PDF-1.4\nArtificial')
        self.assertFalse(service.check_all(str(pdf))['success'])

    def test_module_errors_are_partial_not_a_false_complete_or_chinese_fallback(self):
        service = EnglishPaperFormatService()
        options = dict(modules=['Abstract', 'Table'], reports_dir=str(self.root / 'reports'),
                       annotate_dir=str(self.root / 'annotations'))
        with patch.object(service.detector, 'detect_all', return_value={
            'Abstract': {'error': 'artificial failure'}, 'Table': {'error': 'artificial failure'}}):
            result = service.check_all(str(self.docx), **options)
        self.assertFalse(result['success'])
        self.assertFalse((self.root / 'reports').exists())
        with patch.object(service.detector, 'detect_all', return_value={
            'Abstract': {'error': 'artificial failure'}, 'Table': {'numbering': {'ok': True, 'messages': []}, 'tables': []}}):
            result = service.check_all(str(self.docx), **options)
        self.assertTrue(result['success'])
        self.assertTrue(result['data']['incomplete'])
        self.assertEqual(result['data']['module_errors'], ['Abstract'])
        self.assertFalse(result['data']['annotated_saved'])
        self.assertIn('未能可靠生成批注', result['data']['report_text'])

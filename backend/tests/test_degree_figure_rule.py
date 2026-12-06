from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from docx import Document
from docx.oxml import OxmlElement

from agent.knowledge_search import PaperKnowledge
from scripts.build_figure_rule_cases import build_case
from services import degree_figure_rule as rule
from services.paper_check_history import _incomplete
from services.paper_format_service import ChinesePaperFormatService


class FigureRuleTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'example.docx'
        self.service = ChinesePaperFormatService()

    def run_case(self, layout, edit=None, **kwargs):
        build_case(self.path, layout)
        if edit:
            doc = Document(self.path)
            edit(doc)
            doc.save(self.path)
        with redirect_stdout(StringIO()):
            raw = self.service.detector.detect_figure(str(self.path), **kwargs)
            self.assertNotIn('error', raw)
            data = self.service.process_report({'Figure': raw})
            report = self.service.generate_comprehensive_report({'Figure': raw})
        checks = raw.get('school_figure_rule', {}).get('checks', {})
        return list(checks.values()), data, report

    @patch.object(rule, '_sources', return_value=[])
    def test_three_layouts_review_not_counted_as_pass_or_failure(self, _):
        for layout, verdicts in [('below', [True]), ('above', [False]), ('ambiguous', [None, None])]:
            with self.subTest(layout=layout):
                rows, result, report = self.run_case(layout)
                self.assertEqual([r.get('ok') for r in rows], verdicts)
                self.assertEqual(_incomplete(result, 'format', ['Figure']), layout == 'ambiguous')
                self.assertIn({True: '通过：', False: '未通过：', None: '待核对：'}[verdicts[0]], report)
                self.assertEqual(sum(type(r.get('ok')) is bool for r in result['data']['results']['Figure']['checks'].values()),
                                 result['data']['summary']['total_checks'])

    @patch.object(rule, '_sources', return_value=[])
    def test_floating_crossref_and_table_barrier_are_not_position_evidence(self, _):
        def anchor(doc):
            p = next(p for p in doc.paragraphs if p._p.xpath('.//wp:inline'))
            p._p.xpath('.//wp:inline')[0].tag = OxmlElement('wp:anchor').tag
        def prose(doc):
            next(p for p in doc.paragraphs if p.text.startswith('图1')).text = '图1-1 显示了各组样本数量。'
        def table(doc):
            p = next(p for p in doc.paragraphs if p.text.startswith('图1'))
            p._p.addprevious(doc.add_table(rows=1, cols=1)._tbl)
        for edit in (anchor, prose, table):
            with self.subTest(edit=edit.__name__):
                rows, _, _ = self.run_case('below', edit)
                self.assertNotIn('ok', rows[0])

    def test_absent_or_changed_source_never_reports_compliance(self):
        for value in (ValueError('missing'), {'resource_id': 'other'}):
            with patch.object(PaperKnowledge, 'excerpt', side_effect=[value]):
                rows, result, _ = self.run_case('below')
                self.assertNotIn('ok', rows[0])
                self.assertTrue(_incomplete(result, 'format', ['Figure']))
                self.assertEqual(result['data']['results']['Figure']['details']['school_rule']['sources'], [])
        with patch.object(PaperKnowledge, 'excerpt', new=Mock(side_effect=AssertionError('skipped lookup'))):
            self.assertEqual(self.run_case('above', skip_checks=['caption_position'])[0], [])

    @unittest.skipUnless(PaperKnowledge().database.is_file(), 'school index is not installed')
    def test_installed_versions_in_report_and_normalized_snapshot(self):
        rows, result, report = self.run_case('above')
        self.assertIs(rows[0]['ok'], False)
        sources = result['data']['results']['Figure']['details']['school_rule']['sources']
        self.assertEqual([s['citation_id'] for s in sources], [s[2] for s in rule.SOURCES])
        for source in sources:
            self.assertIn(source['quote'], report)
            self.assertIn(source['citation_id'], report)

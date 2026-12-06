from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch
from zipfile import ZipFile

from docx import Document
from docx.oxml import OxmlElement
from lxml import etree

from agent.knowledge_search import PaperKnowledge
from services.degree_table_rule import SOURCES
from services.paper_format_service import ChinesePaperFormatService


class TableRuleTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.sample = self.dir / 'table.docx'
        self.service = ChinesePaperFormatService()

    def sample_doc(self, layout):
        doc = Document()
        for block in layout:
            if block in ('tbl', 'float'):
                table = doc.add_table(rows=2, cols=2)
                table.cell(0, 0).text = '采样组'
                if block == 'float':
                    table._tbl.tblPr.append(OxmlElement('w:tblpPr'))
            else:
                doc.add_paragraph(block)
        doc.save(self.sample)

    def check_layout(self, layout, **kwargs):
        self.sample_doc(layout)
        with redirect_stdout(StringIO()):
            raw = self.service.detector.detect_table(str(self.sample), **kwargs)
        self.assertFalse(raw.get('error'), raw.get('error_message'))
        return list(raw.get('school_table_rule', {}).get('checks', {}).values())

    @patch('services.degree_table_rule.resolve_sources', return_value=[])
    def test_correct_misplaced_bilingual_and_uncertain(self, _):
        for layout, verdicts in [
            (['表2-1采样结果', 'tbl'], [True]), (['tbl', '表2-1 采样结果'], [False]),
            (['表2-1 采样结果', 'Table 2-1 Results', 'tbl'], [True]),
            (['表2-1 采样结果', 'Table 9-2 Other', 'tbl'], [None]),
            (['tbl', '表1-1 采样结果', 'tbl'], [None, None]),
            (['tbl', 'tbl', '表1-1 采样结果'], [None, None]),
            (['表1-1（续）', 'tbl'], [None]), (['表1-1 工作负载', 'float'], [None]),
            (['表1-1 显示了测试结果。', 'tbl'], [None]),
            (['表1-1 采样结果', 'tbl', '表1-2 测试记录'], [None]),
            (['tbl', '摘要', '表1 采样组', 'tbl'], [True])]:
            with self.subTest(layout=layout):
                self.assertEqual([r.get('ok') for r in self.check_layout(layout)], verdicts)

    def test_missing_source_and_opt_out(self):
        with patch('services.degree_table_rule.resolve_sources', side_effect=ValueError('changed')):
            rows = self.check_layout(['tbl', '表1 采样结果'])
            self.assertNotIn('ok', rows[0])
            self.assertIn('依据', rows[0]['label'])
            self.assertEqual(self.check_layout(['tbl'], skip_checks=['caption_position']), [])
            self.assertTrue(self.check_layout(['摘要'])[0]['skipped'])

    @skipUnless(PaperKnowledge().database.is_file(), 'school index is not installed')
    def test_misplaced_table_report_source_and_anchored_comment(self):
        self.sample_doc(['摘要', '第一章 结果', 'tbl', '表2-1 采样结果'])
        with redirect_stdout(StringIO()):
            result = self.service.check_all(str(self.sample), modules=['Table'],
                                            reports_dir=str(self.dir), annotate_dir=str(self.dir))
        self.assertTrue(result['success'])
        data = result['data']
        table = data['results']['Table']
        self.assertIs(table['checks']['school_table_1']['ok'], False)
        self.assertEqual(table['details']['school_rule']['sources'][0]['quote'], SOURCES[0][3])
        self.assertIn(SOURCES[0][3], (self.dir / data['report_filename']).read_text(encoding='utf-8'))
        ns = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
        with ZipFile(self.dir / data['annotated_filename']) as package:
            comments = etree.fromstring(package.read('word/comments.xml'))
            ids = comments.xpath("//w:comment[contains(.,'将表号和表名一起移到该表格上方')]/@w:id", namespaces=ns)
            self.assertEqual(len(ids), 1)
            doc = etree.fromstring(package.read('word/document.xml'))
            text = doc.xpath("//w:p[w:commentRangeStart[@w:id=$cid]]//w:t/text()", namespaces=ns, cid=ids[0])
            self.assertEqual(''.join(text), '表2-1 采样结果')

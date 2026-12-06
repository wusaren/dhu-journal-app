from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch
from zipfile import ZipFile

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt
from lxml import etree

from agent.knowledge_search import PaperKnowledge
from scripts.build_figure_rule_cases import build_case
from services import degree_caption_typography as rule
from services.paper_format_service import ChinesePaperFormatService


def styled(doc, p):
    base = doc.styles.add_style('Caption Base', WD_STYLE_TYPE.PARAGRAPH)
    base.font.bold, base.font.size = True, Pt(10.5)
    base.element.rPr.get_or_add_rFonts().set(qn('w:eastAsia'), '宋体')
    base.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.style = doc.styles.add_style('Caption Derived', WD_STYLE_TYPE.PARAGRAPH)
    p.style.base_style = base
    return p.add_run('测试结果')


class TypographyTests(TestCase):
    def setUp(self):
        self.doc = Document()
        self.p = self.doc.add_paragraph('表1 ')
        self.run = styled(self.doc, self.p)
        self.position = {'sources': [1], 'checks': {'a': {'ok': True, 'caption_paragraph_index': 0}}}

    def rows(self, skip=()):
        with patch.object(rule, 'resolve_sources', return_value=[{'quote': rule.SOURCE[0][3]}]):
            group, _ = rule.evaluate(self.doc, self.position, '表题', skip)
        return {k.removeprefix('school_style_0_'): v for k, v in group['checks'].items()}

    def test_inherited_format_and_mixed_runs(self):
        self.assertTrue(all(row['ok'] for row in self.rows().values()))
        self.run.font.size = Pt(9)
        self.run.bold = False
        self.run._r.rPr.get_or_add_rFonts().set(qn('w:eastAsia'), '黑体')
        rows = self.rows()
        for field in ('font_size', 'bold', 'font_name'):
            self.assertFalse(rows[field]['ok'])
        self.assertIn('10.5 pt、9 pt', rows['font_size']['actual'])
        self.assertTrue(rows['alignment']['ok'])

    def test_character_style_toggle_then_direct_override(self):
        char = self.doc.styles.add_style('Character Toggle', WD_STYLE_TYPE.CHARACTER)
        char.font.bold = True
        self.run.style = char
        self.assertFalse(self.rows()['bold']['ok'])
        self.run.bold = True
        self.assertTrue(self.rows()['bold']['ok'])

    def test_theme_not_assumed_and_skip_is_honored(self):
        fonts = self.run._r.get_or_add_rPr().get_or_add_rFonts()
        fonts.set(qn('w:eastAsiaTheme'), 'minorEastAsia')
        rows = self.rows(['bold'])
        self.assertNotIn('ok', rows['font_name'])
        self.assertNotIn('bold', rows)
        self.assertTrue(rows['font_size']['ok'])

    def test_caption_field_identifies_typography_without_concluding_placement(self):
        self.p.clear()
        self.p.add_run('表 ')
        def field(code, cached):
            for kind, val in [('fldChar', 'begin'), ('instrText', code), ('fldChar', 'separate'),
                              ('t', cached), ('fldChar', 'end')]:
                node = OxmlElement('w:' + kind)
                if kind == 'fldChar':
                    node.set(qn('w:fldCharType'), val)
                else:
                    node.text = val
                self.p.add_run()._r.append(node)
        field(r'STYLEREF 1 \s', '4')
        self.p.add_run()._r.append(OxmlElement('w:noBreakHyphen'))
        field(r'SEQ 表 \* ARABIC \s 1', '\u200e2')
        self.p.add_run('各组结果')
        self.position['checks'] = {'a': {'messages': ['位置未确认']}}
        rows = self.rows()
        self.assertEqual(len(rows), 4)
        self.assertTrue(all(row['ok'] for row in rows.values()))
        instr = self.p._p.xpath('./w:r/w:instrText')[-1]
        for code in ['REF 表', 'SEQ 图', 'TOC', 'SEQ 表x']:
            instr.text = code
            self.assertEqual(self.rows(), {})
        instr.text = 'SEQ 表'
        self.p._p.xpath('./w:r/w:fldChar')[-1].set(qn('w:fldCharType'), 'begin')
        self.assertEqual(self.rows(), {})

    def test_ambiguous_binding_and_changed_version_do_not_pass(self):
        self.position['checks']['a'].pop('ok')
        self.assertEqual(self.rows(), {})
        self.position['checks']['a']['ok'] = False
        with patch.object(rule, 'resolve_sources', side_effect=ValueError):
            group, anchors = rule.evaluate(self.doc, self.position, '表题')
        self.assertEqual(anchors, {0})
        self.assertNotIn('ok', group['checks']['school_style_source'])

    @skipUnless(PaperKnowledge().database.is_file(), 'requires school knowledge index')
    def test_live_clause_reaches_both_modules_report_and_caption_comment(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'caps.docx'
            build_case(path, 'below')
            doc = Document(path)
            p = next(p for p in doc.paragraphs if p.text.startswith('图1'))
            styled(doc, p)
            doc.add_paragraph('不同试验的测量汇总如下。')
            t = doc.add_paragraph('表1-1 测量结果', style=p.style)
            t.add_run('分组').bold = False
            doc.add_table(rows=2, cols=2)
            doc.save(path)
            with redirect_stdout(StringIO()):
                out = ChinesePaperFormatService().check_all(str(path), modules=['Figure', 'Table'],
                         reports_dir=tmp, annotate_dir=tmp)
            self.assertTrue(out['success'])
            data = out['data']
            for mod in ['Figure', 'Table']:
                result = data['results'][mod]
                checks = [v for v in result['checks'].values() if v.get('rule_id') == rule.RULE]
                self.assertEqual(len(checks), 4)
                self.assertEqual(result['details']['school_caption_typography']['sources'][0]['quote'], rule.SOURCE[0][3])
                self.assertEqual([v['ok'] for v in checks].count(False), int(mod == 'Table'))
            self.assertIn(rule.SOURCE[0][3], (Path(tmp) / data['report_filename']).read_text(encoding='utf-8'))
            with ZipFile(Path(tmp) / data['annotated_filename']) as z:
                comments = etree.fromstring(z.read('word/comments.xml'))
                body = etree.fromstring(z.read('word/document.xml'))
            ns = {'w': qn('w:id')[1:].split('}')[0]}
            ids = comments.xpath("//w:comment[contains(., '将该题注的字重统一设为加粗')]/@w:id", namespaces=ns)
            self.assertEqual(len(ids), 1)
            self.assertEqual(''.join(body.xpath('//w:p[w:commentRangeStart[@w:id=$i]]//w:t/text()',
                                                namespaces=ns, i=ids[0])), t.text)

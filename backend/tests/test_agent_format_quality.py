"""Format result identity and review-only package preservation."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from docx import Document
from docx.shared import Pt
from docx.oxml import OxmlElement
from services.Chinese_paper_detect.Title_detect import find_abstract_start, find_title_paragraph
from services.annotation_package import preserve_original_parts
from services.paper_format_service import ChinesePaperFormatService


class FormatQualityTests(unittest.TestCase):
    def test_text_report_uses_the_same_summary_as_the_page(self):
        raw = {'Title': {'chinese': {'structure': {'ok': True}},
                         'english': {'structure': {'ok': False, 'messages': ['An example issue.']}}},
               'Table': {'numbering': {'ok': True}, 'tables': [
                   {'caption_format': {'ok': True}, 'table_style': {'ok': False}}]}}
        service = ChinesePaperFormatService()
        summary = service.process_report(raw)['data']['summary']
        text = service.generate_comprehensive_report(raw)
        self.assertIn('总检测项数: ' + str(summary['total_checks']), text)
        self.assertIn('通过项数: ' + str(summary['passed_checks']), text)
        self.assertIn('失败项数: ' + str(summary['failed_checks']), text)
        self.assertIn(f"通过率: {summary['pass_rate']:.2f}%", text)

    def test_unchanged_copy_does_not_claim_new_comments(self):
        with TemporaryDirectory() as temp:
            source, output = Path(temp) / 'source.docx', Path(temp) / 'annotated.docx'
            doc = Document()
            doc.add_paragraph('No review changes.')
            doc.save(source)
            doc.save(output)
            self.assertEqual(preserve_original_parts(source, output)['added_comment_count'], 0)
            self.assertEqual(source.read_bytes(), output.read_bytes())

    def test_formula_comment_does_not_leave_a_new_empty_body_run(self):
        with TemporaryDirectory() as temp:
            source, output = Path(temp) / 'source.docx', Path(temp) / 'annotated.docx'
            doc = Document()
            paragraph = doc.add_paragraph()
            math = OxmlElement('m:oMathPara')
            math.append(OxmlElement('m:oMath'))
            paragraph._p.append(math)
            doc.add_paragraph('Formula explanation.')
            doc.save(source)
            annotated = Document(source)
            anchor = annotated.paragraphs[0].add_run('')
            annotated.add_comment(anchor, 'Check the equation numbering.')
            annotated.save(output)
            preserve_original_parts(source, output)
            result = Document(output)
            runs = result.paragraphs[0].runs
            self.assertEqual(len(runs), 0)
            self.assertIsNotNone(result.paragraphs[1]._p.find('.//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}commentReference'))
            self.assertIn('公式批注说明', next(iter(result.comments)).text)

    def test_title_locator_does_not_select_author_or_affiliation(self):
        doc = Document()
        title = doc.add_paragraph('校园预约服务的设计与实现')
        title.runs[0].font.size = Pt(16)
        doc.add_paragraph('作者：示例甲')
        doc.add_paragraph('示例大学')
        doc.add_paragraph('摘要')
        self.assertEqual(find_abstract_start(doc), 3)
        self.assertEqual(find_title_paragraph(doc, 3)[1], 0)

    def test_bilingual_checks_cannot_overwrite_each_other(self):
        raw = {'chinese': {'structure': {'ok': True}}, 'english': {'structure': {'ok': False}}}
        result = ChinesePaperFormatService()._normalize_report(raw, 'Title')
        self.assertEqual(len(result['checks']), 2)
        self.assertEqual(sorted(c['ok'] for c in result['checks'].values()), [False, True])

    def test_existing_office_parts_and_body_text_are_preserved(self):
        with TemporaryDirectory() as temp:
            source, output = Path(temp) / 'source.docx', Path(temp) / 'annotated.docx'
            doc = Document()
            doc.add_paragraph('Original body text.')
            doc.sections[0].header.paragraphs[0].text = 'Original header'
            doc.save(source)
            annotated = Document(source)
            annotated.add_comment(annotated.paragraphs[0].runs, 'A review comment.')
            annotated.save(output)
            preserve_original_parts(source, output)
            with ZipFile(source) as a, ZipFile(output) as b:
                for name in a.namelist():
                    if name not in {'word/document.xml', 'word/_rels/document.xml.rels', '[Content_Types].xml', 'word/styles.xml'}:
                        self.assertEqual(a.read(name), b.read(name), name)
            restored = Document(output)
            self.assertEqual(restored.paragraphs[0].text, 'Original body text.')
            self.assertEqual(len(restored.comments), 1)


if __name__ == '__main__':
    unittest.main()

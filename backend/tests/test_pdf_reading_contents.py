from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import fitz

from services.pdf_reading_contents import heading_parts, pdf_outline
from services.paper_writing_guide import reading_contents


class PDFContentsTests(unittest.TestCase):
    def test_no_numeric_sentences_dates_or_chapter_introductions(self):
        for text in ('0.349 降至 0.347', '第一章：本章主要介绍研究背景', '第四章：本章进行了模型性能验证工作',
                     '第六章: 本章总结全文研究成果', '12 日', '5 月'):
            self.assertIsNone(heading_parts(text))
        self.assertEqual(heading_parts('2.3 本章小结'), ((2, 3), '本章小结'))

    def test_bookmark_destination_cannot_link_to_contents_page(self):
        indexed = {('1.1 研究背景', '第3页第2行'): ('toc', 0), ('1.1 研究背景', '第11页第3行'): ('body', 0)}
        result = reading_contents([{'heading': '1.1 研究背景', 'page': 11}], indexed)
        self.assertEqual(result[0]['sections'][0]['citation_id'], 'body')
        self.assertNotIn('citation_id', reading_contents([{'heading': '1.1 研究背景', 'page': 12}], indexed)[0]['sections'][0])
        self.assertEqual(reading_contents([{'heading': '1.1 研究背景'}], indexed, after_page=3)[0]['sections'][0]['page'], 11)

    def test_printed_columns_or_bookmarks_but_not_ordinary_prose(self):
        with TemporaryDirectory() as folder, fitz.open() as pdf:
            page = pdf.new_page()
            page.insert_text((115, 40), 'Contents')
            for i, (n, label, printed) in enumerate([('1', 'Introduction', '1'), ('1.1', 'Motivation . . .', '2'), ('2', 'Evaluation', '4')]):
                for x, value in [(80, n), (120, label), (410, printed)]:
                    page.insert_text((x, 90 + i * 20), value)
            pdf.new_page().insert_text((72, 70), '0.349 down to 0.347')
            path = Path(folder) / 'print.pdf'
            pdf.save(path)
            self.assertEqual(pdf_outline(path, 'a'), ((('1 Introduction', None), ('1.1 Motivation', None), ('2 Evaluation', None)), 1))
            pdf.set_toc([[1, '1 Introduction', 2], [2, '1.1 Motivation', 2], [1, '2 Evaluation', 2]])
            path = Path(folder) / 'bookmarked.pdf'
            pdf.save(path)
            self.assertEqual(pdf_outline(path, 'b')[0][1], ('1.1 Motivation', 2))

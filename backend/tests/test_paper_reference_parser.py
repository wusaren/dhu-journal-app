"""Reference-paper headings must not promote ordinary prose into structural evidence."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from docx import Document
from services.paper_reference_parser import parse_reference


class PaperReferenceParserTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / 'temp')
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_summary_prose_is_not_a_docx_heading(self):
        document = Document(); document.add_heading('总结', 1)
        sentence = '总结平台方案及尚未开展的部署评估。本文件完全由人工编写，仅用于验收，不是正式优秀论文。'
        document.add_paragraph(sentence)
        document.add_paragraph('这里继续说明人工论文的验证范围和未完成事项，不代表任何学校的强制写作要求。')
        path = self.root / 'artificial.docx'; document.save(path)
        result = parse_reference(path)
        self.assertEqual([row['title'] for row in result['headings']], ['总结'])
        self.assertTrue(any(sentence in row['text'] for row in result['chunks']))
        self.assertTrue(all(sentence not in row['text'] for row in result['chunks'] if row['section'] == '章节标题索引'))

    def test_standalone_labels_are_distinct_from_plain_text_prose(self):
        path = self.root / 'artificial.txt'
        prose = ['摘要介绍预约平台的设计过程和数据验证，不代表学校统一规定。',
                 'Abstract describes an artificial reservation platform, not an institutional requirement.',
                 '总结平台功能并讨论尚未开展的真实用户测试。', '参考文献中的书目需要与研究问题相关，这里只是普通正文说明。']
        path.write_text('\n'.join(['摘要', prose[0], 'Abstract', prose[1], '总结与展望', prose[2], '参考文献', prose[3]]), encoding='utf-8')
        result = parse_reference(path)
        self.assertEqual([row['title'] for row in result['headings']], ['摘要', 'Abstract', '总结与展望', '参考文献'])
        index = '\n'.join(row['text'] for row in result['chunks'] if row['section'] == '章节标题索引')
        self.assertTrue(all(sentence not in index for sentence in prose))

    def test_explicit_docx_heading_style_remains_authoritative(self):
        document = Document(); document.add_heading('研究设计', 1)
        document.add_paragraph('人工论文中的研究设计说明问题、方法及可行的验证路径。' * 4)
        path = self.root / 'styled.docx'; document.save(path)
        self.assertEqual([row['title'] for row in parse_reference(path)['headings']], ['研究设计'])

    def test_numbered_chapters_keep_their_structure(self):
        path = self.root / 'numbered.txt'
        path.write_text('第一章 绪论\n' + '人工论文说明图书预约问题与研究范围。' * 3 + '\n1.1 研究背景\n' + '描述人工案例的研究背景与验证计划。' * 3, encoding='utf-8')
        self.assertEqual([row['title'] for row in parse_reference(path)['headings']], ['第一章 绪论', '1.1 研究背景'])

    def test_pdf_with_empty_password_and_extraction_permission(self):
        path = self.root / 'permitted.pdf'
        page = Mock()
        page.extract_text.return_value = '第一章 绪论\n' + '人工论文说明研究范围和验证计划。' * 5
        with patch('pdfplumber.open') as open_pdf:
            document = open_pdf.return_value.__enter__.return_value
            document.doc.encryption = object()
            document.doc.is_extractable = True
            document.pages = [page]
            result = parse_reference(path)
        open_pdf.assert_called_once_with(path, password='')
        self.assertEqual(result['headings'], [{'title': '第一章 绪论', 'location': '第1页第1行'}])
        self.assertEqual(result['chunks'][0]['location'], '第1页第1行 至 第1页第2行')
        page.flush_cache.assert_called_once_with()

    def test_pdf_without_extraction_permission_is_rejected_before_reading_pages(self):
        with patch('pdfplumber.open') as open_pdf:
            document = open_pdf.return_value.__enter__.return_value
            document.doc.is_extractable = False
            with self.assertRaisesRegex(ValueError, '不允许提取文字'):
                parse_reference(self.root / 'restricted.pdf')
            document.pages.__len__.assert_not_called()
            document.pages.__iter__.assert_not_called()

    def test_pdf_requiring_open_password_is_rejected(self):
        from pdfminer.pdfdocument import PDFPasswordIncorrect
        with patch('pdfplumber.open', side_effect=PDFPasswordIncorrect), self.assertRaisesRegex(ValueError, '需要打开密码'):
            parse_reference(self.root / 'password.pdf')

    def test_pdf_directory_entries_and_numbered_lines_do_not_split_sections(self):
        page = Mock()
        lines = ['目 录', '第一章 绪论…………1', '1.1 研究背景.....2', '第一章 绪论',
                 '1.1 研究背景', '2025 年度测试结果仅用于人工论文验证。', '人工论文说明研究范围和验证计划。' * 4]
        page.extract_text.return_value = '\n'.join(lines)
        with patch('pdfplumber.open') as open_pdf:
            document = open_pdf.return_value.__enter__.return_value
            document.doc.is_extractable = True
            document.pages = [page]
            result = parse_reference(self.root / 'structure.pdf')
        self.assertEqual([row['title'] for row in result['headings']], ['目 录', '第一章 绪论', '1.1 研究背景'])
        self.assertEqual('\n'.join(row['text'] for row in result['chunks'][:-1]), '\n'.join(lines))

    def test_pdf_chunk_can_hold_two_adjacent_lines_without_exceeding_embedding_limit(self):
        full_text = '\n'.join(['人工正文' * 180] * 2)
        page = Mock()
        page.extract_text.return_value = full_text
        with patch('pdfplumber.open') as open_pdf:
            document = open_pdf.return_value.__enter__.return_value
            document.doc.is_extractable = True
            document.pages = [page]
            result = parse_reference(self.root / 'compact.pdf')
        self.assertEqual(result['chunks'], [{'section': '正文', 'location': '第1页第1行 至 第1页第2行', 'text': full_text}])
        self.assertLessEqual(len(result['chunks'][0]['text']), 1800)

    def test_pdf_page_limit_precedes_text_extraction(self):
        page = Mock()
        with patch('pdfplumber.open') as open_pdf:
            document = open_pdf.return_value.__enter__.return_value
            document.doc.is_extractable = True
            document.pages = [page] * 201
            with self.assertRaisesRegex(ValueError, '200页'):
                parse_reference(self.root / 'large.pdf')
        page.extract_text.assert_not_called()

    def test_pdf_without_text_still_requires_an_ocr_version(self):
        page = Mock()
        page.extract_text.return_value = None
        with patch('pdfplumber.open') as open_pdf:
            document = open_pdf.return_value.__enter__.return_value
            document.doc.is_extractable = True
            document.pages = [page]
            with self.assertRaisesRegex(ValueError, '扫描 PDF 暂不进行 OCR'):
                parse_reference(self.root / 'scanned.pdf')


if __name__ == '__main__':
    unittest.main()

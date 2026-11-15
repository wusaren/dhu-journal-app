"""DOCX ingress checks using an artificial paper, never a business document."""
from io import BytesIO
import unittest
from zipfile import ZipFile

from docx import Document
from werkzeug.datastructures import FileStorage

from blueprints.numeric_consistency import _read_docx


PAPER_FILENAME = "固溶时效对铝合金室温力学性能的影响.docx"
ABSTRACT = "经固溶时效处理后，铝合金试样的室温拉伸强度为 450.0 MPa。该试样的弹性模量为 72 GPa。断裂伸长率为 12.50%。"
RESULTS = ABSTRACT.replace("450.0", "462.5").replace("12.50", "12.51")


def paper_docx():
    document = Document()
    document.add_heading(PAPER_FILENAME[:-5], level=0)
    document.add_heading("摘要", level=1)
    document.add_paragraph(ABSTRACT)
    document.add_paragraph("关键词：铝合金；固溶时效；力学性能")
    for heading, body in [
        ("1 引言", "固溶时效是调控铝合金力学性能的常用工艺。"),
        ("2 材料与方法", "试样在 175 ℃ 下时效 8 小时，随后进行室温拉伸试验。"),
        ("3 结果与讨论", RESULTS),
        ("4 结论", "固溶时效处理后，铝合金试样表现出稳定的室温力学性能。"),
    ]:
        document.add_heading(heading, level=1)
        document.add_paragraph(body)
    stream = BytesIO()
    document.save(stream)
    return stream.getvalue()


class NumericDocumentTests(unittest.TestCase):
    def test_extracts_paragraphs_and_headings(self):
        text = _read_docx(FileStorage(BytesIO(paper_docx()), filename=PAPER_FILENAME))
        self.assertIn("摘要\n" + ABSTRACT, text)
        self.assertIn("3 结果与讨论\n" + RESULTS, text)

    def test_rejects_pdf_or_non_docx_zip(self):
        with self.assertRaisesRegex(ValueError, "docx"):
            _read_docx(FileStorage(BytesIO(b"%PDF"), filename="paper.pdf"))
        stream = BytesIO()
        with ZipFile(stream, "w") as archive:
            archive.writestr("unrelated.txt", "not a document")
        stream.seek(0)
        with self.assertRaisesRegex(ValueError, "无法读取"):
            _read_docx(FileStorage(stream, filename="paper.docx"))

    def test_rejects_corrupt_and_empty_documents(self):
        with self.assertRaisesRegex(ValueError, "无法读取"):
            _read_docx(FileStorage(BytesIO(b"not a zip"), filename="paper.docx"))
        stream = BytesIO()
        Document().save(stream)
        stream.seek(0)
        with self.assertRaisesRegex(ValueError, "没有可读取"):
            _read_docx(FileStorage(stream, filename="paper.docx"))

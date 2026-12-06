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
    def test_table_caption_context_excludes_other_tables_and_sections(self):
        doc=Document()
        doc.add_heading('2 实验结果',1)
        doc.add_paragraph('前表的说明不应混入。')
        doc.add_table(rows=1,cols=2)
        doc.add_paragraph('递进式改进见表2-1。')
        doc.add_paragraph('表2-1 各阶段模型对比')
        doc.add_paragraph('')
        table=doc.add_table(rows=2,cols=2)
        for row,values in zip(table.rows,[('模型','准确率'),('甲','0.95')]):
            for cell,value in zip(row.cells,values):
                cell.text=value
        doc.add_paragraph('本表数值换算依据。')
        doc.add_heading('3 结论',1)
        doc.add_paragraph('结论中的数字不能用作独立刻度。')
        stream=BytesIO()
        doc.save(stream)
        stream.seek(0)
        tables={}
        _read_docx(FileStorage(stream,filename='matrix.docx'),word_tables=tables)
        entry=tables['entries'][1]
        self.assertEqual((entry['before'],entry['caption'],entry['after']),
                         ('递进式改进见表2-1。','表2-1 各阶段模型对比','本表数值换算依据。'))

    def test_native_tables_preserve_order_and_never_flatten_merged_cells_into_prose(self):
        doc = Document()
        doc.add_paragraph('摘要')
        doc.add_paragraph('摘要文字')
        doc.add_heading('2 结果与讨论', 1)
        table = doc.add_table(rows=2, cols=2)
        for row, values in zip(table.rows, [('分组', '时延（秒）'), ('轻载', '0.18')]):
            for cell, value in zip(row.cells, values):
                cell.text = value
        complex_table = doc.add_table(rows=2, cols=2)
        complex_table.cell(0, 0).merge(complex_table.cell(0, 1)).text = '合并表头'
        stream = BytesIO()
        doc.save(stream); stream.seek(0)
        tables = {}
        body = _read_docx(FileStorage(stream, filename='table.docx'), word_tables=tables)
        self.assertNotIn('0.18', body)
        first, second = tables['entries']
        self.assertEqual((first['anchor'], first['table'], first['grid'][1]), (body.index('2 结果'), 1, ['轻载', '0.18']))
        self.assertIn('notice', second)

    def test_extracts_paragraphs_and_headings(self):
        offsets = []
        text = _read_docx(FileStorage(BytesIO(paper_docx()), filename=PAPER_FILENAME), chapter_offsets=offsets)
        self.assertIn("摘要\n" + ABSTRACT, text)
        self.assertIn("3 结果与讨论\n" + RESULTS, text)
        self.assertEqual([text[start:].split('\n', 1)[0] for start in offsets],
                         ['摘要', '1 引言', '2 材料与方法', '3 结果与讨论', '4 结论'])

    def test_rectangular_metrics_preserve_empty_middle_cell_and_reject_bad_layouts(self):
        from services.check_docx_reader import _table_grid
        doc = Document()
        table = doc.add_table(rows=2, cols=4)
        for row, texts in zip(table.rows, [('方法', '准确率（%）', '召回率（%）', '时延（ms）'), ('甲','94','','35')]):
            for cell, text in zip(row.cells, texts):
                cell.text = text
        self.assertEqual(_table_grid(table._tbl)['grid'][1], ['甲','94','','35'])
        tr = table.rows[1]._tr
        tr.remove(table.cell(1,2)._tc)
        self.assertIn('notice', _table_grid(table._tbl))
        self.assertIn('notice', _table_grid(doc.add_table(rows=2, cols=9)._tbl))

    def test_saved_directory_items_do_not_become_numeric_inputs(self):
        from tests.test_paper_structure_check import add_toc
        document = Document(BytesIO(paper_docx()))
        add_toc(document, [(1, '摘要'), (1, '3 唯一目录内容')])
        stream = BytesIO()
        document.save(stream)
        stream.seek(0)
        text = _read_docx(FileStorage(stream, filename=PAPER_FILENAME))
        self.assertNotIn('唯一目录内容', text)
        self.assertEqual(text.splitlines().count('摘要'), 1)

    def test_identifies_styled_second_and_third_levels_but_not_prose_or_directory(self):
        from tests.test_paper_structure_check import add_toc

        document = Document()
        document.add_heading('摘要', 1)
        document.add_paragraph(ABSTRACT)
        add_toc(document, [(2, '3.6对比实验')])
        document.add_heading('第三章 算法', 1)
        document.add_paragraph('3.1仿真验证')
        document.add_heading('3.5实验结果与分析', 2)
        document.add_heading('3.5.4实验结果与分析', 3)
        document.add_paragraph(RESULTS)
        stream = BytesIO()
        document.save(stream)
        stream.seek(0)
        offsets = []
        text = _read_docx(FileStorage(stream, filename=PAPER_FILENAME), heading_offsets=offsets)
        self.assertEqual([text[start:].split('\n', 1)[0] for start in offsets],
                         ['摘要', '第三章 算法', '3.5实验结果与分析', '3.5.4实验结果与分析'])
        self.assertNotIn('3.6对比实验', text)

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

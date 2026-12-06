"""Create an artificial, single-page DOCX for the two local acceptance checks."""
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor


def build(path, *, table_comparison=False):
    doc = Document()
    for name in ('Normal', 'Title', 'Heading 1', 'Caption'):
        style = doc.styles[name]
        style.font.name = 'Calibri'
        style.element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'), '等线')
        style.font.color.rgb = RGBColor.from_string('253D46')
    doc.styles['Normal'].font.size = Pt(11)
    doc.add_heading('请求响应时间的分组测量', 0)
    doc.add_heading('摘要', 1)
    doc.add_paragraph('本文使用人工记录对两种负载下的请求进行比较。轻载响应时延为 120 毫秒。高载响应时延为 150 毫秒。')
    doc.add_paragraph('关键词：响应时延；性能测试')
    doc.add_heading('1 测试方法', 1)
    doc.add_paragraph('各组采用相同的计时起点和结束条件，分别记录从请求发出到响应返回的耗时。')
    doc.add_heading('2 结果与讨论', 1)
    doc.add_paragraph('轻载响应时延为 0.12 秒。高载响应时延为 0.15 秒。' if table_comparison else
                      '轻载响应时延为 0.12 秒。高载响应时延为 0.18 秒。')
    if table_comparison:
        doc.add_paragraph('表2-1 各负载分组的响应时延', style='Caption').alignment = WD_ALIGN_PARAGRAPH.CENTER
    table = doc.add_table(rows=3, cols=2)
    table.style = 'Light Shading Accent 1'
    for row, data in zip(table.rows, [('负载分组', '响应时延（秒）' if table_comparison else '记录值'),
                                      ('轻载', '0.12' if table_comparison else '0.12 秒'),
                                      ('高载', '0.18' if table_comparison else '0.18 秒')]):
        for cell, value in zip(row.cells, data):
            cell.text = value
    if not table_comparison:
        doc.add_paragraph('表2-1 各负载分组的观测记录', style='Caption').alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.add_heading('3 结论', 1)
    doc.add_paragraph('两组观测记录用于核对摘要与结果章节之间的数值一致性。')
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)


if __name__ == '__main__':
    build(Path(__file__).resolve().parents[2] / 'outputs' / 'caption-duration' / '请求响应时间的分组测量.docx')

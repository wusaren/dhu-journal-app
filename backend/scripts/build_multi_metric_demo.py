"""Synthetic single-page paper: only one cell disagrees with the abstract."""
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor


def _document():
    doc = Document()
    for name in ('Normal', 'Title', 'Heading 1', 'Caption'):
        style = doc.styles[name]
        style.font.name = 'Calibri'
        style.element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'), '等线')
        style.font.color.rgb = RGBColor.from_string('253D46')
    doc.styles['Normal'].font.size = Pt(11)
    return doc


def build(path):
    doc = _document()
    doc.add_heading('两种分类模型的识别性能对比', 0)
    doc.add_heading('摘要', 1)
    doc.add_paragraph('本研究在同一测试集上比较两种分类模型。基线模型的准确率、召回率分别为 90% 和 90%。'
                      '基线模型的平均响应时延为 40 毫秒。改进模型的准确率为 94%。'
                      '改进模型的召回率为 92%。改进模型的平均响应时延为 35 毫秒。')
    doc.add_paragraph('关键词：分类模型；召回率；响应时延')
    doc.add_heading('1 实验设计', 1)
    doc.add_paragraph('两种模型使用相同的输入、分类阈值和计时方式。以下为演示用的人工实验记录。')
    doc.add_heading('2 结果与讨论', 1)
    doc.add_paragraph('改进模型的准确率为 94%。改进模型的召回率为 92%。改进模型的平均响应时延为 0.035 秒。')
    doc.add_paragraph('表2-1 两种模型在测试集上的结果', style='Caption').alignment = WD_ALIGN_PARAGRAPH.CENTER
    table = doc.add_table(rows=3, cols=4)
    table.style = 'Light Shading Accent 1'
    for row, values in zip(table.rows, [('模型', '准确率（%）', '召回率（%）', '平均响应时延（ms）'),
                                         ('基线模型', '90', '90', '40'), ('改进模型', '94', '94', '35')]):
        for cell, value in zip(row.cells, values):
            cell.text = value
    doc.add_heading('3 结论', 1)
    doc.add_paragraph('表中记录同时用于核对分类质量和推理耗时。')
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)


def build_conditioned(path):
    doc = _document()
    doc.add_heading('两个测试集上的分类性能核对', 0)
    doc.add_heading('摘要', 1)
    doc.add_paragraph('在测试集甲上，模型甲的准确率为 84%。模型甲在测试集乙上的准确率为 84%。'
                      '模型甲的召回率为 92%。在测试集甲上，模型甲的准确率相对提升了 5%。'
                      '在测试集甲上，模型甲的准确率提高了 5 个百分点。')
    doc.add_paragraph('关键词：分类性能；实验条件；百分比变化')
    doc.add_heading('1 实验设计', 1)
    doc.add_paragraph('使用人工构造的两个测试集，同一模型在各自数据集上评估。准确率的提升以同一数据集的对照方法为基准。')
    doc.add_heading('2 结果与讨论', 1)
    doc.add_paragraph('测试集甲的对照准确率为 80%。各项指标与两种提升口径见表2-1。')
    doc.add_paragraph('表2-1 模型甲的分数据集结果', style='Caption').alignment = WD_ALIGN_PARAGRAPH.CENTER
    table = doc.add_table(rows=3, cols=6)
    table.style = 'Light Shading Accent 1'
    for row, values in zip(table.rows, [('数据集', '模型', '准确率（%）', '召回率（%）', '准确率相对提升（%）', '准确率提升（百分点）'),
                                        ('测试集甲', '模型甲', '84','92','5','4'), ('测试集乙','模型甲','80','88','0','0')]):
        for cell, value in zip(row.cells, values):
            cell.text = value
    doc.add_heading('3 结论', 1)
    doc.add_paragraph('报告模型性能时，应写明测试集，并区分相对变化率与百分比之差。')
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)


def build_baseline(path):
    doc = _document()
    doc.add_heading('分类模型的准确率与推理耗时', 0)
    doc.add_heading('摘要', 1)
    doc.add_paragraph('在测试集甲上，与基线模型相比，改进模型的准确率相对提高了5%。'
                      '在测试集甲上，改进模型的准确率比基线模型提高了5个百分点。'
                      '在测试集乙上，改进模型相比基线模型的推理时间相对降低了20%。'
                      '改进模型的准确率比基线模型相对提高了5%。')
    doc.add_paragraph('关键词：分类模型；基线比较；推理时间')
    doc.add_heading('1 实验设计', 1)
    doc.add_paragraph('以下数据为人工构造的核对用例。对每个测试集，分别记录两种模型的准确率与单次推理耗时。')
    doc.add_heading('2 结果与讨论', 1)
    doc.add_paragraph('表2-1 两个测试集上的原始测量结果', style='Caption').alignment = WD_ALIGN_PARAGRAPH.CENTER
    rows = [('测试集','模型','准确率（%）','推理时间（ms）'), ('测试集甲','基线模型','80','90'),
            ('测试集甲','改进模型','84','75'), ('测试集乙','基线模型','72','100'),
            ('测试集乙','改进模型','78','80')]
    table = doc.add_table(rows=len(rows), cols=4)
    table.style = 'Light Shading Accent 1'
    for row, values in zip(table.rows, rows):
        for cell, value in zip(row.cells, values):
            cell.text = value
    doc.add_heading('3 结论', 1)
    doc.add_paragraph('比较模型性能时，应同时指出基线、测试集及变化口径。')
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)


if __name__ == '__main__':
    build(Path(__file__).resolve().parents[2] / 'outputs' / 'numeric-matrix' / '双模型性能指标核对.docx')

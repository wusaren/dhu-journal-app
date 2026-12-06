"""Create the synthetic operations case used for structure-reference UI acceptance."""

from pathlib import Path

from docx import Document


if __name__ == '__main__':
    title = '面向运维异常发现的时间序列预测研究'
    doc = Document()
    doc.core_properties.title = title
    doc.add_paragraph('硕士学位论文')
    doc.add_paragraph(title, style='Title')
    doc.add_paragraph('关键词：时间序列预测；运维指标；异常发现')
    doc.add_paragraph('结构合理性检测人工验收用例；以下为章节示意，并非真实学位论文。')
    sections = [
        ('绪论', '本用例关注服务器运维指标中的异常波动，研究问题是如何区分正常负载变化与持续异常。'),
        ('方法设计', '方法以历史时间窗口为输入，预测下一时刻的指标值，再以预测残差判断异常。'),
        ('实验评价', '本章说明如何设置预测基线与异常评估指标，分别比较预测误差和误报率。'),
        ('总结', '本章概括预测与异常发现的衔接，并讨论当指标分布变化时方法的局限。'),
    ]
    for i, (heading, body) in enumerate(sections, 1):
        doc.add_heading(f'第{i}章 {heading}', level=1)
        doc.add_paragraph(body)
    path = Path(__file__).resolve().parents[1] / 'outputs/structure-acceptance' / (title + '（人工用例）.docx')
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)
    print(path)

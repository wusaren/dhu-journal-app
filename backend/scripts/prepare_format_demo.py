"""Create two artificial papers for isolated format-detector acceptance."""

import argparse
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor


def paragraph(doc, text, size=12, font="宋体", bold=False, center=False):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(6)
    p.paragraph_format.line_spacing = 1.25
    p.paragraph_format.first_line_indent = Pt(24) if not center else Pt(0)
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER if center else WD_ALIGN_PARAGRAPH.LEFT
    r = p.add_run(text)
    r.font.name = "Times New Roman"
    r._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), font)
    r.font.size, r.bold, r.italic = Pt(size), bold, False
    return p


def create(path, variant):
    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.top_margin = section.bottom_margin = Cm(2.2)
    section.left_margin = section.right_margin = Cm(2.5)
    normal = doc.styles["Normal"]
    normal.font.name, normal.font.size = "Times New Roman", Pt(12)
    normal.element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), "宋体")
    for name in ("Title", "Heading 1", "Heading 2"):
        doc.styles[name].font.color.rgb = RGBColor(0, 0, 0)
    for border in list(doc.styles.element.iter(qn("w:pBdr"))):
        border.getparent().remove(border)
    title = "校园图书预约服务的流程优化研究" if variant == 1 else "校园教室预约平台的交互设计研究"
    p = paragraph(doc, title, size=18 if variant == 1 else 16,
                  font="宋体" if variant == 1 else "黑体", bold=variant != 1, center=variant != 1)
    p.style = doc.styles["Title"]
    if variant == 2:
        p.paragraph_format.space_before = p.paragraph_format.space_after = Cm(.7)
        p.paragraph_format.line_spacing = 1
    paragraph(doc, "示例作者甲" if variant == 1 else "示例作者乙", center=True)
    paragraph(doc, "演示学院 信息管理专业", size=10.5, center=True)
    paragraph(doc, "摘要" if variant == 1 else "摘 要", size=14 if variant == 1 else 16,
              font="黑体", bold=True, center=True)
    doc.add_paragraph()
    abstract = (
        "本文以校园公共服务中的预约办理过程为研究对象，围绕信息展示、请求提交和结果反馈三个环节展开分析。"
        "研究采用人工构造的业务情境，不采集真实师生信息，不包含实际实验结论。首先整理预约流程中的角色与输入条件，"
        "然后将可用资源、时间冲突和办理状态分开表达，最后形成便于用户确认的操作步骤。系统原型使用统一的状态提示，"
        "在资料缺失时请求补充，在任务完成后保留可查询的结果。本文关注界面信息组织与流程可理解性，"
        "通过示例任务说明减少重复输入和避免错误提交的设计方法。对比分析仅用于解释方案，不用于证明某种方法优于其他方法。"
        "后续工作将通过真实用户测试检验可用性，并补充异常恢复与无障碍访问设计。"
        "本示例同时保留少量排版偏差，以验证论文格式检查、批注文档生成和批量报告导出功能。"
    )
    paragraph(doc, abstract, size=11 if variant == 1 else 12)
    paragraph(doc, "关键词：预约服务，流程优化，交互设计" if variant == 1 else "关键词：资源预约；状态反馈；可用性", size=12)
    paragraph(doc, "Abstract", size=16, font="黑体", bold=True, center=True)
    doc.add_paragraph()
    paragraph(doc,
              "This demonstration paper examines a fictional campus reservation service. "
              "The proposed design separates resource availability, request submission and status feedback. "
              "Missing information is collected before an operation starts, and completed results remain available for review. "
              "All names, scenarios and observations are artificial. No real participant data or experimental claims are included. "
              "The paper is used only to demonstrate document format checking and report generation.", size=12)
    paragraph(doc, "Keywords: reservation service; workflow design; user interface", size=12)
    doc.add_page_break()
    paragraph(doc, "1 绪论", size=14, font="黑体", bold=True)
    paragraph(doc, "校园预约服务需要在规则约束与操作便利性之间取得平衡。用户需要清楚了解可申请的资源、申请条件以及当前处理进度。本文以虚构情境讨论信息展示方式，不涉及真实学校的管理制度。")
    paragraph(doc, "2 方案设计", size=14, font="黑体", bold=True)
    paragraph(doc, "2.1 任务与状态", size=12, font="黑体", bold=True)
    paragraph(doc, "系统将预约状态划分为待提交、待确认和已完成。用户提交前可以核对日期与资源名称，遇到信息缺失时保留已填内容。所有流程均为人工设计的演示情境。", size=10.5 if variant == 2 else 12)
    paragraph(doc, "表1 演示任务状态与反馈", size=10.5, center=True)
    table = doc.add_table(rows=1, cols=3)
    table.style = "Table Grid"
    for cell, text in zip(table.rows[0].cells, ("状态", "条件", "反馈")):
        cell.text = text
    for row in (("待提交", "缺少日期", "请求补充日期"), ("待确认", "信息完整", "展示确认摘要"), ("已完成", "提交成功", "提供结果记录")):
        for cell, text in zip(table.add_row().cells, row):
            cell.text = text
    paragraph(doc, "3 讨论与结论", size=14, font="黑体", bold=True)
    paragraph(doc, "清晰的状态反馈有助于用户理解系统当前正在处理什么。演示方案仍需在真实使用环境中进行验证，不应将此处文字当作研究证据。后续可进一步完善状态恢复与多端一致性。")
    paragraph(doc, "参考文献", size=14, font="黑体", bold=True, center=True)
    paragraph(doc, "[1] 示例文献甲. 校园服务信息组织方法[Z]. 人工演示资料, 2026.", size=10.5)
    paragraph(doc, "[2] 示例文献乙. 预约界面状态反馈设计[Z]. 人工演示资料, 2026.", size=10.5)
    footer = section.footer.paragraphs[0]
    footer.text = "人工示例论文，仅用于系统演示，不作为真实研究成果。"
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for r in footer.runs:
        r.font.size = Pt(9)
    doc.core_properties.author = "论文检测系统演示"
    doc.core_properties.title = title
    doc.save(path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for index, name in enumerate(("示例论文A_图书预约.docx", "示例论文B_教室预约.docx"), 1):
        create(args.output_dir / name, index)
    print("Created two artificial demonstration papers.")

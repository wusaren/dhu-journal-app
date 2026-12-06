"""Build three single-page, artificial Word fixtures; no student papers or model calls."""
import argparse
from io import BytesIO
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches
from PIL import Image, ImageDraw


def build_case(path, layout):
    image = Image.new('RGB', (700, 190), 'white')
    draw = ImageDraw.Draw(image)
    draw.line([(45, 18), (45, 159), (666, 159)], fill='#364a53', width=3)
    for i, height in enumerate((55, 83, 71, 104, 123)):
        left = 86 + i * 114
        draw.rectangle((left, 159-height, left+62, 158), fill='#377a76')
    stream = BytesIO()
    image.save(stream, 'PNG')
    doc = Document()
    doc.add_heading('采样记录的汇总与展示', 0)
    doc.add_heading('摘要', 1)
    doc.add_paragraph('本文以五组人工采样记录演示统计结果的组织与呈现。')
    doc.add_heading('第一章 采样结果', 1)
    doc.add_paragraph('各组样本数量见图1-1。')
    def caption():
        p = doc.add_paragraph('图1-1 各组样本数量', style='Caption')
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    def picture():
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        stream.seek(0)
        p.add_run().add_picture(stream, width=Inches(4.2))
    if layout == 'above':
        caption()
    picture()
    if layout == 'ambiguous':
        picture()
    if layout != 'above':
        caption()
    doc.add_paragraph('五组样本采用同一采样口径，本文仅讨论样本数量的分布。')
    doc.save(path)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    for layout, name in [('below', '01-图题在下'), ('above', '02-图题在上'), ('ambiguous', '03-图组待核对')]:
        build_case(args.output / (name + '.docx'), layout)

"""Build a marked demonstration copy; leave other Word package parts untouched."""
import argparse
from pathlib import Path
from zipfile import ZipFile

from docx import Document
from docx.oxml.ns import qn
from lxml import etree


EDITS = (
    ("Heading 1", "面向未见指标项的NLU模型设计与优化", "全文总结与展望"),
    ("Heading 3", "4.4.3评估指标", "4.4.2评估指标"),
)


def build(source, target):
    if source.resolve() == target.resolve() or target.exists():
        raise ValueError("Provide a new output file, not the original manuscript.")
    document = Document(source)
    for style, before, after in EDITS:
        paragraphs = [p for p in document.paragraphs if p.style.name == style and p.text.strip() == before]
        if len(paragraphs) != 1:
            raise ValueError(f"Expected exactly one {style}: {before}; found {len(paragraphs)}")
        nodes = list(paragraphs[0]._p.iter(qn("w:t")))
        nodes[0].text = after
        for node in nodes[1:]:
            node.text = ""
    xml = etree.tostring(document.element, encoding="UTF-8", xml_declaration=True, standalone=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(source) as src, ZipFile(target, "x") as dst:
        for entry in src.infolist():
            dst.writestr(entry, xml if entry.filename == "word/document.xml" else src.read(entry))
    before, after = Document(source), Document(target)
    delta = [(a.text.strip(), b.text.strip()) for a, b in zip(before.paragraphs, after.paragraphs) if a.text != b.text]
    assert len(before.paragraphs) == len(after.paragraphs) and delta == [(a, b) for _, a, b in EDITS]
    print(target, delta)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    build(args.source, args.target)

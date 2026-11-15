"""Local OOXML extraction retaining smart-tag text and document section context."""

from pathlib import Path
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile


NS = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
W = '{' + NS['w'] + '}'


def visible_text(element):
    parts = []
    def visit(node):
        if node.tag in {W + 'del', W + 'instrText'}:
            return
        if node.tag == W + 't':
            parts.append(node.text or '')
        elif node.tag == W + 'tab':
            parts.append(' ')
        elif node.tag in {W + 'br', W + 'cr'}:
            parts.append('\n')
        else:
            for child in node:
                visit(child)
    visit(element)
    return ''.join(parts).strip()


def read_blocks(path, mode):
    if mode not in {'requirements', 'template'}:
        raise ValueError('Unsupported extraction mode.')
    with ZipFile(Path(path)) as archive:
        root = ET.fromstring(archive.read('word/document.xml'))
        styles = ET.fromstring(archive.read('word/styles.xml'))
    levels = {}
    for style in styles.findall('w:style', NS):
        name = style.find('w:name', NS)
        if name is not None:
            match = re.fullmatch(r'heading ([1-9])', name.get(W + 'val', '').lower())
            if match:
                levels[style.get(W + 'styleId')] = int(match.group(1))
    heading, subheading, detail = '', '', ''
    blocks, paragraphs = [], []
    front = '封面与前置页'

    def flush():
        if paragraphs:
            text = '\n'.join(paragraphs)
            section = ' / '.join(item for item in (heading or front, subheading, detail) if item)
            block = {'section': section, 'text': text,
                     'content_kind': 'requirement' if mode == 'requirements' else 'template_instructions_and_examples'}
            if text not in {heading, subheading, detail, front} and (not blocks or block != blocks[-1]):
                blocks.append(block)
            paragraphs.clear()

    for child in root.find('w:body', NS):
        if child.tag == W + 'p':
            text = visible_text(child)
            if not text:
                continue
            style = child.find('w:pPr/w:pStyle', NS)
            style_id = style.get(W + 'val', '') if style is not None else ''
            level = levels.get(style_id)
            # A TOC is a navigation aid, not a second copy of the rules.
            if style_id.lower().startswith('toc'):
                continue
            if mode == 'requirements':
                if re.match(r'^第[一二三四五六七八九十]+条', text):
                    flush(); heading, subheading, detail = text, '', ''
                elif re.match(r'^（[一二三四五六七八九十]+）', text):
                    flush()
                    subheading = text if len(text) <= 60 else re.match(r'^（[一二三四五六七八九十]+）', text).group()
                    detail = ''
            elif level:
                flush()
                if level == 1:
                    heading, subheading, detail = text, '', ''
                elif level == 2:
                    subheading, detail = text, ''
                else:
                    detail = text
            else:
                compact = re.sub(r'\s+', '', text)
                back_heading = compact in {'参考文献', '作者简历及在学期间所获得的学术成果', '致谢', '翻译作品或艺术实践成果介绍'} or bool(re.match(r'^附录[A-Z][ _X]*$', compact))
                if back_heading:
                    flush(); heading, subheading, detail = text, '', ''
                elif not heading and compact in {'中文论文题目', '摘要', 'ABSTRACT', '目录', '图录', '表录', '符号说明'}:
                    flush(); front = compact
            if sum(map(len, paragraphs)) + len(text) > 1100:
                flush()
            paragraphs.append(text)
        elif child.tag == W + 'tbl':
            rows = [' | '.join(visible_text(cell) for cell in row.findall('w:tc', NS))
                    for row in child.findall('w:tr', NS)]
            text = '\n'.join(row for row in rows if row.replace(' | ', '').strip())
            if text:
                if sum(map(len, paragraphs)) + len(text) > 1100:
                    flush()
                paragraphs.append('表格内容（模板表格可能为填写示例）：\n' + text)
    flush()
    # Repeated empty example paragraphs may yield identical source locators.
    unique = {(block['section'], block['text']): block for block in blocks}
    return list(unique.values())

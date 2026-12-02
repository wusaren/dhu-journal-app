"""Preserve original package parts when adding review-only comments."""

from copy import deepcopy
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile, ZIP_DEFLATED

from lxml import etree

W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
C = 'http://schemas.openxmlformats.org/package/2006/content-types'
M = 'http://schemas.openxmlformats.org/officeDocument/2006/math'


def preserve_original_parts(original, annotated):
    """Keep unsupported Office extensions, headers and compatibility settings intact."""
    if Path(original).resolve() == Path(annotated).resolve():
        raise ValueError('Review comments require a separate output copy.')
    with ZipFile(original) as source, ZipFile(annotated) as result:
        payload = {item.filename: source.read(item.filename) for item in source.infolist()}
        document = etree.fromstring(result.read('word/document.xml'))
        comment_tree = etree.fromstring(result.read('word/comments.xml')) if 'word/comments.xml' in result.namelist() else None
        old_comments = etree.fromstring(source.read('word/comments.xml')) if 'word/comments.xml' in source.namelist() else []
        counts = {'comment_count': len(comment_tree) if comment_tree is not None else 0,
                  'added_comment_count': max(0, (len(comment_tree) if comment_tree is not None else 0) - len(old_comments))}
        original_document = etree.fromstring(source.read('word/document.xml'))
        original_paragraphs = original_document.findall('.//{%s}p' % W)
        paragraphs = document.findall('.//{%s}p' % W)
        if len(original_paragraphs) != len(paragraphs):
            raise ValueError('Review comments must not add or remove body paragraphs.')
        for paragraph_index, (before, after) in enumerate(zip(original_paragraphs, paragraphs)):
            content = [node for node in before if node.tag != '{%s}pPr' % W]
            if len(content) != 1 or content[0].tag != '{%s}oMathPara' % M:
                continue
            math = after.find('{%s}oMathPara' % M)
            if math is None:
                raise ValueError('A formula paragraph disappeared during annotation.')
            for run in list(after.findall('{%s}r' % W)):
                if not any(node.tag != '{%s}rPr' % W for node in run):
                    after.remove(run)
            markers = [node for node in after.iter() if node.tag in {'{%s}commentRangeStart' % W, '{%s}commentRangeEnd' % W}]
            if not markers:
                continue
            # Some Word versions reflow display math even for legal range markers.
            # Use a clearly labelled note on a nearby explanatory paragraph instead.
            candidates = list(range(paragraph_index + 1, len(paragraphs))) + list(range(paragraph_index - 1, -1, -1))
            destination = next((paragraphs[i] for i in candidates
                if paragraphs[i].getparent() is after.getparent()
                and original_paragraphs[i].find('{%s}oMathPara' % M) is None
                and original_paragraphs[i].find('.//{%s}t' % W) is not None
                and original_paragraphs[i].find('{%s}r' % W) is not None), None)
            if destination is None:
                raise ValueError('No safe explanatory paragraph is available for a formula review note.')
            runs = [node for node in destination.findall('{%s}r' % W) if node.find('{%s}commentReference' % W) is None]
            for marker in markers:
                marker.getparent().remove(marker)
                start = marker.tag.endswith('commentRangeStart')
                position = list(destination).index(runs[0] if start else runs[-1]) + (not start)
                destination.insert(position, marker)
                if start and comment_tree is not None:
                    comment_id = marker.get('{%s}id' % W)
                    comment = next((c for c in comment_tree if c.get('{%s}id' % W) == comment_id), None)
                    if comment is not None and not ''.join(comment.itertext()).startswith('公式批注说明'):
                        prefix = etree.Element('{%s}p' % W)
                        text = etree.SubElement(etree.SubElement(prefix, '{%s}r' % W), '{%s}t' % W)
                        text.text = '公式批注说明：为保持公式排版，本批注挂在相邻说明段。目标公式：' + ''.join(content[0].itertext())[:180]
                        comment.insert(0, prefix)
            for reference in list(after.findall('{%s}r' % W)):
                if reference.find('{%s}commentReference' % W) is not None:
                    after.remove(reference)
                    destination.append(reference)
        # A comment reference is metadata, not a new full-height body glyph.
        for run in document.findall('.//{%s}commentReference/..' % W):
            props = run.find('{%s}rPr' % W)
            if props is None:
                props = etree.Element('{%s}rPr' % W)
                run.insert(0, props)
            for name in ('sz', 'szCs'):
                node = props.find('{%s}%s' % (W, name))
                if node is None:
                    node = etree.SubElement(props, '{%s}%s' % (W, name))
                node.set('{%s}val' % W, '2')
        payload['word/document.xml'] = etree.tostring(document, xml_declaration=True, encoding='UTF-8', standalone=True)
        rels = etree.fromstring(source.read('word/_rels/document.xml.rels'))
        output_rels = etree.fromstring(result.read('word/_rels/document.xml.rels'))
        comment_rels = [r for r in output_rels if r.get('Type', '').endswith('/comments')]
        if not comment_rels:
            from shutil import copyfile
            copyfile(original, annotated)
            return counts
        existing = {r.get('Id'): r for r in rels}
        for rel in comment_rels:
            previous = existing.get(rel.get('Id'))
            if previous is not None:
                if previous.get('Type') != rel.get('Type'):
                    raise ValueError('Comment relationship conflicts with an original relationship.')
                rels.remove(previous)
            rels.append(deepcopy(rel))
        payload['word/_rels/document.xml.rels'] = etree.tostring(rels, xml_declaration=True, encoding='UTF-8', standalone=True)
        payload['word/comments.xml'] = etree.tostring(comment_tree, xml_declaration=True, encoding='UTF-8', standalone=True)
        types = etree.fromstring(source.read('[Content_Types].xml'))
        if not any(n.get('PartName') == '/word/comments.xml' for n in types):
            etree.SubElement(types, '{%s}Override' % C, PartName='/word/comments.xml',
                             ContentType='application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml')
        payload['[Content_Types].xml'] = etree.tostring(types, xml_declaration=True, encoding='UTF-8', standalone=True)
        # Append new comment styles without rewriting existing style definitions.
        styles = etree.fromstring(source.read('word/styles.xml'))
        ids = {n.get('{%s}styleId' % W) for n in styles}
        for style in etree.fromstring(result.read('word/styles.xml')):
            if style.get('{%s}styleId' % W) not in ids:
                styles.append(deepcopy(style))
        payload['word/styles.xml'] = etree.tostring(styles, xml_declaration=True, encoding='UTF-8', standalone=True)
    destination = Path(annotated)
    temporary = destination.with_name(destination.name + '.' + uuid4().hex + '.tmp')
    try:
        with ZipFile(temporary, 'w', ZIP_DEFLATED) as archive:
            for name, value in payload.items():
                archive.writestr(name, value)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return counts

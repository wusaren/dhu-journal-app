"""Run the existing format detector locally without model or database access."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import stat
import sys
from unittest.mock import patch
from zipfile import ZipFile

from lxml import etree

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
NS = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}


def sha256(path):
    with path.open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def comments(path):
    with ZipFile(path) as archive:
        if 'word/comments.xml' not in archive.namelist():
            return 0
        tree = etree.fromstring(archive.read('word/comments.xml'))
        return len(tree.findall('w:comment', NS))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    source, root = args.source.resolve(), args.output.resolve()
    if not source.is_file() or source.suffix.lower() != '.docx':
        raise ValueError('Expected an existing original .docx file.')
    if not root.is_relative_to((BACKEND / 'temp').resolve()) or (root / 'detection.json').exists():
        raise ValueError('Use a new isolated output directory under backend/temp.')
    root.mkdir(parents=True, exist_ok=True)
    before = sha256(source)
    original_comments = comments(source)
    copy = root / 'original.docx'
    shutil.copy2(source, copy)
    # Preserve the source's read-only attribute; only our isolated working copy is writable.
    copy.chmod(stat.S_IREAD | stat.S_IWRITE)
    reports, annotations = root / 'reports', root / 'annotations'
    reports.mkdir(exist_ok=True)
    annotations.mkdir(exist_ok=True)
    os.chdir(BACKEND)
    # This example is local-only, including accidental network requests by optional modules.
    with patch.object(socket.socket, 'connect', side_effect=RuntimeError('Network disabled for local annotation example.')):
        from services.paper_format_service import ChinesePaperFormatService
        result = ChinesePaperFormatService().check_all(str(copy), reports_dir=str(reports),
            annotate_dir=str(annotations), enable_figure_api=False, enable_classification_api=False)
    if result.get('success') is not True:
        raise RuntimeError('Local format detection failed: ' + str(result.get('message')))
    if not result.get('data', {}).get('annotated_saved'):
        raise RuntimeError('The detector did not produce a saved annotated document; inspect the local log.')
    (root / 'detection.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    annotated = annotations / result['data']['annotated_filename']
    with ZipFile(annotated) as archive:
        tree = etree.fromstring(archive.read('word/comments.xml'))
        body = etree.fromstring(archive.read('word/document.xml'))
        ids = {c.get('{%s}id' % NS['w']) for c in tree.findall('w:comment', NS)}
        for tag in ('commentRangeStart', 'commentRangeEnd', 'commentReference'):
            anchors = {c.get('{%s}id' % NS['w']) for c in body.findall('.//w:' + tag, NS)}
            if ids != anchors:
                raise ValueError('The generated comment anchors did not match comments.xml.')
    after = sha256(source)
    if after != before:
        raise ValueError('The source changed during detection; inspect before delivering.')
    evidence = {'mode': 'local_existing_format_detector_no_model_no_database',
                'source_name': source.name, 'source_sha256': before, 'source_unchanged': after == before,
                'summary': result['data']['summary'], 'original_comments': original_comments,
                'generated_document_comments': len(ids), 'comment_anchors_valid': True,
                'annotated_filename': annotated.name, 'report_filename': result['data']['report_filename']}
    (root / 'evidence.json').write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(evidence, ensure_ascii=False))


if __name__ == '__main__':
    main()

"""Evaluate writing recommendations on the reviewed catalog, offline and read-only."""

import argparse
from contextlib import ExitStack, closing, contextmanager
import json
from pathlib import Path
import re
import sqlite3
import sys
from tempfile import TemporaryDirectory
from unicodedata import normalize

from flask import Flask
import pdfplumber

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from services.knowledge_papers import DEFAULT_ROOT
from services.paper_reference_index import PaperReferenceIndex
from services.paper_reference_parser import PDF_CHUNK_SIZE
from services.writing_requirements import empty_fields, validate_fields
from services.writing_resource_matches import match_writing_resources
from agent.writing_research import outcome_type


LOCATION = re.compile(r' · 第(\d+)页第(\d+)行(?: · 字符(\d+))?(?: 至 第(\d+)页第(\d+)行(?: · 字符(\d+))?)?$')


def compact(value):
    return re.sub(r'\s+', '', normalize('NFKC', value)).casefold()


def recommendation(fields):
    result = match_writing_resources(1, fields, {'papers': 1, 'standards': 1}, 20)
    if result['model_used'] or result['embedding_used']:
        raise RuntimeError('Expected strictly local retrieval.')
    return result['groups']['papers']['items']


def audit_citation(index, excerpt, stack, pdfs, lines_by_page):
    from services.paper_reference_parser import reference_pdf_text
    key = excerpt['citation_id']
    resolved = index.excerpt(1, key)
    if any(resolved[field] != excerpt[field] for field in ('sha256', 'resource_id', 'section', 'excerpt')):
        raise ValueError('Citation no longer resolves to the indexed source: ' + key)
    resource = excerpt['resource_id']
    if resource not in pdfs:
        row, path = index.pdf_asset(resource)
        doc = stack.enter_context(pdfplumber.open(path, password=''))
        if doc.doc.is_extractable is not True:
            raise ValueError('PDF no longer permits extraction: ' + resource)
        pdfs[resource] = (row['sha256'], doc, row['paper'].get('publication_type') == 'conference')
    digest, doc, conference_pdf = pdfs[resource]
    if digest != excerpt['sha256']:
        raise ValueError('Citation binds to a different PDF version: ' + key)
    if excerpt['section'].startswith('章节标题索引 · '):
        return {'id': key, 'kind': 'outline', 'pages': None}
    marks = LOCATION.search(excerpt['section'])
    if not marks:
        raise ValueError('No page and line location for citation: ' + key)
    start, first, first_offset, end, last, last_offset = marks.groups()
    first_page, last_page = int(start), int(end or start)
    expected = []
    for n in range(first_page, last_page + 1):
        cache_key = (resource, n)
        if cache_key not in lines_by_page:
            page = doc.pages[n - 1]
            lines_by_page[cache_key] = reference_pdf_text(page, conference_pdf=conference_pdf).splitlines()
            page.flush_cache()
        lines = lines_by_page[cache_key]
        left = int(first) - 1 if n == first_page else 0
        right = int(last or first) if n == last_page else len(lines)
        for i, raw in enumerate(lines[left:right], left):
            text = raw.strip()
            offset = first_offset if n == first_page and i == left else last_offset if n == last_page and i == right - 1 else None
            offset = int(offset or 1) - 1
            if text:
                expected.append(text[offset:offset + PDF_CHUNK_SIZE])
    if '\n'.join(expected) != excerpt['excerpt']:
        raise ValueError('PDF page/line text does not match citation: ' + key)
    return {'id': key, 'kind': 'verbatim', 'pages': [first_page, last_page]}


def install_trial_labels(index, labels):
    """The CLI calls this only after opening its disposable snapshot."""
    reviewed = []
    with ExitStack() as stack:
        pdfs, pages = {}, {}
        for label in labels:
            key = label['resource_id']
            detail = index.get(1, key)
            if detail['sha256'] != label['sha256'] or outcome_type(label['outcome_type']) == 'unspecified':
                raise ValueError('Trial label does not match the indexed PDF version: ' + key)
            evidence = []
            for citation in label['evidence_ids']:
                excerpt = index.excerpt(1, citation)
                if excerpt['resource_id'] != key or excerpt['sha256'] != detail['sha256']:
                    raise ValueError('Trial evidence must come from the same indexed PDF: ' + key)
                audit = audit_citation(index, excerpt, stack, pdfs, pages)
                if audit['kind'] != 'verbatim':
                    raise ValueError('Trial evidence must point to verbatim PDF pages: ' + key)
                evidence.append(audit)
            ids = label['evidence_ids']
            if not 1 <= len(ids) <= 4 or len(set(ids)) != len(ids):
                raise ValueError('Trial label requires one to four distinct excerpts: ' + key)
            reviewed.append({**label, 'evidence': evidence})
    with index.connect() as db:
        for label in reviewed:
            key = label['resource_id']
            profile = json.loads(db.execute('SELECT profile_json FROM reference_documents WHERE id=?', (key,)).fetchone()[0])
            profile.update(outcome_type=label['outcome_type'], evidence_ids=label['evidence_ids'])
            db.execute('UPDATE reference_documents SET profile_json=?,revision=revision+1 WHERE id=?',
                       (json.dumps(profile, ensure_ascii=False), key))
            db.execute('DELETE FROM reference_vectors WHERE document_id=?', (key,))
    return reviewed


def evaluate(cases, labels=None):
    index = PaperReferenceIndex()
    reviewed = install_trial_labels(index, labels) if labels else []
    curated = index.curated_papers()
    states = index.states(curated)
    expected_ids = {case['expected'] for case in cases if case.get('expected')}
    if expected_ids - states.keys():
        raise ValueError('The snapshot is missing an expected version of a reference paper.')
    report = {'scope': 'curated_papers_only', 'model_calls': 0, 'curated_papers': len(curated),
              'labeled_papers': sum(row['paper_profile']['outcome_type'] != 'unspecified' for row in states.values()),
              'trial_labels_in_snapshot': reviewed, 'cases': []}
    audits = {}
    with ExitStack() as stack:
        pdfs, page_cache = {}, {}
        for case in cases:
            fields = validate_fields({**empty_fields(), **{key: case[key] for key in
                ('title', 'direction', 'outcome_type', 'requirements') if key in case}})
            matches = recommendation(fields)
            expected = case.get('expected')
            rank = next((i for i, item in enumerate(matches, 1) if item['resource']['id'] == expected), None)
            top, anchored = [], False
            for item in matches[:3]:
                resource_id = item['resource']['id']
                row = {'resource_id': resource_id, 'outcome_match': item.get('outcome_match'),
                       'basis': item['match_basis'], 'citations': []}
                for excerpt in item['excerpts']:
                    key = excerpt['citation_id']
                    if key not in audits:
                        audits[key] = audit_citation(index, excerpt, stack, pdfs, page_cache)
                    audit = audits[key]
                    row['citations'].append(audit)
                    if resource_id == expected and audit['kind'] == 'verbatim':
                        anchored |= any(compact(word) in compact(excerpt['excerpt']) for word in case['anchors'])
                top.append(row)
            report['cases'].append({'id': case['id'], 'mode': case['mode'], 'pair': case.get('pair'), 'fields': fields,
                'expected': expected, 'expected_rank': rank, 'expected_top3_with_topic_cue': anchored,
                'total_matches': len(matches), 'top3': top})
    fixed = {**empty_fields(), 'title': '室内移动机器人自动寻找并抓取物体', 'direction': '定位目标后完成实机验证'}
    report['outcome_contrast'] = {outcome: [{'resource_id': item['resource']['id'], 'outcome_match': item.get('outcome_match')}
        for item in recommendation({**fixed, 'outcome_type': outcome})[:3]] for outcome in ('application', 'algorithm', 'hybrid')}
    report['trial_outcome_checks'] = {}
    cases_by_paper = {row['expected']: row['fields'] for row in report['cases'] if row['expected']}
    for label in reviewed:
        key = label['resource_id']
        checks = {}
        for outcome in ('application', 'algorithm', 'hybrid'):
            matches = recommendation({**cases_by_paper[key], 'outcome_type': outcome})
            checks[outcome] = next(({'rank': n, 'outcome_match': item.get('outcome_match')}
                for n, item in enumerate(matches, 1) if item['resource']['id'] == key), None)
        report['trial_outcome_checks'][key] = checks
    report['unique_citations'] = {kind: sum(row['kind'] == kind for row in audits.values()) for kind in ('verbatim', 'outline')}
    report['summary_by_mode'] = {}
    for mode in dict.fromkeys(row['mode'] for row in report['cases']):
        rows = [row for row in report['cases'] if row['mode'] == mode]
        positive = [row for row in rows if row['expected']]
        controls = [row for row in rows if not row['expected']]
        report['summary_by_mode'][mode] = {'cases': len(rows), 'expected_top1': sum(r['expected_rank'] == 1 for r in positive),
            'expected_top3': sum(r['expected_rank'] in (1, 2, 3) for r in positive),
            'expected_not_retrieved': sum(r['expected_rank'] is None for r in positive),
            'expected_top3_with_topic_cue': sum(r['expected_top3_with_topic_cue'] for r in positive),
            'controls_with_recommendations': sum(bool(r['total_matches']) for r in controls)}
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, default=BACKEND / 'instance/paper_references.sqlite3')
    parser.add_argument('--paper-dir', type=Path, default=DEFAULT_ROOT)
    parser.add_argument('--cases', type=Path, default=Path(__file__).parent / 'data/writing_reference_acceptance.json')
    parser.add_argument('--trial-labels', type=Path, help='Apply evidence-backed labels to the evaluation snapshot only.')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    cases = json.loads(args.cases.read_text(encoding='utf-8'))
    labels = json.loads(args.trial_labels.read_text(encoding='utf-8')) if args.trial_labels else None
    with isolated_catalog(args.database, args.paper_dir, args.output.parent):
        report = evaluate(cases, labels)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    for row in report['cases']:
        print(row['id'], 'rank=', row['expected_rank'], 'hits=', row['total_matches'], 'topic_cue=', row['expected_top3_with_topic_cue'])
    print('Citation audit:', report['unique_citations'])
    print('Summary:', json.dumps(report['summary_by_mode'], ensure_ascii=False))
    print('Report:', args.output)


@contextmanager
def isolated_catalog(database, paper_dir, scratch_parent):
    scratch_parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=scratch_parent) as directory:
        root = Path(directory)
        snapshot = root / 'references.sqlite3'
        with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as src, closing(sqlite3.connect(snapshot)) as dst:
            src.backup(dst)
        app = Flask(__name__)
        app.config.update(PAPER_REFERENCE_DB=str(snapshot), KNOWLEDGE_PAPER_DIR=str(paper_dir),
            KNOWLEDGE_CATALOG_DB=str(root / 'catalog.sqlite3'), KNOWLEDGE_UPLOAD_FOLDER=str(root / 'uploads'),
            AGENT_KNOWLEDGE_DIR=str(root / 'school'), KNOWLEDGE_TERM_DIR=str(root / 'terms'))
        with app.app_context():
            yield snapshot


if __name__ == '__main__':
    main()

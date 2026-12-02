"""Compare local term-source selection policies against the current PDF archive."""

import argparse
from contextlib import ExitStack, nullcontext
import json
import os
from pathlib import Path
import sys
from time import monotonic
from unittest.mock import patch

from flask import current_app

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from scripts.evaluate_confirmed_writing_evidence import verified_pdf_term
from scripts.evaluate_local_paper_embeddings import block_network
from scripts.evaluate_writing_references import isolated_catalog
from services.knowledge_papers import DEFAULT_ROOT
from services.knowledge_terms import DEFAULT_ROOT as DEFAULT_TERMS
from services.local_paper_embeddings import DEFAULT_MODEL, INDEX_FILENAME
from services.paper_reference_index import PaperReferenceIndex
from services.writing_evidence import compact
from services.writing_evidence_review import preview_evidence_conditions, suggest_evidence_terms
from services.writing_requirements import empty_fields


def legacy_sources(combined, topic, _condition):
    scores = [(key, max(score, topic[key])) for key, score in combined.items()]
    return [key for key, score in sorted(scores, key=lambda row: (-row[1], row[0])) if score >= .40][:2]


def assess(cases, include_legacy, compare_action=False):
    modes = ['current']
    if include_legacy:
        modes.append('legacy_sources')
    if compare_action:
        modes.append('without_individual_action')
    report, audits = [], {}
    index = PaperReferenceIndex()
    scope = 'offline-term-source-acceptance'
    with ExitStack() as stack:
        pdfs, pages = {}, {}
        for case in cases:
            fields = {**empty_fields(), 'title': case['title']}
            condition = {'text': case['condition'], 'kind': case['kind'], 'mode': 'required', 'terms': []}
            token = preview_evidence_conditions(scope, {'fields': fields})['preview_token']
            expected = set(case['sources'])
            runs = {}
            for mode in modes:
                if mode == 'legacy_sources':
                    policy = patch('services.writing_term_suggestions.rank_vocabulary_sources', legacy_sources)
                elif mode == 'without_individual_action':
                    policy = patch('services.writing_term_suggestions.individual_label_query', return_value=None)
                else:
                    policy = nullcontext()
                start = monotonic()
                with policy:
                    result = suggest_evidence_terms(1, scope, {'fields': fields, 'preview_token': token, 'condition': condition})
                elapsed = round(monotonic() - start, 3)
                if result['external_model_used']:
                    raise RuntimeError('External model used during local source acceptance')
                suggestions = []
                for row in result['suggestions']:
                    page_range = verified_pdf_term(index, stack, pdfs, pages, audits, row['citation_id'], row['resource_id'],
                                                   row['sha256'], row['section'], row['term'])
                    suggestions.append({**row, 'pdf_pages': page_range})
                anchored = any(row['resource_id'] in expected and any(compact(mark) in compact(row['term']) for mark in case['anchors'])
                               for row in suggestions)
                off_topic = [row for row in suggestions if row['resource_id'] not in expected]
                issues = []
                if result['status'] == 'unavailable':
                    issues.append('local_lookup_unavailable')
                if expected and not anchored:
                    issues.append('no_expected_anchor_from_in_scope_pdf')
                if off_topic:
                    issues.append('off_topic_pdf_suggestion')
                runs[mode] = {'status': result['status'], 'matched_anchor': anchored, 'out_of_scope_count': len(off_topic),
                              'issues': issues, 'seconds': elapsed, 'suggestions': suggestions}
            report.append({**case, 'runs': runs})
            print(case['id'], {mode: {'terms': [row['term'] for row in runs[mode]['suggestions']], 'issues': runs[mode]['issues']}
                               for mode in modes}, flush=True)
    return {'archive_count': len(index.curated_papers()), 'network_allowed': False, 'external_model_calls': 0,
            'unique_pdf_citations_audited': len(audits), 'cases': report,
            'summary': {mode: {'total': len(report), 'passed': sum(not row['runs'][mode]['issues'] for row in report),
                                'out_of_scope_suggestions': sum(row['runs'][mode]['out_of_scope_count'] for row in report)}
                        for mode in modes}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cases', type=Path, default=Path(__file__).parent / 'data' / 'writing_term_source_acceptance.json')
    parser.add_argument('--database', type=Path, default=BACKEND / 'instance/paper_references.sqlite3')
    parser.add_argument('--paper-dir', type=Path, default=DEFAULT_ROOT)
    parser.add_argument('--index', type=Path, default=BACKEND / 'instance' / INDEX_FILENAME)
    parser.add_argument('--model-dir', type=Path, default=DEFAULT_MODEL)
    parser.add_argument('--term-dir', type=Path, default=DEFAULT_TERMS)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--compare-legacy', action='store_true')
    parser.add_argument('--compare-without-action', action='store_true', help='Keep the same sources but disable the individual-label ranking probe.')
    args = parser.parse_args()
    cases = json.loads(args.cases.read_text(encoding='utf-8'))
    if not cases or len({row['id'] for row in cases}) != len(cases):
        raise ValueError('Supply a nonempty case list with unique IDs')
    os.environ.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1', TOKENIZERS_PARALLELISM='false')
    sys.addaudithook(block_network)
    import torch
    torch.set_num_threads(4)
    torch.set_num_interop_threads(1)
    with isolated_catalog(args.database, args.paper_dir, args.output.parent):
        current_app.config.update(SECRET_KEY='offline-term-source-acceptance-only', LOCAL_PAPER_SEMANTIC_INDEX=args.index.resolve(),
            LOCAL_PAPER_EMBEDDING_MODEL=args.model_dir.resolve(), KNOWLEDGE_TERM_DIR=args.term_dir.resolve())
        report = assess(cases, args.compare_legacy, args.compare_without_action)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, indent=2, ensure_ascii=False)
    print(json.dumps(report['summary']), flush=True)
    print('Report:', args.output.resolve())
    return int(report['summary']['current']['passed'] != len(cases))


if __name__ == '__main__':
    raise SystemExit(main())

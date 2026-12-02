"""Audit actual PDF heading positions and outcome-guide behavior on a read-only snapshot."""

import argparse
from collections import Counter
from contextlib import ExitStack
import json
from pathlib import Path
import sys

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from flask import current_app
from scripts.evaluate_local_paper_embeddings import block_network
from scripts.evaluate_writing_references import audit_citation, isolated_catalog
from services.knowledge_papers import DEFAULT_ROOT
from services.paper_reference_index import PaperReferenceIndex
from services.paper_writing_guide import paper_writing_guide
from services.writing_evidence_review import preview_evidence_conditions, verify_evidence_conditions
from services.writing_requirements import empty_fields


def evaluate():
    index = PaperReferenceIndex()
    papers = index.curated_papers()
    states = index.states(papers)
    current_app.config.update(SECRET_KEY='offline-paper-guides', LOCAL_PAPER_SEMANTIC_ENABLED=False)
    guides, audited = {}, {}
    with ExitStack() as stack:
        pdfs, pages = {}, {}
        for paper in papers:
            key = paper['id']
            pdf = states.get(key, {}).get('reference_pdf')
            guide = paper_writing_guide(1, key, pdf['sha256'] if pdf else paper['sha256'], 'algorithm')
            guides[key] = guide
            if not pdf:
                if guide['status'] != 'catalog_only' or guide['sections'] or guide['outcome'] is not None:
                    raise ValueError('Catalog-only entry claimed evidence: ' + key)
                continue
            items = [(r['citation_id'], r) for r in guide['sections']]
            items.extend((r['citation_id'], None) for r in guide['outcome']['sources'])
            for citation, marker in items:
                if citation not in audited:
                    source = index.excerpt(1, citation)
                    audit = audit_citation(index, source, stack, pdfs, pages)
                    audited[citation] = source, audit
                source, audit = audited[citation]
                if source['resource_id'] != key or source['sha256'] != pdf['sha256'] or audit['kind'] != 'verbatim':
                    raise ValueError('Guide citation does not resolve to its original PDF: ' + citation)
                if marker and (source['excerpt'].split('\n', 1)[0] != marker['title']
                               or not source['section'].startswith(marker['title'] + ' · ' + marker['location'])):
                    raise ValueError('Guide heading or location differs from the original: ' + citation)
    mismatches = []
    cases = json.loads((Path(__file__).parent / 'data/confirmed_writing_evidence_acceptance.json').read_text(encoding='utf-8'))
    for case in cases:
        key = case['expected'].get('paper')
        baseline = guides.get(key)
        if case['expected'].get('paper_status') != 'direct' or not baseline or not baseline['outcome']:
            continue
        actual = baseline['outcome']['paper']
        if actual not in ('application', 'algorithm'):
            continue
        requested = 'algorithm' if actual == 'application' else 'application'
        fields = {**empty_fields(), 'title': case['title'], 'outcome_type': requested}
        preview = preview_evidence_conditions('guide-evaluation', {'fields': fields})
        result = verify_evidence_conditions(1, 'guide-evaluation', {'fields': fields, 'preview_token': preview['preview_token'],
            'conditions': case['conditions'], 'confirmed': True})
        candidate = next((row for row in result['candidates'] if row['resource_id'] == key), None)
        if not candidate or candidate['status'] != 'direct':
            raise ValueError('The expected topic match was not returned: ' + case['id'])
        outcome = paper_writing_guide(1, key, candidate['sha256'], requested)['outcome']
        if outcome['match'] != 'different':
            raise ValueError('Topic match incorrectly changed outcome compatibility: ' + case['id'])
        mismatches.append({'case': case['id'], 'resource_id': key, 'content_status': candidate['status'], 'outcome': outcome['match']})
    return {'catalog_size': len(papers), 'status_counts': dict(Counter(g['status'] for g in guides.values())),
            'papers_with_located_sections': sum(bool(g['sections']) for g in guides.values()),
            'paper_heading_count': sum(len(g['sections']) for g in guides.values()), 'unique_citations_audited': len(audited),
            'outcome_counts': dict(Counter(g['outcome']['paper'] for g in guides.values() if g['outcome'])),
            'topic_matches_with_different_outcomes': mismatches, 'production_mutation': False, 'external_model_calls': 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, default=BACKEND / 'instance/paper_references.sqlite3')
    parser.add_argument('--paper-dir', type=Path, default=DEFAULT_ROOT)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    sys.addaudithook(block_network)
    with isolated_catalog(args.database, args.paper_dir, args.output.parent):
        report = evaluate()
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    main()

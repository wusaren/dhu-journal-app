"""Replay the live writing-evidence service against an isolated PDF catalog, offline."""

import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys
from time import monotonic

from flask import current_app

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from scripts.evaluate_local_paper_embeddings import block_network
from scripts.evaluate_writing_references import audit_citation, isolated_catalog
from services.knowledge_papers import DEFAULT_ROOT
from services.knowledge_terms import DEFAULT_ROOT as DEFAULT_TERMS
from services.local_paper_embeddings import DEFAULT_MODEL, INDEX_FILENAME
from services.paper_reference_index import PaperReferenceIndex
from services.writing_evidence import compact, validate_conditions
from services.writing_evidence_review import preview_evidence_conditions, suggest_evidence_terms, verify_evidence_conditions
from services.writing_requirements import empty_fields


def expectations(expected, rank, target, overall):
    issues = []
    if expected.get('paper') and target is None:
        issues.append('target_not_recalled')
    if target is not None:
        if 'max_rank' in expected and rank > expected['max_rank']:
            issues.append('target_rank_below_expectation')
        for field in ('paper_status', 'reason', 'checks'):
            actual = target['status'] if field == 'paper_status' else target[field]
            if field == 'checks':
                actual = [row['status'] for row in actual]
            if field in expected and actual != expected[field]:
                issues.append('unexpected_' + field)
        if target['status'] == 'no_match' and target['can_generate_advice']:
            issues.append('rejected_candidate_offers_advice')
    if expected.get('overall_status', overall) != overall:
        issues.append('unexpected_overall_status')
    return issues


def verified_pdf_term(index, stack, pdfs, pages, audits, citation_id, resource_id, digest, section, term):
    if citation_id not in audits:
        excerpt = index.excerpt(1, citation_id)
        audits[citation_id] = excerpt, audit_citation(index, excerpt, stack, pdfs, pages)
    excerpt, audit = audits[citation_id]
    if (audit['kind'] != 'verbatim' or excerpt['resource_id'] != resource_id or excerpt['sha256'] != digest
            or excerpt['section'] != section or compact(term) not in compact(excerpt['excerpt'])):
        raise ValueError('Citation or confirmed term does not match PDF evidence: ' + citation_id)
    return audit['pages']


def summarize_candidate(paper, conditions, index, stack, pdfs, pages, audits):
    proof = []
    if len(paper['checks']) != len(conditions):
        raise ValueError('Candidate omitted a confirmed condition')
    for condition, check in zip(conditions, paper['checks']):
        if (check['condition'], check['mode']) != (condition['text'], condition['mode']):
            raise ValueError('Condition order or priority changed during verification')
        citation_id = check.get('citation_id')
        if not citation_id:
            if check['status'] != 'not_verified' or check.get('matched_term'):
                raise ValueError('A claimed match is missing its citation')
            proof.append(dict(check))
            continue
        if check['matched_term'] not in condition['terms']:
            raise ValueError('The result used an unconfirmed term: ' + citation_id)
        pdf_pages = verified_pdf_term(index, stack, pdfs, pages, audits, citation_id, paper['resource_id'],
                                      paper['sha256'], check['section'], check['matched_term'])
        proof.append({**check, 'pdf_pages': pdf_pages, 'verified_on_pdf': True})
    return {**{key: paper[key] for key in ('resource_id', 'title', 'sha256', 'status', 'reason', 'recall_source')},
            'can_generate_advice': bool(paper.get('advice_token')), 'checks': proof}


def evaluate(cases):
    results, audits = [], {}
    index = PaperReferenceIndex()
    scope = 'offline-confirmed-writing-evidence'
    with ExitStack() as stack:
        pdfs, pages = {}, {}
        for case in cases:
            fields = {**empty_fields(), 'title': case['title']}
            if 'outcome_type' in case:
                fields['outcome_type'] = case['outcome_type']
            conditions = validate_conditions(case['conditions'])
            preview = preview_evidence_conditions(scope, {'fields': fields})
            request = {'fields': fields, 'preview_token': preview['preview_token'], 'conditions': conditions, 'confirmed': True}
            runs = {}
            for mode in ('hybrid', 'lexical'):
                current_app.config['LOCAL_PAPER_SEMANTIC_ENABLED'] = mode == 'hybrid'
                started = monotonic()
                result = verify_evidence_conditions(1, scope, request)
                elapsed = round(monotonic() - started, 3)
                if result['external_model_used']:
                    raise RuntimeError('Verification unexpectedly used an external model')
                papers = [summarize_candidate(paper, conditions, index, stack, pdfs, pages, audits) for paper in result['candidates']]
                expected = case['expected']
                rank = next((i for i, paper in enumerate(papers, 1) if paper['resource_id'] == expected.get('paper')), None)
                target = papers[rank - 1] if rank else None
                issues = expectations(expected, rank, target, result['status'])
                if result['retrieval_mode'] != 'local_' + mode:
                    issues.append('requested_retrieval_unavailable')
                runs[mode] = {'retrieval_mode': result['retrieval_mode'], 'fallback_reason': result['fallback_reason'],
                    'displayed_target_rank': rank, 'overall_status': result['status'], 'seconds': elapsed,
                    'issues': issues, 'candidates': papers}
            results.append({'id': case['id'], 'title': case['title'], 'confirmed_conditions': conditions,
                            'expected': case['expected'], 'runs': runs})
            hybrid = runs['hybrid']
            print(f"{case['id']}: target rank={hybrid['displayed_target_rank']}, overall={hybrid['overall_status']}, issues={hybrid['issues']}", flush=True)
    return {'archive_count': len(index.curated_papers()), 'network_allowed': False, 'external_model_calls': 0,
            'production_mutation': False, 'unique_pdf_citations_audited': len(audits),
            'cases': results, 'summary': {mode: {'passed': sum(not row['runs'][mode]['issues'] for row in results),
                                                'total': len(results)} for mode in ('hybrid', 'lexical')}}


def evaluate_drafts(cases):
    results, audits = [], {}
    index = PaperReferenceIndex()
    current_app.config['LOCAL_PAPER_SEMANTIC_ENABLED'] = True
    scope = 'offline-writing-draft-acceptance'
    with ExitStack() as stack:
        pdfs, pages = {}, {}
        for case in cases:
            fields = {**empty_fields(), 'title': case['title']}
            preview = preview_evidence_conditions(scope, {'fields': fields})
            rows = [{key: value for key, value in row.items() if key != 'source'} for row in preview['conditions']]
            common = {'fields': fields, 'preview_token': preview['preview_token']}
            report = {'id': case['id'], 'title': case['title'], 'draft': rows, 'suggestion_checks': [], 'issues': []}
            results.append(report)
            try:
                verify_evidence_conditions(1, scope, {**common, 'conditions': rows, 'confirmed': True})
            except ValueError as exc:
                if '有效核对词' not in str(exc):
                    raise
                report['unmodified_draft'] = 'blocked_missing_terms'
            else:
                report['unmodified_draft'] = 'ran_without_review'
                report['issues'].append('unreviewed_ambiguous_condition_was_searchable')
            if len(rows) != len(case['choices']):
                report['issues'].append('unexpected_number_of_draft_conditions')
                continue
            accepted = []
            for row, decision in zip(rows, case['choices']):
                if row['kind'] != decision['kind'] or row['mode'] != 'required' or row['terms']:
                    report['issues'].append('unexpected_draft_condition')
                    continue
                result = suggest_evidence_terms(1, scope, {**common, 'condition': row})
                if result['external_model_used']:
                    raise RuntimeError('Term suggestion unexpectedly used an external model')
                for suggestion in result['suggestions']:
                    verified_pdf_term(index, stack, pdfs, pages, audits, suggestion['citation_id'], suggestion['resource_id'],
                                      suggestion['sha256'], suggestion['section'], suggestion['term'])
                picked = next((term for term in result['suggestions'] if term['term'] == decision['term']
                               and term['resource_id'] == case['expected']['paper']), None)
                report['suggestion_checks'].append({'condition': row['text'], 'status': result['status'],
                    'suggestions': result['suggestions'], 'accepted': picked['term'] if picked else None})
                if not picked:
                    report['issues'].append('expected_term_not_suggested')
                else:
                    accepted.append({**row, 'terms': [picked['term']]})
            if len(accepted) != len(rows):
                continue
            matched = verify_evidence_conditions(1, scope, {**common, 'conditions': accepted, 'confirmed': True})
            if matched['external_model_used']:
                raise RuntimeError('Verification unexpectedly used an external model')
            candidates = [summarize_candidate(paper, accepted, index, stack, pdfs, pages, audits) for paper in matched['candidates']]
            rank = next((i for i, paper in enumerate(candidates, 1) if paper['resource_id'] == case['expected']['paper']), None)
            target = candidates[rank - 1] if rank else None
            report['issues'].extend(expectations(case['expected'], rank, target, matched['status']))
            report.update(confirmed_outcome=matched['status'], confirmed_target_rank=rank, candidates=candidates)
    return {'passed': sum(not row['issues'] for row in results), 'total': len(results),
            'unique_pdf_citations_audited': len(audits), 'cases': results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, default=BACKEND / 'instance/paper_references.sqlite3')
    parser.add_argument('--paper-dir', type=Path, default=DEFAULT_ROOT)
    parser.add_argument('--index', type=Path, default=BACKEND / 'instance' / INDEX_FILENAME)
    parser.add_argument('--model-dir', type=Path, default=DEFAULT_MODEL)
    parser.add_argument('--cases', type=Path, default=Path(__file__).parent / 'data/confirmed_writing_evidence_acceptance.json')
    parser.add_argument('--draft-cases', type=Path, help='Also verify ambiguous drafts and human-selected local suggestions.')
    parser.add_argument('--term-dir', type=Path, default=DEFAULT_TERMS)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    cases = json.loads(args.cases.read_text(encoding='utf-8'))
    if not cases or len({case['id'] for case in cases}) != len(cases):
        raise ValueError('Provide a nonempty case list with unique IDs')
    os.environ.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1', TOKENIZERS_PARALLELISM='false')
    sys.addaudithook(block_network)
    import torch
    torch.set_num_threads(4)
    torch.set_num_interop_threads(1)
    with isolated_catalog(args.database, args.paper_dir, args.output.parent):
        current_app.config.update(SECRET_KEY='offline-evidence-acceptance-only',
            LOCAL_PAPER_SEMANTIC_INDEX=args.index.resolve(), LOCAL_PAPER_EMBEDDING_MODEL=args.model_dir.resolve(),
            KNOWLEDGE_TERM_DIR=args.term_dir.resolve())
        result = evaluate(cases)
        if args.draft_cases:
            draft_cases = json.loads(args.draft_cases.read_text(encoding='utf-8'))
            if not draft_cases or len({case['id'] for case in draft_cases}) != len(draft_cases):
                raise ValueError('Provide a nonempty draft case list with unique IDs')
            result['draft_acceptance'] = evaluate_drafts(draft_cases)
            print('Draft acceptance:', {key: result['draft_acceptance'][key] for key in ('passed', 'total')}, flush=True)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(result, stream, indent=2, ensure_ascii=False)
    print(json.dumps(result['summary']), flush=True)
    print('Report:', args.output.resolve())
    drafts = result.get('draft_acceptance', {'passed': 0, 'total': 0})
    return int(result['summary']['hybrid']['passed'] != len(cases) or drafts['passed'] != drafts['total'])


if __name__ == '__main__':
    raise SystemExit(main())

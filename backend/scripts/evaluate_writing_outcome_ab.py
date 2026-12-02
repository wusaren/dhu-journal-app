"""Compare current and trial outcome labels without modifying the live catalog or using the network."""

import argparse
from collections import Counter
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import sys

from flask import current_app

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from agent.writing_research import OUTCOME_LABELS
from scripts.evaluate_local_paper_embeddings import block_network
from scripts.evaluate_writing_references import audit_citation, compact, isolated_catalog, recommendation
from services.knowledge_papers import DEFAULT_ROOT
from services.local_paper_embeddings import DEFAULT_MODEL, INDEX_FILENAME
from services.paper_reference_index import OUTCOME_SUGGESTIONS, PaperReferenceIndex
from services.paper_writing_guide import paper_writing_guide
from services.writing_evidence import validate_conditions
from services.writing_evidence_review import preview_evidence_conditions, verify_evidence_conditions
from services.writing_requirements import empty_fields, validate_fields


FIT = {'same', 'partial', 'different'}
REQUESTED = set(OUTCOME_LABELS) - {'unspecified'}


def expand_cases(scenarios):
    if not isinstance(scenarios, list) or not scenarios or len({row['id'] for row in scenarios}) != len(scenarios):
        raise ValueError('Provide nonempty scenarios with unique IDs.')
    for row in scenarios:
        target = row.get('target')
        variants = row['variants']
        if not variants or set(variants) - REQUESTED or (target and not row.get('anchors')):
            raise ValueError('Invalid variants or missing expected topic cues: ' + row['id'])
        if not target and row.get('forbid_direct') is not True:
            raise ValueError('A control without a target must forbid a direct recommendation: ' + row['id'])
        conditions = validate_conditions(row['conditions'])
        for requested, fit in variants.items():
            if (target and (fit not in FIT or row.get('expected_state') not in ('direct', 'borrow'))) or (not target and fit is not None):
                raise ValueError('Each target needs an independent expected fit and content verdict: ' + row['id'])
            fields = validate_fields({**empty_fields(), 'title': row['title'], 'direction': row['direction'], 'outcome_type': requested})
            yield {**row, 'case_id': row['id'] + ':' + requested, 'fields': fields, 'conditions': conditions, 'expected_fit': fit}


class CitationAudit:
    def __init__(self, stack, index):
        self.stack, self.index = stack, index
        self.pdfs, self.pages, self.verified = {}, {}, {}

    def read(self, citation, document_id, digest, *, local_only=False):
        if citation not in self.verified:
            excerpt = self.index.excerpt(1, citation)
            proof = audit_citation(self.index, excerpt, self.stack, self.pdfs, self.pages)
            self.verified[citation] = (excerpt, proof)
        excerpt, proof = self.verified[citation]
        if excerpt['resource_id'] != document_id or excerpt['sha256'] != digest or (local_only and proof['kind'] != 'verbatim'):
            raise ValueError('Citation does not belong to the selected PDF version: ' + citation)
        return excerpt, proof


def apply_trials(index, snapshot, proposals, audit):
    if index.database != snapshot.resolve():
        raise RuntimeError('Refusing to apply evaluations outside the disposable snapshot.')
    queue = {row['id']: row for row in index.outcome_queue()}
    applied, skipped = [], []
    seen = set()
    for proposal in proposals:
        key, digest = proposal['resource_id'], proposal['sha256']
        if key in seen:
            raise ValueError('More than one trial proposed for ' + key)
        seen.add(key)
        row = queue.get(key)
        if not row or not row['reference_pdf'] or digest != row['reference_pdf']['sha256']:
            raise ValueError('Trial has no matching current PDF: ' + key)
        if row['status'] == 'confirmed':
            skipped.append(key)
            continue
        detail = index.get(1, key, expected=digest)
        ids = proposal['evidence_ids']
        if not isinstance(ids, list) or not 1 <= len(ids) <= 4 or proposal['outcome_type'] not in REQUESTED:
            raise ValueError('Trial must provide an outcome and one to four citations: ' + key)
        for citation in ids:
            audit.read(citation, key, digest, local_only=True)
        index.review_outcome(1, 'offline-outcome-ab', key, {'sha256': digest, 'revision': detail['revision'],
            'outcome_type': proposal['outcome_type'], 'evidence_ids': ids})
        applied.append(key)
    return {'applied': applied, 'skipped_already_confirmed': skipped}


def rank_of(rows, target):
    return next((i for i, row in enumerate(rows, 1) if row['id'] == target), None) if target else None


def run_arm(cases, audit, mode):
    results = []
    guides = {}
    scope = 'offline-outcome-ab'
    for case in cases:
        target, fields = case.get('target'), case['fields']
        shortlist = []
        for item in recommendation(fields)[:3]:
            row = item['resource']
            quotes = [audit.read(quote['citation_id'], row['id'], quote['sha256']) for quote in item['excerpts']]
            topic_quote = bool(row['id'] == target and any(
                proof['kind'] == 'verbatim' and any(compact(cue) in compact(excerpt['excerpt']) for cue in case['anchors'])
                for excerpt, proof in quotes))
            shortlist.append({'id': row['id'], 'outcome_match': item.get('outcome_match'), 'basis': item['match_basis'],
                              'has_topic_quote': topic_quote, 'citations': [proof for _, proof in quotes]})
        preview = preview_evidence_conditions(scope, {'fields': fields})
        result = verify_evidence_conditions(1, scope, {'fields': fields, 'preview_token': preview['preview_token'],
            'conditions': case['conditions'], 'confirmed': True})
        if result['external_model_used'] or result['retrieval_mode'] != 'local_' + mode:
            raise RuntimeError('Requested evidence-retrieval mode is unavailable: ' + str(result['fallback_reason']))
        candidates = []
        for paper in result['candidates']:
            key, version = paper['resource_id'], paper['sha256']
            proofs = []
            if len(case['conditions']) != len(paper['checks']):
                raise ValueError('The verifier omitted a confirmed condition.')
            for condition, check in zip(case['conditions'], paper['checks']):
                if (check['condition'], check['mode']) != (condition['text'], condition['mode']):
                    raise ValueError('The verifier changed a confirmed condition.')
                citation = check.get('citation_id')
                if not citation and check['status'] != 'not_verified':
                    raise ValueError('A content finding is missing a citation.')
                if citation:
                    excerpt, proof = audit.read(citation, key, version, local_only=True)
                    term = check.get('matched_term')
                    if term not in condition['terms'] or compact(term) not in compact(excerpt['excerpt']):
                        raise ValueError('The matched term is not supported by its PDF location: ' + citation)
                    proofs.append(proof)
            candidates.append({'id': key, 'state': paper['status'], 'reason': paper['reason'], 'citations': proofs})
            if key == target:
                cache_key = (key, version, fields['outcome_type'])
                if cache_key not in guides:
                    outcome = paper_writing_guide(1, key, version, fields['outcome_type'])['outcome']
                    for source in outcome['sources']:
                        audit.read(source['citation_id'], key, version, local_only=True)
                    guides[cache_key] = outcome['match']
                candidates[-1]['outcome_fit'] = guides[cache_key]
        target_case = next((row for row in candidates if row['id'] == target), {})
        results.append({'id': case['case_id'], 'target': target, 'expected_state': case.get('expected_state'),
            'expected_fit': case['expected_fit'], 'forbid_direct': case.get('forbid_direct', False),
            'reference_rank': rank_of(shortlist, target), 'reference_topic_quote': any(row['has_topic_quote'] for row in shortlist),
            'reference_top3': shortlist, 'evidence_rank': rank_of(candidates, target), 'target_state': target_case.get('state'),
            'outcome_fit': target_case.get('outcome_fit'), 'overall_state': result['status'], 'evidence_candidates': candidates})
        print(case['case_id'], 'list=', results[-1]['reference_rank'], 'evidence=', results[-1]['evidence_rank'],
              'fit=', results[-1]['outcome_fit'], flush=True)
    return results


def summarize(rows):
    targets = [row for row in rows if row['target']]
    gates = [row for row in rows if row['forbid_direct']]
    no_target = [row for row in rows if not row['target']]
    return {'cases': len(rows), 'target_cases': len(targets), 'no_direct_cases': len(gates), 'no_target_cases': len(no_target),
        'reference_top3': sum(row['reference_rank'] in (1, 2, 3) for row in targets),
        'reference_top3_with_topic_quote': sum(row['reference_topic_quote'] for row in targets),
        'evidence_top3': sum(row['evidence_rank'] in (1, 2, 3) for row in targets),
        'target_verdict_correct': sum(row['target_state'] == row['expected_state'] for row in targets),
        'visible_outcome_judgments': sum(row['outcome_fit'] in FIT for row in targets),
        'expected_outcome_judgments': sum(row['outcome_fit'] == row['expected_fit'] for row in targets),
        'unrelated_reference_list_nonempty': [row['id'] for row in no_target if row['reference_top3']],
        'false_direct': [row['id'] for row in gates if row['overall_state'] == 'direct']}


def compare(baseline, trial):
    contrast = []
    if len(baseline) != len(trial):
        raise ValueError('A/B arms must contain the same number of scenarios.')
    for before, after in zip(baseline, trial):
        if before['id'] != after['id']:
            raise ValueError('A/B arms must use the exact same scenarios in the same order.')
        result = {'id': before['id']}
        for name in ('reference_rank', 'reference_topic_quote', 'evidence_rank', 'target_state', 'outcome_fit', 'overall_state'):
            if before[name] != after[name]:
                result[name] = {'before': before[name], 'after': after[name]}
        before_papers = [r['id'] for r in before['reference_top3']], [r['id'] for r in before['evidence_candidates']]
        after_papers = [r['id'] for r in after['reference_top3']], [r['id'] for r in after['evidence_candidates']]
        if before_papers != after_papers:
            result['papers_changed'] = {'reference_list': before_papers[0] != after_papers[0], 'evidence': before_papers[1] != after_papers[1]}
        if len(result) > 1:
            contrast.append(result)
    prev, new = summarize(baseline), summarize(trial)
    return {'baseline': prev, 'trial': new, 'changes': contrast,
            'newly_false_direct': sorted(set(new['false_direct']) - set(prev['false_direct']))}


def evaluate(snapshot, cases, proposals, mode):
    index = PaperReferenceIndex()
    available = {row['id']: row['reference_pdf']['sha256'] for row in index.outcome_queue() if row['reference_pdf']}
    if any(row.get('target') and row['target'] not in available for row in cases):
        raise ValueError('An expected paper has no current PDF in the snapshot.')
    baseline_states = Counter(row['status'] for row in index.outcome_queue())
    with ExitStack() as stack:
        audit = CitationAudit(stack, index)
        print('A: existing confirmed labels', flush=True)
        baseline = run_arm(cases, audit, mode)
        updates = apply_trials(index, snapshot, proposals, audit)
        print('B: existing confirmed labels plus pending trials', flush=True)
        trial = run_arm(cases, audit, mode)
        proofs = Counter(proof['kind'] for _, proof in audit.verified.values())
    return {**compare(baseline, trial), 'baseline_states': dict(baseline_states), 'trial_application': updates,
            'paper_versions': available, 'unique_citation_audit': dict(proofs), 'evidence_mode': mode,
            'external_calls': 0, 'production_mutation': False, 'arms': {'baseline': baseline, 'trial': trial}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, default=BACKEND / 'instance/paper_references.sqlite3')
    parser.add_argument('--paper-dir', type=Path, default=DEFAULT_ROOT)
    parser.add_argument('--index', type=Path, default=BACKEND / 'instance' / INDEX_FILENAME)
    parser.add_argument('--model-dir', type=Path, default=DEFAULT_MODEL)
    parser.add_argument('--cases', type=Path, default=Path(__file__).parent / 'data/writing_outcome_ab_cases.json')
    parser.add_argument('--trial-labels', type=Path, default=OUTCOME_SUGGESTIONS[0])
    parser.add_argument('--evidence-mode', choices=('hybrid', 'lexical'), default='hybrid')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    cases_raw, trial_raw = args.cases.read_bytes(), args.trial_labels.read_bytes()
    cases = list(expand_cases(json.loads(cases_raw)))
    proposals = json.loads(trial_raw)
    os.environ.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1', TOKENIZERS_PARALLELISM='false')
    sys.addaudithook(block_network)
    if args.evidence_mode == 'hybrid':
        import torch
        torch.set_num_threads(4)
        torch.set_num_interop_threads(1)
    with isolated_catalog(args.database, args.paper_dir, args.output.parent) as snapshot:
        current_app.config.update(SECRET_KEY='offline-outcomes-only', LOCAL_PAPER_SEMANTIC_ENABLED=args.evidence_mode == 'hybrid',
            LOCAL_PAPER_SEMANTIC_INDEX=args.index.resolve(), LOCAL_PAPER_EMBEDDING_MODEL=args.model_dir.resolve())
        report = evaluate(snapshot, cases, proposals, args.evidence_mode)
    report.update(cases_sha256=sha256(cases_raw).hexdigest(), trial_labels_sha256=sha256(trial_raw).hexdigest())
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    print(json.dumps({k: report[k] for k in ('baseline', 'trial', 'newly_false_direct', 'unique_citation_audit')}, indent=2))
    print('Report:', args.output.resolve())


if __name__ == '__main__':
    main()

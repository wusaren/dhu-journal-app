"""Score a frozen set of archived PDF excerpts against the local outline refiner."""

import argparse
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from time import monotonic
from unicodedata import normalize
from unittest.mock import patch

from flask import current_app

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from scripts.evaluate_writing_references import audit_citation, isolated_catalog
from services.knowledge_papers import DEFAULT_ROOT
from services.local_outline_model import call_local_outline_model, outline_model_destination
from services.outline_candidate_review import REVIEW_GOALS
from services.paper_outline_refinement import (
    ACTIONS, EXCERPT_LIMIT, outline_model_payload, prepare_outline_refinement, preview_outline_refinement, refine_outline,
    validate_refinements,
)
from services.paper_reference_index import PaperReferenceIndex
from services.paper_writing_guide import paper_writing_guide
from services.writing_advice import AdviceProblem


CASES = Path(__file__).parent / 'data/real_catalog_writing_acceptance.json'


def loopback_only(host, port):
    def guard(event, args):
        if event == 'socket.connect' and args[1][:2] != (host, port):
            raise RuntimeError('Only the selected loopback service may be contacted.')
        if event == 'socket.getaddrinfo' and args[:2] != (host, port):
            raise RuntimeError('Only the selected loopback address may be resolved.')
        if event in {'socket.gethostbyname', 'socket.gethostbyaddr', 'socket.sendto'}:
            raise RuntimeError('Networking outside the pinned local generator is disabled.')
    return guard


def diagnose_reply(value, payload):
    """Classify failed output without putting a single excerpt in the report."""
    try:
        validate_refinements(value, payload)
        return []
    except ValueError:
        pass
    if not isinstance(value, dict) or set(value) != {'refinements'} or not isinstance(value['refinements'], list):
        return ['schema']
    if len(value['refinements']) > 6:
        return ['total_item_limit']
    sources = {row['evidence_id']: row for row in payload['sources']}
    issues = set()
    for row in value['refinements']:
        keys = {'chapter', 'action', 'evidence_id'}
        if not isinstance(row, dict) or set(row) not in (keys, keys | {'anchors'}) or any(not isinstance(row[key], str) for key in keys):
            issues.add('item_schema')
            continue
        if row['evidence_id'] not in sources:
            issues.add('unknown_evidence_id')
        elif 'anchors' in row:
            issues.add('review_membership_or_anchors')
        elif row['evidence_id'] not in payload['actions'].get(row['chapter'], {}).get(row['action'], {}).get('evidence_ids', []):
            issues.add('evidence_not_allowed_for_action')
    return sorted(issues) or ['duplicate_or_chapter_item_limit']


def eligible_pairs(payload, bucket='actions'):
    return {(key, action) for table in payload.get(bucket, {}).values() for action, row in table.items() for key in row['source_ids']}


def load_span_rubric(raw, cases):
    declared = {(case['id'], spec['id'], action) for case in cases for spec in case.get('sections', []) for action in spec['expected']}
    labels = {}
    for case_id, sections in json.loads(raw).items():
        for citation, actions in sections.items():
            for action, groups in actions.items():
                if ((case_id, citation, action) not in declared or not isinstance(groups, list) or not groups
                        or any(not isinstance(group, list) or not group or not all(isinstance(word, str) and word.strip() for word in group)
                               for group in groups)):
                    raise ValueError('Span rubric must be attached to a declared action and contain nonempty anchor groups.')
                labels[case_id, citation, action] = groups
    return labels


def supports_span(quote, groups):
    if not groups:
        return True

    def key(text):
        return re.sub(r'\s+', '', normalize('NFKC', text)).casefold()

    actual = key(quote)
    return all(any(key(term) in actual for term in group) for group in groups)


def evaluate(cases, allow_generation, span_rubric=None):
    index = PaperReferenceIndex()
    scope = 'offline-real-catalog-outline'
    actions = {(kind, rule[0]): key for kind, table in ACTIONS.items() for key, rule in table.items()}
    actions.update({(kind, REVIEW_GOALS[key][1]): key for kind, table in ACTIONS.items() for key in table if key in REVIEW_GOALS})
    span_rubric = span_rubric or {}
    report = {'model': None, 'model_calls_attempted': 0,
              'production_mutation': False, 'external_model_calls': 0, 'cases': []}
    if allow_generation:
        destination = outline_model_destination()
        if destination is None:
            raise ValueError('Configure the pinned loopback model before evaluation.')
        sys.addaudithook(loopback_only(*destination[:2]))
        report['model'] = destination[3]
    with ExitStack() as stack:
        pdfs, pages, prepared = {}, {}, []
        for case in cases:
            if not case.get('sections'):
                continue
            paper, digest = case['expected']['paper'], case['sha256']
            specs = {row['id']: row for row in case['sections']}
            if len(specs) != len(case['sections']):
                raise ValueError('Duplicate citation in ' + case['id'])
            sections = {item['citation_id']: item for item in paper_writing_guide(1, paper, digest, case['outcome_type'])['sections']}
            offered = {key: item['kind'] for key, item in sections.items()}
            selected = case.get('selection_citation_ids')
            if selected is not None:
                if not set(selected) <= offered.keys():
                    raise ValueError('Recommended section not found in the current PDF version: ' + case['id'])
                for key in selected:
                    page = int(sections[key]['location'].partition('页')[0][1:])
                    specs.setdefault(key, {'id': key, 'page': page, 'expected': [], 'blocked': []})
            excerpts = {}
            for key, row in specs.items():
                excerpt = index.excerpt(1, key)
                audit = audit_citation(index, excerpt, stack, pdfs, pages)
                if (excerpt['resource_id'] != paper or excerpt['sha256'] != digest or audit['kind'] != 'verbatim'
                        or audit['pages'][0] != row['page']):
                    raise ValueError('Fixture does not resolve to the frozen paper and page: ' + key)
                excerpts[key] = excerpt['excerpt'].partition('\n')[2].strip()[:EXCERPT_LIMIT]
            filtered = [key for key, spec in specs.items() if key not in offered and spec.get('exclude_from_generation')]
            unoffered = [key for key in specs if key not in offered and key not in filtered]
            mismatches = [{'citation_id': key, 'offered_kind': offered[key], 'expected_kind': spec['kind']}
                          for key, spec in specs.items() if key in offered and 'kind' in spec and spec['kind'] != offered[key]]
            selection = {'subject': case['title'], 'outcome_type': case['outcome_type'], 'expected_sha256': digest,
                         'citation_ids': selected if selected is not None else [key for key in specs if key in offered]}
            outline, eligible, pending_review, span_supported = None, set(), set(), set()
            if selection['citation_ids']:
                outline, _, payload = prepare_outline_refinement(1, paper, selection)
                eligible = eligible_pairs(payload)
                pending_review = eligible_pairs(payload, 'review')
                evidence = {item['evidence_id']: item for item in payload['sources']}
                span_supported = {(row['citation_id'], action) for bucket in ('actions', 'review') for table in payload.get(bucket, {}).values()
                                  for action, rule in table.items()
                                  for key in rule['evidence_ids'] for row in (evidence[key],)
                                  if supports_span(row['excerpt'], span_rubric.get((case['id'], row['citation_id'], action), []))}
            # Inspect missing/misclassified evidence separately; never send it to the model.
            inspection_ids = unoffered + [row['citation_id'] for row in mismatches]
            probe = [{'citation_id': key, 'kind': specs[key]['kind'], 'excerpt': excerpts[key]}
                     for key in inspection_ids if 'kind' in specs[key]]
            shadow = eligible_pairs(outline_model_payload(case['title'], case['outcome_type'], probe)) if probe else set()
            prepared.append((case, selection, specs, outline, filtered, eligible, pending_review, span_supported, unoffered, mismatches, shadow, excerpts))

        for case, selection, specs, outline, filtered, eligible, pending_review, span_supported, unoffered, mismatches, shadow, excerpts in prepared:
            paper = case['expected']['paper']
            preview = (preview_outline_refinement(1, scope, paper, selection) if outline else
                       {'status': 'no_selectable_section', 'sources': []})
            rows = [{'citation_id': row['citation_id'], 'chapter': row['kind'], 'page': specs[row['citation_id']]['page'],
                     'state': row['state'], 'body_chars': len(row['excerpt']), 'excerpt_truncated': row['excerpt_truncated']}
                    for row in preview['sources']]
            blocked_sources = [row['citation_id'] for row in rows if row['state'] == 'usable'
                               and specs[row['citation_id']].get('exclude_from_generation')]
            required = {(spec['id'], action) for spec in specs.values() for action in spec['expected']}
            blocked = {(spec['id'], action) for spec in specs.values() for action in spec['blocked']}
            result = {'id': case['id'], 'paper': paper, 'sha256': case['sha256'], 'outcome_type': case['outcome_type'],
                      'baseline_chapters': [chapter['kind'] for chapter in outline['chapters']] if outline else [],
                      'sources': rows, 'material_preflight_passed': not (blocked_sources or unoffered or mismatches),
                      'unexpected_usable_sources': blocked_sources, 'filtered_non_body_sources': filtered, 'runs': [],
                      'unoffered_sections': unoffered, 'section_kind_mismatches': mismatches,
                      'required_action_count': len(required), 'required_actions_reaching_model': len(required & (eligible | pending_review)),
                      'missing_action_candidates': sorted(required - eligible - pending_review), 'forbidden_action_candidates': sorted(blocked & eligible),
                      'pending_review_candidates': sorted(pending_review),
                      'required_actions_with_supported_spans': len(required & span_supported),
                      'weak_candidate_spans': sorted((required & (eligible | pending_review)) - span_supported),
                      'offline_shadow_supported_actions': sorted(required & shadow)}
            report['cases'].append(result)
            if not allow_generation:
                continue
            start = monotonic()
            if preview['status'] != 'ready':
                result['generation_status'] = preview['status']
                if preview['status'] in ('no_body', 'no_evidence', 'no_selectable_section'):
                    result.update(missing=sorted(required), rubric_passed=not required and result['material_preflight_passed'],
                                  supported_writing_additions=0)
                print(case['id'], result['generation_status'], 'missing=', result.get('missing'), flush=True)
                continue
            report['model_calls_attempted'] += 1
            try:
                def inspect_reply(destination, payload):
                    raw = call_local_outline_model(destination, payload)
                    result['validation_diagnostics'] = diagnose_reply(raw, payload)
                    return raw

                with patch('services.paper_outline_refinement.call_local_outline_model', inspect_reply):
                    answer = refine_outline(1, scope, paper, {'selection': selection, 'preview_token': preview['preview_token'], 'confirmed': True})
                actual = {(row['citation_id'], actions[(row['chapter'], row['text'])]) for row in answer['refinements']}
                weak = {(row['citation_id'], action) for row in answer['refinements'] for action in (actions[(row['chapter'], row['text'])],)
                        if (row['citation_id'], action) in required
                        and not supports_span(row['quote'], span_rubric.get((case['id'], row['citation_id'], action), []))}
                passed = required <= actual and not ((blocked & actual) or weak) and (not case.get('expect_abstention') or not actual)
                result.update(generation_status='completed', missing=sorted(required - actual), forbidden=sorted(blocked & actual),
                              unlabelled=sorted(actual - required - blocked),
                              matched=sorted(actual & required), rubric_passed=passed and result['material_preflight_passed'],
                              weak_selected_spans=sorted(weak), supported_writing_additions=len((actual & required) - weak))
                # Keep source offsets for manual review without storing excerpts in the report.
                for row in answer['refinements']:
                    key, quote = row['citation_id'], row['quote']
                    span_start = excerpts[key].find(quote)
                    result['runs'].append({'citation_id': key, 'action': actions[(row['chapter'], row['text'])], 'page': specs[key]['page'],
                                           'body_span': [span_start, span_start + len(quote)] if span_start >= 0 else None,
                                           'review_kind': row.get('review_kind')})
            except AdviceProblem as failure:
                result['generation_status'] = failure.code
                if failure.code == 'local_outline_invalid':
                    result.setdefault('validation_diagnostics', ['response_not_parseable'])
            result['seconds'] = round(monotonic() - start, 2)
            print(case['id'], result['generation_status'], 'matched=', result.get('matched'),
                  'missing=', result.get('missing'), 'blocked=', result.get('forbidden'),
                  'weak_spans=', result.get('weak_selected_spans'), 'diagnostics=', result.get('validation_diagnostics'), flush=True)
    rows = report['cases']
    report['summary'] = {'total': len(rows), 'material_preflight_passed': sum(r['material_preflight_passed'] for r in rows),
                         'candidate_checks_passed': sum(not (r['missing_action_candidates'] or r['forbidden_action_candidates']
                                                             or r['weak_candidate_spans']) for r in rows),
                         'required_actions': sum(r['required_action_count'] for r in rows),
                         'required_actions_reaching_model': sum(r['required_actions_reaching_model'] for r in rows),
                         'required_actions_with_supported_spans': sum(r['required_actions_with_supported_spans'] for r in rows),
                         'generated': sum(r.get('generation_status') == 'completed' for r in rows),
                         'passed': sum(r.get('rubric_passed', False) for r in rows),
                         'required_additions_captured': sum(r.get('supported_writing_additions', 0) for r in rows)}
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, default=BACKEND / 'instance/paper_references.sqlite3')
    parser.add_argument('--paper-dir', type=Path, default=DEFAULT_ROOT)
    parser.add_argument('--cases', type=Path, default=CASES)
    parser.add_argument('--span-rubric', type=Path, help='Frozen per-action anchor groups for stricter evidence scoring.')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--only', help='Optional single predeclared case ID to inspect.')
    parser.add_argument('--generate-local', action='store_true', help='Send only the confirmed PDF fragments, to the configured loopback server.')
    args = parser.parse_args()
    if args.output.exists():
        parser.error('Output already exists.')
    raw_cases = args.cases.read_bytes()
    cases = json.loads(raw_cases)
    if not cases or len({case['id'] for case in cases}) != len(cases):
        parser.error('Expected a nonempty case list with unique IDs.')
    raw_rubric = args.span_rubric.read_bytes() if args.span_rubric else None
    span_rubric = load_span_rubric(raw_rubric, cases) if raw_rubric is not None else None
    if args.only:
        cases = [case for case in cases if case['id'] == args.only and case.get('sections')]
        if not cases:
            parser.error('Selected case does not have labelled outline evidence.')
    with isolated_catalog(args.database, args.paper_dir, args.output.parent):
        current_app.secret_key = 'offline-real-catalog-outline-only'
        report = evaluate(cases, args.generate_local, span_rubric)
    report['dataset'] = args.cases.stem
    report['fixture_sha256'] = sha256(raw_cases).hexdigest()
    if raw_rubric is not None:
        report['span_rubric_sha256'] = sha256(raw_rubric).hexdigest()
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    print(report['summary'])
    summary = report['summary']
    return int(summary['material_preflight_passed'] != summary['total'] or summary['candidate_checks_passed'] != summary['total']
               or (args.generate_local and summary['passed'] != summary['total']))


if __name__ == '__main__':
    raise SystemExit(main())

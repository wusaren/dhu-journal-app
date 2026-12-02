"""Grade the production outline-refinement contract using only bundled artificial material."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

from flask import Flask

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from agent.writing_research import OUTCOME_LABELS
from services.local_outline_model import call_local_outline_model, outline_model_destination
from services.paper_outline_refinement import ACTIONS, EXCERPT_LIMIT, outline_model_payload, validate_refinements
from services.paper_writing_outline import CITATION_ID
from services.writing_advice import AdviceProblem


CASES = Path(__file__).resolve().parent / 'data/local_outline_quality_cases.json'
HOLDOUT_CASES = CASES.with_name('local_outline_quality_holdout.json')
GAP_CASES = CASES.with_name('local_outline_gap_cases.json')
REVIEW_NEGATIVES = CASES.with_name('local_outline_review_negatives.json')
CASE_SUITES = {'acceptance': CASES, 'holdout': HOLDOUT_CASES, 'research-gap': GAP_CASES, 'review-negatives': REVIEW_NEGATIVES}
MOVE_FIELDS = ('chapter', 'action', 'citation_id')


def move(row):
    return tuple(row[key] for key in MOVE_FIELDS)


def fixture_reply(case):
    payload = payload_for(case)
    refinements = []
    for row in case['expected']:
        kind, action, citation = move(row)
        allowed = payload['actions'].get(kind, {}).get(action, {}).get('evidence_ids', [])
        item = next((item for item in payload['sources'] if item['evidence_id'] in allowed and item['citation_id'] == citation
                     and row['anchor'].casefold() in item['excerpt'].casefold()), None)
        if item is None:
            raise ValueError('No evidence window contains the fixture anchor: ' + case['id'])
        refinements.append({'chapter': kind, 'action': action, 'evidence_id': item['evidence_id']})
    return {'refinements': refinements}


def payload_for(case):
    return outline_model_payload(case['subject'], case['outcome_type'], case['sources'])


def load_cases(raw):
    cases = json.loads(raw)
    if not isinstance(cases, list) or not cases or len({case['id'] for case in cases}) != len(cases):
        raise ValueError('Expected a nonempty list of unique artificial cases.')
    for case in cases:
        if (set(case) != {'id', 'subject', 'outcome_type', 'sources', 'expected'}
                or not case['subject'].startswith(('人工用例：', 'Artificial example: '))
                or case['outcome_type'] not in OUTCOME_LABELS or not 1 <= len(case['sources']) <= 4):
            raise ValueError('Evaluation requires bundled artificial input only.')
        ids = set()
        for item in case['sources']:
            if (set(item) != {'citation_id', 'kind', 'excerpt'} or not CITATION_ID.fullmatch(item['citation_id'])
                    or not item['citation_id'].startswith('K0000000000') or item['citation_id'] in ids
                    or item['kind'] not in ACTIONS or not 24 <= len(item['excerpt']) <= EXCERPT_LIMIT):
                raise ValueError('Invalid artificial source: ' + case['id'])
            ids.add(item['citation_id'])
        for expected in case['expected']:
            if not expected['anchor'] or expected['anchor'] not in expected['quote']:
                raise ValueError('Each expected move must have a concrete evidence anchor: ' + case['id'])
        validate_refinements(fixture_reply(case), payload_for(case))
    return cases


def assess(case, payload, response):
    gold = {move(row): row['anchor'] for row in case['expected']}
    result = {'id': case['id'], 'expected_moves': len(gold)}
    try:
        verified = validate_refinements(response, payload)
    except ValueError:
        return {**result, 'status': 'structure_rejected', 'anchored_moves': 0}
    actual = {(row['chapter'], raw['action'], row['citation_id']): row['quote']
              for row, raw in zip(verified, response['refinements'])}
    missing, unexpected = sorted(gold.keys() - actual.keys()), sorted(actual.keys() - gold.keys())
    weak = sorted(key for key in gold.keys() & actual.keys() if gold[key].casefold() not in actual[key].casefold())
    return {**result, 'status': 'quality_fail' if missing or unexpected or weak else 'pass',
            'anchored_moves': len(gold) - len(missing) - len(weak),
            'missing': missing, 'unexpected': unexpected, 'weak_quote': weak}


def evaluate(cases, provider):
    rows, stopped = [], False
    for case in cases:
        if stopped:
            rows.append({'id': case['id'], 'status': 'not_run', 'expected_moves': len(case['expected']), 'anchored_moves': 0})
            continue
        payload = payload_for(case)
        try:
            rows.append(assess(case, payload, provider(case, payload)))
        except AdviceProblem as exc:
            stopped = exc.status == 503
            rows.append({'id': case['id'], 'status': 'service_unavailable' if stopped else 'structure_rejected',
                         'expected_moves': len(case['expected']), 'anchored_moves': 0})
    counts = Counter(row['status'] for row in rows)
    abstention = [row for row in rows if not row['expected_moves']]
    return {'cases': rows, 'counts': dict(counts), 'summary': {
        'total': len(rows), 'passed': counts['pass'], 'expected_moves': sum(r['expected_moves'] for r in rows),
        'anchored_moves': sum(r['anchored_moves'] for r in rows), 'abstention_cases': len(abstention),
        'correct_abstentions': sum(row['status'] == 'pass' for row in abstention)}}


def exercise_grader(cases):
    by_id = {case['id']: case for case in cases}
    comparison = by_id['comparison-in-shared-conditions']
    baseline = fixture_reply(comparison)['refinements'][0]
    hard_negative = by_id['negated-baseline-is-not-a-baseline']
    tests = [
        ('unselected_source', comparison, {**baseline, 'evidence_id': 'S999'}, 'structure_rejected'),
        ('fabricated_quote', comparison, {**baseline, 'quote': '本节对比两种从未出现过的基线算法。'}, 'structure_rejected'),
        ('wrong_chapter', comparison, {**baseline, 'chapter': 'method', 'action': 'trace_inputs'}, 'structure_rejected'),
        ('free_form_results', comparison, {**baseline, 'text': '学生已经验证了所有结论。'}, 'structure_rejected'),
        ('negated_evidence', hard_negative, baseline, 'structure_rejected'),
    ]
    result = []
    for name, case, row, expected in tests:
        status = assess(case, payload_for(case), {'refinements': [row]})['status']
        result.append({'probe': name, 'expected': expected, 'actual': status, 'passed': expected == status})
    missing = assess(comparison, payload_for(comparison), {'refinements': []})['status']
    result.append({'probe': 'missing_expected_evidence', 'expected': 'quality_fail', 'actual': missing, 'passed': missing == 'quality_fail'})
    return result


def restrict_network(destination):
    allowed_host, allowed_port = destination[:2] if destination else (None, None)

    def guard(event, args):
        if event == 'socket.connect' and args[1][:2] != (allowed_host, allowed_port):
            raise RuntimeError('Connection outside the configured local test service is blocked.')
        if event == 'socket.getaddrinfo' and args[:2] != (allowed_host, allowed_port):
            raise RuntimeError('Lookup outside the configured local test service is blocked.')
        if event in {'socket.gethostbyname', 'socket.gethostbyaddr', 'socket.sendto'}:
            raise RuntimeError('External network access is disabled during outline evaluation.')

    sys.addaudithook(guard)


def run(mode, cases, destination, suite='acceptance'):
    if mode == 'local' and destination is None:
        return {'status': 'not_configured', 'mode': mode, 'model_quality': 'not_measured', 'evaluated_cases': 0}
    if mode == 'local':
        result = evaluate(cases, lambda _, payload: call_local_outline_model(destination, payload))
        counts = result['counts']
        if counts.get('service_unavailable'):
            result['model_quality'] = 'incomplete'
        else:
            result['model_quality'] = 'acceptance_passed' if result['summary']['passed'] == len(cases) else 'acceptance_failed'
        return {**result, 'status': 'service_unavailable' if counts.get('service_unavailable') else 'completed', 'mode': mode}
    report = {**evaluate(cases, lambda case, _: fixture_reply(case)), 'status': 'completed', 'mode': mode,
              'model_quality': 'not_measured'}
    if suite == 'acceptance':
        report['grader_probes'] = exercise_grader(cases)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=('fixture', 'local'), default='fixture')
    parser.add_argument('--suite', choices=CASE_SUITES, default='acceptance')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error('The report output must not already exist.')
    raw = CASE_SUITES[args.suite].read_bytes()
    cases = load_cases(raw)
    if args.suite == 'review-negatives' and any(not payload_for(case).get('review') for case in cases):
        raise ValueError('Each review negative must reach the semantic review step.')
    with Flask(__name__).app_context():
        destination = outline_model_destination() if args.mode == 'local' else None
        restrict_network(destination)
        report = run(args.mode, cases, destination, args.suite)
    report.update(suite=args.suite, cases_sha256=sha256(raw).hexdigest(), synthetic_only=True, writes_project_database=False)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    print(json.dumps({key: report[key] for key in ('status', 'mode', 'model_quality', 'summary') if key in report}))
    print('Report:', args.output.resolve())
    if report['status'] != 'completed':
        return 2
    return int(report['summary']['passed'] != len(cases) or any(not row['passed'] for row in report.get('grader_probes', ())))


if __name__ == '__main__':
    raise SystemExit(main())

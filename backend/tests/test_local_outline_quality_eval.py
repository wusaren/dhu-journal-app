import json
import unittest
from unittest.mock import Mock, patch

from scripts.evaluate_local_outline_quality import CASES, GAP_CASES, HOLDOUT_CASES, assess, evaluate, fixture_reply, load_cases, payload_for, run
from scripts.evaluate_real_catalog_outline import diagnose_reply, evaluate as evaluate_real, load_span_rubric, loopback_only, supports_span
from services.paper_outline_refinement import outline_model_payload
from services.writing_advice import AdviceProblem


class LocalOutlineQualityTests(unittest.TestCase):
    def setUp(self):
        self.cases = load_cases(CASES.read_bytes())

    def test_research_gap_suite_has_dedicated_positive_and_abstention_cases(self):
        cases = load_cases(GAP_CASES.read_bytes())
        result = run('fixture', cases, None, 'research-gap')
        self.assertEqual(result['summary'], {'total': 6, 'passed': 6, 'expected_moves': 3, 'anchored_moves': 3,
                                             'abstention_cases': 3, 'correct_abstentions': 3})
        self.assertTrue(all('identify_gap' not in payload_for(case)['actions'].get('background', {})
                            for case in cases if not case['expected']))

    def test_reference_fixtures_verify_the_grader_but_not_model_quality(self):
        result = run('fixture', self.cases, None)
        self.assertEqual(result['summary'], {'total': 11, 'passed': 11, 'expected_moves': 8, 'anchored_moves': 8,
                                             'abstention_cases': 4, 'correct_abstentions': 4})
        self.assertTrue(all(row['passed'] for row in result['grader_probes']))
        self.assertEqual(result['model_quality'], 'not_measured')

    def test_negated_evidence_is_blocked_while_weak_quotes_still_need_quality_assessment(self):
        row = next(case for case in self.cases if case['id'] == 'negated-baseline-is-not-a-baseline')
        negative = {'refinements': [{'chapter': 'evaluation', 'action': 'compare_baselines',
                                    'evidence_id': 'S01'}]}
        scored = assess(row, payload_for(row), negative)
        self.assertEqual(scored['status'], 'structure_rejected')
        self.assertEqual(payload_for(row)['actions'], {})
        first = self.cases[0]
        base = fixture_reply(first)['refinements'][0]
        alternate = {**first, 'sources': [{**first['sources'][0], 'excerpt': '本文对比现有方法，并记录原始观测。'}]}
        weak = assess(first, payload_for(alternate), {'refinements': [{**base, 'evidence_id': 'S01'}]})
        self.assertEqual(weak['status'], 'quality_fail')
        self.assertEqual(weak['weak_quote'], [('evaluation', 'compare_baselines', first['sources'][0]['citation_id'])])
        skipped = assess(first, payload_for(first), {'refinements': []})
        self.assertEqual(skipped['status'], 'quality_fail')
        self.assertEqual(len(skipped['missing']), 1)

    def test_proof_labels_are_never_sent_to_a_local_model(self):
        by_subject = {row['subject']: row for row in self.cases}
        destination = ('127.0.0.1', 11434, '/v1/chat/completions', 'synthetic')

        def respond(target, payload):
            self.assertEqual(target, destination)
            self.assertEqual(set(payload), {'subject', 'outcome_type', 'sources', 'actions'})
            self.assertTrue(all(set(source) == {'evidence_id', 'citation_id', 'kind', 'excerpt'} for source in payload['sources']))
            return fixture_reply(by_subject[payload['subject']])

        with patch('scripts.evaluate_local_outline_quality.call_local_outline_model', side_effect=respond) as model:
            result = run('local', self.cases, destination)
        self.assertEqual(model.call_count, len(self.cases))
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['summary']['passed'], len(self.cases))

    def test_not_configured_and_unavailable_never_count_as_abstention_or_success(self):
        with patch('scripts.evaluate_local_outline_quality.call_local_outline_model') as model:
            unconfigured = run('local', self.cases, None)
        model.assert_not_called()
        self.assertEqual(unconfigured['status'], 'not_configured')
        self.assertEqual(unconfigured['model_quality'], 'not_measured')
        provider = Mock(side_effect=AdviceProblem(503, 'local_outline_unavailable', 'Unavailable'))
        failed = evaluate(self.cases, provider)
        provider.assert_called_once()
        self.assertEqual(failed['counts'], {'service_unavailable': 1, 'not_run': len(self.cases) - 1})
        self.assertEqual(failed['summary']['correct_abstentions'], 0)

    def test_non_fixture_identity_is_rejected(self):
        raw = [{**self.cases[0], 'subject': 'A non-fixture subject'}]
        with self.assertRaises(ValueError):
            load_cases(json.dumps(raw))

    def test_holdout_stays_separate_and_preserves_supported_choices(self):
        holdout = load_cases(HOLDOUT_CASES.read_bytes())
        self.assertEqual(len(holdout), 6)
        self.assertFalse({row['id'] for row in self.cases} & {row['id'] for row in holdout})
        outcome = run('fixture', holdout, None, 'holdout')
        self.assertEqual(outcome['summary']['passed'], len(holdout))
        self.assertNotIn('grader_probes', outcome)
        for case in holdout:
            actions = payload_for(case)['actions']
            for row in case['expected']:
                self.assertIn(row['citation_id'], actions[row['chapter']][row['action']]['source_ids'])

    def test_real_pdf_diagnostics_do_not_allow_normalized_or_fabricated_quotes(self):
        source = {'citation_id': 'K123456789abc', 'kind': 'evaluation',
                  'excerpt': 'The study used the baseline on the same\nvalidation set.'}
        payload = outline_model_payload('Artificial subject', 'algorithm', [source])
        row = {'chapter': source['kind'], 'evidence_id': payload['sources'][0]['evidence_id'], 'action': 'compare_baselines'}
        self.assertEqual(diagnose_reply({'refinements': [row]}, payload), [])
        self.assertEqual(diagnose_reply({'refinements': [{**row, 'quote': source['excerpt'].replace('\n', ' ')}]}, payload), ['item_schema'])
        self.assertEqual(diagnose_reply({'refinements': [{**row, 'evidence_id': 'S99'}]}, payload), ['unknown_evidence_id'])

    def test_real_pdf_evaluation_blocks_sockets_outside_the_selected_model(self):
        guard = loopback_only('127.0.0.1', 11557)
        guard('socket.getaddrinfo', ('127.0.0.1', 11557))
        guard('socket.connect', (None, ('127.0.0.1', 11557)))
        with self.assertRaises(RuntimeError):
            guard('socket.connect', (None, ('127.0.0.1', 5000)))
        with self.assertRaises(RuntimeError):
            guard('socket.getaddrinfo', ('example.invalid', 443))

    def test_independent_pdf_audit_counts_missing_guide_candidates_without_bypassing_the_route(self):
        paper, digest, key = 'offline-paper', 'a' * 64, 'K' + '4' * 12
        case = {'id': 'independent-example', 'title': '如何写评价指标', 'outcome_type': 'algorithm',
                'expected': {'paper': paper}, 'sha256': digest,
                'sections': [{'id': key, 'page': 7, 'kind': 'evaluation', 'expected': ['define_metrics'], 'blocked': []}]}
        excerpt = {'resource_id': paper, 'sha256': digest,
                   'excerpt': '实验评价指标\n准确率指标定义为正确样本数量除以全部评测样本数量。'}
        module = 'scripts.evaluate_real_catalog_outline.'
        with patch(module + 'PaperReferenceIndex') as index, \
                patch(module + 'audit_citation', return_value={'kind': 'verbatim', 'pages': [7, 7]}), \
                patch(module + 'paper_writing_guide', return_value={'sections': []}), \
                patch(module + 'outline_model_destination', return_value=('127.0.0.1', 11557, '/v1/chat/completions', 'synthetic')), \
                patch(module + 'sys.addaudithook'), patch(module + 'refine_outline') as generate:
            index.return_value.excerpt.return_value = excerpt
            report = evaluate_real([case], allow_generation=True)
        generate.assert_not_called()
        [actual] = report['cases']
        self.assertEqual(actual['generation_status'], 'no_selectable_section')
        self.assertEqual(actual['unoffered_sections'], [key])
        self.assertEqual(actual['offline_shadow_supported_actions'], [(key, 'define_metrics')])
        self.assertEqual(actual['required_actions_reaching_model'], 0)
        self.assertFalse(actual['rubric_passed'])

    def test_span_rubric_requires_all_evidence_groups_in_the_actual_quote(self):
        citation = 'K' + '5' * 12
        cases = [{'id': 'case', 'sections': [{'id': citation, 'expected': ['define_metrics']}]}]
        label = [['PSNR', '峰值信噪比'], ['MSE', '均方误差'], ['除以', '之比']]
        rules = load_span_rubric(json.dumps({'case': {citation: {'define_metrics': label}}}), cases)
        groups = rules['case', citation, 'define_metrics']
        self.assertTrue(supports_span('ＰＳＮＲ 按像素峰值除以均方\n误差计算。', groups))
        self.assertFalse(supports_span('本实验列出 PSNR 和 MSE 两种度量。', groups))
        with self.assertRaises(ValueError):
            load_span_rubric(json.dumps({'case': {citation: {'follow_workflow': label}}}), cases)

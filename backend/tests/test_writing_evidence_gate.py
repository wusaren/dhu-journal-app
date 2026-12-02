"""Model-free regression tests for explicit PDF evidence requirements."""

import unittest

from scripts.evaluate_writing_evidence_gate import Passage, conditions_by_case, judge, passages
from services.writing_evidence import check_conditions, propose_conditions, validate_conditions
from services.writing_requirements import empty_fields


def sample(text, page=15, chapter='3', primary=True):
    return Passage(f'cite-{page}', 'Experiment', page, chapter, primary, text)


class WritingEvidenceGateTests(unittest.TestCase):
    def setUp(self):
        self.profile = conditions_by_case([{'cases': ['artificial'],
            'object': ['Robotic feeding assembly', ['feeding assembly']],
            'method': ['Tactile force control', ['force control']],
            'validation': ['Insertion trials', ['insertion trials']]}])['artificial']

    def test_direct_requires_core_co_occurrence_and_linked_validation(self):
        state, evidence, missing = judge([sample('The feeding assembly uses force control.'),
                                           sample('We ran insertion trials.', page=22)], self.profile)
        self.assertEqual(state, 'direct')
        self.assertFalse(missing)
        self.assertEqual(evidence['method'][0].citation_id, 'cite-15')
        self.assertEqual(evidence['validation'][0].citation_id, 'cite-22')

    def test_unlinked_matches_never_get_direct_status(self):
        cases = [
            [sample('This chapter is on feeding assembly.'), sample('It also discusses force control.', page=16),
             sample('We ran insertion trials.', page=17)],
            [sample('The feeding assembly uses force control.'), sample('We ran insertion trials.', page=60, chapter='7')],
        ]
        for units in cases:
            with self.subTest(units=units):
                state, _, missing = judge(units, self.profile)
                self.assertEqual(state, 'borrow')
                self.assertTrue(missing)

    def test_background_negation_and_cited_work_are_not_direct_evidence(self):
        statement = 'The feeding assembly uses force control and insertion trials.'
        self.assertEqual(judge([sample(statement, primary=False)], self.profile)[0], 'borrow')
        negated = sample('The feeding assembly exists. \u672a\u91c7\u7528 force control. We ran insertion trials.')
        state, evidence, missing = judge([negated], self.profile)
        self.assertEqual(state, 'borrow')
        self.assertNotIn('method', evidence)
        self.assertIn('Tactile force control', missing)
        excluded = sample('The feeding assembly exists. Force control was not tested. We ran insertion trials.'.lower())
        self.assertNotIn('method', judge([excluded], self.profile)[1])
        referred = sample('Earlier work et al. ran tests. Li et al used force control with feeding assembly.')
        self.assertEqual(judge([referred], self.profile)[0], 'no_match')

    def test_unrelated_validation_does_not_create_a_borrow_result(self):
        self.assertEqual(judge([sample('They ran insertion trials.')], self.profile)[0], 'no_match')

    def test_reference_pages_and_cover_are_not_verified_as_support(self):
        text = 'The feeding assembly uses force control and insertion trials.'
        inputs = [{'citation_id': key, 'section': section, 'text': text} for key, section in (
            ('cover', '\u6b63\u6587 \u00b7 \u7b2c1\u9875\u7b2c1\u884c'),
            ('refs', 'References \u00b7 \u7b2c80\u9875\u7b2c2\u884c'),
            ('background', '2.1 Related work \u00b7 \u7b2c10\u9875\u7b2c1\u884c'),
            ('experiment', '3.1 Experiment \u00b7 \u7b2c15\u9875\u7b2c2\u884c'))]
        evidence = list(passages(inputs))
        self.assertEqual([(row.citation_id, row.primary) for row in evidence], [('background', False), ('experiment', True)])

    def test_local_draft_splits_source_phrases_without_generating_synonyms(self):
        fields = {**empty_fields(), 'title': '用腕部惯性数据评估静止性手抖', 'direction': '必须有实机验证',
                  'requirements': '希望参考章节安排；而不使用手机录音。'}
        rows, limited = propose_conditions(fields)
        self.assertFalse(limited)
        self.assertEqual([(row['text'], row['kind'], row['mode']) for row in rows], [
            ('腕部惯性数据', 'method', 'required'), ('评估静止性手抖', 'object', 'required'),
            ('有实机验证', 'validation', 'required'), ('参考章节安排', 'other', 'preferred'), ('手机录音', 'other', 'excluded')])
        for row in rows:
            self.assertIn(row['text'], fields[row['source']])
            self.assertEqual(row['terms'], [row['text']])

    def test_unusable_anchor_and_exclusion_only_requests_are_rejected(self):
        row = {'text': '排除使用手机录音的资料', 'kind': 'method', 'mode': 'excluded', 'terms': ['手机录音']}
        with self.assertRaises(ValueError):
            validate_conditions([row])
        with self.assertRaises(ValueError):
            validate_conditions([{**row, 'mode': 'required', 'terms': []}])

    def test_no_substitute_statements_keep_the_actual_requirement(self):
        rows, _ = propose_conditions({**empty_fields(), 'requirements': '不以抓取成功率代替插接验证。'})
        self.assertEqual([(row['text'], row['mode'], row['kind']) for row in rows], [('插接验证', 'required', 'validation')])

    def test_colloquial_actions_are_preserved_but_not_prefilled_as_literal_terms(self):
        title = '机器人拿起物体并投到指定区域'
        rows, _ = propose_conditions({**empty_fields(), 'title': title})
        self.assertEqual([(row['text'], row['kind'], row['mode'], row['terms']) for row in rows], [
            ('机器人拿起物体', 'object', 'required', []), ('投到指定区域', 'method', 'required', [])])
        title = '只给几张圈好对象的示例图，分割没见过的同类物体'
        rows, _ = propose_conditions({**empty_fields(), 'title': title})
        self.assertEqual([(row['text'], row['kind'], row['terms']) for row in rows], [(title, 'object', [])])
        ordered = '先采集信号再验证设备状态'
        rows, _ = propose_conditions({**empty_fields(), 'title': ordered})
        self.assertEqual([(row['text'], row['terms']) for row in rows], [(ordered, [])])

    def test_individual_labeling_stays_a_pending_method_without_expanding_exclusions(self):
        rows, _ = propose_conditions({**empty_fields(), 'title': '在三维图里给每片叶子编号',
                                      'requirements': '不要为每个样本标号'})
        self.assertEqual([(row['text'], row['kind'], row['mode'], row['terms']) for row in rows], [
            ('在三维图里给每片叶子编号', 'method', 'required', []),
            ('为每个样本标号', 'other', 'excluded', ['为每个样本标号'])])

    def test_nominal_methods_and_explicit_exclusion_override_are_kept(self):
        rows, _ = propose_conditions({**empty_fields(), 'title': '基于边缘计算的图像识别',
                                      'requirements': '不参考边缘计算，云端部署；必须验证端侧延迟'})
        self.assertEqual([(row['text'], row['mode'], row['terms']) for row in rows], [
            ('边缘计算', 'excluded', ['边缘计算']), ('图像识别', 'required', ['图像识别']),
            ('云端部署', 'excluded', ['云端部署']), ('验证端侧延迟', 'required', ['验证端侧延迟'])])

    def test_separate_explicit_conflicting_priorities_are_not_silently_dropped(self):
        rows, _ = propose_conditions({**empty_fields(), 'requirements': '需要惯性数据；不要使用惯性数据'})
        self.assertEqual([(row['text'], row['mode']) for row in rows], [('惯性数据', 'required'), ('惯性数据', 'excluded')])
        with self.assertRaises(ValueError):
            validate_conditions([{key: value for key, value in row.items() if key != 'source'} for row in rows])

    def test_generic_validation_alone_does_not_recommend_a_paper(self):
        rows = [{'text': 'Run trials', 'mode': 'required', 'kind': 'validation', 'terms': ['insertion trials']}]
        state, checks, reason = check_conditions([sample('We ran insertion trials.')], rows)
        self.assertEqual((state, reason), ('no_match', 'topic_unverified'))
        self.assertEqual(checks[0]['status'], 'supported')

    def test_decision_reasons_distinguish_missing_and_unlinked_evidence(self):
        rows = [{'text': term, 'kind': kind, 'mode': 'required', 'terms': [term]} for kind, term in (
            ('object', 'feeding assembly'), ('method', 'force control'), ('validation', 'insertion trials'))]
        anchor = sample('The feeding assembly uses force control.')
        trials = sample('We ran insertion trials.', page=60, chapter='7')
        cases = [
            ([anchor, sample(trials.text, primary=False)], rows, 'required_unverified'),
            ([sample('The feeding assembly exists.'), sample('We use force control.', page=16), trials], rows, 'core_not_co_located'),
            ([anchor, trials], rows, 'required_not_linked'),
            ([anchor, trials], [{**row, 'mode': 'preferred'} for row in rows], 'no_required_core'),
        ]
        for units, conditions, expected in cases:
            with self.subTest(reason=expected):
                state, checks, reason = check_conditions(units, conditions)
                self.assertEqual((state, reason), ('borrow', expected))
                if expected == 'required_unverified':
                    self.assertEqual(checks[-1]['status'], 'background_only')

    def test_direct_trace_returns_actual_alias_from_linked_location(self):
        rows = [
            {'text': 'Feeding assembly', 'kind': 'object', 'mode': 'required', 'terms': ['feeding assembly']},
            {'text': 'Insertion experiment', 'kind': 'validation', 'mode': 'required', 'terms': ['insertion experiment', 'insertion trials']},
        ]
        units = [sample('We ran an insertion experiment.', page=5, chapter='1'), sample('The feeding assembly is used for alignment.'),
                 sample('We ran insertion trials.', page=16)]
        state, checks, reason = check_conditions(units, rows)
        self.assertEqual((state, reason), ('direct', 'linked_required'))
        self.assertEqual((checks[1]['matched_term'], checks[1]['citation_id']), ('insertion trials', 'cite-16'))


if __name__ == '__main__':
    unittest.main()

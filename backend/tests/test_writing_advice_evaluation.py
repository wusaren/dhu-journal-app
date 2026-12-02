"""Review metrics must not present keyword coverage as semantic citation validation."""

import unittest
from agent.writing_advice_evaluation import guidance_cases, artificial_reference_sections, evidence_sheet, comparison, contract_diagnostics, render_review
from tests.test_writing_advice import fake_model


def payload(case, sources=None):
    return {'fields': case['fields'], 'sources': sources or []}


class WritingAdviceEvaluationTests(unittest.TestCase):
    def test_same_topic_differs_only_in_outcome(self):
        cases = guidance_cases()
        values = [{key: value for key, value in case['fields'].items() if key != 'outcome_type'} for case in cases[:4]]
        self.assertTrue(all(value == values[0] for value in values))
        self.assertEqual(len(cases), 5)
        self.assertFalse(cases[-1]['requires_reference'])

    def test_corpus_is_explicitly_artificial_and_outcome_specific(self):
        for outcome in ('application', 'algorithm', 'hybrid'):
            sections = artificial_reference_sections(outcome)
            self.assertIn('人工', sections[-1][1]); self.assertIn('不是正式优秀论文', sections[-1][1])
        self.assertIn('消融', str(artificial_reference_sections('algorithm')))
        self.assertIn('平台集成', str(artificial_reference_sections('hybrid')))

    def test_empty_reference_is_uncited_and_requires_semantic_review(self):
        case = guidance_cases()[-1]; value = payload(case)
        sheet = evidence_sheet(case, value, fake_model(value)['advice'])
        self.assertTrue(sheet['automated_checks_passed'])
        self.assertEqual(sheet['semantic_review_status'], 'requires_review')
        self.assertNotIn('semantic_checks_passed', sheet)

    def test_expected_reference_does_not_pass_with_empty_citations(self):
        case = guidance_cases()[0]; value = payload(case)
        sheet = evidence_sheet(case, value, fake_model(value)['advice'])
        self.assertFalse(sheet['automated_checks_passed'])

    def test_valid_id_does_not_claim_semantic_entailment(self):
        case = guidance_cases()[0]
        source = dict(citation_id='K' + '1' * 12, resource_id='artificial-paper', sha256='1' * 64,
            title='人工论文', source='人工资料', version='人工版', scope='参考论文，不是强制规范', section='系统设计',
            excerpt='人工参考只描述预约平台的业务设计，不含学校篇幅要求。', content_kind='paper_reference',
            version_status='reference', excerpt_truncated=False)
        value = payload(case, [source]); advice = fake_model(value)['advice']
        # Deliberately unsupported content with an existing ID remains a review item.
        advice['suggestions'][0]['text'] = '学校规定论文必须写满八万字。'
        sheet = evidence_sheet(case, value, advice)
        self.assertTrue(sheet['automated_checks_passed'])
        self.assertEqual(sheet['semantic_review_status'], 'requires_review')
        cited = next(item for item in sheet['items_with_source_text'] if item['citations'])
        self.assertEqual(cited['citations'][0]['excerpt'], source['excerpt'])
        self.assertIn('八万', cited['text'])
        self.assertEqual(cited['relationship'], 'inspiration_only')
        self.assertTrue(sheet['evidence_quotes_verified'])
        self.assertFalse(sheet['proposal_entailment_verified'])

    def test_unknown_citations_still_rejected(self):
        case = guidance_cases()[0]; value = payload(case); advice = fake_model(value)['advice']
        advice['outline'][0]['citation_ids'] = ['K' + '0' * 12]
        with self.assertRaises(ValueError): evidence_sheet(case, value, advice)

    def test_inline_citation_failure_is_diagnosed_without_repair(self):
        case = guidance_cases()[0]; case['payload'] = payload(case)
        advice = fake_model(case['payload'])['advice']; advice['summary'] = '来源 K000000000000'
        case['raw_model_reply'] = advice
        result = contract_diagnostics(case)
        self.assertEqual(result['status'], 'rejected')
        self.assertEqual(result['reason'], 'Unstructured citation in guidance')
        self.assertIn('K000000000000', case['raw_model_reply']['summary'])

    def test_identical_outline_is_reported_not_a_quality_score(self):
        cases = guidance_cases()[:3]
        for case in cases: case['result'] = fake_model(payload(case))
        result = comparison(cases)
        self.assertTrue(result['all_three_results_present']); self.assertFalse(result['outlines_are_not_identical'])

    def test_different_titles_do_not_claim_semantic_success(self):
        cases = guidance_cases()[:3]
        for case in cases:
            case['result'] = fake_model(payload(case)); case['result']['advice']['outline'][0]['title'] = case['id']
        result = comparison(cases)
        self.assertTrue(result['outlines_are_not_identical'])
        self.assertIn('不证明', result['note'])

    def test_review_document_contains_inputs_and_pending_rubric(self):
        cases = guidance_cases(); cases[-1]['payload'] = payload(cases[-1])
        cases[-1]['result'] = fake_model(cases[-1]['payload'])
        cases[-1]['review'] = evidence_sheet(cases[-1], cases[-1]['payload'], cases[-1]['result']['advice'])
        document = render_review(cases[-1:], {'mode': 'offline_test'})
        self.assertIn('不能代替引用语义审查', document); self.assertIn('内容审查问题', document)
        self.assertIn('无可用参考资料', document)


if __name__ == '__main__':
    unittest.main()

"""Verbatim evidence is independently checkable; linked model proposals are not certified facts."""

from copy import deepcopy
import json
import unittest
from agent.writing_advice_contract import AdviceSchemaMismatch, parse_advice, parse_generated_advice
from tests.test_writing_advice import fake_model, legacy_fake_model
from services.writing_requirements import empty_fields


def artificial_payload():
    texts = ['人工论文讨论预约平台的设计与场景验证，不提供真实实验数值。',
             '另一人工论文分析排序算法的比较基线与复杂度。']
    sources = [dict(citation_id='K' + str(index) * 12, resource_id='artificial-' + str(index), sha256=str(index) * 64,
        title='人工参考论文', source='人工验证资料', version='人工版', scope='参考论文，不是学校规范', section='摘要',
        excerpt=text, content_kind='paper_reference', version_status='reference', excerpt_truncated=False)
        for index, text in enumerate(texts, 1)]
    return {'fields': {**empty_fields(), 'title': '图书预约研究'}, 'sources': sources}


class WritingEvidenceContractTests(unittest.TestCase):
    def setUp(self):
        self.payload = artificial_payload(); self.advice = fake_model(self.payload)['advice']

    def test_v2_roundtrip_preserves_quotes_and_separate_proposals(self):
        parsed = parse_generated_advice(json.dumps(self.advice, ensure_ascii=False), self.payload)
        self.assertEqual(parsed, self.advice)
        self.assertEqual(parsed['evidence'][0]['quote'], self.payload['sources'][0]['excerpt'])
        self.assertTrue(all(row['citation_ids'] == [] for row in parsed['outline'] + parsed['suggestions']))
        self.assertEqual(parsed['suggestions'][0]['evidence_ids'], ['E1'])

    def test_rewording_negation_is_rejected(self):
        self.advice['evidence'][0]['quote'] = '人工论文讨论预约平台的设计与场景验证，不使用真实实验数据。'
        with self.assertRaisesRegex(ValueError, 'not verbatim'): parse_generated_advice(self.advice, self.payload)

    def test_noncontiguous_quote_is_not_repaired(self):
        self.advice['evidence'][0]['quote'] = '人工论文讨论预约平台，不提供真实实验数值。'
        with self.assertRaises(ValueError): parse_generated_advice(self.advice, self.payload)

    def test_wrong_source_cannot_support_a_quote_from_another_paper(self):
        self.advice['evidence'][0]['citation_id'] = self.payload['sources'][1]['citation_id']
        with self.assertRaisesRegex(ValueError, 'not verbatim'): parse_generated_advice(self.advice, self.payload)

    def test_unknown_source_rejected(self):
        self.advice['evidence'][0]['citation_id'] = 'K' + '9' * 12
        with self.assertRaises(ValueError): parse_generated_advice(self.advice, self.payload)

    def test_empty_short_oversized_or_typed_quotes_rejected(self):
        for quote in ('', '预约', '人' * 321, None, ['文字']):
            value = deepcopy(self.advice); value['evidence'][0]['quote'] = quote
            with self.assertRaises(ValueError, msg=str(quote)): parse_generated_advice(value, self.payload)

    def test_short_complete_source_is_allowed(self):
        self.payload['sources'][0]['excerpt'] = '论文结构'
        self.advice['evidence'][0]['quote'] = '论文结构'
        self.assertEqual(parse_generated_advice(self.advice, self.payload)['evidence'][0]['quote'], '论文结构')

    def test_duplicate_quote_or_id_rejected(self):
        for change in ('same', 'same_id', 'same_quote'):
            value = deepcopy(self.advice)
            entry = deepcopy(value['evidence'][0])
            if change == 'same_id': entry.update(citation_id=self.payload['sources'][1]['citation_id'], quote=self.payload['sources'][1]['excerpt'])
            elif change == 'same_quote': entry['id'] = 'E2'
            value['evidence'].append(entry)
            with self.assertRaises(ValueError): parse_generated_advice(value, self.payload)

    def test_missing_or_duplicate_basis_rejected(self):
        for ids in (['E8'], ['E1', 'E1'], ['K' + '1' * 12], [1], 'E1'):
            value = deepcopy(self.advice); value['suggestions'][0]['evidence_ids'] = ids
            with self.assertRaises(ValueError): parse_generated_advice(value, self.payload)

    def test_new_proposal_cannot_claim_a_direct_source_citation(self):
        self.advice['outline'][0]['citation_ids'] = [self.payload['sources'][0]['citation_id']]
        with self.assertRaisesRegex(ValueError, 'cannot carry direct'): parse_generated_advice(self.advice, self.payload)

    def test_model_cannot_assign_verified_status_or_source_classification(self):
        for key, value in (('verified', True), ('source_kind', 'school_requirement'), ('offset', 0)):
            advice = deepcopy(self.advice); advice['evidence'][0][key] = value
            with self.assertRaises(ValueError): parse_generated_advice(advice, self.payload)

    def test_quote_does_not_make_a_bad_proposal_semantically_verified(self):
        self.advice['suggestions'][0]['text'] = '学校要求论文必须写满八万字。'
        parsed = parse_generated_advice(self.advice, self.payload)
        self.assertEqual(parsed['suggestions'][0]['citation_ids'], [])
        self.assertNotIn('verified', parsed['suggestions'][0])

    def test_legacy_history_stays_byte_equivalent_but_cannot_be_new_output(self):
        legacy = legacy_fake_model(self.payload)['advice']
        self.assertEqual(parse_advice(legacy, self.payload), legacy)
        with self.assertRaises(AdviceSchemaMismatch): parse_generated_advice(legacy, self.payload)

    def test_v2_cannot_be_downgraded_or_use_unknown_version(self):
        for version in (1, 3, 2.0, '2', True):
            value = deepcopy(self.advice); value['schema_version'] = version
            with self.assertRaises(ValueError): parse_advice(value, self.payload)

    def test_no_source_cannot_have_evidence(self):
        self.payload['sources'] = []
        with self.assertRaises(ValueError): parse_generated_advice(self.advice, self.payload)
        advice = fake_model(self.payload)['advice']
        self.assertEqual(parse_generated_advice(advice, self.payload)['evidence'], [])

    def test_invalid_quote_has_no_fuzzy_or_whitespace_join_fallback(self):
        self.advice['evidence'][0]['quote'] = self.payload['sources'][0]['excerpt'].replace('，', '\n')
        with self.assertRaises(ValueError): parse_generated_advice(self.advice, self.payload)


if __name__ == '__main__':
    unittest.main()

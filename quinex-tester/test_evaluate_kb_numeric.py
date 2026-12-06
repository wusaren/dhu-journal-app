from copy import deepcopy
from unittest import TestCase

from candidate_extractors import adapt_chinese
from evaluate_kb_numeric import blind_review, inputs, score
from table_comparison import compare_tables


class BenchmarkScoringTests(TestCase):
    def setUp(self):
        text = '甲的准确率比乙提高了5个百分点。'
        self.p = dict(alias='T01',topic='测试',sha256='1'*64,
                      passages=[dict(page=2,section='摘要',text=text)],
                      tables=[dict(page=6,caption='表1',grid=[['模型','准确率（%）'],['甲','84'],['乙','80']])],
                      cases=[dict(passage=1,table=1,literal='5个百分点',cells=[[2,2],[3,2]],
                                  gold='inconsistent',why='独立初标')])
        abstract,tails,windows,source = inputs(self.p)
        self.items = adapt_chinese(abstract,{})['items']
        self.findings = compare_tables(source,windows,self.items,abstract,(tails,''))['findings']

    def test_positive_control_requires_verdict_and_both_cells(self):
        case, = self.p['cases']
        result = score(self.p,case,self.findings,self.items)
        self.assertTrue(result['correct'])
        self.assertTrue(result['candidate'])
        self.assertFalse(score(self.p,{**case,'gold':'consistent'},self.findings,self.items)['correct'])
        self.assertFalse(score(self.p,{**case,'cells':case['cells'][::-1]},self.findings,self.items)['correct'])
        findings = deepcopy(self.findings)
        findings[0]['baseline_comparison']['claim_offset'] += 1
        self.assertEqual(score(self.p,case,findings,self.items)['predicted'],'no_verdict')

    def test_abstention_is_not_a_correct_review_or_a_mismatch(self):
        case, = self.p['cases']
        result = score(self.p,{**case,'gold':'review'},[],self.items)
        self.assertEqual(result['predicted'],'no_verdict')
        self.assertFalse(result['correct'])
        self.assertEqual(score(self.p,case,2*self.findings,self.items)['predicted'],'ambiguous_output')

    def test_gold_never_changes_detector_input_or_blind_answers(self):
        other = deepcopy(self.p)
        other['cases'][0].update(gold='review',why='不应泄漏的复核意见',cells=[[3,2]])
        self.assertEqual(inputs(self.p),inputs(other))
        self.assertEqual(blind_review({'papers':[self.p]}),blind_review({'papers':[other]}))
        self.assertNotIn('不应泄漏',blind_review({'papers':[other]}))

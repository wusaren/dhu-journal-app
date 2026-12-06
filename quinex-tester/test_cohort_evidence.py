from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from candidate_extractors import adapt_chinese
from numeric_pipeline import compare_texts
from test_conclusion_levels import check, table


class CohortMeanTests(TestCase):
    def setUp(self):
        self.t = table([['方法','物品放置数（个）','准确率（%）'],
                        ['NetB','21','85.00'],['NetA','18.25','78.30']],
                       '表2 方法对比（D-7数据集，64条序列）',
                       before='基本视觉方法（NetB）用作对照。视觉方法（NetA）为本文方法。')
        self.claim = '视觉方法于D-7数据集的64条测试序列中，平均放置物品数量是18.25件。'
        self.setup = '各方法的测试使用的是D-7数据集。测试集中一共有64条序列。'
        self.topic = '其一，视觉扩展方法完成了部署。系统通过相机收集数据。'
        self.values = '在总计64条测试序列当中，平均放置了18.25个物品，准确率达到了78.30%。'
        self.ref = '其中视觉方法于64条测试序列上平均准确率能够达到78.30%。'

    def findings(self,claim=None,t=None,setup=None,topic=None,values=None,ref=None):
        ctx = {1:[('设置',self.setup if setup is None else setup),
                  ('结果', (self.topic if topic is None else topic)+(self.values if values is None else values)),
                  ('实验小结',self.ref if ref is None else ref)]}
        return check(claim or self.claim,t or self.t,context=ctx)['findings']

    def test_confirm_mean_and_keep_independent_evidence(self):
        r, = self.findings()
        self.assertEqual((r['row'],r['column'],r['status']),(3,2,'exact_match'))
        for word in ('测试集中一共有64条序列','平均放置了18.25个物品','平均准确率能够达到78.30%','NetA'):
            self.assertIn(word,r['conclusion_binding']['aggregation'])

    def test_does_not_use_target_value_to_select_the_row(self):
        bad, = self.findings(claim=self.claim.replace('18.25','21'))
        self.assertEqual((bad['group'],bad['status'],bad['diff']),('NetA','numeric_mismatch',-2.75))
        ambiguous = deepcopy(self.t)
        ambiguous['grid'][1][2]='78.304'
        self.assertFalse(self.findings(t=ambiguous))
        ambiguous['grid'][1][2]='--'
        self.assertFalse(self.findings(t=ambiguous))

    def test_cohort_must_be_the_complete_same_test_set(self):
        for args in [dict(setup=''),dict(setup=self.setup.replace('64','164')),
                     dict(setup=self.setup+self.setup.replace('64','32')),
                     dict(setup=self.setup.replace('D-7','D-71')),
                     dict(values=self.values.replace('总计','前')),dict(ref=self.ref.replace('64','63')),
                     dict(ref=self.ref.replace('于64','于D-8数据集的64')),
                     dict(values=self.values.replace('在总计','在D-8数据集的总计'))]:
            with self.subTest(args=args):
                self.assertFalse(self.findings(**args))

    def test_same_number_in_wrong_or_unknown_context_is_not_proof(self):
        for args in [dict(ref=''),dict(ref=self.ref.replace('视觉方法','基本视觉方法')),
                     dict(ref=self.ref+self.ref.replace('视觉方法','基本视觉方法')),
                     dict(ref=self.ref+self.ref.replace('78.30','80.0')),
                     dict(topic=''),dict(topic='其一，另一模型完成了评估。'),
                     dict(topic=self.topic.replace('视觉扩展方法','基本视觉方法')),
                     dict(topic=self.topic.replace('系统通过相机收集数据','系统采用对照模型进行测试')),
                     dict(values=self.values.replace('平均放置','总共放置')),
                     dict(values=self.values.replace('物品','箱子')),
                     dict(values=self.values.replace('18.25','19')),
                     dict(values=self.values+self.topic+self.values.replace('18.25','19'))]:
            with self.subTest(args=args):
                self.assertFalse(self.findings(**args))

    def test_local_paper_pipeline_can_read_evidence_but_not_borrow_it_from_tail(self):
        def run(body, tail):
            text = ('摘要\n本文介绍检测方法。\n关键词：检测\n2 实验设置\n'+self.setup+
                    '\n3 实验结果\n'+self.t['caption']+'\n'+body+'\n4 结论\n'+self.claim+'\n参考文献\n'+tail)
            with patch('numeric_pipeline.extract_candidates',side_effect=lambda texts,_:[adapt_chinese(t,{}) for t in texts]):
                r = compare_texts(dict(language='zh',paperText=text,wordTables=dict(entries=[
                    dict(self.t,table=1,anchor=text.index('表2'))],overflow=False)))
            return r['table_comparison']['findings']
        proof = '\n'.join([self.topic,self.values,self.ref])
        r, = run(proof,'')
        self.assertEqual((r['group'],r['claim_source']['value']),('NetA','18.25件'))
        self.assertFalse(run(self.topic+self.values,self.ref))

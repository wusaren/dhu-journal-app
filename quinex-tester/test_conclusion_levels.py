from unittest import TestCase
from unittest.mock import patch

from candidate_extractors import adapt_chinese
from numeric_pipeline import compare_texts
from table_comparison import compare_tables


def table(rows, caption, before='', after=''):
    return dict(grid=rows,caption=caption,before=before,after=after)


def check(claim, *tables, context=None):
    entries = [dict(t,table=i,anchor=i) for i,t in enumerate(tables,1)]
    return compare_tables(dict(overflow=False,entries=entries),[(1,50,'结果')],[],'',
                          ([('主要结论',120,claim)],''),model_context=context)


class TerminalLevelTests(TestCase):
    def setUp(self):
        self.g = table([['模型','测试集MAE','测试集R²','测试集RMSE'],
                        ['Baseline','3.5','0.81','4.5'],['Refined','3.1','0.92','4.2']],
                       '表2 标准数据集下模型在测试集上的性能',before='经优化的网络模型（Refined）用于评价。')
        self.claim = '结果表明：经优化的网络在标准测试集上取得了R²=0.81、RMSE=4.2、MAE=3.1的最优性能，优于Baseline（R²=0.81）。'
        self.pack = table([['方法','空间利用率（%）','物品放置数（个）'],['BasicNet','82','11.1'],['OptNet','75','10.2']],
                          '表3 对比（D-3数据集，80条序列）',
                          before='初始方法（BasicNet），即本文所复现的方案。视觉方法（OptNet）用于对照。')
        self.mean = '视觉方法于D-3数据集的80条测试序列中，平均空间利用率为82%，平均放置物品数量是10.2件。'

    def test_named_group_bracket_and_offsets_no_numeric_row_selection(self):
        out = check(self.claim,self.g)
        fs = out['findings']
        self.assertEqual([(f['row'],f['column'],f['status']) for f in fs],
                         [(3,3,'numeric_mismatch'),(3,4,'exact_match'),(3,2,'exact_match'),(2,3,'exact_match')])
        self.assertEqual(out['conclusion_scope']['recognized'],4)
        for f in fs:
            s = f['claim_source']
            self.assertEqual(self.claim[s['start']-120:s['end']-120],s['value'])
            self.assertNotIn('abstract_value',f)
        self.assertIn('refined',fs[0]['conclusion_binding']['model'])

    def test_unmapped_ambiguous_negated_or_other_condition_rejected(self):
        for t in [dict(self.g,before=''),dict(self.g,before='经优化的网络模型（Refined）。经优化的网络模型（Baseline）。'),
                  dict(self.g,caption='表1 标准数据集在训练集上的性能'),
                  dict(self.g,grid=[row+['设备' if i==0 else 'A'] for i,row in enumerate(self.g['grid'])])]:
            self.assertFalse(check(self.claim,t)['findings'])
        self.assertFalse(check(self.claim,self.g,self.g)['findings'])
        self.assertFalse(check(self.claim.replace('标准测试集','增强测试集'),self.g)['findings'])
        self.assertFalse(check('预计'+self.claim,self.g)['findings'])

    def test_replication_role_requires_an_affirmative_definition(self):
        claim = '在D-3数据集上的复现结果（空间利用率75%）与参考结果一致。'
        f, = check(claim,self.pack)['findings']
        self.assertEqual((f['group'],f['status']),('BasicNet','numeric_mismatch'))
        for before in ['初始方法（BasicNet）只是基线。',self.pack['before']+'另一方法（OptNet），即本文所复现的另一方案。']:
            self.assertFalse(check(claim,dict(self.pack,before=before))['findings'])
        self.assertFalse(check(claim,dict(self.pack,caption='表4（D-30数据集）'))['findings'])
        self.assertFalse(check(claim,dict(self.pack,caption='表4（D-3数据集和D-4数据集）'))['findings'])

    def test_means_bound_to_method_scope_metric_and_population(self):
        proof = '视觉方法于D-3数据集的80条测试序列上平均空间利用率为该指标。'
        out = check(self.mean,self.pack,context={1:[('结果正文',proof)]})
        f, = out['findings']
        self.assertEqual((f['row'],f['column'],f['status']),(3,2,'numeric_mismatch'))
        self.assertTrue(any('平均口径未核实' in n for n in out['notices']))
        for false in [proof.replace('80','81'),proof.replace('D-3','D-4'),proof.replace('视觉方法','基本视觉方法')]:
            self.assertFalse(check(self.mean,self.pack,context={1:[('结果正文',false)]})['findings'])
        g = [list(r) for r in self.pack['grid']]
        g[0][2]='平均物品放置数（个）'
        g[2][2]='10.2个'
        f, = check(self.mean,dict(self.pack,grid=g))['findings']
        self.assertEqual((f['group'],f['claim_source']['value'],f['status']),('OptNet','10.2件','exact_match'))
        self.assertFalse(check(self.mean.replace('80条','180条'),dict(self.pack,grid=g))['findings'])

    def test_product_context_not_from_abstract_conclusion_or_back_matter(self):
        alias = '经优化的网络模型（Refined）用于评价。'
        def product(before,after):
            text = '摘要\n'+alias+'\n关键词：网络\n2 实验设置\n'+before+'\n3 实验结果\n表2 标准数据集测试集\n4 结论\n'+self.claim+'\n参考文献\n'+after
            entry = dict(self.g,before='',table=1,anchor=text.index('表2'))
            with patch('numeric_pipeline.extract_candidates',side_effect=lambda texts,_:[adapt_chinese(t,{}) for t in texts]):
                return compare_texts(dict(language='zh',paperText=text,wordTables=dict(entries=[entry],overflow=False)))
        self.assertFalse(product('未说明命名。',alias)['table_comparison']['findings'])
        out = product(alias,'')
        self.assertEqual(len(out['table_comparison']['findings']),4)
        self.assertNotIn('definition_range',out['sections'])

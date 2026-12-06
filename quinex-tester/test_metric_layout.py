from unittest import TestCase

from candidate_extractors import adapt_chinese
from table_comparison import compare_tables


def run(text, grid, caption='', before='', after='', other=None):
    entries = [dict(table=1,anchor=1,grid=grid,caption=caption,before=before,after=after)]
    if other:
        entries.append(dict(table=2,anchor=2,grid=other))
    return compare_tables(dict(entries=entries,overflow=False),[(1,3,'实验结果')],
                          adapt_chinese(text,{})['items'],text)['findings']


class TableAxesTests(TestCase):
    def test_row_label_and_fraction_scale_are_not_matched_by_number(self):
        g = [['指标','备注','数值'],['阅读均分','A','4.10/5'],['口语均分','B','3.80/5']]
        r, = run('口语均分为4.10/5。',g)
        self.assertEqual((r['layout_kind'],r['row'],r['column'],r['status']),('rows',3,3,'numeric_mismatch'))
        self.assertFalse(run('口语均分为3.80/10。',g))
        self.assertFalse(run('口语均分为3.80/5。',g+[g[-1]]))
        self.assertFalse(run('口语均分为3.80/5。',g,other=g))

    def test_statistic_and_denominator_require_evidence(self):
        g = [['评价维度','最低分','平均分'],['表达','2','3.8']]
        self.assertFalse(run('表达维度为3.8/5。',g,'表2 平均分表'))
        r, = run('表达维度为3.8/5。',g,'表2 平均分表','表达平均分为3.8/5。')
        self.assertEqual((r['row'],r['column']), (2,3))
        self.assertFalse(run('表达维度为3.8/5。',g,'表2 平均分表','表达平均分为3.8/5。表达平均分为7.6/10。'))

    def test_transposed_grid_uses_row_metric_and_named_column(self):
        grid = [['Model','方法甲','方法乙'],['Recall (%)','83','92'],['Precision (%)','92','83']]
        r, = run('方法甲的召回率为92%。',grid)
        self.assertEqual((r['layout_kind'],r['row'],r['column'],r['status']),('transposed',2,2,'numeric_mismatch'))
        self.assertFalse(run('方法甲的召回率为83%以上。',grid))

    def test_caption_metric_and_dataset_identify_cell_even_when_values_repeat(self):
        g = [['配置','DB1','说明','DB2'],['完整模型','94%','保留','85%'],['精简模型','85%','保留','94%']]
        ctx = '比较DB1数据集和DB2数据集。'
        r, = run('本文模型在DB2数据集上的准确率为94%。',g,'表8 不同配置（准确率）',ctx)
        self.assertEqual((r['layout_kind'],r['row'],r['column'],r['diff']),('caption',2,4,-9))
        for title in ['实验结果','表8 不同配置（召回率）','表8 不同配置（准确率和召回率）']:
            self.assertFalse(run('本文模型在DB2数据集上的准确率为94%。',g,title,ctx))
        self.assertFalse(run('本文模型在DB2数据集上的准确率为94%。',g+[['本文方法','95%','保留','95%']],
                             '表8（准确率）',ctx))
        self.assertFalse(run('本文模型在DB2数据集上的准确率为94%。',
                             [r+['种子' if i==0 else '7'] for i,r in enumerate(g)],'表8（准确率）',ctx))

    def test_other_outcomes_do_not_block_but_conditions_do(self):
        g = [['模型变体','Test Loss','备注','Test AUC'],['线性模型','0.50','未校准','0.918'],
             ['完整模型','0.30','已校准','0.923']]
        claim = '本文模型在测试集上的AUC为0.92。'
        r, = run(claim,g)
        self.assertEqual((r['row'],r['column'],r['status'],r['diff']), (3,4,'rounded_match',0.003))
        for claim2 in ['本文模型在验证集上的AUC为0.92。','本文模型的AUC为0.92。',
                       '在训练集上，本文模型在测试集上的AUC为0.92。','本文模型在测试集上的AUC提升为0.92。']:
            self.assertFalse(run(claim2,g))
        self.assertFalse(run(claim,[r+['设备' if i==0 else 'CPU'] for i,r in enumerate(g)]))
        self.assertFalse(run(claim,g,other=[['模型','测试集AUC','工况'],['完整模型','0.92','低负载']]))

    def test_existing_match_survives_unrelated_note_and_bounded_unknowns_stay_open(self):
        g = [['模型','召回率（%）','备注','Test Loss'],['网络甲','88','包含增强','0.2']]
        r, = run('网络甲的召回率为88%。',g)
        self.assertEqual((r['row'],r['column'],r['status']),(2,2,'exact_match'))
        self.assertFalse(run('网络甲的召回率为88%以上。',g))

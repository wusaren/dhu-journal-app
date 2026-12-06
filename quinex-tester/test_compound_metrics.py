from unittest import TestCase

from candidate_extractors import adapt_chinese
from table_comparison import compare_tables


class CompoundMetricTests(TestCase):
    explicit = 'GRU在测试集上的准确率达到84.25%，宏平均F1值达到0.875。'
    implicit = '实验结果表明，GRU的表现优于CNN，最终模型在测试集上的准确率达到84.25%，宏平均F1值达到0.875。'
    cell = 'Macro-F1 为 0.875，accuracy：84.25％'
    header = ['编号','测试内容','测试依据']
    rows = [['A-1','检查CNN模型测试结果','准确率84.25%，Macro-F1为0.875'],
            ['A-2','检查 GRU 模型测试结果',cell]]
    fact = '本文最终确定的 GRU 模型在测试集上取得较好结果。'

    def run_case(self,text=None,rows=None,head=None,fact=None,copies=1):
        text=self.explicit if text is None else text
        grid=[head or self.header,*(rows if rows is not None else self.rows)]
        es=[dict(table=i,anchor=i,grid=grid) for i in range(1,copies+1)]
        ctx={e['table']:[('实验结果',fact)] for e in es} if fact else {}
        return compare_tables(dict(entries=es,overflow=False),[(0,10,'结果')],adapt_chinese(text,{})['items'],text,
                              model_context=ctx)

    def test_selection_precedes_value_and_every_output_has_its_own_cell_span(self):
        fs=self.run_case(self.implicit,fact=self.fact)['findings']
        self.assertEqual([(f['header'],f['cell'],f['row'],f['column'],f['status']) for f in fs],
                         [('准确率','84.25％',3,3,'exact_match'),('宏平均 F1','0.875',3,3,'exact_match')])
        for f in fs:
            m=f['cell_metric']
            self.assertEqual(m['text'][m['value_start']:m['end']],f['cell'])
            self.assertTrue(m['text'][m['start']:].startswith(m['label']))
            self.assertEqual(m['record'],'A-2')
            self.assertTrue(self.implicit[f['claim_offset']:].startswith(f['abstract_value']))
        self.assertEqual(len({f['cell_metric']['start'] for f in fs}),2)

    def test_wrong_score_does_not_borrow_the_other_models_score(self):
        row=[*self.rows[1][:2],self.cell.replace('0.875','0.925')]
        fs=self.run_case(rows=[self.rows[0],row])['findings']
        self.assertEqual([(f['status'],f['diff'],f['diff_unit']) for f in fs],
                         [('exact_match',0,'个百分点'),('numeric_mismatch',0.05,'F1 分值')])
        fs=self.run_case(rows=[[*row[:2],self.cell.replace('0.875','87.5%')]])['findings']
        self.assertEqual(fs[1]['status'],'exact_match')

    def test_macro_is_not_micro_weighted_or_unspecified_f1(self):
        for label in ['Micro-F1','weighted F1','F1']:
            result=self.run_case(rows=[[*self.rows[1][:2],self.cell.replace('Macro-F1',label)]])
            self.assertEqual([f['header'] for f in result['findings']],['准确率'])
            self.assertTrue(any('宏平均' in s for s in result['notices']))

    def test_duplicate_malformed_or_qualified_values_never_guess(self):
        for cell in [self.cell+'，宏平均F1为0.875',self.cell.replace('0.875','0.875±0.012'),
                     self.cell.replace('0.875','≥0.875'),self.cell.replace('为','目标为'),'0.875，84.25%']:
            self.assertFalse(self.run_case(rows=[[*self.rows[1][:2],cell]])['findings'])
        fs=self.run_case(rows=[[*self.rows[1][:2],self.cell.replace('0.875','87.5')]])['findings']
        self.assertEqual([f['header'] for f in fs],['准确率'])

    def test_unconfirmed_final_model_or_ambiguous_config_abstains(self):
        for fact in ['',self.fact.replace('GRU','CNN'),self.fact.replace('测试集','验证集'),
                     self.fact+self.fact.replace('GRU','CNN'),'如果选择这个方案，'+self.fact]:
            self.assertFalse(self.run_case(self.implicit,fact=fact)['findings'])
        for rows,head in [(self.rows+[self.rows[1]],None),
                          ([[*r,'大'] for r in self.rows],self.header+['批大小']),
                          ([[*self.rows[1][:1],'检查GRU模型验证结果',self.cell]],None)]:
            self.assertFalse(self.run_case(rows=rows,head=head)['findings'])
        self.assertFalse(self.run_case(copies=2)['findings'])
        self.assertFalse(self.run_case(self.implicit,rows=[['GRU',self.cell]],head=['模型','实验结果'],fact=self.fact)['findings'])
        self.assertEqual(len(self.run_case(rows=[['GRU',self.cell]],head=['模型','测试集结果'])['findings']),2)

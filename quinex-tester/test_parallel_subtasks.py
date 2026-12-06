from copy import deepcopy
from unittest import TestCase

from candidate_extractors import adapt_chinese
from table_comparison import compare_tables, validate_tables


class ParallelTasksTests(TestCase):
    text = '最终模型在音调识别、节奏识别两个子任务上的测试准确率分别达到85%和75%，较基线模型分别提升了5和15个百分点。'
    grid = [['参数量(M)','节奏准确率','模型','音调准确率'],
            ['17','0.6000','基线','0.8000'],['18','0.7500','+滤波','0.8100'],['18','0.7500','+投影','0.8500']]
    entry = dict(grid=grid,caption='表2-1 各阶段实验结果',before='采用逐步叠加。各阶段见表2-1。',
                 after='滤波模块引入后，音调识别准确率从0.8000上升到0.8100，提高1个百分点；节奏识别从0.6000上升到0.7500，提高15个百分点。投影模块加入之后，继续验证。')

    def run_case(self, text=None, entries=None):
        text = self.text if text is None else text
        entries = [self.entry] if entries is None else entries
        source = dict(overflow=False,entries=[dict(e,table=i,anchor=i) for i,e in enumerate(entries,1)])
        return compare_tables(source,[(0,10,'实验结果')], adapt_chinese(text,{})['items'],text)

    def test_reordered_columns_repeated_levels_and_inherited_unit(self):
        fs=self.run_case()['findings']
        self.assertEqual([(f['row'],f['column'],f['abstract_value'],f['status']) for f in fs],
                         [(4,4,'85%','exact_match'),(4,4,'5','exact_match'),(4,2,'75%','exact_match'),(4,2,'15个百分点','exact_match')])
        self.assertEqual(fs[1]['inherited_unit'],'个百分点')
        self.assertEqual([f['baseline_comparison']['row'] for f in fs if 'baseline_comparison' in f],[2,2])
        self.assertTrue(all(self.text[f['claim_offset']:].startswith(f['abstract_value']) for f in fs))

    def test_wrong_claims_do_not_choose_scale_or_rows(self):
        only_gain = self.run_case(self.text.replace('提升了5','提升了8'))['findings']
        self.assertEqual([f['diff'] for f in only_gain],[0,-3,0,0])
        wrong = self.run_case(self.text.replace('85%','81%').replace('提升了5','提升了1'))['findings']
        self.assertEqual([(f['row'],f['diff']) for f in wrong], [(4,4),(4,4),(4,0),(4,0)])
        independent = self.run_case(self.text.replace('85%','0.85%'))['findings']
        self.assertEqual(independent[0]['status'],'numeric_mismatch')

    def test_contextless_or_ambiguous_does_not_guess(self):
        for es in [[dict(grid=self.grid)], [dict(self.entry,before='各方法独立消融，见表2-1。')],
                   [dict(self.entry,after='')], [self.entry,self.entry],
                   [dict(self.entry,grid=[self.grid[0],self.grid[1],self.grid[3],self.grid[2]])],
                   [dict(self.entry,grid=[row+[row[1]] for row in self.grid])]]:
            with self.subTest(es=es):
                out=self.run_case(entries=es)
                self.assertFalse(out['findings'])
                self.assertTrue(out['notices'])

    def test_missing_or_contradictory_units_and_incomplete_lists(self):
        for text in [self.text.replace('15个百分点','15%'),self.text.replace('5和15','5%、15'),
                     self.text.replace('5和15','15'),self.text.replace('两个','三个'),self.text.replace('音调识别','节奏识别')]:
            self.assertFalse(self.run_case(text)['findings'])
        one = self.run_case(entries=[dict(self.entry,after=self.entry['after'].replace('提高15个百分点','下降15个百分点'))])
        self.assertEqual([r['column'] for r in one['findings']],[4,4])

    def test_explicit_model_names_units_and_mismatched_test_configuration(self):
        g=[['模型','音调准确率(%)','节奏准确率(%)','测试设备'],['完整模型','85','75','甲'],['原始模型','80','60','甲']]
        self.assertEqual(len(self.run_case(entries=[dict(grid=g)])['findings']),4)
        g[-1][-1]='乙'
        self.assertFalse(self.run_case(entries=[dict(grid=g)])['findings'])

    def test_context_bounds(self):
        for key,value in [('before','x'*451),('after','x'*1001),('caption',42)]:
            entry=deepcopy(self.entry)
            entry[key]=value
            with self.assertRaisesRegex(ValueError,'上下文'):
                validate_tables(dict(overflow=False,entries=[dict(entry,table=1,anchor=0)]))

import unittest
from unittest.mock import Mock

from agent.structure_report_reader import REFERENCE_OVERVIEW, explain_report
from agent.task_context import workspace_snapshot


class ReportReaderTests(unittest.TestCase):
    reference = 'a' * 32 + '-44-structure'

    def setUp(self):
        self.refs = [dict(title='论文'+str(i), scope=scope, basis=f'依据{i}', chapters=[{
            'chapter': 3, 'title': '方法', 'location': '第9页', 'sections': [{'title':'3.2 实验','location':'第15页'}]}])
                     for i, scope in enumerate(['whole_structure', 'method_experiment', 'method_experiment'], 1)]
        self.saved = {'record': {'id':self.reference, 'kind':'structure', 'title':'样稿', 'formatProfile':'master_thesis',
                                 'status':'partial'}, 'result':{'success':True,'data':{'knowledge_structure':{
            'message':'整篇参照不足。','references':self.refs, 'findings':[]}}}}
        self.lookup = Mock(return_value=self.saved)
        self.select = Mock(return_value={'focus':'references','indices':[2,3]})

    def answer(self, question):
        return explain_report(123, self.reference, question, self.lookup, self.select)

    def test_grounded_indices_and_no_paper_material_sent_to_model(self):
        ok, answer = self.answer('为什么后两篇只能参考方法？')
        self.assertTrue(ok)
        self.assertNotIn('依据1', answer)
        for token in ('依据2','依据3','不参与整篇结构判断','整篇参照不足','aaaaaaaa'):
            self.assertIn(token, answer)
        self.select.assert_called_once_with({'question':'为什么后两篇只能参考方法？','count':3})
        self.lookup.assert_called_once_with(123, self.reference)
        self.select.return_value = {'focus':'chapters','indices':[1]}
        self.assertIn('3.2 实验（第15页）', self.answer('论文1的哪些章节？')[1])
        self.select.assert_called_with({'question':'第1篇的哪些章节？','count':3})

    def test_overall_question_with_named_references_keeps_both_kinds_of_evidence(self):
        self.select.return_value = {'focus':'overall', 'indices':[2,3]}
        ok, answer = self.answer('后两篇为什么不能判断整篇结构？')
        self.assertTrue(ok)
        for term in ('依据2','依据3','整篇参照不足'):
            self.assertIn(term, answer)
        self.assertNotIn('依据1', answer)

    def test_legacy_and_missing_scope_not_invented(self):
        del self.refs[0]['scope']
        self.assertIn('旧报告未区分', self.answer(REFERENCE_OVERVIEW)[1])
        self.select.assert_not_called()
        self.lookup.return_value = None
        self.assertFalse(self.answer('解释报告')[0])
        self.lookup.return_value = self.saved
        self.saved['record']['id'] = 'another'
        self.assertFalse(self.answer('解释报告')[0])
        self.select.assert_not_called()

    def test_invalid_model_selection_never_reads_another_paper_or_initiates_check(self):
        for indices in ([4],[0],[True],[-1],[2,2]):
            self.select.return_value = {'focus':'chapters','indices':indices}
            ok, answer = self.answer('最后一篇')
            self.assertFalse(ok)
            self.assertNotIn('依据', answer.split('可以点击')[0])
        self.select.return_value = {'focus':['references'], 'chapters':[], 'overall':[2,3], 'unsupported':[]}
        self.assertFalse(self.answer('后两篇为什么仅作方法参照')[0])
        self.select.return_value = {'focus':'unsupported','indices':[]}
        self.assertIn('退出本轮解读', self.answer('重新检测')[1])

    def test_only_explicit_read_mode_retains_report_locator(self):
        base = dict(area='检测历史', phase='解读结构报告', report_run=self.reference, findings=['假结论'])
        self.assertEqual(workspace_snapshot(base)['report_run'], self.reference)
        self.assertNotIn('findings', workspace_snapshot(base))
        for changed in ({'phase':'浏览检测记录'},{'area':'论文检测'},{'report_run':self.reference+'1'}):
            self.assertNotIn('report_run', workspace_snapshot({**base, **changed}))

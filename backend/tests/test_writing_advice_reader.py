import unittest
from unittest.mock import Mock

from agent.task_context import workspace_snapshot
from agent.writing_advice_reader import SOURCES_QUESTION, explain


class WritingAdviceReaderTests(unittest.TestCase):
    def setUp(self):
        self.version = 'a'*32
        self.result = dict(generation_id=self.version, fields=dict(title='运维异常'),
            advice=dict(schema_version=3, outline=[
                dict(title='平台', points=['验证功能流程。'], evidence_ids=[], citation_ids=[]),
                dict(title='实验', points=['比较预测模型。'], evidence_ids=['E1'], citation_ids=[])],
                evidence=[dict(id='E1', citation_id='S1', quote='使用对照数据。')]),
            sources=[dict(citation_id='S1', title='预测研究', section='第八页')],
            automatic_references=dict(papers=[dict(title='未引用的推荐')]))
        self.select = Mock()

    def test_scope_and_grounding(self):
        self.select.return_value = dict(focus='arrangement', chapters=[1,2])
        reply = explain(self.result,self.version,'为什么分两章？',[],self.select)
        self.assertTrue(reply.ok)
        text = reply.answer
        self.assertEqual(reply.focus_chapters, [1,2])
        self.assertEqual(reply.displayed_chapters, [1,2])
        self.assertIn('本章没有绑定可核对的原文',text)
        self.assertIn('对应摘录：使用对照数据。',text)
        self.assertNotIn('未引用的推荐',text)
        self.select.assert_called_once_with(dict(question='为什么分两章？',titles=['平台','实验'],previous=[]))
        self.select.return_value = dict(focus='sources',chapters=[1])
        self.assertNotIn('使用对照数据',explain(self.result,self.version,'这章引用谁？',[1],self.select)[1])
        self.assertEqual(self.select.call_args.args[0]['previous'],[1])

    def test_missing_version_refusal_and_legacy(self):
        self.assertFalse(explain(self.result,'different','修改',[],self.select)[0])
        self.select.assert_not_called()
        overview = explain(self.result,self.version,SOURCES_QUESTION,[],self.select)
        self.assertEqual(overview.displayed_chapters, [1,2])
        self.assertEqual(overview.focus_chapters, [])
        text = overview.answer
        self.assertIn('推荐不等于',text)
        self.select.assert_not_called()
        del self.result['advice']['schema_version']
        self.result['advice']['outline'][1]['citation_ids']=['S1']
        self.assertIn('非逐字摘录',explain(self.result,self.version,SOURCES_QUESTION,[],self.select)[1])
        self.select.return_value=dict(focus='sources',chapters=[3])
        self.assertFalse(explain(self.result,self.version,'第三章',[],self.select)[0])
        self.select.return_value=dict(focus='unsupported',chapters=[])
        reply = explain(self.result,self.version,'重新生成',[],self.select)
        self.assertIn('不执行修改', reply.answer)
        self.assertEqual(reply.displayed_chapters, [])

    def test_page_context_does_not_store_credentials_and_expires_on_exit(self):
        page=dict(area='写作指导',phase='解读写作建议',advice_id=self.version,advice_receipt='secret',advice={'fake':True})
        self.assertEqual(workspace_snapshot(page)['advice_id'],self.version)
        for k in ('advice_receipt','advice'):
            self.assertNotIn(k,workspace_snapshot(page))
        self.assertNotIn('advice_id',workspace_snapshot({**page,'phase':'填写需求'}))

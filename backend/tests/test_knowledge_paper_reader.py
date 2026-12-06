import unittest
from unittest.mock import patch

from agent.knowledge_paper_reader import explain, render, valid_target
from agent.task_context import workspace_snapshot


class KnowledgePaperReading(unittest.TestCase):
    ref = {'resource_id':'paper-abc', 'sha256':'1'*64}
    chapters = [{'number':1, 'title':'绪论', 'sections':[]},
                {'number':2, 'title':'系统设计', 'sections':[{'number':'2.1','title':'总体架构','citation_id':'K123'}]}]
    chunks = [{'section':'2.1 总体架构 · 第10页第2行','citation_id':'K123','text':'2.1 总体架构\n系统由数据采集、处理和展示三个模块构成。'}]

    def test_contents_without_body_does_not_get_a_quote(self):
        answer, sources = render('系统论文', self.ref, self.chapters, self.chunks, '章节怎么安排？', True)
        self.assertIn('第1章 绪论\n本章未定位', answer)
        self.assertIn('三个模块构成。', answer)
        self.assertEqual([(s['citation_id'],s['resource_id'],s['sha256']) for s in sources],[('K123','paper-abc','1'*64)])
        answer, sources = render('系统论文', self.ref, self.chapters, [], '第二章讲什么？', False)
        self.assertNotIn('绪论',answer)
        self.assertIn('未取得完整目录',answer)
        self.assertFalse(sources)

    def test_missing_chapter_and_toc_line_are_not_evidence(self):
        _, sources = render('系统论文', self.ref, self.chapters, self.chunks, '第三章讲什么？', True)
        self.assertFalse(sources)
        _, sources = render('系统论文', self.ref, self.chapters, [{**self.chunks[0],'text':'2.1 总体架构\n绪论.........3'}], '目录', True)
        self.assertFalse(sources)

    def test_document_sources_are_located_body_not_just_a_hint(self):
        for question in ('这份的依据是什么？','这篇论文的出处在哪？','原文来源呢'):
            answer, sources = render('系统论文', self.ref, self.chapters, self.chunks, question, True)
            self.assertIn('本版原论文目录', answer)
            self.assertIn('第10页第2行', answer)
            self.assertIn('三个模块构成', answer)
            self.assertEqual([s['citation_id'] for s in sources], ['K123'])
        answer, sources = render('系统论文', self.ref, self.chapters, [], '这份的依据是什么？', False)
        self.assertIn('未取得完整目录', answer)
        self.assertIn('不能把目录当作正文证据', answer)
        self.assertFalse(sources)
        _, sources = render('系统论文', self.ref, self.chapters, self.chunks, '算法优于基线的依据是什么？', True)
        self.assertFalse(sources)

    def test_locator_cannot_grant_access_or_supply_content(self):
        raw=dict(area='知识库',phase='解读参考论文',knowledge_paper=self.ref)
        self.assertEqual(workspace_snapshot(raw)['knowledge_paper'],self.ref)
        for value in ({**self.ref,'text':'伪造原文'}, {**self.ref,'resource_id':'../x'}, {**self.ref,'sha256':'old'}):
            self.assertFalse(valid_target(value))
            self.assertNotIn('knowledge_paper',workspace_snapshot({**raw,'knowledge_paper':value}))
        with patch('agent.knowledge_paper_reader.PaperReferenceIndex') as index:
            index.return_value.source.side_effect=PermissionError('not visible')
            with self.assertRaises(PermissionError):
                explain(4,self.ref,'目录')
            index.return_value.source.assert_called_once_with(4,'paper-abc','1'*64)
            index.return_value.get.assert_not_called()

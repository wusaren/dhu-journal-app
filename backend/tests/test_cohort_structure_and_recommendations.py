import unittest
from unittest.mock import patch

from services.paper_structure_knowledge import chapter_sequence, compare_chapters
from services.writing_automatic_references import select_automatic_references
from agent.writing_advice_contract import parse_generated_advice
from services.writing_requirements import empty_fields
from tests.test_writing_advice import fake_model


class KnowledgeStructureTests(unittest.TestCase):
    def setUp(self):
        source = [{'section': '目录 · 第4页第1行', 'citation_id': 'source-page',
                   'text': '第一章 绪论……1\n2.1 问题定义\n第二章 方法设计----5\n第三章 实验评价----19\n第四章 总结与展望----50'}]
        self.seq = chapter_sequence(source)
        self.refs = [dict(title=t, chapters=self.seq) for t in ('甲', '乙')]

    def test_grounded_sequence_and_reversed_order(self):
        self.assertEqual([c['chapter'] for c in self.seq], [1, 2, 3, 4])
        self.assertTrue(all(c['citation_id'] == 'source-page' for c in self.seq))
        self.assertEqual(compare_chapters(['引言','方法设计','实验评价','总结'], self.refs)['state'], 'aligned')
        out = compare_chapters(['绪论','总结与展望','实验评价'], self.refs)
        self.assertEqual(out['state'], 'review')
        self.assertTrue(any('顺序相反' in s for s in out['findings']))
        self.assertTrue(any('方法设计' in s for s in out['findings']))
        self.assertEqual(compare_chapters(['引言','方法设计'], self.refs[:1])['state'], 'insufficient')

    def test_combined_chapter_not_a_reversal(self):
        actual = ['绪论','方法设计与实验评价','总结']
        self.assertEqual(compare_chapters(actual,self.refs)['state'], 'aligned')


class RecommendationTests(unittest.TestCase):
    def test_no_padding_and_three_independent_recommendations(self):
        fields = dict(empty_fields(), title='知识图谱')
        condition = dict(text='知识图谱', source='title', kind='object', mode='required', terms=['知识图谱'])
        rows = [dict(status='direct', advice_token=str(i), checks=[dict(condition='知识图谱', status='supported',
                    mode='required')]) for i in range(5)]
        for n in (0,1,2,3,5):
            with patch('services.writing_automatic_references.automatic_conditions', return_value=[condition]), \
                 patch('services.writing_automatic_references.find_evidence', return_value={'candidates':rows[:n]}):
                self.assertEqual(select_automatic_references(1,'owner',fields)[1], [str(i) for i in range(min(n,3))])

    def test_current_outline_no_longer_needs_an_overview(self):
        payload = {'fields': dict(empty_fields(), title='图书预约管理系统'), 'sources': [], 'outline_depth':3}
        advice = fake_model(payload)['advice']
        advice.pop('summary')
        self.assertEqual(parse_generated_advice(advice,payload)['summary'],'')

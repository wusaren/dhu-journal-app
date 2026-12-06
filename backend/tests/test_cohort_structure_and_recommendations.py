import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from docx import Document
from flask import Flask

from services.paper_reference_index import PaperReferenceIndex
from services.paper_structure_knowledge import assess, chapter_sequence, compare_chapters, reference_tip, scoped_chapters
from services.structure_reference_topic import LOCAL, WHOLE, document_topic, match_topic
from services.writing_automatic_references import select_automatic_references
from agent.writing_advice_contract import parse_generated_advice
from services.writing_requirements import empty_fields
from tests.test_writing_advice import fake_model


class KnowledgeStructureTests(unittest.TestCase):
    def setUp(self):
        source = [{'section': '目录 · 第4页第1行', 'citation_id': 'source-page',
                   'text': '第一章 绪论……1\n2.1 问题定义\n第二章 方法设计----5\n第三章 实验评价----19\n第四章 总结与展望----50'}]
        self.seq = chapter_sequence(source)
        self.refs = [dict(title=t, scope=WHOLE, chapters=self.seq) for t in ('甲', '乙')]

    def test_scope_requires_object_and_task_not_just_shared_technique(self):
        args = ('运维异常发现的时间序列预测研究', ['运维指标', '时间序列预测'])
        self.assertEqual(match_topic(*args, '运维指标预测及异常发现研究', ['时间序列预测']).scope, WHOLE)
        for title in ('面向极端事件的时间序列预测算法研究', '基于空洞卷积的短期时序预测'):
            self.assertEqual(match_topic(*args, title, ['时间序列预测']).scope, LOCAL)
        self.assertEqual(match_topic('面向服装领型识别的图像分类研究', [], '基于图像分类的服装领型识别', []).scope, WHOLE)

    def test_local_and_legacy_references_cannot_vote_or_dilute_the_denominator(self):
        local = dict(scope=LOCAL, chapters=[{'chapter': 2, 'roles': ['背景基础']}])
        unknown = dict(chapters=self.seq)
        actual = ['绪论', '总结与展望', '实验评价']
        for refs in ([local, local], [self.refs[0], local, unknown]):
            out = compare_chapters(actual, refs)
            self.assertEqual(out['state'], 'insufficient')
            self.assertEqual(out['findings'], [])
            self.assertEqual(out['references'], refs)
        expected = compare_chapters(actual, self.refs)['findings']
        self.assertTrue(expected)
        self.assertEqual(compare_chapters(actual, [local, *self.refs, local])['findings'], expected)

    def test_structure_candidates_do_not_require_a_matching_or_known_degree(self):
        doc = Document()
        subject = '面向服装领型识别的图像分类研究'
        doc.add_paragraph('硕士学位论文')
        doc.add_paragraph(subject)
        papers = [
            ('undergrad', '基于图像分类的服装领型识别', '本科'),
            ('unlabeled', '服装领型识别的图像分类方法', None),
            ('unrelated', '面向城市路网的交通流量预测', '硕士'),
            ('self', subject, '本科'),
        ]
        catalog = [dict(id=rid, title=title, paper={'degree': degree}) for rid, title, degree in papers]
        app = Flask(__name__)
        with TemporaryDirectory() as folder, app.app_context():
            app.config['PAPER_REFERENCE_DB'] = Path(folder) / 'refs.sqlite3'
            with PaperReferenceIndex().connect() as db:
                db.executemany('INSERT INTO reference_chunks(document_id, ordinal, citation_id, section, text) VALUES (?,0,?,?,?)',
                               [(rid, rid + '-toc', '目录', '第一章 绪论\n第二章 方法设计\n第三章 实验评价') for rid, _, _ in papers])
            with patch.object(PaperReferenceIndex, 'curated_papers', return_value=catalog):
                report = assess(doc, ['绪论', '方法设计', '实验评价'])
        self.assertEqual({(p['resource_id'], p['scope']) for p in report['references']},
                         {('undergrad', WHOLE), ('unlabeled', WHOLE)})

    def test_only_eligible_chapters_and_verified_experiment_subsections_are_exposed(self):
        chapters = self.seq + [dict(chapter=5, title='预测模块', roles=[])]
        labels = ['1.2 实验评估', '5.1 实验评估 . . . 40', '5.1 实验评估 40', '5.1 实验评估', '5.1 实验评估', '5.2 实验对比']
        chunks = [dict(section=title+' · 正文位置', text=title if i < 5 else '非标题', citation_id=str(i))
                  for i, title in enumerate(labels)]
        partial = scoped_chapters(chapters, LOCAL, chunks)
        self.assertEqual([v['chapter'] for v in partial], [2, 3, 5])
        self.assertEqual([s['citation_id'] for s in partial[-1]['sections']], ['3'])
        self.assertIs(scoped_chapters(chapters, WHOLE, chunks), chapters)

    def test_broad_technique_is_not_the_object_and_abstract_can_corroborate_it(self):
        title = '基于改进的目标检测算法的布匹瑕疵检测系统设计与实现'
        self.assertIsNone(match_topic(title, ['目标检测'], '基于目标检测的OJ考试客户端研究与开发', ['目标检测']))
        match = match_topic(title, ['目标检测'], '基于YOLOv5的非印花面料瑕疵检测', [], '在布匹瑕疵数据集上比较三种算法。')
        self.assertEqual(match.scope, WHOLE)
        self.assertIn('布匹瑕疵',match.basis)

    def test_algorithm_evaluation_does_not_validate_the_students_platform(self):
        ref = dict(chapter=3, title='模型实验', roles=['验证评价'], card_role='算法评估',
                   purpose='评价模型误差', citation_id='ref', location='第8页')
        located = [('第4章 系统测试','系统测试',38,'系统测试'),
                   ('2.1 实验方法','实验方法',12,'相关技术')]
        self.assertIsNone(reference_tip(located, [ref]))
        tip = reference_tip(located+[('3.1 预测误差实验','预测误差实验',25,'实验评价')], [ref])
        self.assertEqual((tip['student_paragraph'],tip['citation_id']), (25,'ref'))

    def test_method_guidance_prefers_related_algorithm_over_system_architecture_or_background(self):
        source = dict(chapter=3,title='基于YOLOv5的检测方法',roles=['方法设计'],location='第10页',citation_id='r')
        actual = [('2.1 YOLOv8模型','YOLOv8模型',20,'相关技术'),('4.1 架构设计','架构设计',40,'系统设计'),
                  ('5.1 核心算法','核心算法',50,'系统实现'),('5.1.3 YOLOv8算法','YOLOv8算法',53,'系统实现')]
        self.assertEqual(reference_tip(actual,[source])['student_paragraph'], 53)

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

    def test_topic_is_not_the_cover_boilerplate_or_same_type(self):
        doc = Document()
        for line in ['专业学位硕士学位论文', '面向电力指标问答的NLU模型设计与优化', '摘 要',
                     '关键词：自然语言理解；句法分析树；大语言模型']:
            doc.add_paragraph(line)
        title, terms, degree = document_topic(doc, '毕业论文.docx')
        self.assertTrue(title.startswith('面向电力'))
        self.assertEqual(degree, '硕士')
        self.assertIn('自然语言理解', terms)
        for unrelated in ('新型可降解输尿管支架管的智能建模与优化仿真', '面向生成式代码的自适应水印技术研究',
                          '基于大语言模型的多任务日志分析研究'):
            self.assertIsNone(match_topic(title, terms, unrelated, ['大语言模型']))
        self.assertIsNotNone(match_topic(title, terms, '面向电力指标问答的自然语言理解', []))

    def test_independent_evidence_and_abstention(self):
        title, terms = '运维异常发现的时间序列预测研究', ['运维指标','时间序列预测']
        self.assertIsNotNone(match_topic(title, terms, '运维指标预测及异常发现研究', ['时间序列预测']))
        self.assertIsNone(match_topic(title, terms, '神经网络及其电力应用', ['电力时间序列']))
        insufficient = compare_chapters(['绪论','方法设计'], self.refs[:1])
        self.assertEqual(insufficient['references'], self.refs[:1])
        self.assertFalse(insufficient['findings'])

    def test_abstract_numbered_claims_cannot_replace_the_first_chapter(self):
        chunks = [dict(section='摘 要 · 第2页', citation_id='a', text='1. 提出深度模型设计'),
                  dict(section='目 录 · 第5页', citation_id='b', text='第一章 绪论 1\n第二章 方法设计 9')]
        self.assertEqual([(c['title'], c['citation_id']) for c in chapter_sequence(chunks)],
                         [('绪论','b'), ('方法设计','b')])

    def test_running_pages_do_not_shadow_genuine_chapters_with_the_same_number(self):
        chunks = [dict(section='正文', citation_id='old', text='8 第一章 绪论\n12 第二章 相关工作\n14 第二章 相关工作\n16 第二章 相关工作'),
                  dict(section='正文', citation_id='actual',
                       text='第一章 绪论\n第二章 相关工作\n8 实验评估\n第十二章 系统实现\n14. 方法设计\n第16章 总结与展望')]
        seq = chapter_sequence(chunks)
        self.assertEqual([c['chapter'] for c in seq], [1, 2, 8, 12, 14, 16])
        self.assertTrue(all(c['citation_id'] == 'actual' for c in seq))
        self.assertEqual(chapter_sequence(chunks[:1]), [])

    def test_split_toc_page_numbers_need_title_evidence_and_roles_are_optional(self):
        seq = chapter_sequence([
            dict(section='第五章 交通流量可视化与预测系统 63 · 第11页', citation_id='toc',
                 text='第五章 交通流量可视化与预测系统 63'),
            dict(section='正文', citation_id='body', text='第五章 交通流量可视化与预测系统\n第六章 实验方案 2')])
        self.assertEqual([(c['chapter'], c['title']) for c in seq],
                         [(5, '交通流量可视化与预测系统'), (6, '实验方案 2')])
        self.assertEqual(seq[0]['citation_id'], 'toc')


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

import unittest
from copy import deepcopy
from agent.writing_outline_work import WorkOutlineError, outline_placements, valid_stored_placements, work_plan
from agent.writing_work_language import research_parts, research_roles


def outline(*titles):
    return {'schema_version': 3, 'outline': [
        {'title': '绪论', 'children': [{'title': '模型训练相关工作'}]},
        {'title': '工作设计', 'points': [], 'children': [{'title': '技术路线', 'children': [{'title': t} for t in titles]}]},
        {'title': '总结与展望', 'children': [{'title': '未来开展消融实验'}]}]}


class WorkOutlineTests(unittest.TestCase):
    def test_uncertain_clause_does_not_inherit_completed_status(self):
        self.assertEqual(list(research_parts('已完成数据采集，是否已完成部署；告警平台已完成。')), [
            ('done', '已完成数据采集'), ('topics', '是否已完成部署'), ('done', '告警平台已完成')])

    def test_research_content_is_not_implicitly_completed(self):
        text = '已完成数据采集，正在设计告警平台；计划开展对比实验、消融实验。模型训练。暂不做压力测试。'
        plan = work_plan(text)
        self.assertEqual(plan['done'], ['数据采集'])
        self.assertEqual(set(plan['topics']), {'系统实现','模型训练'})
        self.assertEqual(set(plan['planned']), {'对比实验','消融实验'})
        self.assertIn('压力测试',plan['outside'])
        self.assertIn('消融实验',research_roles(text))
        self.assertNotIn('部署与测试',research_roles(text))
        advice = outline('数据采集','告警平台设计','模型训练方案','对比实验方案')
        mapping = outline_placements(advice,plan)
        self.assertIn('消融实验',mapping['needs_review'])
        self.assertTrue(valid_stored_placements(mapping,advice))
        advice['suggestions'] = [{'text':'本文已完成对比实验。'}]
        with self.assertRaises(WorkOutlineError):
            outline_placements(advice,plan)

    def test_same_topic_different_completed_work(self):
        algorithm = work_plan('已完成模型训练、基线对比和消融实验。')
        application = work_plan('已完成告警平台的采集、推送和部署测试，未训练新模型。')
        one = outline('预测模型训练过程', '基线方法比较', '消融实验分析')
        two = outline('告警平台的指标采集','告警推送模块','平台部署与系统测试')
        for advice, plan in [(one, algorithm), (two, application)]:
            result = outline_placements(advice, plan)
            self.assertEqual({r['work'] for r in result['mapped']}, set(plan['done']))
            self.assertTrue(all(row['path'][:2] == [2, 1] for row in result['mapped']))
            self.assertTrue(valid_stored_placements(result, advice))
        with self.assertRaises(WorkOutlineError) as ex:
            outline_placements(one, application)
        self.assertIn('模型训练', ex.exception.extra)
        self.assertIn('消息推送', ex.exception.missing)

    def test_missing_not_covered_by_background_or_points(self):
        a = outline('已有材料'); a['outline'][1]['points'] = ['应交代模型训练安排。']
        with self.assertRaises(WorkOutlineError) as ex:
            outline_placements(a, work_plan('模型训练'))
        self.assertEqual(ex.exception.missing, ['模型训练'])

    def test_no_invented_experiments_or_confusion_with_using_a_model(self):
        p = work_plan('仅调用预训练模型，未训练新模型；消融实验尚未开展。')
        self.assertEqual(p['done'], ['模型调用'])
        self.assertEqual(set(p['outside']), {'模型训练','消融实验'})
        a = outline('预训练模型推理接口')
        self.assertTrue(outline_placements(a, p)['mapped'])
        a['outline'][1]['points'] = ['本章展示已完成的对比实验。']
        with self.assertRaises(WorkOutlineError) as ex:
            outline_placements(a, p)
        self.assertEqual(ex.exception.extra, ['对比实验'])

    def test_unclassified_materials_and_conflicting_scopes_are_not_asserted(self):
        plan = work_plan('已完成园区布点记录、光谱校准；已完成功能测试，但没有开展压力测试。')
        a = outline('光谱校准过程','功能测试用例')
        result = outline_placements(a, plan)
        self.assertEqual(result['mapped'], [{'work':'功能测试','path':[2,1,2]}, {'work':'光谱校准','path':[2,1,1]}])
        self.assertEqual(set(result['needs_review']), {'园区布点记录'})
        with self.assertRaises(WorkOutlineError) as omitted:
            outline_placements(outline('光谱校准过程'), plan)
        self.assertIn('功能测试', omitted.exception.missing)
        with self.assertRaises(WorkOutlineError) as ex:
            outline_placements(outline('光谱校准过程', '压力测试结果'), plan)
        self.assertIn('压力测试', ex.exception.extra)
        bad = deepcopy(result); bad['mapped'][0]['path'] = [2,50]
        self.assertFalse(valid_stored_placements(bad, a))
        self.assertIsNone(outline_placements(a, work_plan('')))
        self.assertIsNone(outline_placements({'schema_version':2}, plan))

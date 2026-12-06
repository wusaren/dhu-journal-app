"""Paired, synthetic operations drafts. No real student work or KB text."""
import unittest
from docx import Document

from services.paper_structure_check import inspect_structure
from services.structure_semantic_review import ReadingPacket, advice_outline, evaluate


def example_document(measured):
    doc = Document()
    doc.add_paragraph('演示封面：不纳入评审')
    for title, paragraphs in [
        ('摘要', ['本文研究服务器时序指标异常检测，目标是在告警平台上降低误报。']),
        ('第一章 绪论', ['运维人员需要查看异常记录并确认告警状态，平台应支持完整的告警处置流程。']),
        ('第二章 检测方法', ['以历史时序窗口预测下一时刻负载，按预测残差设置告警阈值。']),
        ('第三章 平台实现', ['平台实现告警接入、去重、工单确认和历史查询。']),
        ('3.1 功能验证', ['在平台上回放重复告警并提交确认工单，检查去重、状态更新和历史回查；30 个功能用例全部通过。']),
        ('第四章 对比实验', ['在同一带标签的独立测试集上，将提出的方法与固定阈值基线进行对比。',
                      '按正常窗口统计误报率，固定阈值基线为 8%，本文方法为 3%。' if measured else
                      '对比结果：平均预测绝对误差由 0.26 降至 0.19，单窗口推理耗时为 12 毫秒。']),
        ('第五章 总结与展望', ['本文完成时序预测方法与运维告警平台的实现，后续将扩大部署规模。'])]:
        doc.add_heading(title, level=2 if title.startswith('3.1') else 1)
        for p in paragraphs:
            doc.add_paragraph(p)
    return doc


def example(measured):
    doc = example_document(measured)
    reader = ReadingPacket()
    inspect_structure(doc, review_reader=reader)
    advice = advice_outline({'result': {'advice': {'outline': [
        {'title': '告警平台实现', 'points': ['交代功能链路。']},
        {'title': '平台功能测试', 'points': ['建议单列一章呈现功能测试。']},
        {'title': '算法评估', 'points': ['用对照实验证明降低误报这一目标。']}]}}})
    return reader, advice


class ReviewTest(unittest.TestCase):
    def test_student_sources_and_nonbinding_advice(self):
        reader, advice = example(False)
        packet = reader.build(advice)
        self.assertEqual(len(packet['linked_outline']), 3)
        self.assertEqual(len(packet['outline']), 7)
        self.assertFalse(packet['sampled'])
        self.assertEqual([p['id'] for p in packet['paragraphs']], ['P3','P5','P7','P9','P11','P13','P14','P16'])
        self.assertNotIn('演示封面', str(packet))
        row = {'topic':'误报验证','status':'gap','reason':'核对摘要与实验结果。','evidence':['P3','P14']}
        report = evaluate(reader, advice, lambda _: {'arrangement':row, 'validation':row})
        self.assertEqual(report['findings'][0]['evidence'][1]['text'], packet['paragraphs'][-2]['text'])
        for invalid in [['A1','P14'], ['P14','P14'], ['P1','P14']]:
            self.assertEqual(evaluate(reader, advice, lambda _: {'arrangement':row, 'validation':dict(row, evidence=invalid)})['state'], 'unavailable')

    def test_no_evidence_no_model(self):
        self.assertEqual(evaluate(ReadingPacket(), invoke=lambda _: self.fail())['state'], 'insufficient')

    def test_experiments_inform_work_checks_but_do_not_form_duplicate_works(self):
        from agent.structure_semantic_core import candidate_groups, identify_works, sentence_units, placement_finding, uncertain_work
        reader, advice = example(False)
        packet = reader.build(advice)
        units = sentence_units(packet)
        groups = candidate_groups(units)
        self.assertEqual([g['chapter'] for g in groups], ['第二章 检测方法','第三章 平台实现'])
        def unit(n):
            return next(u['id'] for u in units if u['source'] == f'P{n}')
        works = identify_works(groups, {'C2':{'topic':'告警平台','activity':unit(9)},
                                        'C1':{'topic':'时序模型','activity':unit(7)}})
        checks = [placement_finding(dict(w, verification=unit(n), relation='verified'), packet, units)
                  for w,n in zip(works,[14,11])]
        goal = {'topic':'降低误报','status':'gap','reason':'所核对的结果段只有预测误差和耗时。','evidence':['P3','P14']}
        rows = evaluate(reader, advice, lambda _: {'arrangement':checks,'validation':goal})['findings']
        self.assertEqual([r['status'] for r in rows], ['supported','supported','gap'])
        self.assertIn('不必为此另设一章', rows[1]['reason'])
        self.assertEqual([p['paragraph'] for p in rows[1]['evidence']], [9,11])
        # A swapped or missing model anchor cannot erase the platform or attach it to an algorithm paragraph.
        incomplete = identify_works(groups, {'C2':{'topic':'告警平台','activity':unit(7)}})
        self.assertEqual([w['activity'] for w in incomplete], [unit(7),unit(9)])
        self.assertEqual(uncertain_work(incomplete[1],packet,units)['status'], 'uncertain')
        merged = [dict(u, chapter='第三章 方案设计', section=section) for u,section in
                  zip(units, ['3.1 算法设计','3.2 平台实现','3.3 功能测试'])]
        self.assertEqual(len(candidate_groups(merged)), 2)

    def test_chapter_placement_is_not_a_proxy_for_completed_work(self):
        from agent.structure_semantic_core import placement_finding, sentence_units
        reader, advice = example(True)
        packet = reader.build(advice)
        units = sentence_units(packet)
        activity, check = (u['id'] for u in units if u['source'] == 'P11')
        value = {'activity': activity, 'verification': check, 'topic': '告警功能测试', 'relation': 'verified'}
        def resolve(v):
            return placement_finding(v, packet, units)
        self.assertEqual(resolve(value)['status'], 'supported')
        self.assertEqual(resolve(dict(value, verification=activity))['status'], 'uncertain')
        self.assertEqual(resolve(dict(value, verification=None))['status'], 'uncertain')
        with self.assertRaises(ValueError):
            resolve(dict(value, verification='A1'))

    def test_long_paper_covers_different_chapters(self):
        reader = ReadingPacket()
        for i in range(6):
            reader.heading(1, f'第{i+1}章 主题', i*100)
            for j in range(1, 80):
                reader.body(i*100+j, f'对比实验结果显示，条件 {j} 下响应正常。')
        packet = reader.build(None)
        self.assertTrue(packet['sampled'])
        self.assertEqual(len(packet['paragraphs']), 32)
        self.assertEqual(len({p['chapter'] for p in packet['paragraphs']}), 6)

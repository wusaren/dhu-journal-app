import json
import sqlite3
import unittest
from unittest.mock import MagicMock, patch

from agent.writing_chapter_layout import bind_student_chapter_mentions, check_chapter_claims, placement_summary
from agent.writing_advice_core import _add_link, _evidence_options, _ground_attribution
from agent.writing_advice_contract import EvidenceBasisError
from services.reference_structure import chapter_profile, for_generation, rank_chapter_cards
from services.writing_automatic_references import _specific_object_hit


FIELDS = {'requirements':'算法效果评估和告警平台测试适合分章吗？'}


def advice(*chapters, claim=''):
    return {'schema_version':3,'outline':[{'title':title,'points':[],
            'children':[{'title':s,'children':[]} for s in subs]} for title,subs in chapters],
            'suggestions':[{'text':claim}] if claim else []}


class ReviewedChapterGuidanceTests(unittest.TestCase):
    def test_generic_suffix_does_not_establish_domain_match(self):
        self.assertFalse(_specific_object_hit(dict(condition='智能温室大棚监控系统设计与实现',matched_term='监控系统')))
        self.assertTrue(_specific_object_hit(dict(condition='智能温室大棚监控系统设计与实现',matched_term='温室大棚')))

    def test_only_current_digest_is_eligible(self):
        with sqlite3.connect(':memory:') as conn:
            conn.executescript('CREATE TABLE reference_documents(id,sha256);'
                               'CREATE TABLE reference_chapter_profiles_v1(document_id,sha256,cards_json);')
            conn.execute("INSERT INTO reference_documents VALUES ('a','current')")
            for digest in ('old','current'):
                conn.execute("INSERT INTO reference_chapter_profiles_v1 VALUES ('a',?,?)",
                             (digest,json.dumps([digest])))
            self.assertEqual(chapter_profile(conn,'a','old'),[])
            self.assertEqual(chapter_profile(conn,'a','current'),['current'])

    def test_prefer_requested_distinct_functions(self):
        cards = [{'role':s,'title':s,'purpose':s} for s in ['方法设计','系统实现','算法评估','平台测试','算法评估']]
        ranked=rank_chapter_cards(cards,FIELDS)
        self.assertEqual({c['role'] for c in ranked[:2]}, {'算法评估','平台测试'})
        self.assertEqual(rank_chapter_cards(cards,{'requirements':'古文字断代'}),[])

    def test_generation_receives_every_reviewed_purpose_but_not_all_quotes(self):
        store = MagicMock()
        store.states.return_value = {'paper':{'reference_pdf':{'sha256':'digest','model_excerpts':True}}}
        cards = [dict(number=n,title='标题'+str(n),role='算法评估',purpose='第%d章的归纳'%n,
                      page=n+10,quote='不应自动发送这条原文') for n in range(1,7)]
        with patch('services.reference_structure.chapter_profile',return_value=cards):
            result, = for_generation(store,[dict(title='参考论文',resource_id='paper',sha256='digest')])
        self.assertEqual(len(result['headings']),6)
        self.assertTrue(all(c['purpose'] in result['notes'][i] for i,c in enumerate(cards)))
        self.assertNotIn(cards[0]['quote'],str(result))

    def test_topic_in_chapter_purpose_without_explicit_structure_question(self):
        related = {'role':'理论基础','title':'相关技术','purpose':'运维指标的采样与聚合'}
        other = {'role':'理论基础','title':'相关技术','purpose':'服装领型的标注规则'}
        self.assertEqual(rank_chapter_cards([other, related], {'title':'基于运维指标的异常检测'}), [related])
        self.assertEqual(rank_chapter_cards([], {'title':'运维指标'}), [])

    def test_check_siblings_not_just_chapter_title(self):
        combined=advice(('实验与验证',['算法效果评估','平台测试']),claim='两类验证独立成章。')
        self.assertEqual(placement_summary(combined,FIELDS),{'algorithm':[1],'platform':[1],'mode':'同章'})
        with self.assertRaisesRegex(ValueError,'不一致'):
            check_chapter_claims(combined,{'fields':FIELDS,'sources':[]})
        split=advice(('方法',['模型性能验证']),('告警平台',['功能测试']))
        self.assertEqual(placement_summary(split,FIELDS),{'algorithm':[1],'platform':[2],'mode':'分章'})

    def test_unspecified_is_not_automatically_split(self):
        partial=advice(('平台实现',['可视化展示']),('效果分析',['算法效果评估']))
        self.assertEqual(placement_summary(partial,FIELDS)['mode'],'待核对')
        self.assertIsNone(placement_summary(partial,{'requirements':'怎样组织绪论？'}))
        repeated=advice(('算法评估',['平台测试']),('后续验证',['平台测试']))
        self.assertEqual(placement_summary(repeated,FIELDS)['mode'],'待核对')

    def test_no_model_authored_source_ordinals(self):
        proposal=advice(('平台实现',['功能测试']),claim='借鉴参考论文第5章的平台验收。')
        p={'fields':FIELDS,'sources':[{'section':'第6章 系统测试 · PDF 第62页'}]}
        with self.assertRaisesRegex(ValueError,'章号'):
            check_chapter_claims(proposal,p)

    def test_bind_only_numbered_student_headings_without_changing_evidence(self):
        p = {'fields':FIELDS,'sources':[{'section':'第6章 系统测试 · PDF 第62页'}]}
        draft = advice(('绪论',[]),('时序联合建模',['训练方案']),('模型验证',['数据集设计']),
                       claim='第2章标题强调‘联合建模’，可避免概念重复。')
        draft['outline'][2]['points'] = ['参考写法：先划分数据，支撑本论文第三章“数据集设计”小节的组织。']
        draft['evidence'] = [{'id':'E1','quote':'原论文第三章介绍数据。'}]
        fixed = bind_student_chapter_mentions(draft,p)
        check_chapter_claims(fixed,p)
        self.assertIn('《时序联合建模》',fixed['suggestions'][0]['text'])
        self.assertIn('本论文的《模型验证》',fixed['outline'][2]['points'][0])
        self.assertIn('第2章',draft['suggestions'][0]['text'])
        self.assertEqual(fixed['evidence'],draft['evidence'])
        self.assertEqual(fixed,bind_student_chapter_mentions(fixed,p))
        for bad in ('借鉴参考论文第2章的组织。','第2章中“数据集设计”需要细化。',
                    '本论文第8章“联合建模”需要细化。','第2章写得很好。',
                    '第2章中“联合建模”是原文的亮点。','本论文第2章“无关的节”适合作为参考。'):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError,'章号'):
                check_chapter_claims(bind_student_chapter_mentions(advice(('绪论',[]),('时序联合建模',[]),claim=bad),p),p)

    def test_server_supplies_source_reason_only_for_compatible_target(self):
        section='第6章 原型测试 · PDF 第62页'
        purpose='先模拟再实地测试。'
        source=dict(citation_id='K000000000001', title='温室监控论文',section=section,content_kind='paper_reference',
                    excerpt='进入使用环境核对原型是否满足用户提出的需求。',scope='论文正文片段；核读职能：平台测试；正文')
        options=_evidence_options([source],[dict(title=source['title'],notes=[section+'｜'+purpose])])
        proposal=advice(('方法设计',['模型构建']),('平台实现',['功能测试']))
        for row in proposal['outline']:
            row['evidence_ids']=[]
        link=dict(chapter=1,evidence_id='E1',reason='参考论文第五章进行了平台验收。')
        self.assertFalse(_add_link(link,proposal,options))
        self.assertFalse(proposal['outline'][0]['evidence_ids'])
        self.assertTrue(_add_link(dict(link,chapter=2),proposal,options))
        self.assertEqual(proposal['outline'][1]['points'], ['参考写法：'+purpose])

    def test_implicit_draft_references_are_bound_to_the_unique_actual_subject(self):
        p = {'fields':{'requirements':'平台的功能测试和算法的对比实验分别放在哪里？'},
             'sources':[{'title':'人工参考论文','section':'第6章 系统测试 · PDF 第62页'}]}
        draft = advice(('绪论',[]),('算法性能评估与对比实验',[]),('平台设计',['功能测试与使用示例']),
                       claim='第2章不出现平台相关描述，确保算法评估的客观性。')
        draft['suggestions'].append({'text':'第三章的功能测试不引用算法指标。'})
        draft['outline'][2]['points'] = ['说明验收安排；区别于第2章的算法评估，本章验证系统是否按设计运行。']
        fixed = bind_student_chapter_mentions(draft,p)
        check_chapter_claims(fixed,p)
        self.assertIn('《算法性能评估与对比实验》',fixed['suggestions'][0]['text'])
        self.assertIn('《平台设计》',fixed['suggestions'][1]['text'])
        self.assertIn('区别于《算法性能评估与对比实验》',fixed['outline'][2]['points'][0])
        self.assertEqual(placement_summary(fixed,p['fields']),{'algorithm':[2],'platform':[3],'mode':'分章'})
        self.assertEqual(bind_student_chapter_mentions(fixed,p),fixed)
        for bad in ('第2章的功能测试不讨论指标。','第3章不写界面，确保算法评估的客观性。',
                    '参见原论文。第3章的功能测试不讨论指标。','第3章的功能测试平台开发是重点。',
                    '第2章不涉及算法评估，确保算法评估的独立性。','第3章的功能测试见人工参考论文。'):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError,'章号'):
                check_chapter_claims(bind_student_chapter_mentions({**draft,'suggestions':[{'text':bad}]},p),p)
        draft['outline'][0]['children'].append({'title':'功能测试流程','children':[]})
        with self.assertRaisesRegex(ValueError,'章号'):
            check_chapter_claims(bind_student_chapter_mentions(draft,p),p)

    def test_source_link_reason_is_not_reinterpreted_as_a_student_comparison(self):
        draft = advice(('绪论',[]),('算法性能评估',[]),('平台测试',[]))
        draft['outline'][2].update(evidence_ids=['E1'],points=['安排测试。','区别于第2章的算法评估，本章验证系统。'])
        p = {'fields':FIELDS,'sources':[{'section':'第2章 其他方法 · PDF 第20页'}]}
        with self.assertRaisesRegex(ValueError,'章号'):
            check_chapter_claims(bind_student_chapter_mentions(draft,p),p)

    def test_conditional_student_destination_and_structured_link_target(self):
        options = [dict(id='E2',title='某篇参考论文',section='第6章 实验设计 · PDF 第25页',content_kind='paper_reference')]
        p = dict(fields=FIELDS,sources=options)
        note = '若已有试用反馈，可在第3章‘功能测试’中单列‘可用性反馈’小节。'
        draft = advice(('绪论',[]),('算法评估',['实验设置']),('平台实现',['功能测试与验收']),claim=note)
        for ch in draft['outline']:
            ch.update(points=['组织本章材料。'],evidence_ids=[])
        reason = '在第2章‘实验设置’小节中说明评价方法，借鉴E2将数据和基线并列的写法。'
        self.assertTrue(_add_link(dict(chapter=2,evidence_id='E2',reason=reason),draft,options))
        fixed = bind_student_chapter_mentions(draft,p)
        check_chapter_claims(fixed,p)
        self.assertIn('可在《平台实现》的‘功能测试’',fixed['suggestions'][0]['text'])
        self.assertEqual(fixed['outline'][1]['points'][-1], reason.replace('第2章','《算法评估》的'))
        self.assertEqual(fixed['outline'][1]['evidence_ids'],['E2'])
        for bad in (note.replace('第3章','第2章'), note.replace('功能测试','无关标题'),
                    '原文写到，可在第3章‘功能测试’中单列验收。', '若有材料，可在第3章‘功能测试’中复现原文。',
                    note.replace('第3章','第7章')):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError,'章号'):
                check_chapter_claims(bind_student_chapter_mentions({**draft,'suggestions':[{'text':bad}]},p),p)
        for wrong in (reason.replace('第2章','第3章'), reason.replace('实验设置','算法评估'),
                      reason.replace('借鉴E2','借鉴E1'), reason.replace('借鉴E2','借鉴E2第6章')):
            bad = advice(('绪论',[]),('算法评估',['实验设置']),('平台实现',['实验设置']))
            for ch in bad['outline']:
                ch.update(points=['说明。'],evidence_ids=[])
            self.assertTrue(_add_link(dict(chapter=2,evidence_id='E2',reason=wrong),bad,options))
            with self.subTest(wrong=wrong), self.assertRaisesRegex(ValueError,'章号'):
                check_chapter_claims(bind_student_chapter_mentions(bad,p),p)

    def test_rejected_reference_cannot_survive_as_a_prose_attribution(self):
        known = {'E1','E2','E3'}
        self.assertEqual(_ground_attribution('本章验证平台功能，对应E3中的测试安排。',[],known),'本章验证平台功能。')
        valid = '本章说明实验设置，借鉴E1、E2中组织实验的方式。'
        self.assertEqual(_ground_attribution(valid,['E1','E2'],known),valid)
        for text in ('借鉴E3确定本章结构。','本章安排功能验证，对应E9的写法。',
                     '本章验证平台功能，对应E3中的测试安排；下一节说明过程。'):
            with self.subTest(text=text), self.assertRaises(EvidenceBasisError):
                _ground_attribution(text,[],known)

    def test_destination_uses_chapter_number_for_identical_subtitles(self):
        p = dict(fields=FIELDS,sources=[dict(section='第6章 平台评估 · PDF 第25页')])
        draft = advice(('模型评估',['实验设置']),('平台验证',['实验设置']),
                       claim='建议把联调的说明放在第2章的实验设置小节中。')
        fixed = bind_student_chapter_mentions(draft,p)
        check_chapter_claims(fixed,p)
        self.assertEqual(fixed['suggestions'][0]['text'],'建议把联调的说明放在《平台验证》的实验设置小节中。')
        self.assertEqual(bind_student_chapter_mentions(draft,dict(fields=FIELDS,sources=[])),fixed)
        for note in ('建议把联调的说明放在第2章的实验设置协议小节中。','参照原文，将结果归入第2章的实验设置小节中。'):
            with self.subTest(note=note), self.assertRaisesRegex(ValueError,'章号'):
                check_chapter_claims(bind_student_chapter_mentions({**draft,'suggestions':[{'text':note}]},p),p)
        draft['outline'][1]['children'] = [{'title':s,'children':[]} for s in ('功能测试与联调','功能测试与验收')]
        draft['suggestions'] = [{'text':'若已有材料，可在第2章“功能测试”中补充说明。'}]
        with self.assertRaisesRegex(ValueError,'章号'):
            check_chapter_claims(bind_student_chapter_mentions(draft,p),p)

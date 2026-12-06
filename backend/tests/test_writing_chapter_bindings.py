"""Draft chapter relationships and knowledge-base evidence occupy separate namespaces."""

from copy import deepcopy
import json
import os
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from agent.writing_advice_contract import EvidenceBasisError
from agent.writing_advice_core import (
    ChapterPointMismatch, GroundedOutputFormatError, _compact_evidence,
    _directory_draft, _evidence_options, run_writing_advice,
)
from agent.writing_chapter_layout import ChapterClaimError, bind_student_chapter_mentions, check_chapter_claims
from tests.test_writing_evidence_contract import artificial_payload


def example():
    payload = artificial_payload()
    source = next(s for s in payload['sources'] if s['content_kind']=='paper_reference')
    section = '第3章 效果分析 · PDF 第12页'
    source.update(section=section,scope='论文正文片段；核读职能：算法评估；')
    sources = [source, {**source,'citation_id':'K000000000099','section':'系统测试 · PDF 第22页',
                        'excerpt':'系统验收按业务流程说明各模块的测试范围。','scope':'论文正文片段；'}]
    payload.update(outline_depth=3, require_paper_evidence=True,sources=sources,
                   reference_structures=[dict(title=source['title'],headings=['效果分析'],
                                              notes=[section+'｜先交代评价指标，再展示效果。'],truncated=False)])
    payload['fields'].update(requirements='算法效果评估和平台功能测试适合分章吗？')
    chapters = [dict(title=t,point='组织本章的研究材料。',sections=[s]) for t,s in (
        ('绪论',['研究背景','问题定义']),('算法性能验证',['实验评估','误差分析']),
        ('系统功能测试',['业务场景','告警流程']),('总结与展望',['研究局限']))]
    raw = dict(chapters=chapters, references=[dict(chapter=2,evidence_id='E1')],
               suggestions=[dict(draft_chapters=[2,3],text='前者组织指标实验，后者核对应用流程。')],questions=[])
    return payload, raw


class ChapterBindingsTests(unittest.TestCase):
    def test_structured_chapter_targets_and_source_links(self):
        p,raw = example()
        opt = _evidence_options(p['sources'],p['reference_structures'])
        out = _compact_evidence(raw,p,opt)
        self.assertEqual(out['suggestions'][0]['text'],'《算法性能验证》与《系统功能测试》：前者组织指标实验，后者核对应用流程。')
        self.assertEqual(out['outline'][1]['evidence_ids'],['E1'])
        self.assertEqual(out['outline'][1]['points'][-1],'参考写法：先交代评价指标，再展示效果。')
        self.assertEqual(out['evidence'][0]['citation_id'],p['sources'][0]['citation_id'])
        for ids,note in (([True],'甲乙'),([5],'指向不存在的章'),([2,2],'重复'),(['E1'],'不是学生章节'),
                         ([2],'见第3章'),([2],'呼应E1')):
            with self.subTest(ids=ids,note=note), self.assertRaises(GroundedOutputFormatError):
                _directory_draft({**raw,'suggestions':[dict(draft_chapters=ids,text=note)]},p)

    def test_legacy_boundary_needs_two_distinct_verified_roles(self):
        p,raw = example()
        note = '第2章中‘实验评估’小节应避免混入界面截图，确保与第3章职责边界清晰'
        def check(text):
            draft=_directory_draft({**raw,'suggestions':[text]},p)
            out=bind_student_chapter_mentions(draft,p)
            check_chapter_claims(out,p)
            return out['suggestions'][0]['text']
        self.assertIn('与《系统功能测试》',check(note))
        for bad in (note.replace('与第3章','与第1章'),note.replace('实验评估','无关标题'),
                    note.replace('避免混入界面截图','参考原文'), '确保与第3章职责边界清晰'):
            with self.subTest(note=bad),self.assertRaises(ChapterClaimError):
                check(bad)
        raw['chapters'][0]['sections'][0][0]='平台功能测试'
        with self.assertRaises(ChapterClaimError):
            check(note)

    def test_invalid_inline_reference_is_not_relabelled_or_silently_dropped(self):
        p,raw = example()
        opts=_evidence_options(p['sources'],p['reference_structures'])
        raw['chapters'][1]['point'] = '说明验证方法，呼应E2中的写法。'
        with self.assertRaises(ChapterPointMismatch):
            _compact_evidence(raw,p,opts)


class TargetedPointRepairTests(unittest.IsolatedAsyncioTestCase):
    async def test_hidden_question_cannot_reject_grounded_outline_or_supply_its_evidence(self):
        p, raw = example()
        raw['references'].append(dict(chapter=3,evidence_id='E1'))
        for legacy in (False, True):
            output = deepcopy(raw)
            if legacy:
                output['questions'] = ['E2中的数据是否已使用？']
            else:
                output.pop('questions')
            model = SimpleNamespace(invoke=AsyncMock(return_value=SimpleNamespace(content=json.dumps(output))))
            with self.subTest(legacy=legacy), patch.dict(os.environ,{'DASHSCOPE_API_KEY':'offline'}), \
                    patch('agent.model_transport.paper_model_configs',return_value=('offline','offline')), \
                    patch('openjiuwen.core.foundation.llm.Model',return_value=model):
                result = (await run_writing_advice(p))['advice']
            self.assertEqual(model.invoke.await_count, 1)
            self.assertEqual(result['questions'], [])
            self.assertEqual(result['outline'][1]['evidence_ids'], ['E1'])
            self.assertEqual(result['outline'][2]['evidence_ids'], [])
        options = _evidence_options(p['sources'],p['reference_structures'])
        with self.assertRaises(EvidenceBasisError):
            _compact_evidence({**raw, 'references':[], 'questions':['参考E1？']},p,options)

    async def test_only_point_can_change_even_if_model_attempts_to_replace_outline_or_links(self):
        p,raw = example()
        raw['chapters'][1]['point']='评价检测效果；呼应E1、E2中的组织逻辑。'
        original=deepcopy(raw)
        for replacement in ({'point':'先组织实验评估，再讨论误差。'}, {'point':'参照E2的安排。'},
                            {'point':'重写全部内容。','references':[]}, {'point':'放在第1章讨论。'}):
            model=SimpleNamespace(invoke=AsyncMock(side_effect=[
                SimpleNamespace(content=json.dumps(value,ensure_ascii=False)) for value in (raw,replacement)]))
            with self.subTest(reply=replacement), patch.dict(os.environ,{'DASHSCOPE_API_KEY':'offline'}), \
                    patch('agent.model_transport.paper_model_configs',return_value=('offline','offline')), \
                    patch('openjiuwen.core.foundation.llm.Model',return_value=model):
                if replacement['point'].startswith('先组织'):
                    result=(await run_writing_advice(p))['advice']
                    self.assertEqual(result['outline'][1]['points'][0],replacement['point'])
                    self.assertEqual(result['outline'][1]['evidence_ids'],['E1'])
                    self.assertEqual([r['title'] for r in result['outline']],[r['title'] for r in original['chapters']])
                    self.assertEqual(result['outline'][1]['children'][0]['children'][0]['title'],'误差分析')
                else:
                    with self.assertRaises(EvidenceBasisError):
                        await run_writing_advice(p)
            self.assertEqual(model.invoke.await_count,2)
            sent=json.loads(model.invoke.await_args_list[1].kwargs['messages'][1]['content'])
            self.assertEqual(sent, {k:raw['chapters'][1][k] for k in ('title','sections')})

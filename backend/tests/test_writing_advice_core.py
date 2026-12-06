"""The Jiuwen generation boundary receives evidence as data, not canned outcome replies."""

import json
import os
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
from agent.writing_advice_core import (
    ADVICE_PROMPT, STRUCTURE_SCOPE, GroundedOutputFormatError, WritingModelProblem, run_writing_advice,
)
from agent.writing_advice_contract import EvidenceBasisError, WRITING_CORE_SECONDS, WRITING_MODEL_SECONDS, WRITING_REPAIR_SECONDS, parse_generated_advice
from agent.writing_advice_evaluation import guidance_cases
from tests.test_writing_advice import fake_model
from tests.test_writing_evidence_contract import artificial_payload


class WritingAdviceCoreRouteTests(unittest.TestCase):
    def test_repair_messages_meet_cloud_json_mode_contract(self):
        from agent.writing_advice_core import CHAPTER_POINT_PROMPT, writing_messages
        for prompt in (CHAPTER_POINT_PROMPT, '只选择一个参考证据。'):
            messages = writing_messages(prompt, '{"title":"人工章节"}')
            self.assertIn('json', messages[0]['content'].lower())
            self.assertEqual(json.loads(messages[1]['content']), {'title':'人工章节'})

    def test_timeout_is_reported_as_safe_gateway_timeout(self):
        from agent_core_service import AgentCoreHandler

        handler = object.__new__(AgentCoreHandler)
        handler.path = '/writing-advice'
        handler.headers = {'Content-Length': '2', 'X-Agent-Internal-Token': 'offline-test-token'}
        handler.client_address = ('127.0.0.1', 1234)
        handler._read_json = Mock(return_value={})
        handler._send_json = Mock()
        with patch.dict(os.environ, {'AGENT_INTERNAL_TOKEN': 'offline-test-token'}), \
                patch('agent.writing_advice_core.run_writing_advice', new=AsyncMock(side_effect=WritingModelProblem('model_timeout'))):
            handler.do_POST()
        handler._send_json.assert_called_once_with(
            {'success': False, 'code': 'model_timeout', 'message': 'Writing model request failed'}, 504)


class WritingAdviceCoreTests(unittest.IsolatedAsyncioTestCase):
    async def test_work_mismatch_has_targeted_single_repair(self):
        from agent.writing_outline_work import WorkOutlineError
        payload = {'fields': {**guidance_cases()[0]['fields'], 'completed_work': '已完成消息推送，未训练新模型。'},
                   'sources': [], 'outline_depth': 3}
        valid = fake_model(payload)['advice']
        valid['outline'][1]['children'][0]['children'][0]['title'] = '告警消息推送'
        bad = deepcopy(valid)
        bad['outline'][1]['children'][0]['children'][0]['title'] = '模型训练策略'
        for second in (valid, bad):
            model = SimpleNamespace(invoke=AsyncMock(side_effect=[SimpleNamespace(content=json.dumps(row)) for row in (bad, second)]))
            with patch.dict(os.environ, {'DASHSCOPE_API_KEY':'artificial-offline-marker'}), \
                    patch('agent.model_transport.paper_model_configs', return_value=('fake','fake')), \
                    patch('openjiuwen.core.foundation.llm.Model', return_value=model):
                if second is valid:
                    self.assertEqual((await run_writing_advice(payload))['advice'], valid)
                else:
                    with self.assertRaises(WorkOutlineError):
                        await run_writing_advice(payload)
            self.assertEqual(model.invoke.await_count, 2)
            first, repair = [call.kwargs['messages'] for call in model.invoke.await_args_list]
            self.assertEqual(first[1], repair[1])
            self.assertEqual(json.loads(first[1]['content'])['work_inventory']['done'], ['消息推送'])
            self.assertIn('主体目录缺少：消息推送', repair[0]['content'])
            self.assertIn('模型训练', repair[0]['content'])

    async def test_optional_note_does_not_leave_the_experiment_chapter_at_the_end(self):
        payload = {'fields': {**guidance_cases()[0]['fields'], 'requirements': ''}, 'sources': [], 'outline_depth': 3}
        advice = fake_model(payload)['advice']
        advice['outline'][-1]['title'] = '实验分析与结果讨论'
        advice['outline'][-1]['children'] = deepcopy(advice['outline'][0]['children'])
        client = SimpleNamespace(invoke=AsyncMock(return_value=SimpleNamespace(content=json.dumps(advice))))
        with patch.dict(os.environ, {'DASHSCOPE_API_KEY': 'artificial-offline-marker'}), \
                patch('agent.model_transport.paper_model_configs', return_value=('fake-client', 'fake-config')), \
                patch('openjiuwen.core.foundation.llm.Model', return_value=client):
            result = await run_writing_advice(payload)
        client.invoke.assert_awaited_once()
        prompt = client.invoke.await_args.kwargs['messages'][0]['content']
        self.assertIn('可留空', prompt)
        self.assertIn('完整论文主体三级目录', prompt)
        self.assertEqual(result['outline_completion'], 'closing_added')
        self.assertEqual(result['advice']['outline'][:-1], advice['outline'])
        self.assertEqual(result['advice']['outline'][-1]['title'], '总结与展望')

    async def test_full_outline_without_a_closure_uses_the_existing_repair_budget(self):
        payload = {'fields': guidance_cases()[0]['fields'], 'sources': [], 'outline_depth': 3}
        valid = fake_model(payload)['advice']
        invalid = {**valid, 'outline': [{**valid['outline'][0], 'title': f'研究内容{n}'} for n in range(8)]}
        client = SimpleNamespace(invoke=AsyncMock(side_effect=[
            SimpleNamespace(content=json.dumps(row)) for row in (invalid, valid)]))
        with patch.dict(os.environ, {'DASHSCOPE_API_KEY': 'artificial-offline-marker'}), \
                patch('agent.model_transport.paper_model_configs', return_value=('fake-client', 'fake-config')), \
                patch('openjiuwen.core.foundation.llm.Model', return_value=client):
            result = await run_writing_advice(payload)
        self.assertEqual(result['advice'], valid)
        self.assertEqual(client.invoke.await_count, 2)
        first, second = [call.kwargs['messages'] for call in client.invoke.await_args_list]
        self.assertIn('不超过八章', second[0]['content'])
        self.assertEqual(first[1], second[1])

    async def test_three_level_outline_repairs_once_without_changing_input(self):
        payload = {'fields': guidance_cases()[0]['fields'], 'sources': [], 'outline_depth': 3}
        valid = fake_model(payload)['advice']
        invalid = deepcopy(valid)
        invalid['outline'][0]['children'][0]['children'] = []
        client = SimpleNamespace(invoke=AsyncMock(side_effect=[
            SimpleNamespace(content=json.dumps(row)) for row in (invalid, valid)]))
        limits = []

        async def awaited(coroutine, *, timeout):
            limits.append(timeout)
            return await coroutine

        with patch.dict(os.environ, {'DASHSCOPE_API_KEY': 'artificial-offline-marker'}), \
                patch('agent.model_transport.paper_model_configs', return_value=('fake-client', 'fake-config')) as config, \
                patch('agent.writing_advice_core.asyncio.wait_for', side_effect=awaited), \
                patch('openjiuwen.core.foundation.llm.Model', return_value=client):
            result = await run_writing_advice(payload)
        config.assert_called_once_with('artificial-offline-marker', timeout=WRITING_MODEL_SECONDS)
        self.assertEqual(limits, [WRITING_MODEL_SECONDS, WRITING_REPAIR_SECONDS])
        self.assertGreater(WRITING_CORE_SECONDS, sum(limits))
        self.assertEqual(result['advice'], valid)
        self.assertEqual(client.invoke.await_count, 2)
        calls = [call.kwargs['messages'] for call in client.invoke.await_args_list]
        self.assertIn('章 → 节 → 小节', calls[0][0]['content'])
        self.assertIn('每章有节', calls[1][0]['content'])
        self.assertEqual(calls[0][1], calls[1][1])

    async def test_same_prompt_passes_outcome_as_user_data_and_uses_real_contract(self):
        client = SimpleNamespace(invoke=AsyncMock())
        cases = guidance_cases()[:3]
        with patch.dict(os.environ, {'DASHSCOPE_API_KEY': 'artificial-offline-marker'}), \
                patch('agent.model_transport.paper_model_configs', return_value=('artificial-client', 'artificial-config')), \
                patch('openjiuwen.core.foundation.llm.Model', return_value=client) as model:
            for case in cases:
                payload = {'fields': {**case['fields'], 'completed_work': '已完成预约模块与并发验证。'}, 'sources': []}
                advice = fake_model(payload)['advice']
                client.invoke.return_value = SimpleNamespace(content=json.dumps(advice, ensure_ascii=False))
                result = await run_writing_advice(payload)
                sent = client.invoke.call_args.kwargs
                self.assertEqual(sent['messages'][0], {'role': 'system', 'content': STRUCTURE_SCOPE + '\n' + ADVICE_PROMPT + '\n仅返回符合上述格式的 JSON 对象。'})
                self.assertIn('不建议新增算法', sent['messages'][0]['content'])
                self.assertEqual(json.loads(sent['messages'][1]['content']), payload)
                self.assertIsNone(sent['tools'])
                self.assertEqual(result['advice'], advice)
                self.assertEqual(result['executed_by'], 'jiuwen_writing_advice')
            self.assertEqual(model.call_count, 3)

    async def test_invalid_citation_is_not_returned_as_a_success(self):
        payload = {'fields': guidance_cases()[0]['fields'], 'sources': []}
        advice = fake_model(payload)['advice']; advice['suggestions'][0]['citation_ids'] = ['K' + '0' * 12]
        client = SimpleNamespace(invoke=AsyncMock(return_value=SimpleNamespace(content=json.dumps(advice))))
        with patch.dict(os.environ, {'DASHSCOPE_API_KEY': 'artificial-offline-marker'}), \
                patch('agent.model_transport.paper_model_configs', return_value=('artificial-client', 'artificial-config')), \
                patch('openjiuwen.core.foundation.llm.Model', return_value=client):
            with self.assertRaises(ValueError): await run_writing_advice(payload)
        client.invoke.assert_awaited_once()

    async def test_reviewed_mode_sends_conditions_but_no_local_reference(self):
        payload = {'fields': guidance_cases()[0]['fields'], 'sources': [],
                   'confirmed_conditions': [{'text': 'Define applicant workflow', 'mode': 'required'}]}
        advice = fake_model(payload)['advice']
        client = SimpleNamespace(invoke=AsyncMock(return_value=SimpleNamespace(content=json.dumps(advice))))
        with patch.dict(os.environ, {'DASHSCOPE_API_KEY': 'artificial-offline-marker'}), \
                patch('agent.model_transport.paper_model_configs', return_value=('fake-client', 'fake-config')), \
                patch('openjiuwen.core.foundation.llm.Model', return_value=client):
            result = await run_writing_advice(payload)
            self.assertEqual(result['advice']['evidence'], [])
            self.assertEqual(json.loads(client.invoke.call_args.kwargs['messages'][1]['content']), payload)
            wrong = {**payload, 'sources': artificial_payload()['sources']}
            with self.assertRaises(ValueError):
                await run_writing_advice(wrong)
        client.invoke.assert_awaited_once()

    async def test_reference_directory_with_unlinked_chapters_repairs_only_the_evidence_map(self):
        payload = {**artificial_payload(), 'require_paper_evidence':True, 'outline_depth':3,
                   'reference_structures':[dict(title='人工参考',headings=['第一章 绪论','第二章 系统设计'],
                       notes=['第一章 绪论｜界定问题','第二章 系统设计｜说明模块之间的关系'],truncated=False)]}
        payload['fields'] = {**payload['fields'], 'completed_work':'以运维监控数据为对象，采用时间序列预测。'}
        payload['sources'] = [next(s for s in payload['sources'] if s['content_kind']=='paper_reference')]
        from agent.writing_advice_contract import BODY_SOURCE_SCOPE
        payload['sources'][0]['scope']=BODY_SOURCE_SCOPE+'人工'
        draft=fake_model(payload)['advice']
        draft['evidence']=[]
        for row in draft['outline']+draft['suggestions']:
            row['evidence_ids']=[]
        reply={'chapter':2,'evidence_id':'E1','reason':'先说明功能划分，再展开验证流程。'}
        client=SimpleNamespace(invoke=AsyncMock(side_effect=[
            SimpleNamespace(content=json.dumps(draft)),SimpleNamespace(content=json.dumps(reply))]))
        with patch.dict(os.environ,{'DASHSCOPE_API_KEY':'artificial-offline-marker'}), \
                patch('agent.model_transport.paper_model_configs',return_value=('client','config')), \
                patch('openjiuwen.core.foundation.llm.Model',return_value=client):
            result=await run_writing_advice(payload)
        self.assertEqual(client.invoke.await_count,2)
        first,second=[json.loads(x.kwargs['messages'][1]['content']) for x in client.invoke.await_args_list]
        self.assertNotIn('work_inventory', first)
        self.assertEqual(first['reference_structures'],payload['reference_structures'])
        self.assertEqual(set(second),{'chapters','evidence_options'})
        self.assertEqual(result['advice']['outline'][1]['evidence_ids'],['E1'])
        self.assertEqual(result['advice']['evidence'][0]['citation_id'],payload['sources'][0]['citation_id'])

    async def test_network_failure_does_not_produce_a_fallback_outline_or_retry(self):
        payload = {'fields': guidance_cases()[0]['fields'], 'sources': []}
        client = SimpleNamespace(invoke=AsyncMock(side_effect=RuntimeError('artificial-network-failure')))
        with patch.dict(os.environ, {'DASHSCOPE_API_KEY': 'artificial-offline-marker'}), \
                patch('agent.model_transport.paper_model_configs', return_value=('artificial-client', 'artificial-config')), \
                patch('openjiuwen.core.foundation.llm.Model', return_value=client):
            with self.assertRaises(RuntimeError): await run_writing_advice(payload)
        client.invoke.assert_awaited_once()

    async def test_sdk_wrapped_timeout_and_authentication_are_classified_without_retry(self):
        import httpx
        from openai import APITimeoutError, AuthenticationError, RateLimitError

        request = httpx.Request('POST', 'https://artificial.invalid/v1/chat/completions')
        errors = [
            (APITimeoutError(request), 'model_timeout'),
            (AuthenticationError('artificial sensitive message', response=httpx.Response(401, request=request), body=None), 'model_auth'),
            (RateLimitError('artificial sensitive message', response=httpx.Response(429, request=request), body=None), 'model_rate_limited'),
        ]
        payload = {'fields': guidance_cases()[0]['fields'], 'sources': [], 'outline_depth': 3}
        for upstream, code in errors:
            with self.subTest(code=code):
                wrapped = RuntimeError('artificial SDK wrapper')
                wrapped.__cause__ = upstream
                model = SimpleNamespace(invoke=AsyncMock(side_effect=wrapped))
                with patch.dict(os.environ, {'DASHSCOPE_API_KEY': 'artificial-offline-marker'}), \
                        patch('agent.model_transport.paper_model_configs', return_value=('fake-client', 'fake-config')), \
                        patch('openjiuwen.core.foundation.llm.Model', return_value=model):
                    with self.assertRaises(WritingModelProblem) as caught:
                        await run_writing_advice(payload)
                self.assertEqual(str(caught.exception), code)
                model.invoke.assert_awaited_once()

    async def test_bad_evidence_links_get_one_repair_with_the_same_authorized_input(self):
        payload = artificial_payload()
        valid = fake_model(payload)['advice']
        bad = deepcopy(valid)
        bad['suggestions'][0]['evidence_ids'] = ['E4', payload['sources'][0]['citation_id']]
        client = SimpleNamespace(invoke=AsyncMock(side_effect=[
            SimpleNamespace(content=json.dumps(bad)), SimpleNamespace(content=json.dumps(valid)),
        ]))
        with patch.dict(os.environ, {'DASHSCOPE_API_KEY': 'artificial-offline-marker'}), \
                patch('agent.model_transport.paper_model_configs', return_value=('artificial-client', 'artificial-config')), \
                patch('openjiuwen.core.foundation.llm.Model', return_value=client):
            result = await run_writing_advice(payload)
        self.assertEqual(result['advice'], valid)
        self.assertEqual(client.invoke.await_count, 2)
        second = client.invoke.await_args_list[1].kwargs['messages']
        self.assertIn('摘录关联编号无效', second[0]['content'])
        self.assertEqual(len(second), 2)
        self.assertEqual(json.loads(second[1]['content']), payload)

    async def test_repair_never_retries_again_or_accepts_invalid_quotes(self):
        payload = artificial_payload()
        bad_link = fake_model(payload)['advice']
        bad_link['suggestions'][0]['evidence_ids'] = ['E4']
        bad_quote = deepcopy(bad_link)
        bad_quote['evidence'][0]['quote'] = '人工资料中不存在的摘录内容。'
        for replies, error, count in (([bad_link, bad_link], EvidenceBasisError, 2),
                                      ([bad_link, bad_quote], ValueError, 2),
                                      ([bad_quote], ValueError, 1)):
            with self.subTest(error=error, count=count):
                client = SimpleNamespace(invoke=AsyncMock(side_effect=[
                    SimpleNamespace(content=json.dumps(reply)) for reply in replies
                ]))
                with patch.dict(os.environ, {'DASHSCOPE_API_KEY': 'artificial-offline-marker'}), \
                        patch('agent.model_transport.paper_model_configs', return_value=('artificial-client', 'artificial-config')), \
                        patch('openjiuwen.core.foundation.llm.Model', return_value=client):
                    with self.assertRaises(error):
                        await run_writing_advice(payload)
                self.assertEqual(client.invoke.await_count, count)

    async def test_grounded_generation_fills_verbatim_quote_from_server_selected_id(self):
        payload = {**artificial_payload(), 'require_paper_evidence': True}
        original = '人工论文针对预约平台\n设计了容量控制与并发场景验证。每组测试独立复核。'
        payload['sources'][0]['excerpt'] = original
        payload['sources'][1]['content_kind'] = 'requirement'
        advice = fake_model(payload)['advice']
        advice['evidence'] = []
        client = SimpleNamespace(invoke=AsyncMock(return_value=SimpleNamespace(content=json.dumps(advice))))
        with patch.dict(os.environ, {'DASHSCOPE_API_KEY': 'artificial-offline-marker'}), \
                patch('agent.model_transport.paper_model_configs', return_value=('artificial-client', 'artificial-config')), \
                patch('openjiuwen.core.foundation.llm.Model', return_value=client):
            result = await run_writing_advice(payload)
        model_input = json.loads(client.invoke.call_args.kwargs['messages'][1]['content'])
        self.assertEqual(set(model_input), {'fields', 'evidence_options'})
        self.assertTrue(all('citation_id' not in option for option in model_input['evidence_options']))
        self.assertEqual(model_input['evidence_options'][0]['quote'], original)
        self.assertEqual(result['advice']['evidence'], [dict(id='E1', citation_id=payload['sources'][0]['citation_id'], quote=original)])
        self.assertEqual(parse_generated_advice(result['advice'], payload), result['advice'])
        client.invoke.assert_awaited_once()

    async def test_grounded_output_repairs_once_without_accepting_model_written_quotes(self):
        payload = {**artificial_payload(), 'require_paper_evidence': True}
        valid = fake_model(payload)['advice']
        valid['evidence'] = []
        wrong_quote = deepcopy(valid)
        wrong_quote['evidence'] = [{'id': 'E1', 'citation_id': payload['sources'][0]['citation_id'], 'quote': '改写后的摘录。'}]
        wrong_link = deepcopy(valid)
        wrong_link['suggestions'][0]['evidence_ids'] = ['E8']
        leaked_internal_id = deepcopy(valid)
        leaked_internal_id['summary'] += '（' + payload['sources'][0]['citation_id'] + '）'
        for replies, error in (([wrong_quote, valid], None), ([leaked_internal_id, valid], None),
                               ([wrong_quote, wrong_quote], GroundedOutputFormatError),
                               ([wrong_link, wrong_link], EvidenceBasisError)):
            with self.subTest(error=error):
                client = SimpleNamespace(invoke=AsyncMock(side_effect=[SimpleNamespace(content=json.dumps(reply)) for reply in replies]))
                with patch.dict(os.environ, {'DASHSCOPE_API_KEY': 'artificial-offline-marker'}), \
                        patch('agent.model_transport.paper_model_configs', return_value=('artificial-client', 'artificial-config')), \
                        patch('openjiuwen.core.foundation.llm.Model', return_value=client):
                    if error:
                        with self.assertRaises(error):
                            await run_writing_advice(payload)
                    else:
                        result = await run_writing_advice(payload)
                        self.assertEqual(result['advice']['evidence'][0]['quote'], payload['sources'][0]['excerpt'])
                self.assertEqual(client.invoke.await_count, 2)
                self.assertEqual(client.invoke.await_args_list[0].kwargs['messages'][1], client.invoke.await_args_list[1].kwargs['messages'][1])

    async def test_body_evidence_must_be_linked_to_a_chapter_not_just_a_suggestion(self):
        payload = {**artificial_payload(), 'outline_depth': 3, 'require_paper_evidence': True}
        source = payload['sources'][0]
        source['scope'] = '论文正文片段；仅用于人工验收'
        source['section'] = '3.2 系统实现 · 第24页第3行'
        valid = fake_model(payload)['advice']
        valid['evidence'] = []
        wrong = deepcopy(valid)
        wrong['outline'][0]['evidence_ids'] = []
        client = SimpleNamespace(invoke=AsyncMock(side_effect=[SimpleNamespace(content=json.dumps(row)) for row in (wrong, valid)]))
        with patch.dict(os.environ, {'DASHSCOPE_API_KEY': 'artificial-offline-marker'}), \
                patch('agent.model_transport.paper_model_configs', return_value=('fake-client', 'fake-config')), \
                patch('openjiuwen.core.foundation.llm.Model', return_value=client):
            result = await run_writing_advice(payload)
        self.assertEqual(result['advice']['outline'][0]['evidence_ids'], ['E1'])
        self.assertEqual(result['advice']['evidence'][0]['quote'], source['excerpt'])
        self.assertEqual(client.invoke.await_count, 2)
        self.assertIn('对应的正文 E 编号', client.invoke.await_args_list[-1].kwargs['messages'][0]['content'])


if __name__ == '__main__':
    unittest.main()

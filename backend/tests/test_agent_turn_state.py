"""Deterministic task continuity, scope guards and read-only result recovery."""

import json
import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.decision import InvalidAgentDecision
from agent.dynamic_core import DynamicRun, build_react_agent, compact_observation, constrain_check_tools, repair_final_decision, run_dynamic_agent
from agent.observations import summarize_terms
from agent.turn_state import InvalidTurnState, TURN_SCHEMA, ground_history_fields, interpret_turn, parse_turn_state


def frame(kind="check", checks=(), source="unspecified", quote="", goal="检查论文"):
    return {"kind": kind, "goal": goal, "scope_source": source, "scope_quote": quote,
            "requested_checks": list(checks)}


def payload(pending=None, files=True):
    return {"message": "我上传好了", "role": "student", "allowed_checks": ["format_check", "term_check"],
            "available_files": [{"file_id": 7, "title": "论文"}] if files else [],
            "context": {"pending_task": pending}}


def pending(checks=("format_check",), missing=("file",)):
    return {"goal": "只核对排版", "requested_checks": list(checks), "missing_slots": list(missing)}


def decision(answer="回复", evidence=()):
    return {"action": "reply", "answer": answer, "reply_kind": "tool_result" if evidence else "conversation",
            "evidence_tools": list(evidence), "missing_slots": [], "requested_checks": []}


class TurnSchemaTests(unittest.TestCase):
    def test_preference_proposal_requires_explicit_grounded_long_term_words(self):
        message = "这次先列三项修改建议"
        proposal = {**frame("conversation"), "preference_request": "enable_priority_three", "preference_quote": message}
        with self.assertRaises(InvalidTurnState):
            parse_turn_state(proposal, message, None)
        quote = "以后解读结果先列三项修改建议"
        with self.assertRaises(InvalidTurnState):
            parse_turn_state({**proposal, "preference_quote": quote}, message, None)
        self.assertEqual(parse_turn_state({**proposal, "preference_quote": quote}, quote, None)["preference_request"],
                         "enable_priority_three")

    def test_history_quote_and_order_are_grounded_in_actual_user_words(self):
        raw = json.dumps({**frame("result_followup"), "history_quote": "复合结构隔振实验",
                          "history_order": "latest", "history_order_quote": "最近一次"})
        message = "回看隔振那份第一次格式检查，先列标题问题的第一条。"
        grounded = parse_turn_state(ground_history_fields(raw, message), message, None)
        self.assertEqual(grounded["history_quote"], "隔振")
        self.assertEqual(grounded["history_order"], "first")
        self.assertEqual(grounded["history_order_quote"], "第一次")
        both = "隔振的第一次和最近一次都想看"
        self.assertNotIn("history_order", ground_history_fields(raw, both))
        negated = "隔振那份不是第一次，是最近一次"
        self.assertEqual(ground_history_fields(raw, negated)["history_order"], "latest")
        unnamed = "流体实验当时有什么问题"
        invented = json.dumps({**frame("result_followup"), "history_quote": "振动实验"})
        self.assertEqual(ground_history_fields(invented, unnamed)["history_quote"], unnamed)

    def test_term_severity_counts_use_all_pairs_not_only_displayed_examples(self):
        pairs = [{"severity": "high"}] + [{"severity": "medium"}] * 5 + [{"severity": "low"}] * 9
        data = {"total_terms": 15, "similar_pairs": pairs, "new_terms": []}
        summary = summarize_terms(data)
        self.assertEqual(len(summary["similar_pairs"]), 8)
        self.assertTrue(summary["similar_pairs_truncated"])
        self.assertEqual(summary["severity_counts"], {"high": 1, "medium": 5, "low": 9})
        self.assertEqual(compact_observation({"success": True, "data": data})["severity_counts"], summary["severity_counts"])

    def test_schema_and_current_message_scope(self):
        from jsonschema import Draft202012Validator
        Draft202012Validator.check_schema(TURN_SCHEMA)
        value = frame(checks=["format_check"], source="current_message", quote="术语先不管，只看排版")
        self.assertEqual(parse_turn_state(json.dumps(value), "术语先不管，只看排版", None), value)

    def test_continuation_cannot_enlarge_or_erase_agreed_scope(self):
        for value in (frame(checks=["format_check", "term_check"], source="pending_task"), frame()):
            with self.subTest(value=value), self.assertRaises(InvalidTurnState):
                parse_turn_state(value, "传好了", pending())

    def test_current_scope_requires_quote_from_current_message(self):
        for quote in ("", "检查术语", "原来只检查格式"):
            with self.subTest(quote=quote), self.assertRaises(InvalidTurnState):
                parse_turn_state(frame(checks=["term_check"], source="current_message", quote=quote),
                                 "传好了", pending())

    def test_unknown_scope_cannot_authorize_comprehensive_check(self):
        with self.assertRaises(InvalidTurnState):
            parse_turn_state(frame(checks=["format_check", "term_check"]), "传好了", pending(checks=[]))

    def test_non_check_turn_has_no_check_scope(self):
        for kind in ("conversation", "result_followup", "cancel", "other"):
            self.assertEqual(parse_turn_state(frame(kind), "你好", pending())["kind"], kind)
            with self.assertRaises(InvalidTurnState):
                parse_turn_state(frame(kind, checks=["format_check"]), "你好", pending())

    def test_inactive_optional_nulls_are_normalized_without_granting_a_task(self):
        value = {**frame('conversation', goal='查询页边距'), 'work_action': None, 'work_quote': '',
                 'work_source': 'current_message', 'batch_id': None, 'batch_quote': ''}
        result = parse_turn_state(value, '模板里的页边距是多少？', pending())
        self.assertEqual(result, frame('conversation', goal='查询页边距'))
        self.assertIsNone(value['work_action'])

    def test_empty_history_defaults_do_not_block_a_new_check(self):
        message = "另开一项，传感器实验稿只查术语，文件也稍后给"
        check = frame(checks=["term_check"], source="current_message", quote=message)
        for quote in ("", " ", None):
            with self.subTest(quote=quote):
                response = {**check, "history_quote": quote, "history_continue": False,
                            "history_action": None, "history_order": None, "history_order_quote": ""}
                self.assertEqual(parse_turn_state(response, message, None), check)

    def test_active_history_fields_are_not_discarded_to_allow_a_check(self):
        message = "给新稿查术语"
        check = frame(checks=["term_check"], source="current_message", quote=message)
        for extra in ({"history_quote": "旧论文"}, {"history_action": "term_check"}, {"history_continue": True}):
            with self.subTest(extra=extra), self.assertRaises(InvalidTurnState):
                parse_turn_state({**check, **extra}, message, None)
        with self.assertRaises(InvalidTurnState):
            parse_turn_state({**frame("result_followup"), "history_quote": "不在原话"}, "查旧结果", None)

    def test_active_work_still_rejects_null_action_or_source(self):
        for action, source in [(None, 'current_message'), ('start_batch_format', None)]:
            with self.subTest(action=action, source=source), self.assertRaises(InvalidTurnState):
                parse_turn_state({**frame('work'), 'work_action': action, 'work_source': source,
                                  'work_quote': '批量检查'}, '批量检查', None)

    def test_conversation_cannot_hide_an_executable_work_action_or_batch(self):
        for extra in ({'work_action': 'start_batch_format'}, {'batch_id': 7}):
            with self.subTest(extra=extra), self.assertRaises(InvalidTurnState):
                parse_turn_state({**frame('conversation'), **extra}, '查询学校规范', None)

    def test_schema_feedback_names_invalid_field_without_echoing_its_value(self):
        with self.assertRaises(InvalidTurnState) as raised:
            parse_turn_state({**frame('conversation'), 'work_action': 'unsafe-action-value'}, '查询规范', None)
        self.assertIn('work_action', str(raised.exception))
        self.assertNotIn('unsafe-action-value', str(raised.exception))

    def test_knowledge_read_flag_preserves_non_check_scope(self):
        value = {**frame('conversation', goal='查询学校规范'), 'knowledge_query': True}
        self.assertTrue(parse_turn_state(value, '请查一下学校要求', pending())['knowledge_query'])
        with self.assertRaises(InvalidTurnState):
            parse_turn_state({**value, 'requested_checks': ['format_check']}, '请查一下学校要求', pending())

    def test_invalid_frames_fail_closed(self):
        for value in ("not JSON", {}, [], {**frame(), "extra": True}, frame(goal="  ")):
            with self.subTest(value=value), self.assertRaises(InvalidTurnState):
                parse_turn_state(value, "传好了", None)

    def test_changed_goal_uses_new_message_not_old_scope(self):
        value = frame(checks=["term_check"], source="current_message", quote="改为只查专业用词")
        self.assertEqual(parse_turn_state(value, "改为只查专业用词", pending())["requested_checks"], ["term_check"])

    def test_explicit_new_vague_task_can_reset_scope_but_not_authorize_checks(self):
        text = "之前的范围不算了，重新帮我看看"
        value = frame(source="current_message", quote=text)
        self.assertEqual(parse_turn_state(value, text, pending())["requested_checks"], [])


class ScopeTests(unittest.IsolatedAsyncioTestCase):
    async def test_actual_core_ability_list_removes_checks_but_keeps_clarification(self):
        from openjiuwen.core.runner import Runner
        run = self.run_for(frame())
        agent, ids = build_react_agent(run, 'offline-test-key')
        try:
            self.assertEqual(constrain_check_tools(agent, run), [])
            names = {card.name for card in agent.ability_manager.list()}
            self.assertNotIn('format_check', names)
            self.assertNotIn('term_check', names)
            self.assertIn('ask_user', names)
            self.assertIn('get_last_result', names)
        finally:
            Runner.resource_mgr.remove_tool(tool_id=ids)
            await agent.clear_session(session_id=agent.card.id)

    def test_tools_advertised_only_for_current_confirmed_scope(self):
        from unittest.mock import Mock
        for value, files, allowed in [(frame(), True, []), (frame('conversation'), True, []),
                                      (frame('result_followup'), True, []),
                                      (frame(checks=['format_check']), True, ['format_check']),
                                      (frame(checks=['format_check']), False, [])]:
            with self.subTest(value=value, files=files):
                run = self.run_for(value, files=files)
                manager = Mock()
                self.assertEqual(constrain_check_tools(types.SimpleNamespace(ability_manager=manager), run), allowed)
                self.assertEqual([c.args[0] for c in manager.remove.call_args_list if c.args[0] in {'format_check', 'term_check'}],
                                 [n for n in ['format_check', 'term_check'] if n not in allowed])
                self.assertEqual(any(c.args[0] == 'ask_user' for c in manager.remove.call_args_list),
                                 value['kind'] == 'conversation')

    def run_for(self, value, saved=None, files=True, caller=None):
        run = DynamicRun(payload(saved, files), caller or (lambda *args: self.fail("must not execute")))
        run.apply_turn_state(value)
        return run

    async def test_upload_resolves_only_file_and_preserves_goal_and_scope(self):
        run = self.run_for(frame(checks=["format_check"], source="pending_task"), pending())
        self.assertEqual(run.context["pending_task"]["missing_slots"], [])
        self.assertEqual(run.context["pending_task"]["goal"], "只核对排版")
        self.assertFalse(run.ask_user("选择类型", ["task_type"], [])["success"])
        self.assertFalse(run.ask_user("确认其他信息", ["submission_rules"], ["format_check"])["success"])
        self.assertFalse((await run.check("term_check", 7))["success"])
        self.assertFalse(run.results)

    async def test_vague_upload_never_grants_both_checks(self):
        saved = {**pending(checks=[], missing=["file", "task_type"]), "goal": "帮我看看论文"}
        run = self.run_for(frame(), saved)
        self.assertEqual(run.context["pending_task"]["goal"], "帮我看看论文")
        self.assertEqual(run.context["pending_task"]["missing_slots"], ["task_type"])
        for name in ("format_check", "term_check"):
            self.assertFalse((await run.check(name, 7))["success"])
        self.assertTrue(run.ask_user("想检查哪方面？", ["task_type"], [])["success"])

    async def test_small_talk_preserves_goal_but_cannot_resume_checks(self):
        run = self.run_for(frame("conversation"), pending())
        self.assertFalse((await run.check("format_check", 7))["success"])
        self.assertFalse(run.cancel_task()["success"])
        self.assertFalse(run.ask_user("请上传", ["file"], ["format_check"])["success"])
        run.apply_decision(decision("ReAct 是一种结合推理与行动的方式。"))
        response = run.response()
        self.assertEqual(response["status"], "completed")
        self.assertEqual(response["pending_task"]["requested_checks"], ["format_check"])
        self.assertIsNone(response["clarification"])

    async def test_unknown_task_cannot_be_reported_as_completed(self):
        run = self.run_for(frame())
        with self.assertRaises(InvalidAgentDecision):
            run.apply_decision(decision("好了"))

    async def test_known_task_cannot_complete_without_attempting_its_tools(self):
        run = self.run_for(frame(checks=["format_check"], source="pending_task"), pending())
        with self.assertRaises(InvalidAgentDecision):
            run.apply_decision(decision("我会检查"))

    async def test_completed_reply_can_restate_scope_but_cannot_expand_it(self):
        run = self.run_for(frame(checks=["format_check"], source="pending_task"), pending(),
                           caller=lambda *args: {"success": True, "data": {}})
        await run.check("format_check", 7)
        from agent.decision import parse_agent_decision
        value = {**decision("格式检查完成", ["format_check"]), "requested_checks": ["format_check"]}
        run.apply_decision(parse_agent_decision(value))
        self.assertEqual(run.response()["status"], "completed")
        with self.assertRaises(InvalidAgentDecision):
            run.apply_decision({**value, "requested_checks": ["format_check", "term_check"]})

    async def test_model_failure_keeps_agreed_task_for_next_turn(self):
        run = self.run_for(frame(checks=["term_check"], source="current_message", quote="术语"), files=False)
        response = run.response(error="agent_execution_failed")
        self.assertEqual(response["status"], "unavailable")
        self.assertEqual(response["pending_task"]["requested_checks"], ["term_check"])
        self.assertEqual(response["pending_task"]["missing_slots"], ["file"])

    async def test_invalid_final_reply_does_not_hide_behind_a_previous_clarification(self):
        run = self.run_for(frame(), files=False)
        self.assertTrue(run.ask_user("请上传并选择检查范围", ["file", "task_type"], [])["success"])
        response = run.response(error="invalid_agent_decision")
        self.assertFalse(response["success"])
        self.assertEqual(response["status"], "unavailable")
        self.assertEqual(response["pending_task"]["missing_slots"], ["file", "task_type"])

    async def test_changed_scope_filters_partial_results_from_old_scope(self):
        data = payload(pending(checks=["format_check", "term_check"]))
        data.update({"previous_file_id": 7, "previous_results": {
            "format_check": {"success": True, "data": {"summary": {"total_checks": 25}}}}})
        calls = []
        run = DynamicRun(data, lambda *args: calls.append(args) or {"success": True, "data": {"total_terms": 4}})
        run.apply_turn_state(frame(checks=["term_check"], source="current_message", quote="只看术语"))
        await run.check("term_check", 7)
        run.apply_decision(decision(evidence=["term_check"]))
        self.assertEqual(calls, [("term_check", 7)])
        self.assertNotIn("format_check", run.response()["tool_result"])
        self.assertIsNone(run.response()["pending_task"])

    async def test_result_followup_is_read_only_and_must_read_result(self):
        run = self.run_for(frame("result_followup"), pending())
        run.context["last_result_summary"] = {"file_id": 7, "format": {"summary": {"failed_checks": 2}}}
        self.assertFalse((await run.check("format_check", 7))["success"])
        with self.assertRaises(InvalidAgentDecision):
            run.apply_decision(decision("有两个问题"))
        self.assertTrue(run.get_last_result()["success"])
        with self.assertRaises(InvalidAgentDecision):
            run.apply_decision(decision("有两个问题"))
        run.apply_decision(decision("有两个问题", ["get_last_result"]))
        self.assertEqual(run.response()["pending_task"]["requested_checks"], ["format_check"])

    async def test_missing_result_is_read_without_triggering_a_check(self):
        run = self.run_for(frame("result_followup"))
        self.assertFalse(run.get_last_result()["success"])
        run.apply_decision(decision("当前会话还没有检测结果。"))
        self.assertEqual(run.response()["intent"], "result_followup")
        self.assertFalse(run.results)

    async def test_cancel_discards_pending_task(self):
        run = self.run_for(frame("cancel"), pending())
        value = {**decision(), "action": "cancel"}
        run.apply_decision(value)
        self.assertEqual(run.response()["status"], "cancelled")
        self.assertIsNone(run.response()["pending_task"])

    async def test_interpreter_has_no_tools_or_private_result_values(self):
        run = DynamicRun(payload(pending()))
        run.context["last_result_summary"] = {"file_id": 7, "title": "论文", "private_count": 987654}
        value = frame(checks=["format_check"], source="pending_task")
        run.llm = types.SimpleNamespace(invoke=AsyncMock(return_value=types.SimpleNamespace(content=json.dumps(value))))
        self.assertEqual(await interpret_turn(run), value)
        kwargs = run.llm.invoke.call_args.kwargs
        self.assertIsNone(kwargs["tools"])
        self.assertEqual(kwargs["response_format"], {"type": "json_object"})
        self.assertNotIn("987654", str(kwargs["messages"]))
        self.assertEqual(json.loads(kwargs["messages"][-1]["content"]), {"current_user_message": "我上传好了"})

    async def test_invalid_history_continuation_gets_one_no_tool_semantic_repair(self):
        run = DynamicRun(payload())
        invalid = frame(checks=["term_check"], source="pending_task")
        run.llm = types.SimpleNamespace(invoke=AsyncMock(side_effect=[
            types.SimpleNamespace(content=json.dumps(invalid)), types.SimpleNamespace(content=json.dumps(frame()))]))
        self.assertEqual((await interpret_turn(run))["requested_checks"], [])
        self.assertEqual(run.llm.invoke.await_count, 2)
        self.assertTrue(all(call.kwargs["tools"] is None for call in run.llm.invoke.call_args_list))
        self.assertEqual(run.trace[0]["action"], "repair_turn_state")
        repair_messages = run.llm.invoke.call_args.kwargs["messages"]
        self.assertEqual(json.loads(repair_messages[-1]["content"]), {"current_user_message": "我上传好了"})
        self.assertNotIn("recent_turns", repair_messages[1]["content"])

    async def test_recalled_turn_cannot_supply_missing_check_authorization(self):
        run = DynamicRun(payload())
        run.context["relevant_task_turns"] = [{"user": "只查术语", "agent": "已完成"}]
        invalid = frame(checks=["term_check"], source="pending_task")
        run.llm = types.SimpleNamespace(invoke=AsyncMock(side_effect=[
            types.SimpleNamespace(content=json.dumps(invalid)), types.SimpleNamespace(content=json.dumps(frame()))]))
        self.assertEqual((await interpret_turn(run))["requested_checks"], [])
        calls = run.llm.invoke.call_args_list
        self.assertIn("relevant_task_turns", calls[0].kwargs["messages"][1]["content"])
        self.assertNotIn("relevant_task_turns", calls[1].kwargs["messages"][1]["content"])
        self.assertTrue(all(call.kwargs["tools"] is None for call in calls))

    async def test_old_discussion_summary_is_background_and_is_not_used_for_semantic_repair(self):
        run = DynamicRun(payload(files=False))
        run.context["conversation_summary"] = {"background_only": True, "items": [
            {"text": "User previously discussed checking both", "kind": "discussion", "sources": []}]}
        invalid = frame(checks=["format_check", "term_check"], source="pending_task")
        run.llm = types.SimpleNamespace(invoke=AsyncMock(side_effect=[
            types.SimpleNamespace(content=json.dumps(invalid)), types.SimpleNamespace(content=json.dumps(frame()))]))
        self.assertEqual((await interpret_turn(run))["requested_checks"], [])
        calls = run.llm.invoke.call_args_list
        self.assertIn("conversation_summary", calls[0].kwargs["messages"][1]["content"])
        self.assertNotIn("conversation_summary", calls[1].kwargs["messages"][1]["content"])
        self.assertEqual(run.files, {})

    async def test_invalid_semantic_repair_is_bounded_without_scope_fallback(self):
        run = DynamicRun(payload())
        invalid = frame(checks=["term_check"], source="pending_task")
        run.llm = types.SimpleNamespace(invoke=AsyncMock(return_value=types.SimpleNamespace(content=json.dumps(invalid))))
        with self.assertRaises(InvalidTurnState):
            await interpret_turn(run)
        self.assertEqual(run.llm.invoke.await_count, 2)
        self.assertIsNone(run.turn_state)

    async def test_formatter_knows_current_message_and_cannot_turn_chat_into_old_task(self):
        run = self.run_for(frame("conversation"), pending())
        run.payload["message"] = "Workflow 和 ReAct 有什么区别？"
        run.llm = types.SimpleNamespace(invoke=AsyncMock(return_value=types.SimpleNamespace(content=json.dumps(decision()))))
        await repair_final_decision(run, "plain explanation", InvalidAgentDecision("JSON required"))
        kwargs = run.llm.invoke.call_args.kwargs
        schema = json.loads(kwargs["messages"][0]["content"].split("仅输出符合此 Schema 的 JSON：")[1])
        self.assertEqual(schema["properties"]["action"], {"const": "reply"})
        data = json.loads(kwargs["messages"][1]["content"])
        self.assertEqual(data["message"], run.payload["message"])
        self.assertEqual(data["pending_task"]["requested_checks"], ["format_check"])

    async def test_formatter_records_failed_result_read_and_requires_non_data_reply(self):
        run = self.run_for(frame("result_followup"))
        run.get_last_result()
        run.llm = types.SimpleNamespace(invoke=AsyncMock(return_value=types.SimpleNamespace(content=json.dumps(decision()))))
        await repair_final_decision(run, "no result", InvalidAgentDecision("schema"))
        messages = run.llm.invoke.call_args.kwargs["messages"]
        schema = json.loads(messages[0]["content"].split("仅输出符合此 Schema 的 JSON：")[1])
        self.assertEqual(schema["properties"]["reply_kind"], {"const": "conversation"})
        data = json.loads(messages[1]["content"])
        self.assertFalse(data["last_result_available"])
        self.assertIn({"action": "get_last_result", "success": False}, data["tool_outcomes"])


class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_page_status_turn_keeps_old_task_and_never_calls_a_detector(self):
        data = payload(pending())
        data['context']['page_context'] = {'workspace': {
            'area':'论文检测', 'phase':'待开始', 'selection':['结构合理性'], 'paper':'本地新稿',
            'paper_state':'local_selected', 'start_available':True}}
        data['message'] = '我刚选了哪些检测？'
        state = parse_turn_state({**frame('conversation'), 'workspace_status_query':True}, data['message'], pending())
        agent = types.SimpleNamespace(card=types.SimpleNamespace(id='workspace-test'), invoke=AsyncMock(), clear_session=AsyncMock())
        with patch.dict(os.environ, {'DASHSCOPE_API_KEY':'offline-test-key'}), \
                patch('agent.dynamic_core.build_react_agent', return_value=(agent, [])), \
                patch('agent.dynamic_core.interpret_turn', new=AsyncMock(return_value=state)):
            response = await run_dynamic_agent(data, lambda *args: self.fail('unexpected detector call'))
        self.assertEqual(response['intent'], 'general_chat')
        self.assertIn('本地新稿', response['answer'])
        self.assertIn('结构合理性', response['answer'])
        self.assertIn('无需再向聊天框上传', response['answer'])
        self.assertEqual(response['pending_task']['requested_checks'], ['format_check'])
        agent.invoke.assert_not_awaited()

    async def execute(self, dispatch, state=None, caller=None):
        captured = []
        data = payload(pending())
        data["context"]["last_result_summary"] = {"file_id": 7, "format": {"summary": {"failed_checks": 2}}}
        data["can_query_statistics"] = (state or {}).get("kind") == "other"
        agent = types.SimpleNamespace(card=types.SimpleNamespace(id="offline-recovery"), clear_session=AsyncMock())

        async def invoke(request):
            return await dispatch(captured[0], request)

        def configured(run, key):
            captured.append(run)
            agent.invoke = AsyncMock(side_effect=invoke)
            return agent, []

        formatter = AsyncMock(return_value={"output": json.dumps(decision()), "result_type": "answer"})
        with patch.dict(os.environ, {"DASHSCOPE_API_KEY": "offline-test-key"}), \
                patch("agent.dynamic_core.build_react_agent", side_effect=configured), \
                patch("agent.dynamic_core.interpret_turn", new=AsyncMock(return_value=state or frame("result_followup"))), \
                patch("agent.dynamic_core.repair_final_decision", new=formatter):
            response = await run_dynamic_agent(data, caller or (lambda *args: self.fail("must not execute")))
        agent.clear_session.assert_awaited_once()
        return response, captured[0], agent, formatter

    async def test_missing_read_gets_one_read_only_continuation_even_with_invalid_json(self):
        async def dispatch(run, request):
            if not run.read_only:
                return {"result_type": "answer", "output": "unstructured unsupported answer"}
            self.assertFalse((await run.check("format_check", 7))["success"])
            self.assertFalse((await run.statistics())["success"])
            result = run.get_last_result()
            self.assertTrue(result["success"])
            return {"result_type": "answer", "output": json.dumps(decision("摘要有两个未通过项", ["get_last_result"]))}

        response, run, agent, formatter = await self.execute(dispatch)
        self.assertEqual(response["status"], "completed")
        self.assertEqual(response["intent"], "result_followup")
        self.assertEqual(agent.invoke.await_count, 2)
        self.assertEqual(formatter.await_count, 0)
        self.assertFalse(run.results)

    async def test_recovery_is_bounded_and_never_bypasses_missing_evidence(self):
        async def dispatch(run, request):
            return {"result_type": "answer", "output": json.dumps(decision("no evidence"))}

        response, run, agent, formatter = await self.execute(dispatch)
        self.assertEqual(agent.invoke.await_count, 2)
        self.assertEqual(formatter.await_count, 1)
        self.assertEqual(response["error_code"], "invalid_agent_decision")
        self.assertEqual(response["status"], "unavailable")
        self.assertFalse(run.results)

    async def test_missing_statistics_read_can_recover_without_permitting_checks(self):
        calls = []

        async def dispatch(run, request):
            if run.read_only:
                self.assertFalse((await run.check("format_check", 7))["success"])
                self.assertTrue((await run.statistics())["success"])
            return {"result_type": "answer", "output": json.dumps(decision("累计8篇", ["statistics"]))}

        caller = lambda *args: calls.append(args) or {"success": True, "data": {"format_files": {"total": 8}}}
        response, run, agent, formatter = await self.execute(dispatch, frame("other"), caller)
        self.assertEqual(calls, [("statistics", None)])
        self.assertEqual(agent.invoke.await_count, 2)
        self.assertEqual(response["intent"], "statistics")
        self.assertEqual(response["status"], "completed")
        formatter.assert_not_awaited()

    async def test_invalid_interpretation_cannot_reach_agent_tools(self):
        data = payload(pending())
        agent = types.SimpleNamespace(card=types.SimpleNamespace(id="invalid-turn"), invoke=AsyncMock(), clear_session=AsyncMock())
        with patch.dict(os.environ, {"DASHSCOPE_API_KEY": "offline-test-key"}), \
                patch("agent.dynamic_core.build_react_agent", return_value=(agent, [])), \
                patch("agent.dynamic_core.interpret_turn", new=AsyncMock(side_effect=InvalidTurnState("invalid"))):
            response = await run_dynamic_agent(data, lambda *args: self.fail("must not execute"))
        self.assertEqual(response["error_code"], "invalid_turn_state")
        agent.invoke.assert_not_awaited()
        self.assertEqual(response["pending_task"]["requested_checks"], ["format_check"])

    async def test_actual_core_loop_uses_semantic_frame_and_rejects_scope_expansion(self):
        from openjiuwen.core.foundation.llm import AssistantMessage, ToolCall
        calls, models = [], []
        data = payload(pending())

        class ScriptedModel:
            def __init__(self):
                self.round = 0

            async def invoke(self, **kwargs):
                self.round += 1
                if self.round == 1:
                    self.interpret_request = kwargs
                    return AssistantMessage(content=json.dumps(frame(checks=["format_check"], source="pending_task")))
                if self.round == 2:
                    self.agent_request = kwargs
                    return AssistantMessage(content="", tool_calls=[ToolCall(
                        id="wrong", type="function", name="term_check", arguments='{"file_id":7}')])
                if self.round == 3:
                    return AssistantMessage(content="", tool_calls=[ToolCall(
                        id="right", type="function", name="format_check", arguments='{"file_id":7}')])
                return AssistantMessage(content=json.dumps(decision("格式已检查", ["format_check"])))

        def build(run, key):
            agent, ids = build_react_agent(run, key)
            model = ScriptedModel()
            models.append(model)
            run.llm = model
            agent.set_llm(model)
            return agent, ids

        with patch.dict(os.environ, {"DASHSCOPE_API_KEY": "offline-test-key"}), \
                patch("agent.dynamic_core.build_react_agent", side_effect=build):
            response = await run_dynamic_agent(data, lambda *args: calls.append(args) or {"success": True, "data": {}})
        self.assertEqual(calls, [("format_check", 7)])
        self.assertEqual(response["status"], "completed")
        self.assertEqual(response["turn_state"]["scope_source"], "pending_task")
        self.assertIsNone(models[0].interpret_request["tools"])
        self.assertTrue(models[0].agent_request["tools"])

    async def test_actual_core_session_can_continue_read_only_after_missing_result_read(self):
        from openjiuwen.core.foundation.llm import AssistantMessage, ToolCall
        data = payload()
        data["context"]["last_result_summary"] = {"file_id": 7, "format": {"summary": {"failed_checks": 2}}}

        class ScriptedModel:
            def __init__(self):
                self.round = 0

            async def invoke(self, **kwargs):
                self.round += 1
                if self.round == 1:
                    return AssistantMessage(content=json.dumps(frame("result_followup")))
                if self.round == 2:
                    return AssistantMessage(content=json.dumps(decision("还未读取摘要")))
                if self.round == 3:
                    return AssistantMessage(content="", tool_calls=[ToolCall(
                        id="read", type="function", name="get_last_result", arguments='{}')])
                return AssistantMessage(content=json.dumps(decision("摘要有两项未通过", ["get_last_result"])))

        def build(run, key):
            agent, ids = build_react_agent(run, key)
            run.llm = ScriptedModel()
            agent.set_llm(run.llm)
            return agent, ids

        with patch.dict(os.environ, {"DASHSCOPE_API_KEY": "offline-test-key"}), \
                patch("agent.dynamic_core.build_react_agent", side_effect=build):
            response = await run_dynamic_agent(data, lambda *args: self.fail("must not execute"))
        self.assertEqual(response["status"], "completed")
        self.assertEqual(response["intent"], "result_followup")
        self.assertEqual([row["action"] for row in response["execution_trace"]], [
            "interpret_turn", "recover_result_read", "get_last_result"])


if __name__ == "__main__":
    unittest.main()

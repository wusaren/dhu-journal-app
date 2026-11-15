"""Final decision validation and state persistence without a live model."""

import json
import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.decision import DECISION_SCHEMA, InvalidAgentDecision, parse_agent_decision
from agent.dynamic_core import DynamicRun, repair_final_decision, run_dynamic_agent


def decision(action="reply", answer="OK", missing=(), checks=(), evidence=()):
    return {"action": action, "answer": answer, "missing_slots": list(missing), "requested_checks": list(checks),
            "reply_kind": "tool_result" if evidence else "conversation", "evidence_tools": list(evidence)}


def payload():
    return {"message": "check paper", "role": "student", "allowed_checks": ["format_check", "term_check"],
            "available_files": [{"file_id": 7, "title": "paper"}], "context": {}}


class DecisionSchemaTests(unittest.TestCase):
    def test_schema_is_valid_and_accepts_clarification(self):
        from jsonschema import Draft202012Validator
        Draft202012Validator.check_schema(DECISION_SCHEMA)
        value = decision("clarify", "Which check?", ["task_type"])
        self.assertEqual(parse_agent_decision(json.dumps(value)), value)

    def test_invalid_output_is_rejected_without_text_heuristics(self):
        invalid = ["please upload", "```json\n{}\n```", [], None, {},
                   decision("unknown"), decision(answer="  "),
                   decision("reply", missing=["file"]), decision("cancel", checks=["term_check"]),
                   decision("clarify"), decision("clarify", missing=["check_type"]),
                   decision("clarify", missing=["file", "file"]),
                   decision("clarify", missing=["file"], checks=["paper_check"]),
                   {**decision(), "extra": True}, {**decision(), "answer": 1}]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(InvalidAgentDecision):
                parse_agent_decision(value)

    def test_final_clarification_persists_without_an_ask_user_tool_call(self):
        run = DynamicRun(payload())
        value = decision("clarify", "What would you like me to examine?", ["task_type"])
        run.apply_decision(parse_agent_decision(value))
        response = run.response()
        self.assertEqual(response["status"], "awaiting_input")
        self.assertEqual(response["pending_task"]["missing_slots"], ["task_type"])
        self.assertEqual(response["execution_trace"][-1]["source"], "model_final_decision")
        self.assertEqual(response["decision"], value)
        self.assertFalse(run.results)

    def test_final_decision_cannot_override_existing_tool_state(self):
        run = DynamicRun(payload())
        run.ask_user("Which check?", ["task_type"], [])
        with self.assertRaises(InvalidAgentDecision):
            run.apply_decision(decision())
        run.cancel_task()
        with self.assertRaises(InvalidAgentDecision):
            run.apply_decision(decision("clarify", missing=["file"]))

    def test_final_clarification_cannot_grant_another_check(self):
        data = payload()
        data["allowed_checks"] = ["format_check"]
        run = DynamicRun(data)
        with self.assertRaises(InvalidAgentDecision):
            run.apply_decision(decision("clarify", missing=["file"], checks=["term_check"]))
        self.assertIsNone(run.waiting)

    def test_final_cancel_clears_waiting_without_business_calls(self):
        run = DynamicRun(payload(), lambda *args: self.fail("must not execute"))
        run.apply_decision(decision("cancel"))
        self.assertEqual(run.response()["status"], "cancelled")
        self.assertIsNone(run.waiting)

    def test_result_cannot_cite_an_unobserved_tool(self):
        run = DynamicRun(payload())
        with self.assertRaises(InvalidAgentDecision):
            run.apply_decision(decision(evidence=["statistics"]))

    def test_unknown_scope_remains_missing_after_file_request(self):
        data = payload()
        data["available_files"] = []
        run = DynamicRun(data)
        result = run.ask_user("Upload paper", ["file"], [])
        self.assertEqual(result["missing_slots"], ["file", "task_type"])
        # A context-free decision may request only a PDF; check scope is enforced by DynamicRun.
        self.assertEqual(parse_agent_decision(decision("clarify", "Upload paper", ["file"]))['missing_slots'], ['file'])

    def test_current_facts_resolve_stale_slots_without_changing_goal(self):
        data = payload()
        data["context"]["pending_task"] = {"goal": "check terms", "missing_slots": ["file", "task_type"],
                                           "requested_checks": ["term_check"]}
        run = DynamicRun(data)
        self.assertEqual(run.context["pending_task"]["missing_slots"], [])
        self.assertEqual(run.context["pending_task"]["goal"], "check terms")
        self.assertEqual(data["context"]["pending_task"]["missing_slots"], ["file", "task_type"])
        self.assertFalse(run.ask_user("Upload", ["file"], ["term_check"])["success"])
        self.assertFalse(run.ask_user("Choose", ["task_type"], ["term_check"])["success"])

    def test_known_scope_cannot_also_be_declared_unknown(self):
        with self.assertRaises(InvalidAgentDecision):
            parse_agent_decision(decision("clarify", "Upload", ["file", "task_type"], ["term_check"]))

    def test_failed_tool_is_not_valid_evidence(self):
        run = DynamicRun(payload())
        run.trace.append({"action": "statistics", "success": False})
        with self.assertRaises(InvalidAgentDecision):
            run.apply_decision(decision(evidence=["statistics"]))

    def test_unavailable_reply_does_not_claim_a_nonexistent_active_paper(self):
        data = payload()
        data["available_files"] = []
        response = DynamicRun(data).response(error="invalid_agent_decision")
        self.assertNotIn("论文仍保留", response["answer"])
        self.assertIn("没有启动新的检查", response["answer"])


class DecisionRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def run_with_agent(self, invoke, caller=None, checks=()):
        captured = []
        agent = types.SimpleNamespace(card=types.SimpleNamespace(id="offline-decision-test"),
                                      clear_session=AsyncMock())

        async def dispatch(request):
            return await invoke(captured[0], request)

        def build(run, key):
            captured.append(run)
            agent.invoke = AsyncMock(side_effect=dispatch)
            return agent, []

        async def repair(run, previous, error):
            return await invoke(run, {"query": "format-only repair"})

        turn = {"kind": "check", "goal": "check paper", "scope_source": "current_message" if checks else "unspecified",
                "scope_quote": "check paper" if checks else "", "requested_checks": list(checks)}
        with patch.dict(os.environ, {"DASHSCOPE_API_KEY": "offline-test-key"}), \
                patch("agent.dynamic_core.build_react_agent", side_effect=build), \
                patch("agent.dynamic_core.interpret_turn", new=AsyncMock(return_value=turn)), \
                patch("agent.dynamic_core.repair_final_decision", new=AsyncMock(side_effect=repair)) as formatter:
            response = await run_dynamic_agent(payload(), tool_caller=caller)
        agent.formatter = formatter
        agent.clear_session.assert_awaited_once()
        return response, captured[0], agent

    async def test_repair_is_bounded_and_does_not_repeat_business_tools(self):
        calls = []
        outputs = iter(["invalid final text", json.dumps(decision(answer="Actual result retained", evidence=["format_check"]))])

        def caller(action, file_id):
            calls.append((action, file_id))
            return {"success": True, "data": {"summary": {"total_checks": 25}}}

        async def invoke(run, request):
            if not run.finalizing:
                await run.check("format_check", 7)
            else:
                self.assertFalse((await run.check("term_check", 7))["success"])
                self.assertFalse((await run.statistics())["success"])
            return {"result_type": "answer", "output": next(outputs)}

        response, run, agent = await self.run_with_agent(invoke, caller, checks=["format_check"])
        self.assertEqual(agent.invoke.await_count, 1)
        self.assertEqual(agent.formatter.await_count, 1)
        self.assertEqual(calls, [("format_check", 7)])
        self.assertEqual(response["status"], "completed")
        self.assertEqual(response["tool_result"]["format_check"]["data"]["summary"]["total_checks"], 25)
        self.assertIn("repair_decision", [row["action"] for row in run.trace])

    async def test_two_invalid_decisions_fail_safely_without_rule_fallback(self):
        async def invoke(run, request):
            return {"result_type": "answer", "output": "invalid private model output"}

        response, run, agent = await self.run_with_agent(invoke, lambda *args: self.fail("must not execute"))
        self.assertEqual(agent.invoke.await_count, 1)
        self.assertEqual(agent.formatter.await_count, 1)
        self.assertEqual(response["error_code"], "invalid_agent_decision")
        self.assertEqual(response["routed_by"], "jiuwen_react_agent")
        self.assertEqual(response["status"], "unavailable")
        self.assertNotIn("private", response["answer"])
        self.assertFalse(run.results)

    async def test_clarification_without_tool_is_a_saved_pending_task(self):
        async def invoke(run, request):
            return {"result_type": "answer", "output": json.dumps(decision(
                "clarify", "Select what needs examining", ["task_type"]))}

        response, run, agent = await self.run_with_agent(invoke, lambda *args: self.fail("must not execute"))
        self.assertEqual(agent.invoke.await_count, 1)
        self.assertEqual(response["status"], "awaiting_input")
        self.assertEqual(response["pending_task"]["requested_checks"], [])
        self.assertEqual(response["decision"]["action"], "clarify")

    async def test_tool_and_final_status_conflict_is_repaired(self):
        async def invoke(run, request):
            if not run.finalizing:
                run.ask_user("Which check?", ["task_type"], [])
                output = decision()
            else:
                output = decision("clarify", "Choose a check", ["task_type"])
            return {"result_type": "answer", "output": json.dumps(output)}

        response, run, agent = await self.run_with_agent(invoke)
        self.assertEqual(agent.invoke.await_count, 1)
        self.assertEqual(agent.formatter.await_count, 1)
        self.assertEqual(response["status"], "awaiting_input")
        self.assertEqual(response["answer"], "Choose a check")

    async def test_formatter_has_no_tools_and_receives_only_actual_evidence(self):
        run = DynamicRun(payload())
        run.llm = types.SimpleNamespace(invoke=AsyncMock(return_value=types.SimpleNamespace(content=json.dumps(decision()))))
        await repair_final_decision(run, "invalid", InvalidAgentDecision("JSON required"))
        kwargs = run.llm.invoke.call_args.kwargs
        self.assertIsNone(kwargs["tools"])
        self.assertEqual(kwargs["response_format"], {"type": "json_object"})
        self.assertEqual(json.loads(kwargs["messages"][1]["content"])["successful_observations"], {})


if __name__ == "__main__":
    unittest.main()

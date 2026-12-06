"""Dynamic Agent checks that run without database access or model credentials."""

import asyncio
import importlib
from io import BytesIO
import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.dynamic_access import authorize_tool, issue_tool_grant
from agent.dynamic_core import DynamicRun, build_react_agent, compact_observation, run_dynamic_agent
from agent.paper_knowledge import get_guidance


def payload():
    return {"message": "检查论文", "role": "student", "allowed_checks": ["format_check", "term_check"],
            "available_files": [{"file_id": 7, "title": "paper"}], "context": {}}


class GrantTests(unittest.TestCase):
    def test_rejects_other_files_and_admin(self):
        grant = issue_tool_grant(1, "student", [7])
        self.assertEqual(authorize_tool(grant, "format_check", 7)["user_id"], "1")
        for action, file_id in [("format_check", 8), ("statistics", 7), ("term_check", "7")]:
            with self.assertRaises(ValueError):
                authorize_tool(grant, action, file_id)
        with self.assertRaises(ValueError):
            authorize_tool(issue_tool_grant(1, "admin", [7]), "format_check", 7)

    def test_tampering_and_expiry(self):
        grant = issue_tool_grant(1, "student", [7])
        with self.assertRaises(ValueError):
            authorize_tool(grant[:-1] + ("a" if grant[-1] != "a" else "b"), "format_check", 7)
        with patch("agent.dynamic_access.time.time", return_value=100):
            grant = issue_tool_grant(1, "student", [7])
        with patch("agent.dynamic_access.time.time", return_value=701):
            with self.assertRaises(ValueError):
                authorize_tool(grant, "format_check", 7)

    def test_statistics_requires_secretary_and_no_file(self):
        grant = issue_tool_grant(1, "secretary", [])
        self.assertEqual(authorize_tool(grant, "statistics", None)["role"], "secretary")
        with self.assertRaises(ValueError):
            authorize_tool(issue_tool_grant(2, "student", []), "statistics", None)


class DynamicRunTests(unittest.IsolatedAsyncioTestCase):
    async def test_structure_file_followup_preserves_scope(self):
        data = {**payload(), 'allowed_checks': ['structure_check', 'numeric_check'], 'available_files': []}
        state = {'kind': 'check', 'goal': '检查章节组织', 'scope_source': 'current_message', 'requested_checks': ['structure_check']}
        pending = DynamicRun(data)
        pending.apply_turn_state(state)
        self.assertEqual(pending.context['pending_task']['missing_slots'], ['file'])
        run = DynamicRun({**data, 'available_files': payload()['available_files'],
                          'context': pending.context}, lambda *args: {'success': True, 'data': {
                              'knowledge_structure': {'message': '参照论文不足。', 'references': []}}})
        run.apply_turn_state({**state, 'scope_source': 'pending_task'})
        self.assertFalse((await run.check('numeric_check', 7))['success'])
        self.assertEqual((await run.check('structure_check', 7))['overview'], '参照论文不足。')
        self.assertEqual(list(run.results), ['structure_check'])
        self.assertIn('未配对不代表一致', compact_observation({'success': True, 'data': {'comparison': {'summary': {'matched': 0}}}})['overview'])

    async def test_unrelated_reply_does_not_complete_cached_partial_task(self):
        data = payload()
        data.update({"previous_file_id": 7, "previous_results": {
            "format_check": {"success": True, "data": {}}}})
        run = DynamicRun(data, lambda *args: self.fail("must not execute"))
        response = run.response({"output": "hello", "result_type": "answer"})
        self.assertEqual(response["intent"], "general_chat")
        self.assertNotIn("format_check", response["tool_result"])

    async def test_partial_resume_reuses_successful_check_without_business_call(self):
        data = payload()
        data.update({"previous_file_id": 7, "previous_results": {
            "format_check": {"success": True, "data": {"summary": {"failed_checks": 2}}},
            "term_check": {"success": False}}})
        calls = []

        def caller(action, file_id):
            calls.append(action)
            return {"success": True, "data": {"total_terms": 15}}

        run = DynamicRun(data, caller)
        self.assertTrue((await run.check("format_check", 7))["success"])
        await run.check("term_check", 7)
        self.assertEqual(calls, ["term_check"])
        response = run.response({"output": "done", "result_type": "answer"})
        self.assertEqual(response["intent"], "paper_check")
        self.assertEqual(response["execution_trace"][0]["action"], "reuse_result")

    async def test_two_checks_are_independent_and_deduplicated(self):
        calls = []

        def caller(action, file_id):
            calls.append((action, file_id))
            return {"success": True, "data": {"total_terms": 15, "similar_pairs": list(range(15))}}

        run = DynamicRun(payload(), caller)
        await asyncio.gather(run.check("format_check", 7), run.check("term_check", 7), run.check("term_check", 7))
        self.assertEqual(len(calls), 2)
        response = run.response({"output": "done", "result_type": "answer"})
        self.assertEqual(response["intent"], "paper_check")
        self.assertEqual(response["tool_result"]["file_id"], 7)
        term_trace = next(item for item in response["execution_trace"] if item["action"] == "term_check")
        self.assertEqual(term_trace["observation"]["similar_pair_count"], 15)
        self.assertEqual(len(term_trace["observation"]["similar_pairs"]), 8)

    async def test_waiting_does_not_run_checks(self):
        run = DynamicRun(payload(), lambda *args: self.fail("tool must not run"))
        run.record_plan("check paper", ["ask check type"])
        run.ask_user("Which check?", ["task_type"], [])
        await run.check("format_check", 7)
        response = run.response()
        self.assertEqual(response["status"], "awaiting_input")
        self.assertEqual(response["answer"], "Which check?")
        self.assertFalse(run.results)

    async def test_out_of_scope_file_never_executes(self):
        run = DynamicRun(payload(), lambda *args: self.fail("tool must not run"))
        self.assertFalse((await run.check("format_check", 99))["success"])
        self.assertFalse(run.results)

    async def test_unconfirmed_call_is_not_automatically_repeated(self):
        calls = []

        def caller(*args):
            calls.append(args)
            raise TimeoutError()

        run = DynamicRun(payload(), caller)
        await run.check("format_check", 7)
        await run.check("format_check", 7)
        self.assertEqual(len(calls), 1)
        response = run.response({"output": "failed", "result_type": "answer"})
        self.assertFalse(response["success"])
        self.assertEqual(response["status"], "uncertain")

    async def test_model_failure_preserves_executed_results(self):
        run = DynamicRun(payload(), lambda *args: {"success": True, "data": {"summary": {"total_checks": 25}}})
        await run.check("format_check", 7)
        response = run.response(error="agent_execution_failed")
        self.assertEqual(response["status"], "partial")
        self.assertEqual(response["tool_result"]["format_check"]["data"]["summary"]["total_checks"], 25)

    async def test_account_error_preserves_successful_results_and_explains_failure(self):
        run = DynamicRun(payload(), lambda *args: {"success": True, "data": {"summary": {"total_checks": 25}}})
        await run.check("format_check", 7)
        response = run.response(error="model_account_unavailable")
        self.assertEqual(response["status"], "partial")
        self.assertFalse(response["success"])
        self.assertIn("账户", response["answer"])
        self.assertTrue(response["tool_result"]["format_check"]["success"])

    async def test_result_question_needs_no_new_check(self):
        data = payload()
        data["context"]["last_result_summary"] = {"file_id": 7, "format": {"summary": {"failed_checks": 4}}}
        run = DynamicRun(data, lambda *args: self.fail("tool must not run"))
        self.assertTrue(run.get_last_result()["success"])
        self.assertEqual(run.response({"output": "four issues", "result_type": "answer"})["intent"], "result_followup")

    async def test_result_summary_includes_capability_limits(self):
        data = payload()
        data["context"]["last_result_summary"] = {"file_id": 7, "term": {"new_term_count": 0}}
        run = DynamicRun(data, lambda *args: self.fail("must not execute"))
        result = run.get_last_result()
        self.assertEqual(result["data"], data["context"]["last_result_summary"])
        self.assertIn("get_result_details", " ".join(result["interpretation_limits"]))
        self.assertIn("不代表全部术语正确", " ".join(result["interpretation_limits"]))

    async def test_compact_observation_does_not_infer_missing_details_or_valid_terms(self):
        format_result = compact_observation({"success": True, "data": {
            "summary": {"failed_checks": 15},
            "results": {"Title": {"checks": {"format": {"ok": False, "messages": ["title"]}}}}}})
        self.assertEqual(len(format_result["failed_items"]), 1)
        self.assertEqual(format_result["summary"]["failed_checks"], 15)
        self.assertIn("不能猜测", " ".join(format_result["interpretation_limits"]))
        term_result = compact_observation({"success": True, "data": {"total_terms": 15, "new_terms": []}})
        self.assertEqual(term_result["new_term_count"], 0)
        self.assertIn("不代表全部术语正确", " ".join(term_result["interpretation_limits"]))

    async def test_statistics_is_a_role_scoped_read_without_upload(self):
        data = payload()
        data["can_query_statistics"] = True
        data["available_files"] = []
        run = DynamicRun(data, lambda *args: {"success": True, "data": {"format_files": {"total": 8}}})
        self.assertTrue((await run.statistics())["success"])
        response = run.response({"output": "8 papers", "result_type": "answer"})
        self.assertEqual(response["intent"], "statistics")
        self.assertEqual(response["tool_result"]["data"]["format_files"]["total"], 8)


class KnowledgeTests(unittest.TestCase):
    def test_rules_have_actual_project_sources(self):
        result = get_guidance("format")
        title = next(item for item in result["data"]["template_rules"] if item["module"] == "Title")
        expected = json.loads((Path(__file__).resolve().parents[1] / title["source"]).read_text(encoding="utf-8"))
        self.assertEqual(title["rules"]["title_rule"], expected["title_rule"])
        self.assertIn("target_journal", get_guidance("submission")["data"]["requires"])


class BusinessSessionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env_patch = patch.dict(os.environ, {"AGENT_TASK_DB": str(Path(self.temp.name) / "tasks.sqlite3")})
        self.env_patch.start()
        # Isolate the session adapter from unavailable Flask/SQLAlchemy services.
        self.session = {}
        self.db_records = {7: types.SimpleNamespace(id=7, title="paper")}
        query = types.SimpleNamespace(get=self.db_records.get)
        self.save_calls = []

        def save(file, format_profile='master_thesis', owner=None):
            self.assertEqual(format_profile, 'master_thesis')
            self.save_calls.append(file.filename)
            return self.db_records[7]

        modules = {"flask": types.SimpleNamespace(session=self.session),
                   "agent.tools": types.SimpleNamespace(save_format_file=save),
                   "models": types.SimpleNamespace(FormatCheckFile=types.SimpleNamespace(query=query),
                                                  BatchJob=types.SimpleNamespace())}
        self.module_patch = patch.dict(sys.modules, modules)
        self.module_patch.start()
        sys.modules.pop("agent.dynamic_service", None)
        self.adapter = importlib.import_module("agent.dynamic_service")
        self.user = types.SimpleNamespace(id=1)
        self.service = types.SimpleNamespace(
            _conversation_context=lambda page: {"last_result_summary": self.session.get("agent_last_result_summary")},
            _remember_turn=lambda *args: None,
            _remember_file=lambda *args: None,
            _remember_result=lambda *args: None,
            _next_step_prompts=lambda *args: [],
            _response=lambda role, intent, confidence, success, answer, **kw:
                {"intent": intent, "success": success, "answer": answer, **kw},
        )

    def tearDown(self):
        self.module_patch.stop()
        sys.modules.pop("agent.dynamic_service", None)
        self.env_patch.stop()
        self.temp.cleanup()

    def chat(self, message, files=None, request_id=None):
        return self.adapter.handle_dynamic_chat(self.service, self.user, "student", message, files or [], {}, request_id)

    def clarification(self):
        return {"success": True, "intent": "clarification", "answer": "choose", "status": "awaiting_input",
                "tool_result": {}, "routed_by": "jiuwen_react_agent", "pending_task": {
                    "goal": "check paper", "missing_slots": ["task_type"], "requested_checks": []}}

    def test_fingerprint_includes_file_content_and_preserves_stream_position(self):
        stream = BytesIO(b"paper data")
        stream.seek(3)
        file = types.SimpleNamespace(filename="paper.docx", stream=stream)
        fingerprint = self.adapter.request_fingerprint("student", "format", [file], {})
        self.assertEqual(stream.tell(), 3)
        other = types.SimpleNamespace(filename="paper.docx", stream=BytesIO(b"other paper"))
        self.assertNotEqual(fingerprint, self.adapter.request_fingerprint("student", "format", [other], {}))

    def test_same_request_replays_without_saving_or_calling_model_again(self):
        file = types.SimpleNamespace(filename="paper.docx")
        with patch.object(self.adapter, "call_dynamic_core", return_value=self.clarification()) as core:
            original = self.chat("uploaded", [file], "request-123")
            self.session.clear()
            replay = self.chat("uploaded", [file], "request-123")
        self.assertEqual(core.call_count, 1)
        self.assertEqual(self.save_calls, ["paper.docx"])
        self.assertEqual(original["task_id"], replay["task_id"])
        self.assertTrue(replay["replayed"])
        self.assertEqual(self.session["agent_active_file"]["file_id"], 7)
        self.assertEqual(self.session["agent_dynamic_pending_task"]["missing_slots"], ["task_type"])

    def test_request_conflict_does_not_call_model_again(self):
        with patch.object(self.adapter, "call_dynamic_core", return_value=self.clarification()) as core:
            self.chat("uploaded", request_id="request-123")
            response = self.chat("different", request_id="request-123")
        self.assertEqual(core.call_count, 1)
        self.assertFalse(response["success"])
        self.assertEqual(response["routed_by"], "request_conflict")

    def test_querying_old_task_does_not_replace_new_task_context(self):
        with patch.object(self.adapter, "call_dynamic_core", return_value=self.clarification()):
            old = self.chat("uploaded", [types.SimpleNamespace(filename="paper.docx")], "request-old")
            new = self.chat("choose", request_id="request-new")
        self.session["agent_dynamic_pending_task"] = {"goal": "new goal"}
        store = self.adapter.AgentTaskStore()
        snapshot = store.get_task(old["task_id"], self.user.id)
        self.adapter.restore_task_session(self.service, self.user.id, snapshot,
                                          self.adapter.task_response(self.service, "student", snapshot))
        self.assertEqual(self.session["agent_latest_task_id"], new["task_id"])
        self.assertEqual(self.session["agent_dynamic_pending_task"]["goal"], "new goal")

    def test_partial_success_is_passed_to_next_dynamic_request(self):
        def partial(data):
            self.adapter.AgentTaskStore().execute_tool_once(
                data["task_id"], self.user.id, "format_check", 7,
                lambda: {"success": True, "data": {"summary": {"failed_checks": 2}}})
            return {"success": False, "intent": "paper_check", "answer": "partial", "status": "partial",
                    "tool_result": {"file_id": 7, "format_check": {"success": True, "data": {}}},
                    "routed_by": "jiuwen_react_agent"}

        with patch.object(self.adapter, "call_dynamic_core", side_effect=partial):
            first = self.chat("both", [types.SimpleNamespace(filename="paper.docx")])

        def finish(data):
            term_result = self.adapter.AgentTaskStore().execute_tool_once(
                data["task_id"], self.user.id, "term_check", 7, lambda: {"success": True, "data": {}})
            return {"success": True, "intent": "paper_check", "answer": "done", "status": "completed",
                    "tool_result": {"file_id": 7, **data["previous_results"], "term_check": term_result},
                    "routed_by": "jiuwen_react_agent"}

        with patch.object(self.adapter, "call_dynamic_core", side_effect=finish) as core:
            completed = self.chat("continue", request_id="resume-checks")
            self.session.clear()
            replay = self.chat("continue", request_id="resume-checks")
        self.assertEqual(core.call_count, 1)
        data = core.call_args[0][0]
        self.assertEqual(data["context"]["completed_checks"], ["format_check"])
        self.assertEqual(data["previous_results"]["format_check"]["data"]["summary"]["failed_checks"], 2)
        binding = {"file_id": 7, "runs": {"format_check": first["task_id"], "term_check": completed["task_id"]}}
        self.assertEqual(completed["result_binding"], binding)
        self.assertTrue(replay["replayed"])
        self.assertEqual(self.session["agent_result_binding"], binding)

    def test_query_completed_check_clears_pending_file_but_small_talk_does_not(self):
        self.session["agent_active_file"] = {"file_id": 7}
        self.session["agent_dynamic_pending_task"] = {"goal": "format"}
        snapshot = {"task_id": "x", "file": {"file_id": 7}, "response": {}}
        self.adapter.restore_task_session(self.service, self.user.id, snapshot,
                                          {"status": "completed", "intent": "general_chat", "tool_result": {}})
        self.assertIn("agent_active_file", self.session)
        self.adapter.restore_task_session(self.service, self.user.id, snapshot, {
            "status": "completed", "intent": "format_check", "tool_result": {"format_check": {"success": True}}})
        self.assertNotIn("agent_active_file", self.session)
        self.assertNotIn("agent_dynamic_pending_task", self.session)

    def test_role_change_cannot_read_old_statistics_reply(self):
        snapshot = {"tools": [], "response": {"intent": "statistics", "answer": "8 papers"}}
        response = self.adapter.task_response(self.service, "student", snapshot)
        self.assertFalse(response["success"])
        self.assertNotIn("8 papers", response["answer"])

    def test_query_uncertain_task_reads_late_tool_result(self):
        snapshot = {"task_id": "x", "request_id": "request-x", "status": "uncertain", "file": {"file_id": 7},
                    "response": {}, "tools": [{"action": "format_check", "status": "succeeded",
                                                "result": {"success": True, "data": {"summary": {"failed_checks": 2}}}}]}
        response = self.adapter.task_response(self.service, "student", snapshot)
        self.assertEqual(response["status"], "uncertain")
        self.assertEqual(response["tool_result"]["format_check"]["data"]["summary"]["failed_checks"], 2)

    def test_upload_then_choose_type_reuses_saved_paper(self):
        sent = []

        def core(data):
            sent.append(data)
            return {"success": True, "intent": "clarification", "answer": "choose type",
                    "status": "awaiting_input", "tool_result": {}, "routed_by": "jiuwen_react_agent",
                    "pending_task": {"goal": "check paper", "missing_slots": ["task_type"], "requested_checks": []}}

        with patch.object(self.adapter, "call_dynamic_core", side_effect=core):
            response = self.chat("uploaded", [types.SimpleNamespace(filename="paper.docx")])
            self.chat("format only")
        self.assertTrue(response["file_received"])
        self.assertEqual(self.save_calls, ["paper.docx"])
        self.assertEqual(sent[1]["available_files"][0]["file_id"], 7)
        self.assertEqual(sent[1]["context"]["pending_task"]["missing_slots"], ["task_type"])

    def test_plain_vague_request_does_not_authorize_historical_file(self):
        self.session["agent_last_file_id"] = 7
        with patch.object(self.adapter, "call_dynamic_core", return_value={
                "success": True, "intent": "clarification", "answer": "upload", "status": "awaiting_input",
                "tool_result": {}, "routed_by": "jiuwen_react_agent"}) as core:
            self.chat("帮我检查一下")
            self.assertEqual(core.call_args[0][0]["available_files"], [])

    def test_service_failure_preserves_upload_and_never_falls_back(self):
        with patch.object(self.adapter, "call_dynamic_core", side_effect=TimeoutError()):
            response = self.chat("format", [types.SimpleNamespace(filename="paper.docx")])
        self.assertFalse(response["success"])
        self.assertEqual(self.session["agent_active_file"]["file_id"], 7)

    def test_new_pending_paper_does_not_receive_old_result(self):
        self.session["agent_active_file"] = {"file_id": 7, "title": "paper"}
        self.session["agent_last_result_summary"] = {"file_id": 8, "format": {"summary": {}}}
        with patch.object(self.adapter, "call_dynamic_core", return_value={
                "success": True, "intent": "clarification", "answer": "choose", "status": "awaiting_input",
                "tool_result": {}, "routed_by": "jiuwen_react_agent"}) as core:
            self.chat("format only")
            self.assertIsNone(core.call_args[0][0]["context"]["last_result_summary"])

    def test_small_talk_does_not_discard_pending_task(self):
        self.session["agent_dynamic_pending_task"] = {"goal": "format", "missing_slots": ["file"]}
        with patch.object(self.adapter, "call_dynamic_core", return_value={
                "success": True, "intent": "general_chat", "answer": "hello", "status": "completed",
                "tool_result": {}, "routed_by": "jiuwen_react_agent"}):
            self.chat("hello")
        self.assertIn("agent_dynamic_pending_task", self.session)

    def test_final_model_clarification_reaches_api_and_next_turn_context(self):
        from agent.decision import parse_agent_decision
        run = DynamicRun(payload())
        run.apply_decision(parse_agent_decision({"action": "clarify", "answer": "choose a scope",
                                               "missing_slots": ["task_type"], "requested_checks": [],
                                               "reply_kind": "conversation", "evidence_tools": []}))
        with patch.object(self.adapter, "call_dynamic_core", return_value=run.response()) as core:
            first = self.chat("uploaded", [types.SimpleNamespace(filename="paper.docx")])
            self.chat("format only")
        self.assertEqual(first["decision"]["action"], "clarify")
        self.assertEqual(first["status"], "awaiting_input")
        self.assertEqual(core.call_args.args[0]["context"]["pending_task"]["missing_slots"], ["task_type"])


class JiuwenRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_model_receives_result_reference_but_tool_keeps_actual_summary(self):
        data = payload()
        summary = {"file_id": 7, "title": "paper", "format": {"summary": {"failed_checks": 4}}}
        data["context"]["last_result_summary"] = summary
        captured = []
        agent = types.SimpleNamespace(card=types.SimpleNamespace(id="offline-context-test"),
                                      invoke=AsyncMock(return_value={"output": json.dumps({
                                          "action": "reply", "answer": "hello", "missing_slots": [],
                                          "requested_checks": [], "reply_kind": "conversation",
                                          "evidence_tools": []}), "result_type": "answer"}),
                                      clear_session=AsyncMock())

        def build(run, api_key):
            captured.append(run)
            return agent, []

        with patch.dict(os.environ, {"DASHSCOPE_API_KEY": "offline-test-key"}), \
                patch("agent.dynamic_core.interpret_turn", new=AsyncMock(return_value={
                    "kind": "conversation", "goal": "hello", "scope_source": "unspecified",
                    "scope_quote": "", "requested_checks": []})), \
                patch("agent.dynamic_core.build_react_agent", side_effect=build):
            await run_dynamic_agent(data)
        query = json.loads(agent.invoke.call_args.args[0]["query"])
        self.assertNotIn("last_result_summary", query["context"])
        self.assertTrue(query["context"]["last_result_available"])
        self.assertEqual(query["context"]["last_result_reference"], {"file_id": 7, "title": "paper"})
        self.assertEqual(captured[0].get_last_result()["data"], summary)
        self.assertEqual(data["context"]["last_result_summary"], summary)

    async def test_account_rejection_is_classified_and_key_is_redacted(self):
        fake_key = "sk-offline-test-key"
        agent = types.SimpleNamespace(card=types.SimpleNamespace(id="offline-account-test"),
                                      invoke=AsyncMock(side_effect=RuntimeError("Arrearage " + fake_key)),
                                      clear_session=AsyncMock())
        with patch.dict(os.environ, {"DASHSCOPE_API_KEY": fake_key}), \
                patch("agent.dynamic_core.interpret_turn", new=AsyncMock(return_value={
                    "kind": "conversation", "goal": "hello", "scope_source": "unspecified",
                    "scope_quote": "", "requested_checks": []})), \
                patch("agent.dynamic_core.build_react_agent", return_value=(agent, [])), \
                self.assertLogs("agent.dynamic_core", level="WARNING") as logs:
            response = await run_dynamic_agent(payload(), lambda *args: self.fail("must not execute"))
        self.assertEqual(response["error_code"], "model_account_unavailable")
        self.assertEqual(response["status"], "unavailable")
        self.assertFalse(response["success"])
        self.assertNotIn(fake_key, str(logs.output))
        self.assertIn("[REDACTED]", str(logs.output))
        agent.clear_session.assert_awaited_once_with(session_id="offline-account-test")

    async def test_clarification_tool_schema_has_enum_slots_and_persists_waiting(self):
        from openjiuwen.core.runner import Runner

        run = DynamicRun({**payload(), 'allowed_checks': ['format_check', 'term_check', 'structure_check', 'numeric_check']})
        agent, tool_ids = build_react_agent(run, "offline-test-key")
        try:
            tools = await agent.ability_manager.list_tool_info()
            self.assertTrue({'structure_check', 'numeric_check'} <= {item.name for item in tools})
            info = next(item for item in tools if item.name == "ask_user")
            props = info.parameters["properties"]
            self.assertIn("task_type", props["missing_slots"]["items"]["enum"])
            self.assertNotIn("check_type", props["missing_slots"]["items"]["enum"])
            self.assertEqual(set(props["requested_checks"]["items"]["enum"]), {"format_check", "term_check", "structure_check", "numeric_check"})
            tool_id = next(item for item in tool_ids if item.endswith("-ask_user"))
            item = Runner.resource_mgr.get_tool(tool_id=tool_id)
            if hasattr(item, "__await__"):
                item = await item
            result = await item.invoke({"question": "Which check?", "missing_slots": ["task_type"],
                                        "requested_checks": []})
            self.assertEqual(result["status"], "awaiting_input")
            self.assertEqual(run.waiting["missing_slots"], ["task_type"])
        finally:
            Runner.resource_mgr.remove_tool(tool_id=tool_ids)

    async def test_real_model_client_initializes_with_tls_verification(self):
        import certifi
        from openjiuwen.core.runner import Runner

        with patch.dict(os.environ, {"MODEL_PROVIDER": "OpenAI", "AGENT_SSL_CERT": certifi.where()}):
            agent, tool_ids = build_react_agent(DynamicRun(payload()), "offline-test-key")
        try:
            model = agent._get_llm()
            self.assertTrue(model.model_client_config.verify_ssl)
            self.assertNotIn("response_format", model.model_config.model_dump())
            self.assertEqual(model.model_client_config.ssl_cert, certifi.where())
            client = model._client._create_async_openai_client()
            try:
                self.assertEqual(client.max_retries, 0)
                context = client._client._transport._pool._ssl_context
                import ssl
                self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
                self.assertTrue(context.check_hostname)
                self.assertGreater(context.cert_store_stats()["x509_ca"], 0)
            finally:
                await client.close()
        finally:
            Runner.resource_mgr.remove_tool(tool_id=tool_ids)

    async def test_real_react_loop_observes_tool_results_and_chooses_next_tool(self):
        from openjiuwen.core.foundation.llm import AssistantMessage, ToolCall
        from openjiuwen.core.runner import Runner

        calls = []

        def caller(action, file_id):
            calls.append((action, file_id))
            return {"success": True, "data": {"summary": {"failed_checks": 2}}}

        run = DynamicRun(payload(), caller)
        agent, tool_ids = build_react_agent(run, "offline-test-key")

        class ScriptedModel:
            def __init__(self):
                self.round = 0
                self.saw_observation = False

            async def invoke(self, **kwargs):
                self.round += 1
                if self.round == 1:
                    return AssistantMessage(content="", tool_calls=[
                        ToolCall(id="p1", type="function", name="record_plan",
                                 arguments=json.dumps({"goal": "check paper", "steps": ["check format", "observe", "check terms"]})),
                        ToolCall(id="k1", type="function", name="get_paper_guidance", arguments='{"topic": "format"}')])
                if self.round == 2:
                    return AssistantMessage(content="", tool_calls=[ToolCall(id="c1", type="function", name="format_check",
                                                                            arguments='{"file_id": 7}')])
                if self.round == 3:
                    self.saw_observation = any("failed_checks" in str(m) for m in kwargs["messages"])
                    return AssistantMessage(content="", tool_calls=[ToolCall(id="c2", type="function", name="term_check",
                                                                            arguments='{"file_id": 7}')])
                return AssistantMessage(content="completed", tool_calls=[])

        model = ScriptedModel()
        agent.set_llm(model)
        try:
            result = await agent.invoke({"query": "offline check", "conversation_id": agent.card.id})
            self.assertEqual(result["result_type"], "answer")
            self.assertTrue(model.saw_observation)
            self.assertEqual(calls, [("format_check", 7), ("term_check", 7)])
            self.assertEqual(run.response(result)["intent"], "paper_check")
            self.assertEqual(run.plan["goal"], "check paper")
            self.assertTrue(any(item["action"] == "get_paper_guidance" for item in run.trace))
        finally:
            Runner.resource_mgr.remove_tool(tool_id=tool_ids)
            await agent.clear_session(session_id=agent.card.id)


if __name__ == "__main__":
    unittest.main()

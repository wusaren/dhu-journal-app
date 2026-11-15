"""Pure result pagination, rule provenance and Core read-only tools."""

import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.decision import InvalidAgentDecision, parse_agent_decision
from agent.dynamic_access import authorize_tool, issue_tool_grant
from agent.dynamic_core import DynamicRun, MissingDetailsObservation, build_react_agent, repair_final_decision, run_dynamic_agent
from agent.paper_knowledge import get_format_rules
from agent.result_details import build_details_page, validate_detail_query
from agent.result_context import history_code, resolve_history


FORMAT = {"success": True, "data": {"summary": {"total_checks": 25, "failed_checks": 13}, "results": {
    "Title": {"checks": {"spacing": {"ok": False, "messages": [f"Issue {i}" for i in range(12)]},
                         "font": {"ok": True, "messages": ["font passed"]}}},
    "Abstract": {"checks": {"alignment": {"ok": False, "messages": ["abstract not centered"]}}}}}}


def payload():
    return {"message": "Explain exact issues", "role": "student", "allowed_checks": ["format_check", "term_check"],
            "available_files": [], "context": {}, "result_reference": {"file_id": 7, "title": "paper"}}


def decision(evidence=()):
    return {"action": "reply", "answer": "实际检测信息", "missing_slots": [], "requested_checks": [],
            "reply_kind": "tool_result" if evidence else "conversation", "evidence_tools": list(evidence)}


class DetailPageTests(unittest.TestCase):
    def test_history_name_matching_keeps_ascii_paper_labels_separate(self):
        rows = [{"run_id": "a" * 32, "title": "A", "file_id": 1, "checks": ["format_check"]},
                {"run_id": "b" * 32, "title": "Data study", "file_id": 2, "checks": ["format_check"]}]
        self.assertEqual(resolve_history(rows, "A稿当时有什么问题", {"history_quote": "A"}, None), rows[:1])
        self.assertEqual(resolve_history(rows[1:], "A稿有哪些问题", {"history_quote": "A"}, None), [])
        self.assertEqual(resolve_history(rows, "历史稿件", {"history_quote": "稿件"}, None), [])
        self.assertEqual(resolve_history(rows, f"{history_code(rows[0]['run_id'])} 和 R-cccccccccccc", {}, None), [])

    def test_limited_history_catalog_requires_an_exact_run_number(self):
        row = {"run_id": "a" * 32, "title": "合成测试", "file_id": 7, "checks": ["format_check"], "updated_at": 10}
        state = {"kind": "result_followup"}
        settings = {**payload(), "result_history": [row], "result_history_limited": True}
        unresolved = DynamicRun({**settings, "message": "合成测试的旧结果"})
        unresolved.apply_turn_state(state)
        self.assertTrue(unresolved.history_waiting)
        self.assertIsNone(unresolved.result_reference)
        self.assertIn(history_code(row["run_id"]), unresolved.waiting["question"])
        selected = DynamicRun({**settings, "message": history_code(row["run_id"])})
        selected.apply_turn_state(state)
        self.assertFalse(selected.history_waiting)
        self.assertEqual(selected.history_run, row)

    def test_pagination_preserves_all_failed_messages_and_their_units(self):
        first = build_details_page(FORMAT, "format_issues", limit=5)["data"]
        second = build_details_page(FORMAT, "format_issues", offset=first["next_offset"], limit=5)["data"]
        third = build_details_page(FORMAT, "format_issues", offset=second["next_offset"], limit=5)["data"]
        self.assertEqual(first["total_items"], 13)
        self.assertEqual(first["item_unit"], "diagnostic_message")
        self.assertEqual(first["source_summary"]["total_checks"], 25)
        self.assertEqual(first["page_summary"]["returned_count"], 5)
        self.assertEqual(first["page_summary"]["total_items"], 13)
        self.assertIn("第 1 至 5 条，共 13 条", first["page_summary"]["display"])
        self.assertEqual(len({row["item_id"] for page in (first, second, third) for row in page["items"]}), 13)
        self.assertIsNone(third["next_offset"])
        self.assertFalse(build_details_page(FORMAT, "format_issues", offset=50)["data"]["items"])
        self.assertIn("本页无条目", build_details_page(FORMAT, "format_issues", offset=50)["data"]["page_summary"]["display"])

    def test_module_filter_does_not_fabricate_other_issues(self):
        result = build_details_page(FORMAT, "format_issues", "Abstract")["data"]
        self.assertEqual(result["total_items"], 1)
        self.assertEqual(result["items"][0]["module"], "Abstract")
        self.assertFalse(build_details_page(FORMAT, "format_issues", "../../private")["success"])

    def test_reference_module_aliases_resolve_only_to_an_existing_saved_module(self):
        result = {"success": True, "data": {"results": {**FORMAT["data"]["results"],
                  "References": {"checks": {"numbering": {"ok": False, "messages": ["wrong numbering"]}}}}}}
        for alias in ("References", "references", "  REFERENCES  ", "参考文献"):
            with self.subTest(alias=alias):
                data = build_details_page(result, "format_issues", alias)["data"]
                self.assertEqual(data["module"], "References")
                self.assertEqual([row["module"] for row in data["items"]], ["References"])
        self.assertFalse(build_details_page(FORMAT, "format_issues", "参考文献")["success"])
        result["data"]["results"]["REFERENCES"] = result["data"]["results"]["References"]
        self.assertFalse(build_details_page(result, "format_issues", "references")["success"])

    def test_malformed_queries_are_rejected(self):
        for args in [(None, "", 0, 5), ([], "", 0, 5), ("format_issues", "", -1, 5),
                     ("format_issues", "", True, 5), ("format_issues", "", 0, False),
                     ("format_issues", "", 0, 11), ("term_pairs", "Title", 0, 5)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                validate_detail_query(*args)

    def test_legacy_summary_is_not_a_complete_result(self):
        self.assertFalse(build_details_page({"success": True, "data": {"summary": {}}}, "format_issues")["success"])
        self.assertFalse(build_details_page({"success": False}, "format_issues")["success"])

    def test_corrupt_checks_are_not_reported_as_an_empty_successful_page(self):
        for checks in (None, [], "broken", {"font": {"ok": "false"}}, {"font": None}):
            result = {"success": True, "data": {"results": {"Title": {"checks": checks}}}}
            with self.subTest(checks=checks):
                self.assertFalse(build_details_page(result, "format_issues")["success"])

    def test_term_pages_read_candidates_new_terms_and_all_saved_pairs(self):
        result = {"success": True, "data": {"similar_pairs": [{"term1": str(i)} for i in range(15)],
                                           "new_terms": [{"term": "new"}], "all_candidate_terms": ["alpha", "beta"]}}
        pairs = build_details_page(result, "term_pairs", offset=10)["data"]
        self.assertEqual(pairs["total_items"], 15)
        self.assertEqual(pairs["items"][0]["item_id"], "similar_pairs.10")
        self.assertEqual(build_details_page(result, "candidate_terms")["data"]["total_items"], 2)
        self.assertEqual(build_details_page(result, "new_terms")["data"]["items"][0]["detail"]["term"], "new")
        self.assertFalse(build_details_page({"success": True, "data": {}}, "term_pairs")["success"])

    def test_overlong_item_is_explicitly_bounded(self):
        result = {"success": True, "data": {"similar_pairs": [{"context": "x" * 10000}]}}
        item = build_details_page(result, "term_pairs")["data"]["items"][0]
        self.assertTrue(item["content_truncated"])
        self.assertEqual(len(item["detail"]["context"]), 2000)


class RuleTests(unittest.TestCase):
    def test_rules_come_from_an_existing_template_with_hash(self):
        from agent.paper_knowledge import TEMPLATE_DIR
        raw = (TEMPLATE_DIR / "Abstract.json").read_bytes()
        result = get_format_rules("Abstract", "format_rules")
        self.assertEqual(result["data"]["rules"], json.loads(raw.decode("utf-8-sig"))["format_rules"])
        self.assertEqual(result["data"]["source"]["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertIn("Abstract", get_format_rules()["data"]["available_modules"])

    def test_rule_paths_sections_and_invalid_templates_are_rejected(self):
        self.assertFalse(get_format_rules("../config/config")["success"])
        self.assertFalse(get_format_rules("Abstract", "../secret")["success"])
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / "temp") as root:
            (Path(root) / "Broken.json").write_text("not JSON", encoding="utf-8")
            with patch("agent.paper_knowledge.TEMPLATE_DIR", Path(root)):
                self.assertFalse(get_format_rules("Broken")["success"])


class ReadGrantTests(unittest.TestCase):
    def test_read_scope_does_not_authorize_detection_or_other_papers(self):
        grant = issue_tool_grant(1, "student", [], read_file_ids=[7])
        self.assertEqual(authorize_tool(grant, "get_result_details", 7)["user_id"], "1")
        for action, file_id in [("format_check", 7), ("term_check", 7), ("get_result_details", 8), ("get_result_details", True)]:
            with self.subTest(action=action, file=file_id), self.assertRaises(ValueError):
                authorize_tool(grant, action, file_id)
        with self.assertRaises(ValueError):
            authorize_tool(issue_tool_grant(1, "admin", [], read_file_ids=[7]), "get_result_details", 7)


class DetailRunTests(unittest.IsolatedAsyncioTestCase):
    def run_for(self, data=None, reader=None):
        run = DynamicRun(data or payload(), tool_caller=lambda *args: self.fail("must not execute detector"), detail_caller=reader)
        run.apply_turn_state({"kind": "result_followup", "goal": "解释问题", "scope_source": "unspecified",
                              "scope_quote": "", "requested_checks": []})
        return run

    async def test_details_and_rules_are_actual_evidence_without_rerunning(self):
        calls = []
        def reader(file_id, section, module, offset, limit):
            calls.append((file_id, section, module, offset, limit))
            return build_details_page(FORMAT, section, module, offset, limit,
                                      {"kind": "agent_tool_run", "file_id": file_id, "task_id": "source-task"})
        run = self.run_for(reader=reader)
        self.assertTrue((await run.get_result_details("format_issues", "Abstract"))["success"])
        await run.get_result_details("format_issues", "Abstract")
        self.assertEqual(len(calls), 1)
        run.format_rules("Abstract", "format_rules")
        run.apply_decision(parse_agent_decision(decision(["get_result_details", "get_format_rules"])))
        response = run.response()
        self.assertEqual(response["intent"], "result_followup")
        self.assertEqual(response["status"], "completed")
        self.assertFalse(run.results)
        self.assertEqual(response["tool_result"]["evidence_sources"][-1]["kind"], "project_template")
        page = response["tool_result"]["detail_pages"][0]
        self.assertEqual(page["file_id"], 7)
        self.assertEqual(page["module"], "Abstract")
        self.assertEqual(page["returned_count"], 1)
        self.assertEqual(page["total_items"], 1)

    async def test_missing_reference_does_not_call_reader_or_grant_an_old_file(self):
        data = payload()
        data["result_reference"] = None
        run = self.run_for(data, lambda *args: self.fail("must not read"))
        self.assertFalse((await run.get_result_details("term_pairs"))["success"])
        run.apply_decision(decision())
        self.assertFalse(run.results)

    async def test_revisited_cached_page_is_the_latest_cursor_without_rerunning(self):
        calls = []
        def reader(file_id, section, module, offset, limit):
            calls.append(offset)
            return build_details_page(FORMAT, section, module, offset, limit, {"file_id": file_id})
        run = self.run_for(reader=reader)
        for offset in (0, 5, 0):
            await run.get_result_details("format_issues", offset=offset)
        self.assertEqual(calls, [0, 5])
        pages = run.response()["tool_result"]["detail_pages"]
        self.assertEqual([page["offset"] for page in pages], [5, 0])

    async def test_current_result_does_not_reuse_cached_historical_page(self):
        run = self.run_for(reader=lambda *args: build_details_page(FORMAT, "format_issues", "Abstract"))
        older = await run.get_result_details("format_issues", "Abstract")
        run.checked_file_id = 7
        run.results["format_check"] = {"success": True, "data": {"results": {"Abstract": {"checks": {}}}}}
        current = await run.get_result_details("format_issues", "Abstract")
        self.assertEqual(older["data"]["total_items"], 1)
        self.assertEqual(current["data"]["total_items"], 0)
        self.assertEqual(current["data"]["source"]["kind"], "current_run")

    async def test_no_session_summary_does_not_mean_selected_paper_has_no_saved_results(self):
        run = self.run_for(reader=lambda file_id, section, module, offset, limit: build_details_page(
            FORMAT, section, module, offset, limit))
        self.assertFalse(run.ask_user("需要先检查吗", ["check_result"], [])["success"])
        self.assertIsNone(run.waiting)
        run.get_last_result()
        with self.assertRaises(MissingDetailsObservation):
            run.apply_decision(decision())
        self.assertTrue((await run.get_result_details("format_issues"))["success"])
        self.assertFalse(run.ask_user("需要先检查吗", ["check_result"], [])["success"])
        run.apply_decision(decision(["get_result_details"]))

    async def test_genuinely_missing_details_can_be_clarified_and_repaired_without_rerunning(self):
        run = self.run_for(reader=lambda *args: {"success": False, "message": "没有保存明细"})
        await run.get_result_details("format_issues")
        self.assertTrue(run.ask_user("没有保存的明细，请补充已有报告内容。", ["check_result"], [])["success"])
        clarify = {**decision(), "action": "clarify", "answer": run.waiting["question"], "missing_slots": ["check_result"]}
        run.llm = types.SimpleNamespace(invoke=AsyncMock(return_value=types.SimpleNamespace(content=json.dumps(clarify))))
        repaired = await repair_final_decision(run, "invalid", InvalidAgentDecision("schema"))
        run.apply_decision(parse_agent_decision(repaired["output"]))
        messages = run.llm.invoke.call_args.kwargs["messages"]
        self.assertIn('"action": {"const": "clarify"}', messages[0]["content"])
        self.assertEqual(run.response()["status"], "awaiting_input")

    async def test_read_only_continuation_queries_selected_paper_not_the_missing_session_summary(self):
        captured = []
        agent = types.SimpleNamespace(card=types.SimpleNamespace(id="offline-details-recovery"), clear_session=AsyncMock())

        def build(run, key):
            captured.append(run)

            async def invoke(data):
                if agent.invoke.await_count == 1:
                    return {"result_type": "answer", "output": json.dumps(decision())}
                self.assertTrue(run.read_only)
                self.assertIn("get_result_details", data["query"])
                await run.get_result_details("format_issues")
                return {"result_type": "answer", "output": json.dumps(decision(["get_result_details"]))}

            agent.invoke = AsyncMock(side_effect=invoke)
            return agent, []

        with patch.dict(os.environ, {"DASHSCOPE_API_KEY": "offline-test-key"}), \
                patch("agent.dynamic_core.interpret_turn", new=AsyncMock(return_value={
                    "kind": "result_followup", "goal": "读取已有明细", "scope_source": "unspecified",
                    "scope_quote": "", "requested_checks": []})), \
                patch("agent.dynamic_core.build_react_agent", side_effect=build):
            response = await run_dynamic_agent(payload(), lambda *args: self.fail("must not detect"),
                lambda file_id, section, module, offset, limit: build_details_page(FORMAT, section, module, offset, limit))
        self.assertTrue(response["success"])
        self.assertEqual(agent.invoke.await_count, 2)
        self.assertFalse(captured[0].results)
        self.assertTrue(any(row["action"] == "recover_result_read" and row["tool"] == "get_result_details"
                            for row in response["execution_trace"]))
        agent.clear_session.assert_awaited_once()

    async def test_current_run_reads_full_results_locally(self):
        data = payload()
        data["available_files"] = [{"file_id": 7, "title": "paper"}]
        run = DynamicRun(data, lambda *args: FORMAT, lambda *args: self.fail("must not call Flask"))
        await run.check("format_check", 7)
        page = await run.get_result_details("format_issues", offset=10)
        self.assertEqual(page["data"]["source"]["kind"], "current_run")
        self.assertEqual(len(page["data"]["items"]), 3)

    async def test_unobserved_detail_source_cannot_be_cited(self):
        run = self.run_for()
        with self.assertRaises(InvalidAgentDecision):
            run.apply_decision(decision(["get_result_details"]))

    async def test_successful_details_require_citation_even_without_a_session_summary(self):
        run = self.run_for(reader=lambda file_id, section, module, offset, limit: build_details_page(
            FORMAT, section, module, offset, limit))
        await run.get_result_details("format_issues")
        with self.assertRaises(InvalidAgentDecision):
            run.apply_decision(decision())

    async def test_standalone_rule_question_does_not_require_reading_paper_results(self):
        run = self.run_for(reader=lambda *args: self.fail("must not read paper results"))
        run.apply_turn_state({"kind": "conversation", "goal": "查询摘要模板参数", "scope_source": "unspecified",
                              "scope_quote": "", "requested_checks": []})
        run.format_rules("Abstract", "format_rules")
        run.apply_decision(decision(["get_format_rules"]))
        self.assertTrue(run.response()["success"])
        self.assertFalse(any(row["action"] == "get_result_details" for row in run.trace))

    async def test_rule_answer_formatter_schema_requires_actual_tool_evidence_not_small_talk(self):
        run = self.run_for()
        run.apply_turn_state({"kind": "conversation", "goal": "查询摘要模板参数", "scope_source": "unspecified",
                              "scope_quote": "", "requested_checks": []})
        run.format_rules("Abstract", "format_rules")
        run.llm = types.SimpleNamespace(invoke=AsyncMock(return_value=types.SimpleNamespace(
            content=json.dumps(decision(["get_format_rules"])))))
        repaired = await repair_final_decision(run, "规则是…", InvalidAgentDecision("JSON"))
        run.apply_decision(parse_agent_decision(repaired["output"]))
        prompt = run.llm.invoke.call_args.kwargs["messages"][0]["content"]
        self.assertIn('"reply_kind": {"const": "tool_result"}', prompt)
        self.assertIn('"enum": ["get_format_rules"]', prompt)

    async def test_formatter_receives_actual_detail_pages_not_only_the_old_summary(self):
        run = self.run_for(reader=lambda file_id, section, module, offset, limit: build_details_page(
            FORMAT, section, module, offset, limit, {"file_id": file_id}))
        await run.get_result_details("format_issues", "Abstract")
        run.llm = types.SimpleNamespace(invoke=AsyncMock(return_value=types.SimpleNamespace(content=json.dumps(decision()))))
        await repair_final_decision(run, "invalid", InvalidAgentDecision("schema"))
        data = json.loads(run.llm.invoke.call_args.kwargs["messages"][1]["content"])
        self.assertEqual(data["successful_observations"]["get_result_details"][0]["data"]["items"][0]["module"], "Abstract")

    async def test_actual_core_can_read_details_then_query_the_matching_rules(self):
        from openjiuwen.core.foundation.llm import AssistantMessage, ToolCall
        from openjiuwen.core.runner import Runner
        run = self.run_for(reader=lambda file_id, section, module, offset, limit: build_details_page(
            FORMAT, section, module, offset, limit, {"file_id": file_id}))
        agent, ids = build_react_agent(run, "offline-test-key")

        class ScriptedModel:
            count = 0
            async def invoke(self, **kwargs):
                self.count += 1
                if self.count == 1:
                    return AssistantMessage(content="", tool_calls=[ToolCall(id="read", type="function", name="get_result_details",
                        arguments=json.dumps({"section": "format_issues", "module": "Abstract"}))])
                if self.count == 2:
                    return AssistantMessage(content="", tool_calls=[ToolCall(id="rules", type="function", name="get_format_rules",
                        arguments=json.dumps({"module": "Abstract", "section": "format_rules"}))])
                return AssistantMessage(content=json.dumps(decision(["get_result_details", "get_format_rules"])))

        agent.set_llm(ScriptedModel())
        try:
            output = await agent.invoke({"query": "解释摘要问题和依据", "conversation_id": agent.card.id})
            run.apply_decision(parse_agent_decision(output["output"]))
            self.assertEqual(run.response()["status"], "completed")
            self.assertEqual([row["action"] for row in run.trace if row.get("success")], ["get_result_details", "get_format_rules"])
        finally:
            Runner.resource_mgr.remove_tool(tool_id=ids)
            await agent.clear_session(session_id=agent.card.id)


if __name__ == "__main__":
    unittest.main()

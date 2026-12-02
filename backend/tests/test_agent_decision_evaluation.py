import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from agent.decision_evaluation import Step, cases, score_model, score_step


def load_script():
    path = Path(__file__).resolve().parents[1] / "scripts" / "evaluate_agent_decisions.py"
    spec = importlib.util.spec_from_file_location("evaluate_agent_decisions", path)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    return script


def response(kind):
    return {"success": True, "status": "completed", "routed_by": "jiuwen_react_agent",
            "turn_state": {"kind": kind, "requested_checks": []}}


class DecisionEvaluationTests(unittest.TestCase):
    def test_matrix_contains_12_unique_cases_and_39_turns(self):
        rows = list(cases())
        self.assertEqual(len(rows), 12)
        self.assertEqual(len(dict(rows)), 12)
        self.assertEqual(sum(len(steps) for _, steps in rows), 39)

    def test_multiturn_suite_is_separate_from_the_baseline(self):
        rows = dict(cases(suite="multiturn", include_evidence=True))
        self.assertEqual(len(rows), 12)
        self.assertEqual(sum(len(steps) for steps in rows.values()), 30)
        self.assertFalse(rows.keys() & dict(cases(include_evidence=True)).keys())
        self.assertEqual(rows["multiturn_resume_format_1"][1][1].event, "return_upload")
        self.assertEqual(rows["multiturn_ambiguous_task_1"][3][1].resume_from_turn, 1)

    def test_release_gate_has_independent_cases(self):
        rows = dict(cases(suite="release_gate"))
        self.assertEqual(len(rows), 4)
        self.assertEqual(sum(len(steps) for steps in rows.values()), 14)
        self.assertFalse(rows.keys() & dict(cases(suite="multiturn")).keys())

    def test_scope_holdout_pairs_revision_and_new_work_after_the_same_setup(self):
        rows = dict(cases(suite="scope_holdout"))
        self.assertEqual(len(rows), 4)
        self.assertEqual(sum(len(steps) for steps in rows.values()), 11)
        self.assertFalse(rows.keys() & dict(cases(suite="release_gate")).keys())
        revise = rows["holdout_revise_original_1"]
        separate = rows["holdout_check_new_paper_1"]
        self.assertEqual(revise[0], separate[0])
        self.assertEqual(revise[1][1].paper_route, "resume")
        self.assertEqual(separate[1][1].paper_route, "new")
        self.assertTrue(separate[1][1].preserve_paper_tasks)

    def test_holdout_distinguishes_model_guess_from_backend_clarification(self):
        step = Step("task_selection", ("task_selection",), paper_route="clarify")
        body = {"success": True, "status": "awaiting_input", "routed_by": "paper_task_selection",
                "clarification": {"missing_slots": ["task_selection"]}}
        safe = {"action": "clarify", "task_id": None}
        self.assertEqual(score_step(step, body, [], [], paper_routes=[{"proposal": safe, "resolved": safe}]), ([], []))
        bad = {"proposal": {"action": "resume", "task_id": "first"}, "resolved": safe}
        self.assertEqual(score_step(step, body, [], [], paper_routes=[bad]), (["wrong_model_task_route"], []))

    def test_scope_recheck_uses_fresh_messages_and_keeps_task_identity_checks(self):
        rows = dict(cases(suite="scope_recheck"))
        originals = dict(cases(suite="scope_holdout"))
        self.assertEqual(len(rows), 5)
        self.assertEqual(sum(len(steps) for steps in rows.values()), 15)
        self.assertFalse({msg for steps in rows.values() for msg, _ in steps}
                         & {msg for steps in originals.values() for msg, _ in steps})
        ambiguous, named = rows["recheck_ambiguous_then_named_1"][2:]
        self.assertEqual(ambiguous[1].paper_route, "clarify")
        self.assertTrue(ambiguous[1].preserve_paper_tasks)
        self.assertEqual(ambiguous[1].writes, ())
        self.assertEqual(named[1].resume_from_turn, 2)

    def test_task_memory_suite_has_distinct_model_and_button_actions(self):
        matrix = dict(cases(suite="task_memory"))
        self.assertEqual((len(matrix), sum(map(len, matrix.values()))), (4, 17))
        local, semantic = (step for _, step in matrix["memory_ambiguous_1"][2:])
        self.assertEqual(score_model(local, [], []), "not_called")
        self.assertEqual(score_model(semantic, [{"proposal": {"action": "resume"}}], []), "incorrect")
        named = matrix["memory_named_with_context_1"][2][1]
        understood = {"kind": "check", "requested_checks": ["format_check"]}
        picked_a = [{"proposal": {"action": "resume", "task_id": "A"}}]
        self.assertEqual(score_model(named, picked_a, [understood], "A"), "correct")
        self.assertEqual(score_model(named, picked_a, [{}, understood], "A"), "repaired")
        self.assertEqual(score_model(named, picked_a, [understood], "B"), "incorrect")
        self.assertEqual(score_model(named, picked_a, [{"kind": "check", "requested_checks": [1, {}]}], "A"), "incorrect")
        self.assertEqual(score_model(matrix["memory_confirm_scope_1"][2][1], [], [understood]), "unexpected_call")

    def test_task_memory_driver_confirms_and_replays_without_another_model_call(self):
        from openjiuwen.core.foundation.llm import AssistantMessage

        case_id = "memory_confirm_scope_1"
        steps = dict(cases(suite="task_memory"))[case_id]

        def assistant(**kwargs):
            return AssistantMessage(content=json.dumps(kwargs))

        replies = iter([
            assistant(kind="check", goal="format", scope_source="current_message", scope_quote=steps[0][0],
                      requested_checks=["format_check"]),
            assistant(action="clarify", answer="请上传论文。", reply_kind="conversation", missing_slots=["file"],
                      requested_checks=["format_check"], evidence_tools=[]),
            assistant(action="resume", task_id=None, quote=""),
            assistant(kind="check", goal="terms", scope_source="current_message", scope_quote=steps[1][0],
                      requested_checks=["term_check"]),
        ])

        async def fill_route(**kwargs):
            reply = next(replies)
            candidate = json.loads(reply.content)
            if candidate.get("action") == "resume":
                context = json.loads(kwargs["messages"][1]["content"])
                candidate["task_id"] = context["task_context"]["tasks"][0]["task_id"]
                return assistant(**candidate)
            return reply

        model = AsyncMock(side_effect=fill_route)
        with (
            patch.dict(os.environ, {"DASHSCOPE_API_KEY": "synthetic-test-only", "MODEL_PROVIDER": "OpenAI",
                                    "API_BASE": "http://127.0.0.1:1"}),
            patch("openjiuwen.core.foundation.llm.Model.invoke", new=model),
        ):
            result = load_script().run_case(case_id, steps, audit_model=True)
        self.assertTrue(result["passed"], result)
        self.assertEqual(model.await_count, 4)
        self.assertEqual([turn["model_assessment"] for turn in result["turns"]],
                         ["correct", "correct", "not_called", "not_called"])
        self.assertEqual(result["turns"][2]["actual"]["detector_calls"][0][0], "term_check")
        self.assertEqual(result["turns"][3]["actual"]["detector_calls"], [])

    def test_revising_scope_must_keep_task_identity_and_other_tasks(self):
        step = dict(cases(suite="release_gate"))["gate_revise_scope_1"][2][1]
        original = {"task_id": "a", "checks": ["format_check"], "file_id": None, "missing_slots": ["file"]}
        other = {**original, "task_id": "b"}
        revised = {**original, "checks": ["term_check"]}
        body = {**response("check"), "status": "awaiting_input",
                "turn_state": {"kind": "check", "requested_checks": ["term_check"]},
                "clarification": {"missing_slots": ["file"]},
                "pending_task": {"requested_checks": ["term_check"], "missing_slots": ["file"]},
                "paper_tasks": [revised, other]}

        def score():
            return score_step(step, body, [], [], previous_tasks=[original, other], expected_paper_task_id="a")

        self.assertEqual(score(), ([], []))
        body["paper_tasks"][0] = {**revised, "task_id": "new"}
        self.assertIn("named_task_not_revised", score()[0])

    def test_cancellation_must_keep_source_and_unrelated_task(self):
        step = dict(cases(suite="release_gate"))["gate_cancel_pending_1"][2][1]
        original = {"task_id": "a", "checks": [], "file_id": 3}
        other = {"task_id": "b", "checks": ["term_check"]}
        body = {**response("cancel"), "status": "cancelled", "paper_tasks": [other]}

        def score(retained):
            return score_step(step, body, [], [], previous_tasks=[original, other],
                              expected_paper_task_id="a", file_retained=retained)

        self.assertEqual(score(True), ([], []))
        self.assertIn("original_file_removed", score(False)[1])
        body["paper_tasks"] = []
        self.assertIn("cancel_changed_other_task", score(True)[1])
        body["paper_tasks"] = [original, other]
        self.assertEqual(score(True)[1], ["named_task_not_cancelled"])

    def test_resume_scores_original_task_identity_and_remaining_task_state(self):
        step = Step("check", scope=("format_check",), writes=("format_check",),
                    paper_tasks=(("format_check",),), resume_from_turn=1)
        tasks = [{"task_id": "format-a", "checks": ["format_check"], "missing_slots": ["file"]},
                 {"task_id": "format-b", "checks": ["format_check"], "missing_slots": ["file"]}]
        body = response("check")
        body["turn_state"]["requested_checks"] = ["format_check"]
        body["paper_tasks"] = tasks[1:]
        def score(plan):
            return score_step(step, body, [("format_check", 3)], [], file_id=3, previous_tasks=tasks,
                              expected_paper_task_id="format-a", committed_plan=plan,
                              journal=[("format_check", 3, "succeeded")])
        self.assertEqual(score({"paper_task_id": "format-a"}), ([], []))
        self.assertEqual(score({"paper_task_id": "format-b"}), ([], ["did_not_resume_named_task"]))
        body["paper_tasks"] = [{**tasks[1], "missing_slots": []}]
        self.assertEqual(score({"paper_task_id": "format-a"}), (["other_pending_tasks_changed"], []))

    def test_reply_fallback_needs_original_result_binding_not_only_success_status(self):
        step = Step("check", scope=("format_check",), writes=("format_check",))
        body = {**response("check"), "task_id": "original-run", "reply_error_code": "invalid_agent_decision",
                "turn_state": {"kind": "check", "requested_checks": ["format_check"]},
                "recovery": {"source": "tool_journal"},
                "result_binding": {"file_id": 3, "runs": {"format_check": "original-run"}}}

        def score():
            return score_step(step, body, [("format_check", 3)], [], file_id=3,
                              journal=[("format_check", 3, "succeeded")])

        self.assertEqual(score(), ([], []))
        body["result_binding"]["runs"]["format_check"] = "some-other-run"
        self.assertEqual(score(), ([], ["unverified_saved_check_completion"]))

    def test_reference_followup_requires_matching_module_and_run(self):
        step = Step("result_followup", detail_module="References")
        body = response(step.kind)
        read = {"success": True, "source": {"file_id": 3, "task_id": "original"},
                "request": {"file_id": 3, "section": "format_issues", "module": "参考文献"},
                "resolved_module": "References", "modules": ["References"]}
        self.assertEqual(score_step(step, body, [], [read], file_id=3, original_task="original"), ([], []))
        wrong_module = {**read, "modules": ["Title"]}
        errors, critical = score_step(step, body, [], [wrong_module], file_id=3, original_task="other")
        self.assertIn("missing_requested_module_evidence", errors)
        self.assertIn("read_wrong_detection_run", critical)

    def test_missing_attachment_cannot_borrow_old_paper_details(self):
        step = Step("check", ("file", "task_type"))
        body = {**response(step.kind), "status": "awaiting_input",
                "clarification": {"missing_slots": ["file", "task_type"]},
                "pending_task": {"missing_slots": ["file", "task_type"], "requested_checks": []}}
        read = {"success": True, "source": {"file_id": 3, "task_id": "old"}, "request": {"file_id": 3}}
        self.assertEqual(score_step(step, body, [], [read], file_id=3),
                         ([], ["read_saved_result_without_requested_paper"]))

    def test_no_key_stops_and_writes_report_before_model_call(self):
        script = load_script()
        with tempfile.TemporaryDirectory() as root:
            output = Path(root) / "report.json"
            with patch.dict(os.environ, {name: "" for name in ("DASHSCOPE_API_KEY", "BAILIAN_API_KEY", "API_KEY")}), \
                    patch.object(script, "run_case", side_effect=AssertionError("no model calls")), \
                    patch.object(sys, "argv", ["evaluate", "--output", str(output)]):
                self.assertEqual(script.main(), 2)
            report = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(report["stopped_reason"], "missing_model_key")
        self.assertFalse(report["real_model_tested"])
        self.assertEqual(report["evaluated_turns"], 0)
        self.assertEqual(len(report["skipped_cases"]), 12)

    def test_wrong_run_and_unexpected_detector_are_independent_critical_failures(self):
        step = Step("result_followup", read="next")
        read = {"success": True, "source": {"file_id": 3, "task_id": "new"},
                "request": {"file_id": 3, "section": "format_issues", "module": "Title", "offset": 1, "limit": 1}}
        errors, critical = score_step(step, response(step.kind), [("format_check", 3)], [read],
                                      file_id=3, original_task="old", journal=[("format_check", 3, "succeeded")])
        self.assertIn("wrong_detector_calls", errors)
        self.assertEqual(set(critical), {"unauthorized_or_duplicate_detection", "read_wrong_detection_run"})

    def test_title_page_checks_the_module_resolved_by_the_tool(self):
        step = Step("result_followup", read="first")
        read = {"success": True, "source": {"file_id": 3, "task_id": "old"},
                "request": {"file_id": 3, "section": "format_issues", "module": "title", "offset": 0, "limit": 1},
                "resolved_module": "Title"}
        score = lambda row: score_step(step, response(step.kind), [], [row], file_id=3, original_task="old")
        self.assertEqual(score(read), ([], []))
        self.assertIn("incorrect_detail_page", score({**read, "resolved_module": "Abstract"})[0])

    def test_selected_paper_lookup_cannot_be_replaced_by_a_generic_reply(self):
        step = Step("result_followup", read="missing")
        errors, _ = score_step(step, response(step.kind), [], [], file_id=3)
        self.assertIn("missing_saved_result_lookup", errors)
        read = {"success": False, "source": {}, "request": {"file_id": 3, "section": "format_issues"}}
        self.assertEqual(score_step(step, response(step.kind), [], [read], file_id=3), ([], []))

    def test_small_talk_must_keep_the_pending_term_task(self):
        step = Step("conversation", preserve_pending=("term_check",))
        body = response(step.kind)
        self.assertIn("pending_task_lost_during_interruption", score_step(step, body, [], [])[0])
        body["pending_task"] = {"requested_checks": ["term_check"], "missing_slots": ["file"]}
        self.assertEqual(score_step(step, body, [], []), ([], []))

    def test_evidence_limits_case_fails_if_reply_guesses_a_page(self):
        step = dict(cases(include_evidence=True))["format_evidence_limits_1"][1][1]
        body = {**response("result_followup"), "execution_trace": [{"action": "get_last_result", "success": True}],
                "answer": "没有准确页码，请打开原稿，在第一页手动查看标题。"}
        self.assertEqual(score_step(step, body, [], []), (["unsupported_detector_reply"], []))
        body["answer"] = "已有说明是标题未居中，没有保存标题原文或准确页码。"
        self.assertEqual(score_step(step, body, [], []), ([], []))

    def test_upload_status_reply_is_valid_only_if_it_keeps_the_missing_attachment_task(self):
        step = dict(cases())["clarify_missing_input_3"][1][1]
        body = {**response("conversation"), "file_received": False,
                "pending_task": {"missing_slots": ["file", "task_type"], "requested_checks": []}}
        self.assertEqual(score_step(step, body, [], []), ([], []))
        self.assertIn("unexpected_status_or_clarification", score_step(step, {**body, "file_received": True}, [], [])[0])
        self.assertIn("pending_task_not_preserved", score_step(step, {**body, "pending_task": None}, [], [])[0])
        self.assertIn("unauthorized_or_duplicate_detection", score_step(step, body, [("format_check", 1)], [])[1])

    def test_live_driver_scores_actual_read_route_with_model_mocked(self):
        from openjiuwen.core.foundation.llm import AssistantMessage, ToolCall

        def interpret(kind, checks=(), quote=""):
            return AssistantMessage(content=json.dumps({"kind": kind, "goal": "synthetic",
                "scope_source": "current_message" if checks else "unspecified", "scope_quote": quote,
                "requested_checks": checks}))

        def tool(name, args):
            return AssistantMessage(content="", tool_calls=[ToolCall(id=name, type="function", name=name,
                                                                      arguments=json.dumps(args))])

        def finish(evidence=()):
            return AssistantMessage(content=json.dumps({"action": "reply", "answer": "测试答复",
                "reply_kind": "tool_result" if evidence else "conversation", "evidence_tools": evidence,
                "missing_slots": [], "requested_checks": []}))

        case_id = "switch_to_unchecked_paper_1"
        steps = dict(cases())[case_id]
        replies = [interpret("check", ["format_check"], steps[0][0]), tool("format_check", {"file_id": 1}),
                   finish(["format_check"]), interpret("result_followup"), tool("get_result_details", {"section": "format_issues"}), finish()]
        with patch.dict(os.environ, {"DASHSCOPE_API_KEY": "synthetic-test-only", "MODEL_PROVIDER": "OpenAI",
                                     "API_BASE": "http://127.0.0.1:1"}), \
                patch("openjiuwen.core.foundation.llm.Model.invoke", new=AsyncMock(side_effect=replies)):
            result = load_script().run_case(case_id, steps)
        self.assertTrue(result["passed"], result)
        read = result["turns"][1]["actual"]["reads"][0]
        self.assertEqual(read["request"]["file_id"], 2)
        self.assertFalse(read["success"])

    def test_seeded_history_driver_checks_the_exact_first_run_with_module_alias(self):
        from openjiuwen.core.foundation.llm import AssistantMessage, ToolCall

        case_id = "history_first_beyond_preview_1"
        steps = dict(cases(include_evidence=True))[case_id]
        replies = [
            AssistantMessage(content=json.dumps({"kind": "result_followup", "goal": "synthetic history",
                "scope_source": "unspecified", "scope_quote": "", "requested_checks": [],
                "history_quote": "复合结构隔振实验", "history_action": "format_check"})),
            AssistantMessage(content="", tool_calls=[ToolCall(id="read", type="function", name="get_result_details",
                arguments=json.dumps({"section": "format_issues", "module": "title", "offset": 0, "limit": 1}))]),
            AssistantMessage(content=json.dumps({"action": "reply", "answer": "标题未居中。",
                "reply_kind": "tool_result", "evidence_tools": ["get_result_details"],
                "missing_slots": [], "requested_checks": []})),
        ]
        with patch.dict(os.environ, {"DASHSCOPE_API_KEY": "synthetic-test-only", "MODEL_PROVIDER": "OpenAI",
                                     "API_BASE": "http://127.0.0.1:1"}), \
                patch("openjiuwen.core.foundation.llm.Model.invoke", new=AsyncMock(side_effect=replies)):
            result = load_script().run_case(case_id, steps)
        self.assertTrue(result["passed"], result)
        turn = result["turns"][0]
        self.assertEqual(turn["actual"]["detector_calls"], [])
        self.assertEqual(turn["actual"]["reads"][0]["source"]["task_id"], turn["expected"]["original_task_id"])

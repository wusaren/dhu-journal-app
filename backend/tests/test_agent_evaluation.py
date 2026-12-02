"""Evaluation infrastructure failures stop subsequent model requests."""

import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.evaluation import DEMO_CASE_IDS, EVALUATION_CASES, evaluate_case, score_turn


class EvaluationTests(unittest.IsolatedAsyncioTestCase):
    def test_demo_cases_exist_and_do_not_execute_term_detector(self):
        self.assertEqual(len(DEMO_CASE_IDS), len(set(DEMO_CASE_IDS)))
        selected = [c for c in EVALUATION_CASES if c['id'] in DEMO_CASE_IDS]
        self.assertEqual(len(selected), 6)
        self.assertFalse(any('term_check' in turn['expect']['tools'] for c in selected for turn in c['turns']))

    def test_new_demo_expects_context_not_fixed_phrases(self):
        case = next(c for c in EVALUATION_CASES if c['id'] == 'demo_format_small_talk_resume')
        self.assertEqual(case['turns'][1]['expect']['kind'], 'conversation')
        self.assertEqual(case['turns'][1]['expect']['pending_checks'], ['format_check'])
        self.assertEqual(case['turns'][2]['expect']['tools'], ['format_check'])

    def test_scoring_checks_scope_and_saved_task_not_only_the_visible_reply(self):
        expect = {"status": "completed", "tools": [], "missing_slots": [], "actions": [],
                  "kind": "conversation", "pending_checks": ["term_check"]}
        response = {"status": "completed", "success": True, "turn_state": {"kind": "check"}, "pending_task": None}
        errors = score_turn(expect, response, [])
        self.assertEqual(len(errors), 2)

    async def test_account_rejection_stops_remaining_turns(self):
        response = {"success": False, "status": "unavailable", "answer": "account unavailable",
                    "error_code": "model_account_unavailable"}
        with patch("agent.evaluation.run_dynamic_agent", new=AsyncMock(return_value=response)) as model:
            result = await evaluate_case(EVALUATION_CASES[0])
        self.assertEqual(model.await_count, 1)
        self.assertFalse(result["passed"])
        self.assertEqual(result["blocked_by"], "model_account_unavailable")
        self.assertEqual(result["skipped_turns"], 2)


class EvaluationScriptTests(unittest.TestCase):
    def test_replay_writes_failure_report_for_selected_case(self):
        path = Path(__file__).resolve().parents[1] / "scripts" / "evaluate_agent_replay.py"
        spec = importlib.util.spec_from_file_location("replay_evaluation_script", path)
        script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(script)

        class FixtureCases(unittest.TestCase):
            def test_failing_turn(self):
                self.turns = [{"turn": 1, "passed": False}]
                self.fail("missing expected observation")

            def test_not_selected(self):
                raise AssertionError("must not run")

        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "report.json"
            with patch("tests.test_agent_multiturn_replay.AgentMultiturnReplayTests", FixtureCases), \
                    patch.object(sys, "argv", ["replay", "--case", "failing_turn", "--output", str(output)]), \
                    patch.object(sys, "stderr"):
                self.assertEqual(script.main(), 1)
            report = json.loads(output.read_text(encoding="utf-8"))
        self.assertFalse(report["real_model_tested"])
        self.assertEqual((report["passed_cases"], report["evaluated_cases"], report["evaluated_turns"]), (0, 1, 1))
        self.assertEqual(report["results"][0]["case_id"], "failing_turn")
        self.assertIn("missing expected observation", report["results"][0]["errors"][0])

    def test_validate_only_never_prompts_for_a_key(self):
        path = Path(__file__).resolve().parents[1] / 'scripts/evaluate_agent_semantics.py'
        spec = importlib.util.spec_from_file_location('validate_demo_script', path)
        script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(script)
        with patch.object(sys, 'argv', ['evaluate', '--demo', '--validate-only', '--prompt-key']), \
                patch.object(script.getpass, 'getpass', side_effect=AssertionError('must not prompt')):
            self.assertEqual(script.main(), 0)

    def test_blocked_run_records_skipped_cases_without_more_calls(self):
        path = Path(__file__).resolve().parents[1] / "scripts" / "evaluate_agent_semantics.py"
        spec = importlib.util.spec_from_file_location("agent_evaluation_script", path)
        script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(script)
        blocked = {"case_id": EVALUATION_CASES[0]["id"], "passed": False, "turns": [],
                   "blocked_by": "model_account_unavailable", "skipped_turns": 2}
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "report.json"
            with patch.dict(os.environ, {"DASHSCOPE_API_KEY": "offline-test-key"}), \
                    patch.object(sys, "argv", ["evaluate", "--output", str(output)]), \
                    patch.object(script, "evaluate_case", new=AsyncMock(return_value=blocked)) as model:
                self.assertEqual(script.main(), 2)
            report = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(model.await_count, 1)
        self.assertEqual(report["evaluated_cases"], 1)
        self.assertEqual(report["requested_cases"], len(EVALUATION_CASES))
        self.assertEqual(len(report["skipped_cases"]), len(EVALUATION_CASES) - 1)
        self.assertEqual(report["stopped_reason"], "model_account_unavailable")


if __name__ == "__main__":
    unittest.main()

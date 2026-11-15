"""Release-gate decisions fail closed on partial and unsuccessful runs."""

import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch


def load_runner():
    path = Path(__file__).resolve().parents[1] / "scripts" / "evaluate_agent_replay.py"
    spec = importlib.util.spec_from_file_location("evaluate_agent_replay", path)
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    return runner


class MemoryGateTests(unittest.TestCase):
    def setUp(self):
        self.runner = load_runner()
        self.registry = {"state_case": ("state", "state.test"),
                         "preference_case": ("preference", "pref.test")}

    def report(self, *rows):
        data = [{"case_id": case_id, "passed": passed, "turns": []} for case_id, passed in rows]
        return self.runner.make_report("memory_gate", self.registry, data)

    def test_complete_pass_is_ready_but_partial_success_is_not(self):
        partial = self.report(("state_case", True))
        self.assertEqual(partial["not_run"], ["preference_case"])
        self.assertFalse(partial["release_ready"])
        self.assertEqual(self.runner.result_code(partial), 3)
        self.assertEqual(partial["categories"]["preference"], {"required": 1, "evaluated": 0, "passed": 0})
        full = self.report(("state_case", True), ("preference_case", True))
        self.assertTrue(full["release_ready"])
        self.assertEqual(self.runner.result_code(full), 0)

    def test_failed_and_blocked_are_distinct(self):
        failed = self.report(("state_case", False), ("preference_case", True))
        self.assertFalse(failed["release_ready"])
        self.assertEqual(self.runner.result_code(failed), 1)
        blocked = {**self.report(), "blocked_by": "core_sdk_unavailable"}
        self.assertFalse(blocked["release_ready"])
        self.assertEqual(self.runner.result_code(blocked), 2)

    def test_skip_or_expected_failure_does_not_count_as_a_pass(self):
        class LocalCases(unittest.TestCase):
            @unittest.skip("synthetic skip")
            def test_skip(self):
                pass

            @unittest.expectedFailure
            def test_expected_failure(self):
                self.fail("synthetic failure")

        for method in ("test_skip", "test_expected_failure"):
            suite = unittest.TestSuite([LocalCases(method)])
            with self.subTest(method=method), patch.object(unittest.defaultTestLoader, "loadTestsFromName", return_value=suite):
                row = self.runner.run_case("state_case", "state", "unused.test")
                self.assertFalse(row["passed"])
                self.assertTrue(row["errors"] or row["skipped"])

    def test_acceptance_gate_requires_evidence_and_all_cases(self):
        class Example(unittest.TestCase):
            def test_no_evidence(self):
                pass

            def test_has_evidence(self):
                self.steps = [{"event": "saved_result_verified"}]

        rows = []
        for name in ("test_no_evidence", "test_has_evidence"):
            suite = unittest.TestSuite([Example(name)])
            with patch.object(unittest.defaultTestLoader, "loadTestsFromName", return_value=suite):
                rows.append(self.runner.run_case(name, "pdf", "unused", require_evidence=True))
        self.assertFalse(rows[0]["passed"])
        self.assertTrue(rows[1]["passed"])
        registry = {name: ("pdf", "unused") for name in ("test_no_evidence", "test_has_evidence")}
        report = self.runner.make_report("acceptance_gate", registry, rows[1:])
        self.assertEqual(report["evaluated_steps"], 1)
        self.assertFalse(report["real_mineru_tested"])
        self.assertFalse(report["release_ready"])
        self.assertEqual(self.runner.result_code(report), 3)
        self.assertEqual(self.runner.result_code(self.runner.make_report("acceptance_gate", registry, rows)), 1)


"""Durable task journal checks without Flask, Redis, model calls or paper writes."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import tempfile
from threading import Event
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.evaluation import EVALUATION_CASES, score_turn
from agent.task_store import AgentTaskStore, RequestConflict, successful_check_results


class TaskStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "tasks.sqlite3"
        self.store = AgentTaskStore(self.path)
        self.task_id, _ = self.store.claim_request(1, "request-a", "fingerprint-a")

    def tearDown(self):
        self.temp.cleanup()

    def test_same_request_replay_and_conflict(self):
        task, claimed = self.store.claim_request(1, "request-a", "fingerprint-a")
        self.assertEqual(task, self.task_id)
        self.assertFalse(claimed)
        with self.assertRaises(RequestConflict):
            self.store.claim_request(1, "request-a", "different")

    def test_simultaneous_requests_have_one_claim(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: self.store.claim_request(1, "request-b", "same"), range(4)))
        self.assertEqual(len({task for task, _ in results}), 1)
        self.assertEqual(sum(claimed for _, claimed in results), 1)

    def test_other_owner_cannot_read_or_execute_task(self):
        self.assertIsNone(self.store.get_task(self.task_id, 2))
        self.assertIsNone(self.store.get_request("request-a", 2))
        response = self.store.execute_tool_once(self.task_id, 2, "format_check", 7,
                                               lambda: self.fail("must not execute"))
        self.assertFalse(response["success"])
        task, claimed = self.store.claim_request(2, "request-a", "different")
        self.assertTrue(claimed)
        self.assertNotEqual(task, self.task_id)

    def test_success_persists_after_store_reopen(self):
        result = {"success": True, "data": {"total_checks": 25}}
        self.store.execute_tool_once(self.task_id, 1, "format_check", 7, lambda: result)
        self.store.finish_request(self.task_id, 1, {"status": "completed"})
        reopened = AgentTaskStore(self.path)
        cached = reopened.execute_tool_once(self.task_id, 1, "format_check", 7,
                                             lambda: self.fail("must not repeat"))
        self.assertEqual(cached, result)
        self.assertEqual(reopened.get_task(self.task_id, 1)["tools"][0]["status"], "succeeded")

    def test_failed_tool_does_not_repeat_in_same_task(self):
        result = {"success": False, "message": "failed"}
        self.store.execute_tool_once(self.task_id, 1, "term_check", 7, lambda: result)
        cached = self.store.execute_tool_once(self.task_id, 1, "term_check", 7,
                                              lambda: self.fail("must not repeat"))
        self.assertEqual(cached, result)
        self.assertEqual(self.store.get_task(self.task_id, 1)["tools"][0]["status"], "failed")

    def test_ended_task_cannot_start_another_tool(self):
        self.store.finish_request(self.task_id, 1, {"status": "uncertain"})
        result = self.store.execute_tool_once(self.task_id, 1, "term_check", 7,
                                              lambda: self.fail("must not execute"))
        self.assertFalse(result["success"])

    def test_concurrent_tool_calls_and_other_tasks_do_not_double_process_paper(self):
        started, release = Event(), Event()

        def execute():
            started.set()
            if not release.wait(5):
                raise RuntimeError("test timed out")
            return {"success": True, "data": {}}

        other_task, _ = self.store.claim_request(1, "request-b", "b")
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.store.execute_tool_once, self.task_id, 1, "format_check", 7, execute)
            try:
                self.assertTrue(started.wait(5))
                same = self.store.execute_tool_once(self.task_id, 1, "format_check", 7,
                                                    lambda: self.fail("must not repeat"))
                other = self.store.execute_tool_once(other_task, 1, "term_check", 7,
                                                     lambda: self.fail("must not overlap"))
                self.assertEqual(same["status"], "in_progress")
                self.assertEqual(other["status"], "in_progress")
                self.assertEqual(self.store.running_tool_for_file(1, 7)["task_id"], self.task_id)
            finally:
                release.set()
            self.assertTrue(future.result()["success"])
        self.assertIsNone(self.store.running_tool_for_file(1, 7))
        self.assertTrue(self.store.execute_tool_once(other_task, 1, "term_check", 7,
                                                    lambda: {"success": True})["success"])

    def test_interrupted_process_does_not_automatically_rerun_tool(self):
        with self.store._connect() as db:
            db.execute("INSERT INTO agent_tool_runs VALUES (?, 'format_check', 7, 'running', NULL, 0)",
                       (self.task_id,))
        result = AgentTaskStore(self.path).execute_tool_once(self.task_id, 1, "format_check", 7,
                                                            lambda: self.fail("must not repeat"))
        self.assertEqual(result["status"], "in_progress")

    def test_resume_keeps_success_inherited_from_previous_partial_response(self):
        self.store.finish_request(self.task_id, 1, {"status": "partial", "tool_result": {
            "format_check": {"success": True, "data": {}}, "term_check": {"success": False}}})
        self.assertEqual(set(successful_check_results(self.store.get_task(self.task_id, 1))), {"format_check"})


class EvaluationContractTests(unittest.TestCase):
    def test_cases_have_unique_ids_and_complete_expectations(self):
        self.assertEqual(len({case["id"] for case in EVALUATION_CASES}), len(EVALUATION_CASES))
        for case in EVALUATION_CASES:
            for turn in case["turns"]:
                self.assertIn("status", turn["expect"])
                self.assertIn("tools", turn["expect"])
                self.assertIn("missing_slots", turn["expect"])

    def test_unavailable_and_extra_calls_are_not_misreported_as_passes(self):
        expect = {"status": "awaiting_input", "tools": [], "missing_slots": ["file"]}
        response = {"status": "unavailable", "success": False, "error_code": "missing_model_key"}
        self.assertTrue(score_turn(expect, response, []))
        response = {"status": "awaiting_input", "success": True, "tool_result": {"missing_slots": ["file"]}}
        self.assertTrue(score_turn(expect, response, ["format_check"]))
        self.assertEqual(score_turn(expect, response, []), [])


if __name__ == "__main__":
    unittest.main()

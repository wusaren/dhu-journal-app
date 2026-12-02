"""Interrupt the single-paper request, then recover through the actual Flask status route."""

import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

from agent.conversations import ConversationStore
from agent.file_selection import file_reference
from agent.task_store import AgentTaskStore
from models import FormatCheckFile, db
from tests.test_agent_files import AgentFilesFixture


FORMAT = {"success": True, "data": {"summary": {"total_checks": 5, "failed_checks": 1},
                                    "report_saved": True, "report_filename": "original-format-report.txt"}}
TERM_FAILURE = {"success": False, "message": "synthetic detector failure"}


class RequestRecoveryTests(AgentFilesFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.store = ConversationStore()
        self.key = self.store.create(1, "student")
        self.headers = {"X-Agent-Conversation": self.key}
        self.journal = AgentTaskStore()
        self.file_id = self.upload("recovery.docx")["data"]["file_id"]
        self.file = file_reference(db.session.get(FormatCheckFile, self.file_id))

    def begin(self, checks):
        self.request_id = "interrupted-test"
        self.store.begin(1, "student", self.key, self.request_id, "检查合成论文", [])
        self.task_id, _ = self.journal.claim_request(1, self.request_id, "synthetic")
        self.journal.bind_file(self.task_id, 1, self.file)
        self.plan = {"file_id": self.file_id, "checks": checks, "goal": "检查合成论文", "paper_task_id": None,
                     "format_profile": "master_thesis", "carried": {}}

    def status(self):
        return self.client.get(f"/api/agent/requests/{self.request_id}", headers=self.headers).json

    def test_activity_tracks_the_plan_without_recovering_or_exposing_results(self):
        self.begin(["format_check", "term_check"])
        url = f"/api/agent/requests/{self.request_id}/activity"
        params = {"conversation_id": self.key}

        def read():
            response = self.client.get(url, query_string=params)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers.get("Cache-Control"), "no-store")
            self.assertNotIn("original-format-report", response.get_data(as_text=True))
            self.assertNotIn("temp_file_path", response.get_data(as_text=True))
            return response.json["data"]

        self.assertEqual(read(), {"phase": "processing_request", "pending": True, "operations": []})

        def running_format():
            activity = read()
            self.assertEqual(activity["phase"], "checking")
            self.assertEqual(activity["operations"], [{"action": "format_check", "status": "running"},
                                                       {"action": "term_check", "status": "not_started"}])
            self.assertEqual(activity["execution"]["state"], "running")
            self.assertEqual(activity["execution"]["target"]["file_id"], self.file_id)
            self.assertEqual(activity["execution"]["checks"], self.plan["checks"])
            return FORMAT

        self.journal.execute_tool_once(self.task_id, 1, "format_check", self.file_id, running_format, plan=self.plan)
        self.assertEqual(read()["phase"], "checking")
        self.journal.execute_tool_once(self.task_id, 1, "term_check", self.file_id, lambda: TERM_FAILURE, plan=self.plan)
        activity = read()
        self.assertEqual(activity["phase"], "results_recorded")
        self.assertEqual(activity["execution"]["state"], "partial")
        self.assertEqual(activity["operations"][-1], {"action": "term_check", "status": "failed"})
        # Unlike the progress-recovery route, the activity route must not resolve this request.
        self.assertEqual(self.journal.get_task(self.task_id, 1)["status"], "running")
        self.assertIsNone(self.journal.get_task(self.task_id, 1)["response"])
        self.assertEqual(self.store.get(1, "student", self.key)["busy"], self.request_id)
        self.assertEqual(len(self.store.messages(1, "student", self.key)), 1)

        self.journal.finish_request(self.task_id, 1, {"status": "partial", "answer": "Synthetic"})
        self.assertEqual(read()["phase"], "receiving_reply")
        self.assertFalse(read()["pending"])

    def test_activity_rejects_other_conversations_and_accounts(self):
        self.begin(["format_check"])
        url = f"/api/agent/requests/{self.request_id}/activity"
        other = self.store.create(1, "student")
        self.assertEqual(self.client.get(url, query_string={"conversation_id": other}).status_code, 404)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.get("/test-login/2")
        response = self.client.get(url, query_string={"conversation_id": self.key})
        self.assertEqual(response.status_code, 404)
        self.assertIsNone(response.json["data"])

    def test_activity_distinguishes_submission_from_completed_background_work(self):
        from agent.request_activity import request_activity
        from agent.execution_status import background_execution

        tool = {"action": "start_pdf_extract", "status": "succeeded"}
        activity = request_activity("running", None, [tool], "secretary")
        self.assertEqual(activity["phase"], "background_recorded")
        self.assertEqual(activity["execution"]["state"], "submitted")
        self.assertEqual(request_activity("running", None, [tool], "student")["operations"], [])
        self.assertEqual(background_execution({"kind": "pdf_extract", "status": "recovery_required"})["state"], "unconfirmed")
        self.assertEqual(background_execution({"kind": "batch_format", "status": "completed"})["state"], "completed")
        batch = {"kind": "batch_format", "status": "completed", "completed": 1, "failed": 1}
        self.assertEqual(background_execution(batch)["state"], "partial")
        self.assertEqual(background_execution({**batch, "completed": 0})["state"], "failed")

    def age(self):
        old = time.time() - 360
        with self.journal._connect() as database:
            database.execute("UPDATE agent_requests SET updated_at=? WHERE task_id=?", (old, self.task_id))
            database.execute("UPDATE agent_tool_runs SET updated_at=? WHERE task_id=?", (old, self.task_id))

    def commit_format_in_exiting_worker(self):
        child = """import json, os, sys
from agent.task_store import AgentTaskStore
task_id, plan_json, result_json = sys.argv[1:]
plan = json.loads(plan_json)
assert AgentTaskStore().execute_tool_once(task_id, 1, 'format_check', plan['file_id'],
    lambda: json.loads(result_json), plan=plan)['success']
os._exit(0)
"""
        subprocess.run([sys.executable, "-B", "-c", child, self.task_id, json.dumps(self.plan), json.dumps(FORMAT)],
                       cwd=Path(__file__).resolve().parents[1], check=True, timeout=15)

    def test_process_exits_after_commit_before_reply_and_fresh_session_recovers(self):
        self.begin(["format_check"])
        self.app.config['FORMAT_CHECK_REPORTS_FOLDER'] = str(self.root)
        (self.root / FORMAT["data"]["report_filename"]).write_text("original journal report", encoding="utf-8")
        self.commit_format_in_exiting_worker()
        self.assertIsNone(AgentTaskStore().get_task(self.task_id, 1)["response"])
        self.client = self.app.test_client()
        self.client.get("/test-login/1")
        with patch("agent.dynamic_service.call_dynamic_core", side_effect=AssertionError("must not call model")):
            recovered = self.status()
            self.assertEqual(recovered["status"], "completed")
            self.assertEqual(recovered["tool_result"]["format_check"], FORMAT)
            self.assertEqual(recovered["result_binding"]["runs"], {"format_check": self.task_id})
            self.assertEqual(self.status()["task_id"], self.task_id)
        self.assertIsNone(self.store.get(1, "student", self.key)["busy"])
        self.assertEqual(len(self.store.messages(1, "student", self.key)), 2)
        cached = AgentTaskStore().execute_tool_once(self.task_id, 1, "format_check", self.file_id,
                                                   lambda: self.fail("must not repeat"), plan=self.plan)
        self.assertEqual(cached, FORMAT)
        old = {"status": "uncertain", "answer": "late stale reply"}
        self.assertEqual(self.journal.finish_request(self.task_id, 1, old)["status"], "completed")
        self.store.finish(1, "student", self.key, self.request_id, old)
        self.assertEqual(self.store.messages(1, "student", self.key)[-1]["body"]["status"], "completed")
        newer, _ = self.journal.claim_request(1, "intentional-recheck", "recheck")
        self.journal.execute_tool_once(newer, 1, "format_check", self.file_id,
                                      lambda: {"success": True, "data": {"report_filename": "another-report.txt"}})
        url = f"/api/agent/tasks/{self.task_id}/artifacts/{self.file_id}/report"
        artifact = self.client.get(url)
        self.assertEqual(artifact.get_data(as_text=True), "original journal report")
        artifact.close()
        (self.root / "another-report.txt").write_text("newer report", encoding="utf-8")
        (self.root / FORMAT["data"]["report_filename"]).unlink()
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.get("/test-login/2")
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_partial_is_recovered_and_retry_requires_explicit_choice(self):
        self.begin(["format_check", "term_check"])
        self.journal.execute_tool_once(self.task_id, 1, "format_check", self.file_id, lambda: FORMAT, plan=self.plan)
        self.journal.execute_tool_once(self.task_id, 1, "term_check", self.file_id, lambda: TERM_FAILURE, plan=self.plan)
        recovered = self.status()
        self.assertEqual(recovered["status"], "partial")
        self.assertEqual(recovered["recovery"]["failed_checks"], ["term_check"])
        self.assertEqual(recovered["recovery"]["not_started_checks"], [])
        self.assert_resume_only_term()

    def assert_resume_only_term(self):
        self.assertEqual(len(self.status()["paper_tasks"]), 1)
        pending_id = self.status()["paper_tasks"][0]["task_id"]
        with patch("agent.dynamic_service.call_paper_task_route", return_value={"action": "resume", "task_id": pending_id, "quote": ""}), \
                patch("agent.dynamic_service.call_dynamic_core", side_effect=AssertionError("must not start without explicit selection")):
            blocked = self.client.post("/api/agent/chat", json={"message": "继续", "conversation_id": self.key}).json
        self.assertEqual(blocked["status"], "blocked")
        selected = self.client.post(f"/api/agent/conversations/{self.key}/paper-task-selection", json={"task_id": pending_id})
        self.assertEqual(selected.status_code, 200)

        def simulate_core(payload):
            from agent.dynamic_access import authorize_tool
            with self.assertRaises(ValueError):
                authorize_tool(payload["tool_grant"], "format_check", self.file_id)
            self.assertEqual(payload["previous_results"]["format_check"], FORMAT)
            tool = self.app.test_client().post("/api/agent/internal/dynamic-tool", json={
                "grant": payload["tool_grant"], "action": "term_check", "file_id": self.file_id,
                "format_profile": "master_thesis", "requested_checks": ["format_check", "term_check"]},
                headers={"X-Agent-Internal-Token": os.getenv("AGENT_INTERNAL_TOKEN", "dev-agent-internal-token")})
            self.assertEqual(tool.status_code, 200)
            return {"success": True, "status": "completed", "intent": "paper_check", "answer": "完成",
                    "routed_by": "jiuwen_react_agent", "tool_result": {**self.file, "format_check": FORMAT, "term_check": tool.json}}

        with patch("agent.dynamic_service.call_dynamic_core", side_effect=simulate_core), \
                patch("blueprints.agent.run_term_check", return_value={"success": True, "data": {}}) as term, \
                patch("blueprints.agent.run_format_check", side_effect=AssertionError("must not repeat")):
            done = self.client.post("/api/agent/chat", json={"message": "继续原任务", "conversation_id": self.key,
                                                            "paper_task_id": pending_id}).json
            term.assert_called_once()
        self.assertEqual(done["status"], "completed")
        self.assertEqual(done["result_binding"]["runs"], {"format_check": self.task_id, "term_check": done["task_id"]})
        self.assertEqual(done["paper_tasks"], [])

    def test_started_but_interrupted_tool_is_uncertain_and_locked(self):
        self.begin(["format_check"])

        def interrupt():
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self.journal.execute_tool_once(self.task_id, 1, "format_check", self.file_id, interrupt, plan=self.plan)
        self.assertEqual(self.status()["status"], "in_progress")
        self.age()
        response = self.status()
        self.assertEqual(response["status"], "uncertain")
        self.assertEqual(response["paper_tasks"][0]["status"], "uncertain")
        self.assertEqual(response["tool_statuses"], [{"action": "format_check", "status": "uncertain"}])
        self.assertIsNone(self.store.get(1, "student", self.key)["busy"])
        retry, _ = self.journal.claim_request(1, "another-request", "another")
        self.assertEqual(self.journal.execute_tool_once(retry, 1, "term_check", self.file_id,
                         lambda: self.fail("must not execute"))["status"], "in_progress")

    def test_process_exits_between_checks_and_only_unstarted_check_can_resume(self):
        self.begin(["format_check", "term_check"])
        self.commit_format_in_exiting_worker()
        self.assertEqual(self.status()["status"], "in_progress")
        self.age()
        response = self.status()
        self.assertEqual(response["status"], "partial")
        self.assertEqual(response["tool_result"]["format_check"], FORMAT)
        self.assertNotIn("term_check", response["tool_result"])
        self.assertEqual(response["recovery"]["failed_checks"], [])
        self.assertEqual(response["recovery"]["not_started_checks"], ["term_check"])
        self.assertIn({"action": "term_check", "status": "not_started"}, response["tool_statuses"])
        self.assertFalse(self.journal.execute_tool_once(self.task_id, 1, "term_check", self.file_id,
                        lambda: self.fail("late call must not start"), plan=self.plan)["success"])
        self.assert_resume_only_term()

    def test_started_second_check_with_no_result_does_not_allow_resume(self):
        self.begin(["format_check", "term_check"])
        self.journal.execute_tool_once(self.task_id, 1, "format_check", self.file_id, lambda: FORMAT, plan=self.plan)
        started, release = Event(), Event()

        def wait_for_result():
            started.set()
            if not release.wait(5):
                raise RuntimeError("test timed out")
            return {"success": True, "data": {}}

        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.journal.execute_tool_once, self.task_id, 1, "term_check", self.file_id,
                                 wait_for_result, self.plan)
            try:
                self.assertTrue(started.wait(5))
                self.age()
                response = self.status()
                self.assertEqual(response["status"], "uncertain")
                self.assertNotIn("recovery", response)
                retry, _ = self.journal.claim_request(1, "another-request", "another")
                self.assertEqual(self.journal.execute_tool_once(retry, 1, "term_check", self.file_id,
                                 lambda: self.fail("must not rerun started check"))["status"], "in_progress")
            finally:
                release.set()
            self.assertTrue(future.result(timeout=5)["success"])
        self.assertEqual(self.status()["status"], "completed")

    def test_finished_request_with_missing_check_can_be_recovered_without_waiting(self):
        self.begin(["format_check", "term_check"])
        self.journal.execute_tool_once(self.task_id, 1, "term_check", self.file_id, lambda: TERM_FAILURE, plan=self.plan)
        self.journal.finish_request(self.task_id, 1, {"status": "uncertain", "intent": "unknown", "answer": "core disconnected"})
        response = self.status()
        self.assertEqual(response["status"], "partial")
        self.assertEqual(response["recovery"]["failed_checks"], ["term_check"])
        self.assertEqual(response["recovery"]["not_started_checks"], ["format_check"])
        self.assertIsNone(self.journal.running_tool_for_file(1, self.file_id))
        self.assertNotIn("format_check", response["tool_result"])

    def test_exception_without_a_detector_outcome_is_not_retryable_failure(self):
        self.begin(["format_check"])

        def crash():
            raise RuntimeError("unknown if artifact was written")

        with self.assertLogs("agent.task_store", level="ERROR"):
            result = self.journal.execute_tool_once(self.task_id, 1, "format_check", self.file_id, crash, plan=self.plan)
        self.assertEqual(result["status"], "uncertain")
        self.assertEqual(self.journal.get_task(self.task_id, 1)["tools"][0]["status"], "uncertain")
        self.age()
        self.assertEqual(self.status()["status"], "uncertain")

    def test_late_result_updates_only_its_message_not_a_newer_request(self):
        self.begin(["format_check"])
        started, release = Event(), Event()

        def wait_for_reply_loss():
            started.set()
            if not release.wait(5):
                raise RuntimeError("test timed out")
            return FORMAT

        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.journal.execute_tool_once, self.task_id, 1, "format_check", self.file_id,
                                 wait_for_reply_loss, self.plan)
            try:
                self.assertTrue(started.wait(5))
                lost = {"status": "uncertain", "intent": "unknown", "answer": "reply lost"}
                self.journal.finish_request(self.task_id, 1, lost)
                with self.app.test_request_context():
                    self.store.finish(1, "student", self.key, self.request_id, lost)
                self.store.edit_idle_state(1, "student", self.key, lambda state: state.update(agent_latest_task_id="newer"))
                self.store.begin(1, "student", self.key, "newer-request", "another user request", [])
            finally:
                release.set()
            self.assertTrue(future.result(timeout=5)["success"])
        self.assertEqual(self.status()["status"], "completed")
        current = self.store.get(1, "student", self.key)
        self.assertEqual(current["busy"], "newer-request")
        self.assertEqual(json.loads(current["state"])["agent_latest_task_id"], "newer")
        previous = [row for row in self.store.messages(1, "student", self.key) if row["speaker"] == "agent"]
        self.assertEqual(previous[0]["body"]["status"], "completed")

    def test_stale_request_without_any_tool_record_is_not_claimed_complete(self):
        self.begin(["format_check"])
        self.age()
        response = self.status()
        self.assertEqual(response["status"], "uncertain")
        self.assertNotIn("recovery", response)
        self.assertIsNone(self.store.get(1, "student", self.key)["busy"])

    def test_unavailable_model_reply_does_not_hide_committed_result(self):
        self.begin(["format_check"])
        self.journal.execute_tool_once(self.task_id, 1, "format_check", self.file_id, lambda: FORMAT, plan=self.plan)
        self.journal.finish_request(self.task_id, 1, {"status": "unavailable", "intent": "unknown", "answer": "model timeout"})
        self.assertEqual(self.status()["status"], "completed")

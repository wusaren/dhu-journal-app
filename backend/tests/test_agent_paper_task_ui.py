"""HTTP regressions for explicit pending-task controls, without a model."""

from pathlib import Path
import unittest
from unittest.mock import patch

from agent.conversations import ConversationStore
from agent.file_selection import file_reference
from agent.paper_tasks import FOCUS, TASKS
from agent.task_store import AgentTaskStore
from models import FormatCheckFile, db
from tests.test_agent_files import AgentFilesFixture


class PaperTaskControlsTests(AgentFilesFixture, unittest.TestCase):
    a = "a1234567"
    b = "b1234567"

    def setUp(self):
        super().setUp()
        self.store = ConversationStore()
        self.key = self.store.create(1, "student")
        self.url = f"/api/agent/conversations/{self.key}"
        self.file_id = self.upload("B.docx")["data"]["file_id"]
        file_b = file_reference(db.session.get(FormatCheckFile, self.file_id))

        def seed(state):
            state.update({TASKS: {
                self.a: self.task("A 论文", "format_check", None),
                self.b: self.task("B 论文", "term_check", file_b),
            }, FOCUS: self.b, "agent_active_file": file_b})

        self.store.edit_idle_state(1, "student", self.key, seed)

    @staticmethod
    def task(title, action, file):
        return {"label": title, "file": file, "status": "partial" if file else "awaiting_input", "pending": {
            "task_kind": "paper_check", "goal": title, "format_profile": "master_thesis",
            "requested_checks": [action], "missing_slots": [] if file else ["file"]}}

    def select(self, task_id):
        return self.client.post(self.url + "/paper-task-selection", json={"task_id": task_id})

    def test_select_is_read_only_for_detection_and_clears_other_paper(self):
        with patch("agent.dynamic_service.call_dynamic_core", side_effect=AssertionError("must not run")) as core, \
                patch("agent.dynamic_service.call_paper_task_route", side_effect=AssertionError("must not route")) as route:
            response = self.select(self.a)
            self.assertEqual(response.json["data"]["selected_paper_task_id"], self.a)
            current = self.client.get("/api/agent/current-file", headers={"X-Agent-Conversation": self.key})
            self.assertIsNone(current.json["data"]["current_file"])
            core.assert_not_called()
            route.assert_not_called()
        self.client = self.app.test_client()
        self.client.get("/test-login/1")
        restored = self.client.get("/api/agent/conversations", query_string={"active_id": self.key})
        self.assertEqual(restored.json["data"]["selected_paper_task_id"], self.a)
        self.assertEqual(len(restored.json["data"]["paper_tasks"]), 2)

    def test_explicit_send_uses_selected_task_without_routing_or_reusing_b(self):
        self.select(self.a)
        with patch("agent.dynamic_service.call_dynamic_core", return_value=self.clarify()) as core, \
                patch("agent.dynamic_service.call_paper_task_route", side_effect=AssertionError("must not route")) as route:
            response = self.client.post("/api/agent/chat", json={"message": "继续这项", "conversation_id": self.key,
                                                                "paper_task_id": self.a, "file_selection": {"file_id": None}})
            self.assertEqual(response.status_code, 200)
            payload = core.call_args.args[0]
            self.assertEqual(payload["available_files"], [])
            self.assertEqual(payload["context"]["pending_task"]["requested_checks"], ["format_check"])
            route.assert_not_called()

    def test_stale_selection_and_conflicting_bound_file_do_not_execute(self):
        self.select(self.b)
        other_id = self.upload("other.docx")["data"]["file_id"]
        with patch("agent.dynamic_service.call_dynamic_core", side_effect=AssertionError("must not run")) as core:
            for task_id in (self.a, self.b):
                result = self.client.post("/api/agent/chat", json={"message": "继续", "conversation_id": self.key,
                    "paper_task_id": task_id, "file_selection": {"file_id": other_id}})
                self.assertEqual(result.json["routed_by"], "paper_task_selection")
                self.assertEqual(result.json["selected_paper_task_id"], self.b)
            core.assert_not_called()

    def test_cancel_removes_only_task_and_leaves_file_and_completed_result(self):
        self.select(self.b)
        journal = AgentTaskStore()
        run, _ = journal.claim_request(1, "ui-detection-test", "fingerprint")
        journal.execute_tool_once(run, 1, "term_check", self.file_id, lambda: {"success": True})
        path = Path(db.session.get(FormatCheckFile, self.file_id).temp_file_path)
        response = self.client.delete(self.url + f"/paper-tasks/{self.b}")
        self.assertEqual([row["task_id"] for row in response.json["data"]["paper_tasks"]], [self.a])
        self.assertIsNone(response.json["data"]["selected_paper_task_id"])
        self.assertTrue(path.is_file())
        self.assertEqual(journal.latest_check_result(1, self.file_id, "term_check")["task_id"], run)
        restored = self.client.get("/api/agent/conversations", query_string={"active_id": self.key})
        self.assertEqual([row["task_id"] for row in restored.json["data"]["paper_tasks"]], [self.a])

    def test_foreign_account_and_busy_conversation_cannot_mutate_tasks(self):
        self.client.get("/test-login/2")
        self.assertEqual(self.client.get(self.url + "/paper-tasks").status_code, 409)
        self.assertEqual(self.select(self.a).status_code, 409)
        self.assertEqual(self.client.delete(self.url + f"/paper-tasks/{self.a}").status_code, 409)
        self.client.get("/test-login/1")
        self.store.begin(1, "student", self.key, "ui-busy-test", "running", [])
        self.assertEqual(self.select(self.a).status_code, 409)
        self.assertEqual(self.client.delete(self.url + f"/paper-tasks/{self.a}").status_code, 409)

    def test_missing_bound_file_can_be_replaced_after_reselecting(self):
        record = db.session.get(FormatCheckFile, self.file_id)
        Path(record.temp_file_path).unlink()
        response = self.select(self.b)
        task = next(row for row in response.json["data"]["paper_tasks"] if row["task_id"] == self.b)
        self.assertIsNone(task["file_id"])
        self.assertEqual(task["missing_slots"], ["file"])

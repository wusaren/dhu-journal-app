"""Verify durable conversation state and the actual tool grants issued per conversation."""

from io import BytesIO
import os
import unittest
from unittest.mock import patch

from agent.conversations import ConversationStore
from agent.dynamic_access import authorize_tool
from models import db
from tests.test_agent_files import AgentFilesFixture


class MemoryBoundaryTests(AgentFilesFixture, unittest.TestCase):
    def setUp(self):
        super().setUp(persistent_database=True)

    def fresh_client(self, owner=1):
        self.client = self.app.test_client()
        self.assertEqual(self.client.get(f"/test-login/{owner}").status_code, 200)

    def create_conversation(self):
        reply = self.client.post("/api/agent/conversations", json={})
        self.assertEqual(reply.status_code, 200)
        return reply.json["data"]["active_id"]

    def turn(self, key, message, *, upload=False, **fields):
        data = {"conversation_id": key, "message": message, **fields}
        if upload:
            return self.client.post("/api/agent/chat", data={
                **data, "files": (BytesIO(b"synthetic paper"), "test-draft.docx")})
        return self.client.post("/api/agent/chat", json=data)

    @staticmethod
    def response(intent, status="completed", **fields):
        return {"success": True, "intent": intent, "answer": "Synthetic reply",
                "status": status, "routed_by": "jiuwen_react_agent", **fields}

    def pending(self, key, *, upload=False):
        pending = {"task_kind": "paper_check", "goal": "Synthetic pending check",
                   "requested_checks": [] if upload else ["term_check"],
                   "missing_slots": ["task_type"] if upload else ["file"]}
        reply = self.response("clarification", "awaiting_input", pending_task=pending, tool_result={})
        with patch("agent.dynamic_service.call_dynamic_core", return_value=reply):
            result = self.turn(key, "Synthetic pending request", upload=upload)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(len(result.json["paper_tasks"]), 1)
        return result.json

    def checked(self, key, file_id, diagnostic):
        data = {"success": True, "data": {"summary": {"total_checks": 1, "failed_checks": 1},
                "report_filename": "test-run-report.txt",
                "results": {"Title": {"checks": {"font": {"ok": False, "messages": [diagnostic]}}}}}}

        def core(payload):
            result = self.app.test_client().post("/api/agent/internal/dynamic-tool", json={
                "action": "format_check", "file_id": file_id, "grant": payload["tool_grant"],
                "format_profile": "master_thesis", "requested_checks": ["format_check"]},
                headers={"X-Agent-Internal-Token": os.getenv("AGENT_INTERNAL_TOKEN", "dev-agent-internal-token")})
            self.assertEqual(result.status_code, 200)
            self.assertTrue(result.json["success"])
            return self.response("format_check", tool_result={
                "file_id": file_id, "format_check": result.json})

        with patch("agent.dynamic_service.call_dynamic_core", side_effect=core), \
                patch("blueprints.agent.run_format_check", return_value=data) as detector:
            result = self.turn(key, "Check selected paper", file_selection={"file_id": file_id})
            detector.assert_called_once()
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json["status"], "completed")
        return result.json

    def test_recreated_app_restores_pending_and_reads_exact_original_run(self):
        original = self.create_conversation()
        file_id = self.upload("history.docx")["data"]["file_id"]
        completed = self.checked(original, file_id, "original title diagnostic")
        pending = self.pending(original)["paper_tasks"]
        newer = self.create_conversation()
        self.checked(newer, file_id, "later title diagnostic")

        previous_app = self.app
        db.session.remove()
        db.engine.dispose()
        self.context.pop()
        self.create_test_app()
        self.assertIsNot(self.app, previous_app)
        self.fresh_client()
        restored = self.client.get("/api/agent/conversations", query_string={"active_id": original})
        self.assertEqual(restored.status_code, 200)
        history = restored.json["data"]
        self.assertEqual(history["active_id"], original)
        self.assertEqual(history["paper_tasks"], pending)
        self.assertEqual(len(history["messages"]), 4)
        self.assertEqual(history["messages"][1]["body"]["task_id"], completed["task_id"])

        def read_core(payload):
            self.assertEqual(payload["available_files"], [])
            self.assertEqual(payload["context"]["last_result_summary"]["file_id"], file_id)
            self.assertEqual(payload["result_reference"]["file_id"], file_id)
            result = self.details(file_id, grant=payload["tool_grant"], module="Title")
            self.assertEqual(result.status_code, 200)
            page = result.json["data"]
            self.assertEqual(page["source"]["task_id"], completed["task_id"])
            self.assertEqual(page["items"][0]["message"], "original title diagnostic")
            with self.assertRaises(ValueError):
                authorize_tool(payload["tool_grant"], "format_check", file_id)
            return self.response("result_followup", tool_result={})

        with patch("agent.dynamic_service.call_dynamic_core", side_effect=read_core) as core, \
                patch("agent.dynamic_service.call_paper_task_route", return_value={
                    "action": "other", "task_id": None, "quote": ""}), \
                patch("blueprints.agent.run_format_check", side_effect=AssertionError("must not rerun")):
            result = self.turn(original, "Read original diagnostics")
            self.assertEqual(result.json["status"], "completed")
            self.assertEqual(result.json["intent"], "result_followup")
            self.assertEqual(result.json["paper_tasks"], pending)
            core.assert_called_once()

    def test_new_conversation_does_not_carry_old_task_result_or_tool_grant(self):
        original = self.create_conversation()
        file_id = self.upload("old-paper.docx")["data"]["file_id"]
        self.checked(original, file_id, "private previous diagnostic")
        pending_id = self.pending(original)["paper_tasks"][0]["task_id"]
        new_key = self.create_conversation()
        self.assertEqual(ConversationStore().messages(1, "student", new_key), [])
        reply = self.response("clarification", "awaiting_input", tool_result={})
        with patch("agent.dynamic_service.call_dynamic_core", return_value=reply) as core:
            self.turn(new_key, "Continue the previous paper")
            payload = core.call_args.args[0]
            for action in ("format_check", "term_check", "get_result_details"):
                with self.assertRaises(ValueError):
                    authorize_tool(payload["tool_grant"], action, file_id)
            self.assertIsNone(payload["result_reference"])
            self.assertEqual(payload["available_files"], [])
            for field in ("pending_task", "last_result_summary", "last_file_id", "recent_turns", "recent_files"):
                self.assertFalse(payload["context"].get(field), field)
            core.reset_mock()
            blocked = self.turn(new_key, "Use old task", paper_task_id=pending_id)
            self.assertEqual(blocked.json["routed_by"], "paper_task_selection")
            core.assert_not_called()

    def test_another_account_cannot_open_history_progress_or_exact_artifact(self):
        original = self.create_conversation()
        file_id = self.upload("private-history.docx")["data"]["file_id"]
        run = self.checked(original, file_id, "private diagnostic")
        self.app.config["FORMAT_CHECK_REPORTS_FOLDER"] = str(self.root)
        (self.root / "test-run-report.txt").write_text("private diagnostic", encoding="utf-8")
        artifact = f"tasks/{run['task_id']}/artifacts/{file_id}/report"
        owner_report = self.client.get(f"/api/agent/{artifact}")
        self.assertEqual(owner_report.get_data(as_text=True), "private diagnostic")
        owner_report.close()
        self.fresh_client(owner=2)
        catalog = self.client.get("/api/agent/conversations").json["data"]
        self.assertNotIn(original, {row["id"] for row in catalog["conversations"]})
        self.assertEqual(self.client.get("/api/agent/conversations",
                                        query_string={"active_id": original}).status_code, 409)
        self.assertEqual(self.client.get(f"/api/agent/conversations/{original}/paper-tasks").status_code, 409)
        for path in (f"requests/{run['request_id']}", f"tasks/{run['task_id']}", artifact):
            self.assertEqual(self.client.get(f"/api/agent/{path}").status_code, 404)
        with patch("agent.dynamic_service.call_dynamic_core") as core:
            self.assertEqual(self.turn(original, "Read someone else's chat").status_code, 409)
            core.assert_not_called()

    def test_progress_lookup_without_active_conversation_does_not_restore_old_file(self):
        original = self.create_conversation()
        run = self.pending(original, upload=True)
        self.fresh_client()
        reply = self.client.get(f"/api/agent/requests/{run['request_id']}")
        self.assertEqual(reply.status_code, 200)
        self.assertFalse(reply.json["conversation_context_applied"])
        self.assertNotIn("paper_tasks", reply.json)
        self.assertIsNone(self.client.get("/api/agent/current-file").json["data"]["current_file"])
        with self.client.session_transaction() as state:
            self.assertNotIn("agent_dynamic_pending_task", state)
        restored = self.client.get("/api/agent/conversations", query_string={"active_id": original}).json["data"]
        self.assertEqual(restored["paper_tasks"], run["paper_tasks"])

    def test_progress_by_task_id_honors_explicit_conversation(self):
        original = self.create_conversation()
        run = self.pending(original, upload=True)
        other = ConversationStore().create(1, "student")
        reply = self.client.get(f"/api/agent/tasks/{run['task_id']}", headers={"X-Agent-Conversation": other})
        self.assertEqual(reply.status_code, 200)
        self.assertFalse(reply.json["conversation_context_applied"])
        self.assertNotIn("pending_task", reply.json)
        self.assertIsNone(self.client.get("/api/agent/current-file").json["data"]["current_file"])
        self.assertEqual(ConversationStore().get(1, "student", other)["state"], "{}")
        original_status = self.client.get(f"/api/agent/tasks/{run['task_id']}",
                                          headers={"X-Agent-Conversation": original})
        self.assertTrue(original_status.json["conversation_context_applied"])
        self.assertEqual(original_status.json["paper_tasks"], run["paper_tasks"])

"""Real Flask/SQLite file integration; no real model, detector or business DB."""

import ast
from datetime import datetime
from io import BytesIO
import logging
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flask import Flask, g, jsonify, request
from flask_security import Security, auth_required
from flask_security.utils import login_user

from agent.task_store import AgentTaskStore
from agent.dynamic_access import authorize_tool, issue_tool_grant
from blueprints.agent import agent_bp
from models import FormatCheckFile, Role, User, db, user_datastore
from services.word_file_service import save_word_file


class AgentFilesFixture:
    def setUp(self, *, persistent_database=False):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / "temp")
        self.root = Path(self.temp.name)
        self.env = patch.dict(os.environ, {"AGENT_TASK_DB": str(self.root / "tasks.sqlite3"), "AGENT_MODE": "react"})
        self.env.start()
        self.database_uri = f"sqlite:///{self.root / 'business.sqlite3'}" if persistent_database else "sqlite://"
        AgentFilesFixture.create_test_app(self)
        db.create_all()
        student = Role(name="student")
        for user_id in (1, 2):
            db.session.add(User(id=user_id, username="student" + str(user_id), password="not-a-real-password",
                                fs_uniquifier="test-user-" + str(user_id), active=True, roles=[student]))
        db.session.commit()
        self.client = self.app.test_client()
        self.client.get("/test-login/1")

    def create_test_app(self):
        self.app = Flask(__name__)
        self.app.config.update(TESTING=True, SECRET_KEY="test-only", SECURITY_PASSWORD_SALT="test-only",
                               SQLALCHEMY_DATABASE_URI=self.database_uri, WTF_CSRF_ENABLED=False,
                               FORMAT_CHECK_TEMP_FOLDER=str(self.root / "uploads"))
        db.init_app(self.app)
        Security(self.app, user_datastore)
        self.app.register_blueprint(agent_bp)
        from blueprints.english_format import english_format_bp
        self.app.register_blueprint(english_format_bp)

        @self.app.before_request
        def reset_request_identity():
            # This fixture holds an app context for direct database assertions.
            # Real requests have a fresh g; force Flask-Login to reload per request.
            g.pop("_login_user", None)
        # Load the small actual legacy routes without starting app.py's
        # Redis, detector dependencies, default users or real database.
        source = Path(__file__).resolve().parents[1] / "app.py"
        definitions = [node for node in ast.parse(source.read_text(encoding="utf-8")).body
                       if isinstance(node, ast.FunctionDef)
                       and node.name in {"get_format_check_files", "save_temp_file", "get_comprehensive_report"}]
        namespace = {"app": self.app, "auth_required": auth_required, "request": request,
                     "jsonify": jsonify, "FormatCheckFile": FormatCheckFile, "db": db,
                     "datetime": datetime, "os": os, "json": json,
                     "save_word_file": save_word_file, "logger": logging.getLogger(__name__)}
        exec(compile(ast.Module(body=definitions, type_ignores=[]), str(source), "exec"), namespace)

        @self.app.route("/test-login/<int:user_id>")
        def test_login(user_id):
            login_user(db.session.get(User, user_id))
            return "ok"

        self.context = self.app.app_context()
        self.context.push()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        db.engine.dispose()
        self.context.pop()
        self.env.stop()
        self.temp.cleanup()

    def upload(self, name="毕业论文.docx", content=b"test fixture", **fields):
        return self.client.post("/api/paper-format/save-temp", data={
            "file": (BytesIO(content), name), **fields}).get_json()

    def choose(self, file_id):
        return self.client.put("/api/agent/current-file", json={"file_id": file_id})

    def details(self, file_id, section="format_issues", grant=None, **query):
        return self.client.post("/api/agent/internal/result-details", json={
            "file_id": file_id, "section": section, "grant": grant or issue_tool_grant(1, "student", [], read_file_ids=[file_id]),
            **query}, headers={"X-Agent-Internal-Token": os.getenv("AGENT_INTERNAL_TOKEN", "dev-agent-internal-token")})

    @staticmethod
    def clarify():
        return {"success": True, "intent": "clarification", "answer": "请选择检查范围", "status": "awaiting_input",
                "tool_result": {}, "routed_by": "jiuwen_react_agent", "pending_task": {
                    "goal": "检查论文", "missing_slots": ["task_type"], "requested_checks": []}}


class AgentFilesTests(AgentFilesFixture, unittest.TestCase):
    def test_page_upload_then_select_then_chat_uses_one_record(self):
        saved = self.upload(title="原页面论文", submit_date="2026-10-21")
        file_id = saved["data"]["file_id"]
        with patch("agent.dynamic_service.call_dynamic_core", return_value=self.clarify()) as core:
            selected = self.choose(file_id)
            self.assertEqual(selected.status_code, 200)
            core.assert_not_called()
            response = self.client.post("/api/agent/chat", json={"message": "只检查格式",
                "file_selection": {"file_id": file_id}, "request_id": "file-request-1"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(core.call_args.args[0]["available_files"][0]["file_id"], file_id)
        self.assertEqual(FormatCheckFile.query.count(), 1)
        self.assertEqual(self.client.get("/api/paper-format/files").json["data"][0]["id"], file_id)

    def test_term_memory_keeps_complete_severity_totals_despite_truncated_examples(self):
        from agent.service import PaperAgentService
        pairs = [{"severity": "high"}] + [{"severity": "medium"}] * 5 + [{"severity": "low"}] * 9
        summary = PaperAgentService()._build_result_summary("term_check", {
            "file_id": 1, "term_check": {"success": True, "data": {"total_terms": 15, "similar_pairs": pairs}}})
        self.assertEqual(summary["term"]["severity_counts"], {"high": 1, "medium": 5, "low": 9})
        self.assertEqual(len(summary["term"]["similar_pairs"]), 8)
        self.assertTrue(summary["term"]["similar_pairs_truncated"])

    def test_reading_journal_details_is_paged_and_does_not_execute_again(self):
        file_id = self.upload()["data"]["file_id"]
        store = AgentTaskStore()
        task_id, _ = store.claim_request(1, "detail-fixture", "fingerprint")
        result = {"success": True, "data": {"summary": {"total_checks": 25}, "results": {
            "Title": {"checks": {"spacing": {"ok": False, "messages": [f"Issue {i}" for i in range(12)]}}}}}}
        store.execute_tool_once(task_id, 1, "format_check", file_id, lambda: result)
        store.finish_request(task_id, 1, {"status": "completed"})
        with patch("blueprints.agent.run_format_check", side_effect=AssertionError("must not detect")):
            for offset, count in ((0, 5), (5, 5), (10, 2)):
                response = self.details(file_id, offset=offset)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(len(response.json["data"]["items"]), count)
                self.assertEqual(response.json["data"]["source"]["task_id"], task_id)
        self.assertEqual(len(store.get_task(task_id, 1)["tools"]), 1)

    def test_journal_details_do_not_read_another_users_task(self):
        file_id = self.upload()["data"]["file_id"]
        store = AgentTaskStore()
        task_id, _ = store.claim_request(2, "other-user-result", "fingerprint")
        store.execute_tool_once(task_id, 2, "term_check", file_id, lambda: {
            "success": True, "data": {"similar_pairs": [{"term1": "private-other-user"}]}})
        response = self.details(file_id, "term_pairs")
        self.assertFalse(response.json["success"])
        self.assertNotIn("private-other-user", response.get_data(as_text=True))

    def test_readonly_grants_and_query_validation_reject_other_files_and_paths(self):
        file_id = self.upload()["data"]["file_id"]
        wrong = issue_tool_grant(1, "student", [], read_file_ids=[file_id + 1])
        self.assertEqual(self.details(file_id, grant=wrong).status_code, 403)
        for query in ({"limit": True}, {"offset": -1}, {"section": []}, {"path": "C:/private.json"}):
            with self.subTest(query=query):
                self.assertEqual(self.details(file_id, **query).status_code, 400)
        response = self.client.post("/api/agent/internal/result-details", json={"file_id": file_id})
        self.assertEqual(response.status_code, 403)

    def test_read_tool_cannot_be_dispatched_as_a_detector_by_the_write_endpoint(self):
        file_id = self.upload()["data"]["file_id"]
        store = AgentTaskStore()
        task_id, _ = store.claim_request(1, "read-only-dispatch", "fingerprint")
        grant = issue_tool_grant(1, "student", [], task_id=task_id, read_file_ids=[file_id])
        with patch("blueprints.agent.run_term_check", side_effect=AssertionError("must not detect")):
            for action in ("get_result_details", ["term_check"], None):
                response = self.client.post("/api/agent/internal/dynamic-tool", json={
                    "action": action, "file_id": file_id, "grant": grant}, headers={
                    "X-Agent-Internal-Token": os.getenv("AGENT_INTERNAL_TOKEN", "dev-agent-internal-token")})
                self.assertEqual(response.status_code, 400)
        self.assertEqual(store.get_task(task_id, 1)["tools"], [])

    def test_legacy_structured_artifacts_are_read_without_exposing_absolute_paths(self):
        file_id = self.upload()["data"]["file_id"]
        record = db.session.get(FormatCheckFile, file_id)
        path = self.root / "legacy.json"
        path.write_text(json.dumps({"Title": {"checks": {"format": {"ok": False, "messages": ["actual issue"]}}}}), encoding="utf-8")
        record.content_details_path = str(path)
        db.session.commit()
        response = self.details(file_id)
        self.assertEqual(response.json["data"]["items"][0]["message"], "actual issue")
        self.assertEqual(response.json["data"]["source"]["kind"], "stored_detector_json")
        self.assertNotIn(str(self.root), response.get_data(as_text=True))
        path.write_text("broken JSON", encoding="utf-8")
        self.assertFalse(self.details(file_id).json["success"])

    def test_format_tool_persists_structured_results_without_schema_changes(self):
        from agent.tools import _update_format_record
        file_id = self.upload()["data"]["file_id"]
        record = db.session.get(FormatCheckFile, file_id)
        self.app.config["FORMAT_CHECK_REPORTS_FOLDER"] = str(self.root / "reports")
        result = {"success": True, "data": {"summary": {"total_checks": 1, "passed_checks": 0, "failed_checks": 1},
                  "results": {"Abstract": {"checks": {"format": {"ok": False, "messages": ["spacing"]}}}}}}
        _update_format_record(record, result)
        self.assertTrue(Path(record.content_details_path).is_file())
        self.assertTrue(result["data"]["details_saved"])
        self.assertEqual(self.details(file_id).json["data"]["items"][0]["module"], "Abstract")

    def test_last_result_reference_grants_read_only_and_switching_selects_new_result(self):
        first = self.upload()["data"]["file_id"]
        with self.client.session_transaction() as state:
            state["agent_last_result_summary"] = {"file_id": first, "title": "paper", "format": {"summary": {}}}
        with patch("agent.dynamic_service.call_dynamic_core", return_value=self.clarify()) as core:
            self.client.post("/api/agent/chat", json={"message": "查看刚才具体错误"})
            sent = core.call_args.args[0]
            self.assertEqual(sent["available_files"], [])
            self.assertEqual(sent["result_reference"]["file_id"], first)
            authorize_tool(sent["tool_grant"], "get_result_details", first)
            with self.assertRaises(ValueError):
                authorize_tool(sent["tool_grant"], "format_check", first)
            second = self.upload()["data"]["file_id"]
            self.choose(second)
            self.client.post("/api/agent/chat", json={"message": "看这篇的结果"})
            sent = core.call_args.args[0]
            self.assertEqual(sent["result_reference"]["file_id"], second)
            with self.assertRaises(ValueError):
                authorize_tool(sent["tool_grant"], "get_result_details", first)

    def test_detail_cursor_is_real_read_metadata_and_never_carried_to_another_paper(self):
        first = self.upload()["data"]["file_id"]
        self.choose(first)
        page = {"file_id": first, "section": "format_issues", "module": "English_Abstract", "offset": 0,
                "limit": 5, "next_offset": 5, "total_items": 14, "returned_count": 5}
        response = {"success": True, "status": "completed", "intent": "result_followup", "answer": "本页5条，共14条",
                    "routed_by": "jiuwen_react_agent", "tool_result": {"detail_pages": [page]}}
        with patch("agent.dynamic_service.call_dynamic_core", return_value=response) as core:
            self.client.post("/api/agent/chat", json={"message": "查看摘要明细"})
            self.client.post("/api/agent/chat", json={"message": "继续看下一页"})
            self.assertEqual(core.call_args.args[0]["context"]["last_detail_page"], page)
            second = self.upload()["data"]["file_id"]
            self.choose(second)
            self.client.post("/api/agent/chat", json={"message": "查看这篇"})
            self.assertIsNone(core.call_args.args[0]["context"]["last_detail_page"])
            core.return_value = {"success": True, "status": "completed", "intent": "format_check", "answer": "完成",
                "routed_by": "jiuwen_react_agent", "tool_result": {"file_id": second, "format_check": {"success": True, "data": {}}}}
            self.client.post("/api/agent/chat", json={"message": "重新检查格式"})
        with self.client.session_transaction() as state:
            self.assertNotIn("agent_last_detail_page", state)

    @staticmethod
    def format_observation(label):
        return {"success": True, "data": {"summary": {"total_checks": 1, "failed_checks": 1},
                "template_snapshot": {"sha256": label + "-template"},
                "results": {"Title": {"checks": {"font": {"ok": False,
                    "messages": [label + " first", label + " second"]}}}}}}

    def test_two_conversations_keep_their_own_runs_after_session_restore(self):
        from agent.conversations import ConversationStore

        file_id = self.upload()["data"]["file_id"]
        store = ConversationStore()
        older, newer = [store.create(1, "student") for _ in range(2)]

        def run_check(payload):
            result = store.execute_tool_once(payload["task_id"], 1, "format_check", file_id,
                                             lambda: self.format_observation(payload["message"]))
            return {"success": True, "status": "completed", "intent": "format_check", "answer": "done",
                    "routed_by": "jiuwen_react_agent", "tool_result": {"file_id": file_id, "format_check": result}}

        def chat(conversation, message, **values):
            response = self.client.post("/api/agent/chat", json={"conversation_id": conversation, "message": message, **values})
            self.assertEqual(response.status_code, 200)
            return response.json

        with patch("agent.dynamic_service.call_dynamic_core", side_effect=run_check):
            first = chat(older, "old", file_selection={"file_id": file_id})
            second = chat(newer, "new", file_selection={"file_id": file_id})
        self.assertEqual(first["result_binding"], {"file_id": file_id, "runs": {"format_check": first["task_id"]}})
        self.assertEqual(self.details(file_id).json["data"]["source"]["task_id"], second["task_id"])

        def read_page(payload):
            cursor = payload["context"]["last_detail_page"]
            offset = cursor["next_offset"] if cursor else 0
            data = self.details(file_id, grant=payload["tool_grant"], offset=offset, limit=1).json["data"]
            page = {**data["page_summary"], **{key: data[key] for key in
                    ("offset", "limit", "next_offset", "section", "module", "source")}, "file_id": file_id}
            return {"success": True, "status": "completed", "intent": "result_followup",
                    "answer": data["items"][0]["message"], "routed_by": "jiuwen_react_agent",
                    "tool_result": {"detail_pages": [page]}}

        with patch("agent.dynamic_service.call_dynamic_core", side_effect=read_page):
            with self.client.session_transaction() as state:
                for key in list(state):
                    if key.startswith("agent_"):
                        state.pop(key)
            old_page = chat(older, "show issues")
            self.assertEqual(old_page["answer"], "old first")
            self.assertEqual(old_page["tool_result"]["detail_pages"][0]["source"]["template_sha256"], "old-template")
            self.assertEqual(chat(newer, "show issues")["answer"], "new first")
            next_page = chat(older, "next page")
            self.assertEqual(next_page["answer"], "old second")
            self.assertEqual(store.get_task(next_page["task_id"], 1)["tools"], [])

    def test_cursor_on_selected_paper_pins_the_first_saved_run(self):
        file_id = self.upload()["data"]["file_id"]
        self.choose(file_id)
        store = AgentTaskStore()
        first, _ = store.claim_request(1, "first-check", "first")
        store.execute_tool_once(first, 1, "format_check", file_id, lambda: self.format_observation("old"))
        data = self.details(file_id, limit=1).json["data"]
        page = {"file_id": file_id, **{key: data[key] for key in
                ("offset", "limit", "next_offset", "section", "source")}}
        response = {"success": True, "status": "completed", "intent": "result_followup", "answer": "old first",
                    "routed_by": "jiuwen_react_agent", "tool_result": {"detail_pages": [page]}}
        with patch("agent.dynamic_service.call_dynamic_core", return_value=response) as core:
            self.client.post("/api/agent/chat", json={"message": "first page"})
            second, _ = store.claim_request(1, "second-check", "second")
            store.execute_tool_once(second, 1, "format_check", file_id, lambda: self.format_observation("new"))
            self.client.post("/api/agent/chat", json={"message": "next page"})
            payload = core.call_args.args[0]
            self.assertEqual(payload["context"]["last_detail_page"], page)
            continued = self.details(file_id, grant=payload["tool_grant"], offset=1, limit=1).json["data"]
            self.assertEqual(continued["items"][0]["message"], "old second")

    def test_unavailable_pinned_run_never_falls_back_to_latest(self):
        file_id = self.upload()["data"]["file_id"]
        other_file = self.upload(name="other.docx")["data"]["file_id"]
        store = AgentTaskStore()
        latest, _ = store.claim_request(1, "latest-check", "latest")
        foreign, _ = store.claim_request(2, "foreign-check", "foreign")
        wrong_file, _ = store.claim_request(1, "wrong-file-check", "wrong-file")
        wrong_action, _ = store.claim_request(1, "wrong-action-check", "wrong-action")
        store.execute_tool_once(latest, 1, "format_check", file_id, lambda: self.format_observation("latest"))
        store.execute_tool_once(foreign, 2, "format_check", file_id, lambda: self.format_observation("foreign"))
        store.execute_tool_once(wrong_file, 1, "format_check", other_file, lambda: self.format_observation("other file"))
        store.execute_tool_once(wrong_action, 1, "term_check", file_id, lambda: {"success": True})
        self.assertTrue(self.details(file_id).json["success"])
        for task_id in (foreign, wrong_file, wrong_action, "missing-task"):
            with self.subTest(task_id=task_id):
                grant = issue_tool_grant(1, "student", [], read_file_ids=[file_id],
                                         read_result_runs={str(file_id): {"format_check": task_id}})
                self.assertFalse(self.details(file_id, grant=grant).json["success"])
                self.assertEqual(self.details(file_id, grant=grant, task_id=latest).status_code, 400)

    def test_known_goal_survives_chat_and_first_file_selection(self):
        saved_pending = {"task_kind": "paper_check", "goal": "只检查格式",
                         "missing_slots": ["file"], "requested_checks": ["format_check"]}
        calls = []

        def core(data):
            calls.append(data)
            if len(calls) == 1:
                return {**self.clarify(), "answer": "请上传 Word 原稿", "pending_task": saved_pending,
                        "clarification": saved_pending}
            self.assertEqual(data["context"]["pending_task"]["requested_checks"], ["format_check"])
            if len(calls) == 2:
                return {"success": True, "intent": "general_chat", "answer": "ReAct 结合推理与行动。",
                        "status": "completed", "pending_task": saved_pending, "clarification": None,
                        "tool_result": {}, "routed_by": "jiuwen_react_agent"}
            file_id = data["available_files"][0]["file_id"]
            return {"success": True, "intent": "format_check", "answer": "格式检查完成",
                    "status": "completed", "pending_task": None, "clarification": None,
                    "tool_result": {"file_id": file_id, "format_check": {"success": True, "data": {}}},
                    "routed_by": "jiuwen_react_agent"}

        with patch("agent.dynamic_service.call_dynamic_core", side_effect=core):
            self.client.post("/api/agent/chat", json={"message": "只检查格式"})
            chat = self.client.post("/api/agent/chat", json={"message": "ReAct 是什么？"}).json
            self.assertNotIn("clarification_options", chat["tool_result"])
            file_id = self.upload()["data"]["file_id"]
            self.choose(file_id)
            result = self.client.post("/api/agent/chat", json={"message": "材料在这里", "file_selection": {"file_id": file_id}}).json
        self.assertEqual(result["intent"], "format_check")
        self.assertNotIn("term_check", result["tool_result"])
        with self.client.session_transaction() as state:
            self.assertNotIn("agent_dynamic_pending_task", state)
        self.assertEqual(FormatCheckFile.query.count(), 1)

    def test_result_clarification_does_not_show_old_check_options_or_replace_goal(self):
        main = {"task_kind": "paper_check", "goal": "检查论文", "missing_slots": ["file", "task_type"],
                "requested_checks": []}
        with self.client.session_transaction() as state:
            state["agent_dynamic_pending_task"] = main
        response = {"success": True, "intent": "clarification", "answer": "请说明要解释的结果。",
                    "status": "awaiting_input", "pending_task": main,
                    "clarification": {"missing_slots": ["check_result"], "requested_checks": []},
                    "tool_result": {}, "routed_by": "jiuwen_react_agent"}
        with patch("agent.dynamic_service.call_dynamic_core", return_value=response):
            result = self.client.post("/api/agent/chat", json={"message": "解释一下刚才的结果"}).json
        self.assertNotIn("clarification_options", result["tool_result"])
        with self.client.session_transaction() as state:
            self.assertEqual(state["agent_dynamic_pending_task"], main)

    def test_recognized_scope_survives_model_failure_and_request_replay(self):
        main = {"task_kind": "paper_check", "goal": "只查术语", "missing_slots": ["file"],
                "requested_checks": ["term_check"]}
        response = {"success": False, "intent": "general_chat", "answer": "模型回复暂时失败",
                    "status": "unavailable", "pending_task": main, "clarification": None,
                    "error_code": "agent_execution_failed", "tool_result": {}, "routed_by": "jiuwen_react_agent"}
        with patch("agent.dynamic_service.call_dynamic_core", return_value=response) as core:
            for _ in range(2):
                self.client.post("/api/agent/chat", json={"message": "只查术语", "request_id": "scope-failure-replay"})
        core.assert_called_once()
        with self.client.session_transaction() as state:
            self.assertEqual(state["agent_dynamic_pending_task"]["requested_checks"], ["term_check"])

    def test_chat_upload_appears_in_page_list_and_replay_does_not_duplicate(self):
        with patch("agent.dynamic_service.call_dynamic_core", return_value=self.clarify()) as core:
            for _ in range(2):
                response = self.client.post("/api/agent/chat", data={"message": "论文已上传",
                    "request_id": "upload-request-1", "file_selection": '{"file_id":null}',
                    "files": (BytesIO(b"same content"), "聊天上传.docx")})
                self.assertTrue(response.json["file_received"])
        self.assertEqual(core.call_count, 1)
        self.assertEqual(FormatCheckFile.query.count(), 1)
        row = self.client.get("/api/paper-format/files").json["data"][0]
        self.assertEqual(row["title"], "聊天上传")
        self.assertEqual(self.client.get("/api/agent/current-file").json["data"]["current_file"]["file_id"], row["id"])

    def test_same_names_keep_distinct_records_and_paths(self):
        first, second = self.upload(), self.upload(content=b"revised")
        self.assertNotEqual(first["data"]["file_id"], second["data"]["file_id"])
        self.assertNotEqual(first["data"]["temp_file_path"], second["data"]["temp_file_path"])
        self.assertEqual(Path(first["data"]["temp_file_path"]).read_bytes(), b"test fixture")

    def test_invalid_uploads_and_date_do_not_leave_records_or_files(self):
        for name, content, fields in [("test.pdf", b"pdf", {}), ("test.docx", b"", {}),
                                      ("test.docx", b"data", {"submit_date": "bad-date"})]:
            response = self.upload(name, content, **fields)
            self.assertFalse(response["success"])
        self.assertEqual(FormatCheckFile.query.count(), 0)
        self.assertFalse(list((self.root / "uploads").glob("*")))

    def test_oversized_upload_is_rolled_back(self):
        self.app.config["FORMAT_CHECK_MAX_FILE_BYTES"] = 3
        self.assertFalse(self.upload(content=b"too large")["success"])
        self.assertEqual(FormatCheckFile.query.count(), 0)
        self.assertEqual(list((self.root / "uploads").glob("*")), [])

    def test_failed_commit_removes_new_file_only(self):
        existing = self.upload()["data"]["temp_file_path"]
        with patch.object(db.session, "commit", side_effect=RuntimeError("test failure")):
            with self.assertRaises(RuntimeError):
                from werkzeug.datastructures import FileStorage
                save_word_file(FileStorage(stream=BytesIO(b"new"), filename="new.docx"))
        self.assertEqual(list((self.root / "uploads").iterdir()), [Path(existing)])
        self.assertEqual(FormatCheckFile.query.count(), 1)

    def test_selection_validation_and_missing_file_do_not_call_model(self):
        for invalid in ({}, {"file_id": True}, {"file_id": "1"}, {"file_id": -1}, {"file_id": 1, "path": "x"}):
            self.assertEqual(self.client.put("/api/agent/current-file", json=invalid).status_code, 400)
        self.assertEqual(self.choose(999).status_code, 404)
        file_id = self.upload()["data"]["file_id"]
        record = db.session.get(FormatCheckFile, file_id)
        Path(record.temp_file_path).unlink()
        self.assertEqual(self.choose(file_id).status_code, 404)
        with patch("agent.dynamic_service.call_dynamic_core") as core:
            response = self.client.post("/api/agent/chat", json={"message": "检查格式", "file_selection": {"file_id": file_id}})
            core.assert_not_called()
        self.assertEqual(response.json["status"], "awaiting_input")

    def test_clear_selection_cannot_be_restored_by_old_task(self):
        file_id = self.upload()["data"]["file_id"]
        with patch("agent.dynamic_service.call_dynamic_core", return_value=self.clarify()):
            old = self.client.post("/api/agent/chat", json={"message": "检查一下", "request_id": "old-file-task",
                "file_selection": {"file_id": file_id}}).json
        self.assertEqual(self.client.delete("/api/agent/current-file").status_code, 200)
        self.client.get("/api/agent/requests/old-file-task")
        self.assertIsNone(self.client.get("/api/agent/current-file").json["data"]["current_file"])
        with patch("agent.dynamic_service.call_dynamic_core", return_value=self.clarify()) as core:
            self.client.post("/api/agent/chat", json={"message": "检查一下", "file_selection": {"file_id": None}})
        self.assertEqual(core.call_args.args[0]["available_files"], [])
        self.assertTrue(old["success"])

    def test_same_request_with_different_file_is_conflict(self):
        ids = [self.upload()["data"]["file_id"] for _ in range(2)]
        with patch("agent.dynamic_service.call_dynamic_core", return_value=self.clarify()) as core:
            for file_id in ids:
                response = self.client.post("/api/agent/chat", json={"message": "检查", "request_id": "same-request-id",
                    "file_selection": {"file_id": file_id}}).json
        self.assertEqual(core.call_count, 1)
        self.assertEqual(response["routed_by"], "request_conflict")

    def test_switching_clears_old_pending_task_but_first_choice_keeps_goal(self):
        ids = [self.upload()["data"]["file_id"] for _ in range(2)]
        with self.client.session_transaction() as state:
            state["agent_dynamic_user_id"] = "1"
            state["agent_dynamic_pending_task"] = {"goal": "format", "requested_checks": ["format_check"]}
        self.choose(ids[0])
        with self.client.session_transaction() as state:
            self.assertIn("agent_dynamic_pending_task", state)
        self.choose(ids[1])
        with self.client.session_transaction() as state:
            self.assertNotIn("agent_dynamic_pending_task", state)

    def test_running_task_prevents_file_switch(self):
        file_id = self.upload()["data"]["file_id"]
        self.choose(file_id)
        task_id, _ = AgentTaskStore().claim_request(1, "running-task", "fingerprint")
        with self.client.session_transaction() as state:
            state["agent_latest_task_id"] = task_id
        self.assertEqual(self.client.delete("/api/agent/current-file").status_code, 409)

    def test_selected_file_isolated_on_account_switch(self):
        file_id = self.upload()["data"]["file_id"]
        self.choose(file_id)
        self.client.get("/test-login/2")
        self.assertIsNone(self.client.get("/api/agent/current-file").json["data"]["current_file"])

    def test_deleted_record_is_cleared_without_model_call(self):
        file_id = self.upload()["data"]["file_id"]
        self.choose(file_id)
        db.session.delete(db.session.get(FormatCheckFile, file_id))
        db.session.commit()
        with patch("agent.dynamic_service.call_dynamic_core") as core:
            response = self.client.get("/api/agent/current-file")
            core.assert_not_called()
        self.assertIsNone(response.json["data"]["current_file"])

    def test_completed_check_uses_selected_reference_then_clears_current_selection(self):
        file_id = self.upload()["data"]["file_id"]
        self.choose(file_id)
        result = {"success": True, "intent": "format_check", "answer": "完成", "status": "completed",
                  "routed_by": "jiuwen_react_agent", "tool_result": {"file_id": file_id,
                    "format_check": {"success": True, "data": {"summary": {"total_checks": 25,
                        "passed_checks": 12, "failed_checks": 13, "pass_rate": 48}}}}}
        with patch("agent.dynamic_service.call_dynamic_core", return_value=result) as core:
            response = self.client.post("/api/agent/chat", json={"message": "只检查格式", "file_selection": {"file_id": file_id}})
        from agent.dynamic_access import authorize_tool
        self.assertEqual(authorize_tool(core.call_args.args[0]["tool_grant"], "format_check", file_id)["file_ids"], [file_id])
        self.assertEqual(response.json["tool_result"]["file_id"], file_id)
        self.assertEqual(FormatCheckFile.query.count(), 1)
        self.assertIsNone(self.client.get("/api/agent/current-file").json["data"]["current_file"])

    def test_selection_requires_login_and_does_not_accept_path(self):
        anonymous = self.app.test_client()
        self.assertEqual(anonymous.get("/api/agent/current-file", headers={"Accept": "application/json"}).status_code, 401)
        self.assertEqual(anonymous.get("/api/paper-format/files", headers={"Accept": "application/json"}).status_code, 401)
        self.assertEqual(self.client.post("/api/agent/chat", json={"message": "check",
            "file_selection": {"file_id": "/some/path.docx"}}).status_code, 400)


if __name__ == "__main__":
    unittest.main()

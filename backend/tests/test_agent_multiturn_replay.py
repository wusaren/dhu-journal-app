"""Offline replay through real conversation storage, ReAct and tool routes."""

import asyncio
from io import BytesIO
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
import unittest
from unittest.mock import patch

from tests.test_agent_files import AgentFilesFixture
from agent.conversations import ConversationStore, restore_state
from agent.dynamic_core import run_dynamic_agent
from agent.result_context import history_code
from agent.task_store import AgentTaskStore


FORMAT = "format_check"
TERMS = "term_check"
DETAILS = "get_result_details"


class ScriptedModel:
    def __init__(self, interpretation, calls, decision):
        self.interpretation = interpretation
        self.calls = list(calls)
        self.decision = decision
        self.finished = False
        self.interpreted = False
        self.invocations = []

    async def invoke(self, **kwargs):
        from openjiuwen.core.foundation.llm import AssistantMessage, ToolCall

        self.invocations.append(kwargs)
        if not self.interpreted:
            self.interpreted = True
            return AssistantMessage(content=json.dumps(self.interpretation))
        if self.calls:
            name, args = self.calls.pop(0)
            return AssistantMessage(content="", tool_calls=[ToolCall(
                id=f"replay-{len(self.calls)}", type="function", name=name, arguments=json.dumps(args))])
        if self.finished:
            raise AssertionError("Unexpected extra model invocation in replay")
        self.finished = True
        return AssistantMessage(content=json.dumps(self.decision))


class AgentConversationFixture(AgentFilesFixture):
    def setUp(self):
        super().setUp()
        self.conversations = ConversationStore()
        self.conversation = self.conversations.create(1, "student")
        self.checks = []
        self.term_failures = 0
        self.reads = []
        self.read_requests = []
        self.history_lookups = []
        self.payload = None
        self.summary_calls = []
        for target, replacement in (
            ("agent.dynamic_service.call_dynamic_core", self.run_core),
            ("agent.dynamic_service.call_paper_task_route", self.route_paper_task),
            ("agent.dynamic_service.call_context_summary", self.summarize_context),
            ("agent.dynamic_core.urlrequest.urlopen", self.local_tool_request),
            ("blueprints.agent.run_format_check", self.format_result),
            ("blueprints.agent.run_term_check", self.term_result),
            ("agent.scope_execution.run_format_check", self.format_result),
            ("agent.scope_execution.run_term_check", self.term_result),
        ):
            mock = patch(target, replacement)
            mock.start()
            self.addCleanup(mock.stop)

    def run_core(self, payload):
        self.payload = payload
        try:
            return asyncio.run(run_dynamic_agent(payload))
        except Exception as exc:
            self.bridge_error = f"{type(exc).__name__}: {exc}"
            raise

    def route_paper_task(self, payload):
        from agent.paper_task_routing import run_paper_task_route
        return asyncio.run(run_paper_task_route(payload))

    def summarize_context(self, payload):
        self.summary_calls.append(payload)
        return {"items": []}

    def local_tool_request(self, request, **kwargs):
        path = urlsplit(request.full_url).path
        if path not in {"/api/agent/internal/dynamic-tool", "/api/agent/internal/result-details",
                        "/api/agent/internal/result-history"}:
            raise AssertionError("Only in-process tool routes are permitted in replay")
        if path.endswith("/result-details"):
            data = json.loads(request.data)
            self.read_requests.append({key: data.get(key) for key in ("file_id", "section", "module", "offset", "limit")})
        reply = self.app.test_client().post(path, data=request.data, headers=dict(request.header_items()))
        if path.endswith("/result-details"):
            self.reads.append(reply.json or {"success": False})
        if path.endswith("/result-history"):
            self.history_lookups.append(reply.json)
        if reply.status_code != 200:
            raise AssertionError(f"Internal tool returned HTTP {reply.status_code}: {reply.json}")
        return BytesIO(reply.data)

    def format_result(self, record, profile=None):
        self.checks.append((FORMAT, record.id))
        label = f"run-{len(self.checks)}"
        return {"success": True, "data": {"summary": {"total_checks": 1, "failed_checks": 1},
                "template_snapshot": {"sha256": label}, "results": {"Title": {"checks": {
                    "font": {"ok": False, "messages": [label + " first", label + " second"]}}}}}}

    def term_result(self, record):
        self.checks.append((TERMS, record.id))
        if self.term_failures:
            self.term_failures -= 1
            return {"success": False, "message": "Replay: term detector unavailable"}
        return {"success": True, "data": {"total_terms": 1, "all_candidate_terms": ["test term"]}}

    def send(self, message, *, upload=False, selected=None, contextual=False, conversation=None, paper_task_id=None, history_reference=None):
        self.bridge_error = None
        self.payload = None
        data = {"message": message, "conversation_id": conversation or self.conversation}
        if paper_task_id:
            data["paper_task_id"] = paper_task_id
        if selected is not None:
            data["file_selection"] = {"file_id": selected}
            if contextual:
                data["file_selection"]["usage"] = "context"
        if history_reference is not None:
            data["history_reference"] = history_reference
        if upload:
            if history_reference is not None:
                data["history_reference"] = json.dumps(history_reference)
            return self.client.post("/api/agent/chat", data={**data, "files": (BytesIO(b"synthetic fixture"), "replay.docx")})
        return self.client.post("/api/agent/chat", json=data)

    def seed_history_runs(self, file_id, count, *, title="其它样本", prefix="synthetic-filler", diagnostic=None):
        store = AgentTaskStore()
        context = json.loads(self.conversations.get(1, "student", self.conversation)["state"])
        saved = []
        with self.app.test_request_context():
            restore_state(context, self.conversation)
            for index in range(count):
                request_id = f"{prefix}-{index}"
                self.conversations.begin(1, "student", self.conversation, request_id, "Synthetic filler", [])
                task_id, _ = store.claim_request(1, request_id, request_id)
                store.bind_file(task_id, 1, {"file_id": file_id, "title": title})
                result = {"success": True, "data": {}}
                if diagnostic:
                    result["data"]["results"] = {
                        "Abstract": {"checks": {"layout": {"ok": False, "messages": ["摘要间距不符。"]}}},
                        "Title": {"checks": {"font": {"ok": False, "messages": [diagnostic]}}}}
                store.execute_tool_once(task_id, 1, FORMAT, file_id, lambda: result)
                reply = {"status": "completed", "result_binding": {"file_id": file_id, "runs": {FORMAT: task_id}}}
                store.finish_request(task_id, 1, reply)
                self.conversations.finish(1, "student", self.conversation, request_id, reply)
                saved.append(task_id)
        return saved


class AgentMultiturnReplayTests(AgentConversationFixture, unittest.TestCase):
    def setUp(self):
        self.turns = []
        self.paper_route = None
        env = patch.dict(os.environ, {"DASHSCOPE_API_KEY": "offline-replay-only", "MODEL_PROVIDER": "OpenAI",
                                     "API_BASE": "http://127.0.0.1:1", "MODEL_NAME": "offline-replay",
                                     "AGENT_INTERNAL_TOKEN": "offline-replay-token"})
        env.start()
        self.addCleanup(env.stop)
        super().setUp()
        model = patch("openjiuwen.core.foundation.llm.Model.invoke", self.invoke_model)
        model.start()
        self.addCleanup(model.stop)

    async def invoke_model(self, **kwargs):
        return await self.model.invoke(**kwargs)

    def route_paper_task(self, payload):
        if self.paper_route is not None:
            return self.paper_route
        kind = self.model.interpretation["kind"]
        resume = kind in {"check", "cancel"}
        return {"action": "resume" if resume else "other", "task_id": payload["tasks"][0]["task_id"] if resume else None,
                "quote": ""}

    def run_core(self, payload):
        for index, (name, args) in enumerate(self.model.calls):
            if name in {FORMAT, TERMS} and not args:
                self.model.calls[index] = name, {"file_id": payload["available_files"][0]["file_id"]}
        return super().run_core(payload)

    def chat(self, message, *, kind="check", scope=(), continuation=False, missing=(), calls=(),
             expected_writes=(), upload=False, selected=None, conversation=None, status="completed", evidence=(), paper_route=None,
             format_profile=None, paper_task_id=None, history_quote=None, history_continue=False,
             history_order=None, history_order_quote=None, history_action=None, history_reference=None, contextual=False):
        self.paper_route = paper_route
        checks = list(scope)
        self.model = ScriptedModel({"kind": kind, "goal": "replay turn",
            "scope_source": "pending_task" if continuation else "current_message" if checks else "unspecified",
            "scope_quote": message if checks and not continuation else "", "requested_checks": checks}, calls, {
                "action": "clarify" if missing else "cancel" if kind == "cancel" else "reply",
                "answer": "Offline replay response", "reply_kind": "tool_result" if evidence else "conversation",
                "missing_slots": list(missing), "requested_checks": checks, "evidence_tools": list(evidence),
            })
        if format_profile:
            self.model.interpretation.update(format_profile=format_profile, format_profile_source="pending_task",
                                             format_profile_quote="")
        if history_quote:
            self.model.interpretation["history_quote"] = history_quote
        if history_continue:
            self.model.interpretation["history_continue"] = True
        if history_order:
            self.model.interpretation.update(history_order=history_order, history_order_quote=history_order_quote)
        if history_action:
            self.model.interpretation["history_action"] = history_action
        before = len(self.checks)
        read_before = len(self.reads)
        response = self.send(message, upload=upload, selected=selected, conversation=conversation, paper_task_id=paper_task_id,
                             history_reference=history_reference, contextual=contextual)
        body = response.json
        task = AgentTaskStore().get_task((body or {}).get("task_id"), 1)
        writes = self.checks[before:]
        observations = [(row.get("data") or {}).get("source") for row in self.reads[read_before:]]
        row = {"turn": len(self.turns) + 1, "message": message, "uploaded": upload, "selected_file_id": selected,
               "expected": {"status": "awaiting_input" if missing else status, "missing_slots": list(missing),
                            "detectors": list(expected_writes), "kind": kind, "scope": checks},
               "actual": {"http_status": response.status_code, "status": (body or {}).get("status"),
                          "missing_slots": ((body or {}).get("clarification") or {}).get("missing_slots") or [],
                          "turn_state": (body or {}).get("turn_state"),
                          "decision_action": ((body or {}).get("decision") or {}).get("action"),
                          "pending": (body or {}).get("pending_task"), "detector_calls": writes,
                          "reads": observations, "error_code": (body or {}).get("error_code"),
                          "bridge_error": self.bridge_error,
                          "tool_actions": [item["action"] for item in (body or {}).get("execution_trace") or []]},
               "passed": False}
        self.turns.append(row)
        self.assertEqual(response.status_code, 200, body)
        self.assertTrue(self.model.finished, self.bridge_error or body)
        self.assertEqual(body["routed_by"], "jiuwen_react_agent")
        self.assertFalse(body.get("error_code"), body)
        self.assertEqual(row["actual"]["status"], row["expected"]["status"], body)
        self.assertCountEqual(row["actual"]["missing_slots"], missing)
        self.assertEqual(body["turn_state"]["kind"], kind)
        self.assertCountEqual(body["turn_state"]["requested_checks"], checks)
        self.assertCountEqual([name for name, _ in writes], expected_writes)
        self.assertCountEqual([(tool["action"], tool["file_id"]) for tool in task["tools"]], writes)
        self.assertEqual(body["success"], status not in {"partial", "uncertain", "unavailable"})
        row["passed"] = True
        return body

    def test_clarification_after_real_upload(self):
        reply = self.chat("帮我检查一下", missing=("file", "task_type"))
        self.assertEqual(reply["execution_diagnostic"], {"code": "needs_input", "next_action": "provide_input"})
        self.chat("我上传好了", missing=("file", "task_type"))
        self.chat("附件在这", upload=True, missing=("task_type",))
        self.chat("只检查格式", scope=(FORMAT,), calls=((FORMAT, {}),), expected_writes=(FORMAT,), evidence=(FORMAT,))
        self.assertEqual(self.payload["available_files"][0]["title"], "replay")

    def test_acceptance_vague_check_does_not_reuse_history(self):
        previous = self.upload("history-fixture.docx")["data"]["file_id"]
        self.chat("只检查这份历史样本的格式", selected=previous, scope=(FORMAT,), calls=((FORMAT, {}),),
                  expected_writes=(FORMAT,), evidence=(FORMAT,))
        self.chat("帮我检查一下", missing=("file", "task_type"))
        self.assertEqual(self.payload["available_files"], [])
        self.chat("我上传好了", missing=("file", "task_type"))
        self.assertEqual(self.payload["available_files"], [])
        self.assertEqual(self.checks, [(FORMAT, previous)])

    def test_previous_words_do_not_turn_saved_result_into_a_new_attachment(self):
        from agent.dynamic_access import authorize_tool

        file_id = self.upload("previous-paper.docx")["data"]["file_id"]
        completed = self.chat("检查所选论文的格式", selected=file_id, scope=(FORMAT,), calls=((FORMAT, {}),),
                              expected_writes=(FORMAT,), evidence=(FORMAT,))
        self.chat("继续帮我查格式", scope=(FORMAT,), missing=("file",))
        self.assertEqual(self.payload["available_files"], [])
        self.assertEqual(self.payload["result_reference"]["file_id"], file_id)
        with self.assertRaises(ValueError):
            authorize_tool(self.payload["tool_grant"], FORMAT, file_id)
        self.assertEqual(self.checks, [(FORMAT, file_id)])
        self.assertEqual(self.payload["result_history"][0]["run_id"], completed["task_id"])
        reply = self.chat("刚才的格式结果有什么问题", kind="result_followup",
                          calls=((DETAILS, {"section": "format_issues", "module": "Title"}),), evidence=(DETAILS,))
        self.assertEqual(reply["tool_result"]["detail_pages"][0]["source"]["task_id"], completed["task_id"])
        self.assertEqual(self.checks, [(FORMAT, file_id)])

    def test_resuming_after_long_chat_retrieves_only_the_selected_tasks_old_turn(self):
        a = self.chat("论文甲只查格式，Word 稍后给", scope=(FORMAT,), missing=("file",))["paper_tasks"][0]
        b = self.chat("另开论文乙的术语检查，文件稍后给", scope=(TERMS,), missing=("file",),
                      paper_route={"action": "new", "task_id": None, "quote": ""})["paper_tasks"][1]
        for index in range(7):
            self.chat(f"暂时聊点别的，第 {index} 轮", kind="conversation")
        self.client = self.app.test_client()
        self.client.get("/test-login/1")
        reply = self.chat("继续论文甲", scope=(FORMAT,), continuation=True, missing=("file",),
                          paper_route={"action": "resume", "task_id": a["task_id"], "quote": "论文甲"})
        context = self.payload["context"]
        self.assertEqual(context["task_reference"]["paper_task_id"], a["task_id"])
        self.assertEqual(context["pending_task"]["requested_checks"], [FORMAT])
        self.assertEqual(context["relevant_task_turns"][0]["user"], "论文甲只查格式，Word 稍后给")
        self.assertFalse(any("论文乙" in row["user"] for row in context["relevant_task_turns"]))
        self.assertEqual(len(context["recent_turns"]) + len(context["relevant_task_turns"]), 6)
        self.assertEqual(reply["paper_tasks"], [a, b])
        self.assertEqual(self.checks, [])
        background = json.loads(self.model.invocations[0]["messages"][1]["content"])["context"]
        self.assertEqual(background["relevant_task_turns"], context["relevant_task_turns"])
        self.assertEqual(background["task_reference"], context["task_reference"])

    def test_conversation_summary_survives_refresh_has_sources_and_does_not_grant_checks(self):
        from agent.context_summary import SUMMARY_KEY

        for index in range(10):
            self.chat(f"讨论参考文献的问题，第 {index} 轮", kind="conversation")
        def summarize(payload):
            return {"items": [{"text": "参考文献说明尚待继续讨论", "kind": "open_question",
                               "source_request_ids": [payload["turns"][0]["request_id"]]}]}
        with patch("agent.dynamic_service.call_context_summary", side_effect=summarize) as generator:
            reply = self.chat("我们继续讨论", kind="conversation")
            generator.assert_called_once()
        self.assertEqual(reply["context_compaction"]["status"], "updated")
        background = self.payload["context"]["conversation_summary"]
        self.assertTrue(background["background_only"])
        self.assertEqual(background["items"][0]["text"], "参考文献说明尚待继续讨论")
        model_context = json.loads(self.model.invocations[0]["messages"][1]["content"])["context"]
        self.assertEqual(model_context["conversation_summary"], background)
        saved = json.loads(self.conversations.get(1, "student", self.conversation)["state"])[SUMMARY_KEY]
        self.assertEqual(saved["items"], background["items"])
        path = f"/api/agent/conversations/{self.conversation}/context-summary"
        audit = self.client.get(path).json["data"]
        self.assertEqual(audit["summary"], saved)
        self.assertEqual({row["speaker"] for row in audit["sources"]}, {"user", "agent"})
        self.assertIn("第 0 轮", next(row["text"] for row in audit["sources"] if row["speaker"] == "user"))
        self.client = self.app.test_client()
        self.client.get("/test-login/1")
        reply = self.chat("那帮我检查一下", missing=("file", "task_type"))
        self.assertEqual(reply["context_compaction"]["status"], "reused")
        self.assertEqual(self.payload["context"]["conversation_summary"], background)
        self.assertEqual(self.payload["available_files"], [])
        self.assertEqual(reply["pending_task"]["requested_checks"], [])
        self.assertEqual(self.checks, [])
        other = self.conversations.create(1, "student")
        self.chat("继续刚才的讨论", kind="conversation", conversation=other)
        self.assertIsNone(self.payload["context"]["conversation_summary"])
        self.client = self.app.test_client()
        self.client.get("/test-login/2")
        self.assertEqual(self.client.get(path).status_code, 404)

    def test_compaction_for_two_papers_keeps_only_selected_tasks_notes(self):
        a = self.chat("论文甲先查格式，文件稍后给", scope=(FORMAT,), missing=("file",))["paper_tasks"][0]
        b = self.chat("另开论文乙的术语检查", scope=(TERMS,), missing=("file",),
                      paper_route={"action": "new", "task_id": None, "quote": ""})["paper_tasks"][1]
        for index in range(8):
            self.chat(f"插入普通对话 {index}", kind="conversation")
        def summarize(payload):
            return {"items": [{"text": f"待讨论论文 {index}", "kind": "discussion",
                               "source_request_ids": [row["request_id"]]}
                              for index, row in enumerate(payload["turns"][:2])]}
        with patch("agent.dynamic_service.call_context_summary", side_effect=summarize):
            reply = self.chat("继续论文甲", scope=(FORMAT,), continuation=True, missing=("file",),
                              paper_route={"action": "resume", "task_id": a["task_id"], "quote": "论文甲"})
        summary = self.payload["context"]["conversation_summary"]
        self.assertEqual(len(summary["items"]), 1)
        self.assertEqual(summary["items"][0]["sources"][0]["paper_task_id"], a["task_id"])
        self.assertEqual(reply["paper_tasks"], [a, b])
        self.assertEqual(self.payload["available_files"], [])
        self.assertEqual(self.checks, [])

    def test_compaction_failure_does_not_block_the_current_reply_or_destroy_history(self):
        for index in range(10):
            self.chat(f"普通讨论 {index}", kind="conversation")
        with patch("agent.dynamic_service.call_context_summary", side_effect=TimeoutError("offline timeout")) as generator:
            reply = self.chat("这一篇只检查格式，文件稍后给", scope=(FORMAT,), missing=("file",))
            generator.assert_called_once()
        self.assertEqual(reply["context_compaction"]["status"], "unavailable")
        self.assertEqual(reply["pending_task"]["requested_checks"], [FORMAT])
        self.assertEqual(len(self.conversations.messages(1, "student", self.conversation)), 22)
        self.assertEqual(self.checks, [])

    def scope_proposal(self):
        first = self.chat("光谱分析稿先查格式，文件稍后给", scope=(FORMAT,), missing=("file",))
        task = first["paper_tasks"][0]
        message = "附件就是光谱分析稿，改成只查术语"
        self.paper_route = {"action": "resume", "task_id": task["task_id"], "quote": ""}
        self.model = ScriptedModel({"kind": "check", "goal": message, "scope_source": "current_message",
                                    "scope_quote": message, "requested_checks": [TERMS]}, (), {})
        response = self.send(message, upload=True)
        reply = response.json
        file_id = self.payload["available_files"][0]["file_id"]
        evidence = {"turn": 2, "message": message, "uploaded": True,
                    "scripted_proposal": {"kind": "check", "requested_checks": [TERMS]},
                    "expected": {"status": "awaiting_input", "detectors": []},
                    "actual": {"status": reply["status"], "routed_by": reply["routed_by"],
                               "execution": reply.get("execution"), "detector_calls": list(self.checks)},
                    "passed": False}
        self.turns.append(evidence)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(reply["status"], "awaiting_input")
        self.assertEqual(reply["routed_by"], "paper_task_selection")
        self.assertEqual(reply["paper_tasks"], [task])
        self.assertEqual(self.checks, [])
        waiting = reply["execution"]
        self.assertEqual(waiting["state"], "awaiting_confirmation")
        self.assertEqual(waiting["checks"], [FORMAT])
        self.assertEqual(waiting["proposed_checks"], [TERMS])
        self.assertEqual(waiting["target"]["file_id"], file_id)
        self.assertEqual(waiting["target"]["paper_task_id"], task["task_id"])
        self.assertIsNone(AgentTaskStore().get_task(reply["task_id"], 1)["plan"])
        self.assertEqual(reply["scope_confirmation_id"], waiting["confirmation_id"])
        evidence["passed"] = True
        return task, waiting["confirmation_id"], file_id

    def resolve_scope(self, key, action="accept", *, conversation=None, **extra):
        return self.client.post(f"/api/agent/conversations/{conversation or self.conversation}/scope-confirmation",
                                json={"confirmation_id": key, "action": action, **extra})

    def test_acceptance_scope_revision_after_conflicting_attachment(self):
        task, key, file_id = self.scope_proposal()
        with self.client.session_transaction() as state:
            for name in list(state):
                if name.startswith("agent_"):
                    state.pop(name)
        restored = self.client.get("/api/agent/conversations", query_string={"active_id": self.conversation}).json["data"]
        self.assertEqual(restored["scope_confirmation_id"], key)
        with patch("agent.dynamic_service.call_dynamic_core", side_effect=AssertionError("confirmation must not call the model")) as model:
            response = self.resolve_scope(key)
            self.assertEqual(response.status_code, 200, response.json)
            completed = response.json
            replay = self.resolve_scope(key).json
            model.assert_not_called()
        self.assertEqual(self.checks, [(TERMS, file_id)])
        self.assertEqual(completed["execution"]["state"], "completed")
        self.assertEqual(completed["execution"]["checks"], [TERMS])
        self.assertEqual(completed["execution"]["target"]["file_id"], file_id)
        self.assertEqual(completed["execution"]["target"]["paper_task_id"], task["task_id"])
        self.assertEqual(completed["paper_tasks"], [])
        self.assertIsNone(completed["scope_confirmation_id"])
        self.assertEqual(replay["task_id"], completed["task_id"])
        self.assertEqual(replay["result_binding"], completed["result_binding"])
        self.assertEqual(self.resolve_scope(key, "withdraw").status_code, 409)
        messages = self.conversations.messages(1, "student", self.conversation)
        self.assertEqual([row["speaker"] for row in messages if row["request_id"] == key], ["user", "agent"])

    def test_withdraw_scope_preserves_original_task_and_attachment(self):
        task, key, file_id = self.scope_proposal()
        self.assertEqual(self.resolve_scope(key, file_id=file_id).status_code, 400)
        other = self.conversations.create(1, "student")
        self.assertEqual(self.resolve_scope(key, conversation=other).status_code, 409)
        self.assertEqual(self.resolve_scope(key, conversation=self.conversations.create(2, "student")).status_code, 409)
        self.assertEqual(self.resolve_scope(key, conversation=self.conversations.create(1, "secretary")).status_code, 409)
        reply = self.resolve_scope(key, "withdraw").json
        self.assertTrue(reply["success"])
        self.assertEqual(reply["paper_tasks"], [task])
        self.assertIsNone(reply["scope_confirmation_id"])
        self.assertEqual(self.resolve_scope(key, "withdraw").json["task_id"], reply["task_id"])
        self.assertEqual(self.resolve_scope(key).status_code, 409)
        self.assertEqual(self.checks, [])
        self.chat("继续原先的格式检查", selected=file_id, scope=(FORMAT,), continuation=True,
                  calls=((FORMAT, {}),), expected_writes=(FORMAT,), evidence=(FORMAT,))
        self.assertEqual(self.checks, [(FORMAT, file_id)])

    def test_expired_and_replaced_scope_cannot_execute(self):
        task, key, file_id = self.scope_proposal()
        with patch("agent.scope_proposal.time", return_value=10**12):
            self.assertEqual(self.resolve_scope(key).status_code, 409)
        self.assertEqual(self.checks, [])
        select = self.client.put("/api/agent/current-file", json={"file_id": file_id},
                                 headers={"X-Agent-Conversation": self.conversation})
        self.assertEqual(select.status_code, 200, select.json)
        self.assertEqual(self.resolve_scope(key).status_code, 409)
        self.assertEqual(self.checks, [])

    def test_scope_cannot_run_if_saved_attachment_changes(self):
        from models import FormatCheckFile, db

        task, key, file_id = self.scope_proposal()
        with self.app.app_context():
            path = Path(db.session.get(FormatCheckFile, file_id).temp_file_path)
            path.write_bytes(b"synthetic replacement fixture")
        result = self.resolve_scope(key).json
        self.assertEqual(result["status"], "awaiting_input")
        self.assertEqual(result["paper_tasks"], [task])
        self.assertFalse(result["success"])
        self.assertIsNone(AgentTaskStore().get_request(key, 1)["plan"])
        self.assertEqual(self.checks, [])

    def test_scope_reservation_is_one_shot_even_while_busy(self):
        task, key, _ = self.scope_proposal()
        _, task_id, proposal = self.conversations.begin_scope_confirmation(1, "student", self.conversation, key, "accept")
        self.assertEqual(proposal["paper_task_id"], task["task_id"])
        duplicate = self.resolve_scope(key).json
        self.assertEqual(duplicate["status"], "in_progress")
        self.assertEqual(duplicate["task_id"], task_id)
        self.assertEqual(self.resolve_scope(key, "withdraw").status_code, 409)
        self.assertEqual(self.checks, [])

    def test_lost_tool_reply_recovers_the_committed_result_without_rerunning(self):
        file_id = self.upload("回复中断.docx")["data"]["file_id"]

        def lose_reply(request, **kwargs):
            response = self.local_tool_request(request, **kwargs)
            if urlsplit(request.full_url).path.endswith("/dynamic-tool"):
                response.close()
                raise TimeoutError("synthetic lost detector reply")
            return response

        with patch("agent.dynamic_core.urlrequest.urlopen", side_effect=lose_reply):
            response = self.chat("只检查格式", selected=file_id, scope=(FORMAT,), calls=((FORMAT, {}),),
                                 expected_writes=(FORMAT,), status="uncertain")
        self.assertEqual(response["execution_diagnostic"], {"code": "outcomes_recorded", "next_action": "check_progress"})
        self.assertEqual(response["execution"]["state"], "completed")
        trace = next(row for row in response["execution_trace"] if row["action"] == FORMAT)
        self.assertEqual(trace["status"], "uncertain")
        self.assertEqual(response["tool_statuses"], [{"action": FORMAT, "status": "succeeded"}])
        self.assertNotIn("没有执行检查", response["answer"])
        with patch("agent.dynamic_service.call_dynamic_core", side_effect=AssertionError("progress must not call the model")):
            recovered = self.client.get(f"/api/agent/requests/{response['request_id']}",
                                       headers={"X-Agent-Conversation": self.conversation}).json
        self.assertEqual(recovered["status"], "completed")
        self.assertEqual(recovered["execution_diagnostic"], {"code": "result_restored", "next_action": "view_result"})
        self.assertEqual(recovered["result_binding"]["runs"][FORMAT], response["task_id"])
        self.assertEqual(self.checks, [(FORMAT, file_id)])

    def send_with_invalid_reply(self, message, checks, calls, *, selected=None, upload=False):
        self.model = ScriptedModel({"kind": "check", "goal": message, "scope_source": "current_message",
                                    "scope_quote": message, "requested_checks": list(checks)}, calls, {"action": "reply"})
        with patch("agent.dynamic_core.repair_final_decision",
                   return_value={"result_type": "answer", "output": "still not valid JSON"}) as repair:
            response = self.send(message, selected=selected, upload=upload)
            repair.assert_awaited_once()
        self.assertEqual(response.status_code, 200)
        return response.json

    def test_invalid_final_reply_finishes_saved_check_and_keeps_unrelated_task(self):
        self.steps = []
        first = self.chat("光谱稿只查格式，稍后补稿", scope=(FORMAT,), missing=("file",))
        target = first["paper_tasks"][0]
        second = self.chat("另做传感稿，只查术语，暂时没有稿件", scope=(TERMS,), missing=("file",),
                           paper_route={"action": "new", "task_id": None, "quote": ""})
        other = next(row for row in second["paper_tasks"] if row["task_id"] != target["task_id"])

        reports = self.root / "reports"
        reports.mkdir()
        original = reports / "saved-run.txt"
        original.write_text("Original synthetic report", encoding="utf-8")
        self.app.config["FORMAT_CHECK_REPORTS_FOLDER"] = str(reports)

        def detect(record, profile=None):
            result = self.format_result(record, profile)
            result["data"]["report_filename"] = original.name
            return result

        self.paper_route = {"action": "resume", "task_id": target["task_id"], "quote": "光谱稿"}
        with patch("blueprints.agent.run_format_check", side_effect=detect):
            reply = self.send_with_invalid_reply("光谱稿见附件，只查格式", (FORMAT,), ((FORMAT, {}),), upload=True)
        self.assertTrue(reply["success"])
        self.assertEqual(reply["status"], "completed")
        self.assertIsNone(reply["error_code"])
        self.assertEqual(reply["reply_error_code"], "invalid_agent_decision")
        self.assertIn("模型未能生成有效说明", reply["answer"])
        self.assertEqual(reply["execution_diagnostic"], {"code": "result_restored", "next_action": "view_result"})
        self.assertEqual(reply["tool_statuses"], [{"action": FORMAT, "status": "succeeded"}])
        self.assertIsNone(reply["pending_task"])
        self.assertEqual(reply["paper_tasks"], [other])
        file_id = reply["tool_result"]["file_id"]
        self.assertEqual(reply["result_binding"], {"file_id": file_id, "runs": {FORMAT: reply["task_id"]}})
        store = AgentTaskStore()
        saved = store.get_request(reply["request_id"], 1)
        self.assertEqual(saved["status"], "completed")
        self.assertEqual(saved["plan"]["paper_task_id"], target["task_id"])
        self.steps.append({"event": "finish_from_committed_result", "status": saved["status"],
                           "reply_error_code": reply["reply_error_code"], "source": reply["recovery"]["source"],
                           "detector_calls": [action for action, _ in self.checks],
                           "unrelated_task_retained": True})

        self.client = self.app.test_client()
        self.client.get("/test-login/1")
        with patch("agent.dynamic_service.call_dynamic_core", side_effect=AssertionError("must not call Core again")):
            with self.client.get(f"/api/agent/tasks/{reply['task_id']}/artifacts/{file_id}/report") as downloaded:
                self.assertEqual(downloaded.status_code, 200)
                self.assertEqual(downloaded.data, original.read_bytes())
            self.client.post(f"/api/agent/conversations/{self.conversation}/activate", json={})
            history = self.conversations.messages(1, "student", self.conversation)
            self.assertEqual(history[-1]["body"]["result_binding"], reply["result_binding"])
            self.assertEqual(self.client.get(f"/api/agent/conversations/{self.conversation}/paper-tasks").json["data"]["paper_tasks"], [other])
        self.assertEqual(self.checks, [(FORMAT, file_id)])
        self.steps.append({"event": "download_and_reopen", "original_report_unchanged": True,
                           "same_detection_run": True, "additional_detector_calls": len(self.checks) - 1})

    def test_invalid_final_reply_cannot_finish_missing_or_failed_checks(self):
        self.steps = []
        file_id = self.upload("first.docx")["data"]["file_id"]
        incomplete = self.send_with_invalid_reply("格式和术语都检查", (FORMAT, TERMS), ((FORMAT, {}),), selected=file_id)
        self.assertFalse(incomplete["success"])
        self.assertEqual(incomplete["status"], "uncertain")
        self.assertNotIn("reply_error_code", incomplete)
        self.assertEqual(self.checks, [(FORMAT, file_id)])
        self.steps.append({"event": "planned_tool_not_called", "status": incomplete["status"],
                           "detector_calls": [action for action, _ in self.checks], "completed": incomplete["success"]})

        self.conversation = self.conversations.create(1, "student")
        other_file = self.upload("second.docx")["data"]["file_id"]
        self.term_failures = 1
        failed = self.send_with_invalid_reply("只查术语", (TERMS,), ((TERMS, {}),), selected=other_file)
        self.assertFalse(failed["success"])
        self.assertEqual(failed["status"], "partial")
        self.assertNotIn("reply_error_code", failed)
        self.assertEqual(self.checks, [(FORMAT, file_id), (TERMS, other_file)])
        self.steps.append({"event": "detector_failed", "status": failed["status"],
                           "detector_calls": [action for action, _ in self.checks[1:]], "completed": failed["success"]})

    def test_pending_scope_survives_topic_change(self):
        self.chat("只查术语", scope=(TERMS,), missing=("file",))
        reply = self.chat("什么是 ReAct？", kind="conversation")
        self.assertEqual(reply["pending_task"]["requested_checks"], [TERMS])
        self.chat("回到刚才的任务，论文在这", scope=(TERMS,), continuation=True, upload=True,
                  calls=((TERMS, {}),), expected_writes=(TERMS,), evidence=(TERMS,))

    def test_switch_paper_does_not_read_old_result(self):
        first = self.upload("old.docx")["data"]["file_id"]
        second = self.upload("new.docx")["data"]["file_id"]
        self.chat("检查旧稿格式", selected=first, scope=(FORMAT,), calls=((FORMAT, {}),),
                  expected_writes=(FORMAT,), evidence=(FORMAT,))
        self.chat("看一下这篇的格式问题", selected=second, kind="result_followup",
                  calls=((DETAILS, {"section": "format_issues"}),))
        self.assertFalse(self.reads[-1]["success"])
        self.assertIsNone(self.payload["context"]["last_result_summary"])
        self.chat("那就检查这篇的格式", scope=(FORMAT,), calls=((FORMAT, {}),),
                  expected_writes=(FORMAT,), evidence=(FORMAT,))
        self.assertEqual(self.checks, [(FORMAT, first), (FORMAT, second)])

    def test_previous_conversation_pagination_after_recheck(self):
        file_id = self.upload()["data"]["file_id"]
        first = self.chat("查格式", selected=file_id, scope=(FORMAT,), calls=((FORMAT, {}),),
                          expected_writes=(FORMAT,), evidence=(FORMAT,))
        self.chat("看第一页明细", kind="result_followup", calls=((DETAILS, {"section": "format_issues", "limit": 1}),),
                  evidence=(DETAILS,))
        newer = self.conversations.create(1, "student")
        self.chat("重新查格式", conversation=newer, selected=file_id, scope=(FORMAT,), calls=((FORMAT, {}),),
                  expected_writes=(FORMAT,), evidence=(FORMAT,))
        self.client = self.app.test_client()
        self.client.get("/test-login/1")
        self.chat("继续下一页", kind="result_followup",
                  calls=((DETAILS, {"section": "format_issues", "offset": 1, "limit": 1}),), evidence=(DETAILS,))
        self.assertEqual(self.payload["context"]["last_detail_page"]["next_offset"], 1)
        read = self.reads[-1]["data"]
        self.assertEqual(read["source"]["task_id"], first["task_id"])
        self.assertEqual(read["items"][0]["message"], "run-1 second")

    def test_partial_result_is_reused_on_resume(self):
        self.term_failures = 1
        first = self.chat("格式和术语都检查", upload=True, scope=(FORMAT, TERMS),
                          calls=((FORMAT, {}), (TERMS, {})), expected_writes=(FORMAT, TERMS),
                          status="partial", evidence=(FORMAT,))
        task_id = first["paper_tasks"][0]["task_id"]
        selection = self.client.post(f"/api/agent/conversations/{self.conversation}/paper-task-selection", json={"task_id": task_id})
        self.assertEqual(selection.status_code, 200)
        second = self.chat("继续检查格式和术语", scope=(FORMAT, TERMS), calls=((TERMS, {}),),
                           expected_writes=(TERMS,), evidence=(FORMAT, TERMS), paper_task_id=task_id)
        self.assertIn("reuse_result", self.turns[-1]["actual"]["tool_actions"])
        self.assertEqual(second["result_binding"]["runs"], {FORMAT: first["task_id"], TERMS: second["task_id"]})

    def test_separate_paper_tasks_survive_switch_completion_and_refresh(self):
        first = self.chat("A 论文只查格式", scope=(FORMAT,), missing=("file",))
        task_a = first["paper_tasks"][0]
        self.assertIsNone(task_a["file_id"])
        done_b = self.chat("先查 B 这篇的术语", scope=(TERMS,), upload=True, calls=((TERMS, {}),),
                           expected_writes=(TERMS,), evidence=(TERMS,),
                           paper_route={"action": "new", "task_id": None, "quote": "先查 B 这篇的术语"})
        self.assertEqual(done_b["paper_tasks"], [task_a])
        self.client = self.app.test_client()
        self.client.get("/test-login/1")
        continued = self.chat("继续 A 的格式检查", scope=(FORMAT,), continuation=True, missing=("file",))
        self.assertEqual(continued["paper_tasks"][0]["task_id"], task_a["task_id"])
        self.assertEqual(self.payload["available_files"], [])
        done_a = self.chat("A 的附件传上来了", scope=(FORMAT,), continuation=True, upload=True,
                           calls=((FORMAT, {}),), expected_writes=(FORMAT,), evidence=(FORMAT,), format_profile="master_thesis")
        self.assertEqual(done_a["paper_tasks"], [])
        self.assertNotEqual(done_b["tool_result"]["file_id"], done_a["tool_result"]["file_id"])

    def test_ambiguous_resume_is_stopped_even_if_the_model_guesses(self):
        a = self.chat("A 只查格式", scope=(FORMAT,), missing=("file",))["paper_tasks"][0]
        self.chat("另开 B 的术语检查", scope=(TERMS,), missing=("file",),
                  paper_route={"action": "new", "task_id": None, "quote": "另开 B 的术语检查"})
        self.paper_route = {"action": "resume", "task_id": a["task_id"], "quote": "继续"}
        reply = self.send("继续").json
        self.assertEqual(reply["clarification"]["missing_slots"], ["task_selection"])
        self.assertEqual(len(reply["paper_tasks"]), 2)
        self.assertIsNone(self.payload)
        self.assertEqual(self.checks, [])
        chosen = self.chat(f"继续 #{a['task_id']}", scope=(FORMAT,), continuation=True, missing=("file",),
                           paper_route={"action": "resume", "task_id": a["task_id"], "quote": f"#{a['task_id']}"})
        self.assertEqual(len(chosen["paper_tasks"]), 2)
        other = next(row for row in chosen["paper_tasks"] if row["task_id"] != a["task_id"])
        done = self.chat("还是先做 A 那篇，附件发你", scope=(FORMAT,), continuation=True, upload=True,
                         calls=((FORMAT, {}),), expected_writes=(FORMAT,), evidence=(FORMAT,),
                         paper_route={"action": "resume", "task_id": a["task_id"], "quote": "A"})
        self.assertEqual(done["paper_tasks"], [other])
        snapshot = AgentTaskStore().get_task(done["task_id"], 1)
        self.assertEqual(snapshot["plan"]["paper_task_id"], a["task_id"])

    def test_two_papers_keep_task_attachment_and_saved_result_separate(self):
        file_a = self.upload("光谱分析.docx")["data"]["file_id"]
        file_b = self.upload("传感器实验.docx")["data"]["file_id"]
        a = self.chat("光谱分析只查格式，稍后给稿", scope=(FORMAT,), missing=("file",))["paper_tasks"][0]
        self.term_failures = 1
        first_b = self.chat("另做传感器实验的术语检查", selected=file_b, scope=(TERMS,), calls=((TERMS, {}),),
                            expected_writes=(TERMS,), status="partial",
                            paper_route={"action": "new", "task_id": None, "quote": ""})
        b = next(task for task in first_b["paper_tasks"] if task["task_id"] != a["task_id"])
        self.assertEqual(b["file_id"], file_b)
        headers = {"X-Agent-Conversation": self.conversation}
        chooser = f"/api/agent/conversations/{self.conversation}/paper-task-selection"
        context = self.client.put("/api/agent/current-file", json={"file_id": file_b}, headers=headers)
        self.assertEqual(context.status_code, 200, context.json)

        with patch("agent.dynamic_service.call_paper_task_route", side_effect=AssertionError("ambiguous reference must not guess")) as router:
            ambiguous = self.send("继续刚才那个", selected=file_b, contextual=True).json
            router.assert_not_called()
        self.assertEqual(ambiguous["clarification"]["missing_slots"], ["task_selection"])
        self.assertEqual(ambiguous["paper_tasks"], [a, b])
        self.assertEqual(self.checks, [(TERMS, file_b)])

        a_route = {"action": "resume", "task_id": a["task_id"], "quote": "光谱分析"}
        missing = self.chat("继续光谱分析的格式检查", selected=file_b, contextual=True,
                            scope=(FORMAT,), continuation=True, missing=("file",), paper_route=a_route)
        self.assertEqual(self.payload["available_files"], [])
        self.assertEqual(self.payload["context"]["task_reference"]["paper_task_id"], a["task_id"])
        self.assertIsNone(self.payload["context"]["last_result_summary"])
        self.assertIsNone(self.payload["result_reference"])
        self.assertEqual([row["user"] for row in self.payload["context"]["relevant_task_turns"]], ["光谱分析只查格式，稍后给稿"])
        self.assertEqual(missing["paper_tasks"], [a, b])
        finished = self.chat("光谱分析用这份，继续原检查", selected=file_a, scope=(FORMAT,), continuation=True,
                             calls=((FORMAT, {}),), expected_writes=(FORMAT,), evidence=(FORMAT,), paper_route=a_route)
        self.assertEqual(finished["paper_tasks"], [b])
        self.assertEqual(AgentTaskStore().get_task(finished["task_id"], 1)["plan"]["paper_task_id"], a["task_id"])

        self.client = self.app.test_client()
        self.client.get("/test-login/1")
        self.assertEqual(self.client.get("/api/agent/conversations", query_string={"active_id": self.conversation}).json
                         ["data"]["paper_tasks"], [b])
        self.assertEqual(self.client.put("/api/agent/current-file", json={"file_id": file_b}, headers=headers).status_code, 200)
        saved = self.chat("光谱分析之前的标题格式查出了什么", kind="result_followup",
                          calls=((DETAILS, {"section": "format_issues", "module": "Title", "limit": 1, "offset": 0}),),
                          history_quote="光谱分析", evidence=(DETAILS,), selected=file_b, contextual=True)
        self.assertEqual(saved["paper_tasks"], [b])
        self.assertEqual(saved["tool_result"]["detail_pages"][0]["source"]["task_id"], finished["task_id"])
        self.assertEqual(self.checks, [(TERMS, file_b), (FORMAT, file_a)])
        self.assertEqual(self.client.get("/api/agent/current-file", headers=headers).json["data"]["current_file"]["file_id"], file_b)

        self.assertEqual(self.client.post(chooser, json={"task_id": b["task_id"]}).status_code, 200)
        resumed = self.chat("继续传感器实验", selected=file_b, contextual=True, paper_task_id=b["task_id"], scope=(TERMS,),
                            continuation=True, calls=((TERMS, {}),), expected_writes=(TERMS,), evidence=(TERMS,))
        self.assertEqual(resumed["paper_tasks"], [])
        self.assertEqual(self.checks, [(TERMS, file_b), (FORMAT, file_a), (TERMS, file_b)])

    def test_explicit_task_attachment_survives_refresh_without_accepting_stale_context(self):
        file_a = self.upload("光谱分析.docx")["data"]["file_id"]
        file_b = self.upload("传感器实验.docx")["data"]["file_id"]
        task = self.chat("光谱分析只查格式", scope=(FORMAT,), missing=("file",))["paper_tasks"][0]
        task_id = task["task_id"]
        headers = {"X-Agent-Conversation": self.conversation}
        staged = {"file_id": file_a, "paper_task_id": task_id}
        self.assertEqual(self.client.put("/api/agent/current-file", json=staged, headers=headers).status_code, 400)
        choose = self.client.post(f"/api/agent/conversations/{self.conversation}/paper-task-selection", json={"task_id": task_id})
        self.assertEqual(choose.status_code, 200)
        self.assertEqual(self.client.put("/api/agent/current-file", json=staged, headers=headers).status_code, 200)
        self.client = self.app.test_client()
        self.client.get("/test-login/1")
        outdated = self.send("继续这个待办", selected=file_b, contextual=True, paper_task_id=task_id).json
        self.assertEqual(outdated["routed_by"], "dynamic_file_guard")
        self.assertEqual(outdated["paper_tasks"], [task])
        self.assertEqual(self.checks, [])
        self.assertIsNone(self.payload)
        completed = self.chat("继续这个待办", selected=file_a, contextual=True, paper_task_id=task_id,
                              scope=(FORMAT,), continuation=True, calls=((FORMAT, {}),), expected_writes=(FORMAT,),
                              evidence=(FORMAT,))
        self.assertEqual(completed["paper_tasks"], [])
        self.assertEqual(self.checks, [(FORMAT, file_a)])

    def test_new_task_does_not_treat_composer_context_as_a_new_attachment(self):
        file_id = self.upload("传感器实验.docx")["data"]["file_id"]
        original = self.chat("光谱分析只查格式", scope=(FORMAT,), missing=("file",))["paper_tasks"][0]
        chosen = self.client.put("/api/agent/current-file", json={"file_id": file_id},
                                 headers={"X-Agent-Conversation": self.conversation})
        self.assertEqual(chosen.status_code, 200)
        reply = self.chat("另外开个术语检查", selected=file_id, contextual=True, scope=(TERMS,), missing=("file",),
                          paper_route={"action": "new", "task_id": None, "quote": ""})
        self.assertEqual(self.payload["available_files"], [])
        self.assertEqual(reply["paper_tasks"][0], original)
        self.assertIsNone(reply["paper_tasks"][1]["file_id"])
        self.assertEqual(self.checks, [])

    def test_demo_can_open_a_second_task_with_empty_history_defaults(self):
        a = self.chat("光谱分析稿先查格式，Word 等会儿补。", scope=(FORMAT,), missing=("file",))["paper_tasks"][0]
        message = "另开一项，传感器实验稿只查术语，文件也稍后给"
        self.paper_route = {"action": "new", "task_id": None, "quote": ""}
        self.model = ScriptedModel({"kind": "check", "goal": "传感器实验稿术语检查",
                                    "scope_source": "current_message", "scope_quote": "只查术语", "requested_checks": [TERMS],
                                    "history_quote": "", "history_action": None, "history_continue": False}, (), {
            "action": "clarify", "answer": "请补传感器实验稿的 Word。", "reply_kind": "conversation",
            "missing_slots": ["file"], "requested_checks": [TERMS], "evidence_tools": [],
        })
        reply = self.send(message).json
        self.assertEqual(reply["status"], "awaiting_input")
        self.assertEqual(reply["paper_tasks"][0], a)
        self.assertEqual(len(reply["paper_tasks"]), 2)
        self.assertEqual(reply["paper_tasks"][1]["checks"], [TERMS])
        self.assertEqual(reply["paper_tasks"][1]["missing_slots"], ["file"])
        self.assertEqual(len(self.model.invocations), 2)
        self.assertEqual(self.checks, [])

    def test_history_reads_older_paper_after_context_window_and_pages_exact_run(self):
        old_id = self.upload("流体实验.docx")["data"]["file_id"]
        new_id = self.upload("空间通信.docx")["data"]["file_id"]
        first = self.chat("查流体实验的格式", selected=old_id, scope=(FORMAT,), calls=((FORMAT, {}),),
                          expected_writes=(FORMAT,), evidence=(FORMAT,))
        self.chat("查空间通信的格式", selected=new_id, scope=(FORMAT,), calls=((FORMAT, {}),),
                  expected_writes=(FORMAT,), evidence=(FORMAT,))
        for _ in range(7):
            self.chat("插入一轮非检测对话", kind="conversation")
        self.client = self.app.test_client()
        self.client.get("/test-login/1")

        def read(message, *, offset, **target):
            result = self.chat(message, kind="result_followup",
                calls=((DETAILS, {"section": "format_issues", "module": "Title", "offset": offset, "limit": 1}),),
                evidence=(DETAILS,), **target)
            page = result["tool_result"]["detail_pages"][0]
            self.assertEqual(page["file_id"], old_id)
            self.assertEqual(page["history_ref"], history_code(first["task_id"]))
            self.assertEqual(page["source"]["task_id"], first["task_id"])
            self.assertEqual(page["offset"], offset)
            return page

        self.assertEqual(read("流体实验那份当时查出什么问题", offset=0, history_quote="流体实验那份")["next_offset"], 1)
        self.assertIsNone(read("接着看历史结果的下一页", offset=1, history_continue=True)["next_offset"])
        self.assertEqual(self.payload["context"]["last_result_summary"]["file_id"], new_id)
        self.assertEqual(self.checks, [(FORMAT, old_id), (FORMAT, new_id)])

    def test_rechecked_history_asks_for_number_and_does_not_cross_conversation(self):
        file_id = self.upload("复合材料实验.docx")["data"]["file_id"]
        first, second = [
            self.chat("查格式", selected=file_id, scope=(FORMAT,), calls=((FORMAT, {}),),
                      expected_writes=(FORMAT,), evidence=(FORMAT,))
            for _ in range(2)]
        self.model = ScriptedModel({"kind": "result_followup", "goal": "history", "requested_checks": [],
            "scope_source": "unspecified", "scope_quote": "", "history_quote": "复合材料实验"}, [], {})
        ambiguous = self.send("复合材料实验之前有哪些问题").json
        self.assertEqual(ambiguous["status"], "awaiting_input")
        self.assertIsNone(ambiguous["pending_task"])
        for run in (first, second):
            self.assertIn(history_code(run["task_id"]), ambiguous["answer"])
        self.assertEqual(self.reads, [])
        decision = {"action": "reply", "answer": "原记录。", "reply_kind": "tool_result",
                    "evidence_tools": [DETAILS], "missing_slots": [], "requested_checks": []}
        self.model = ScriptedModel({}, [(DETAILS, {"section": "format_issues", "limit": 1})], decision)
        self.model.interpreted = True
        selected = self.send(history_code(first["task_id"])).json
        self.assertEqual(selected["status"], "completed")
        self.assertEqual(selected["tool_result"]["detail_pages"][0]["source"]["task_id"], first["task_id"])

        new = self.conversations.create(1, "student")
        denied = self.send(history_code(first["task_id"]), conversation=new).json
        self.assertEqual(denied["status"], "awaiting_input")
        self.assertEqual(self.payload["result_history"], [])
        self.assertEqual(len(self.reads), 1)
        self.assertEqual(len(self.checks), 2)

    def test_history_read_grant_is_for_exact_run_file_and_check_only(self):
        from agent.dynamic_access import authorize_tool

        file_id = self.upload("old.docx")["data"]["file_id"]
        first = self.chat("查格式", selected=file_id, scope=(FORMAT,), calls=((FORMAT, {}),),
                          expected_writes=(FORMAT,), evidence=(FORMAT,))
        message = f"查看历史 {history_code(first['task_id'])}"
        self.chat(message, kind="result_followup", calls=((DETAILS, {"section": "format_issues"}),), evidence=(DETAILS,))
        grant = self.history_lookups[-1]["read_grant"]
        good = self.details(file_id, grant=grant, history_run_id=first["task_id"])
        self.assertEqual(good.json["data"]["source"]["task_id"], first["task_id"])
        for target, section, run in ((file_id + 1, "format_issues", first["task_id"]),
                                      (file_id, "term_pairs", first["task_id"]),
                                      (file_id, "format_issues", "another-run")):
            self.assertEqual(self.details(target, section, grant, history_run_id=run).status_code, 403)
        with self.assertRaises(ValueError):
            authorize_tool(grant, FORMAT, file_id)
        tampered = self.app.test_client().post("/api/agent/internal/result-history",
            json={"message": "Different message", "grant": self.payload["tool_grant"]},
            headers={"X-Agent-Internal-Token": os.getenv("AGENT_INTERNAL_TOKEN")})
        self.assertEqual(tampered.status_code, 403)

    def test_history_orders_runs_beyond_preview_and_preserves_ambiguity_without_order(self):
        old_id = self.upload("热流实验.docx")["data"]["file_id"]
        filler_id = self.upload("其它样本.docx")["data"]["file_id"]
        first = self.chat("热流实验查格式", selected=old_id, scope=(FORMAT,), calls=((FORMAT, {}),),
                          expected_writes=(FORMAT,), evidence=(FORMAT,))
        self.seed_history_runs(filler_id, 34)
        last = self.chat("热流实验再查一次格式", selected=old_id, scope=(FORMAT,), calls=((FORMAT, {}),),
                         expected_writes=(FORMAT,), evidence=(FORMAT,))
        with AgentTaskStore()._connect() as database:
            database.execute("UPDATE agent_tool_runs SET updated_at=updated_at+3600 WHERE task_id=?", (first["task_id"],))

        def read(message, expected_run, offset=0, **choice):
            answer = self.chat(message, kind="result_followup", evidence=(DETAILS,),
                calls=((DETAILS, {"section": "format_issues", "module": "Title", "offset": offset, "limit": 1}),),
                **choice)
            self.assertEqual(answer["tool_result"]["detail_pages"][0]["source"]["task_id"], expected_run["task_id"])

        read("热流实验第一次的格式问题", first, history_quote="热流实验",
             history_order="first", history_order_quote="第一次", history_action=FORMAT)
        self.assertTrue(self.payload["result_history_limited"])
        self.assertNotIn(first["task_id"], {row["run_id"] for row in self.payload["result_history"]})
        read("继续读这轮下一条", first, offset=1, history_continue=True)
        read("热流实验最近一次的格式问题", last, history_quote="热流实验",
             history_order="latest", history_order_quote="最近一次", history_action=FORMAT)
        self.model = ScriptedModel({"kind": "result_followup", "goal": "history", "requested_checks": [],
            "scope_source": "unspecified", "scope_quote": "", "history_quote": "热流实验"}, [], {})
        ambiguous = self.send("热流实验当时有哪些问题").json
        self.assertEqual(ambiguous["status"], "awaiting_input")
        for run in (first, last):
            self.assertIn(history_code(run["task_id"]), ambiguous["answer"])
        self.assertEqual(self.checks, [(FORMAT, old_id), (FORMAT, old_id)])
        self.assertEqual(len(self.reads), 3)

    def test_cross_conversation_reference_reads_only_selected_run_without_changing_current_task(self):
        from agent.dynamic_access import authorize_tool

        a = self.upload("信号实验.docx")["data"]["file_id"]
        b = self.upload("材料记录.docx")["data"]["file_id"]
        original = self.chat("检查信号实验的格式", selected=a, scope=(FORMAT,), calls=((FORMAT, {}),),
                             expected_writes=(FORMAT,), evidence=(FORMAT,))
        later = self.chat("再查一次信号实验的格式", selected=a, scope=(FORMAT,), calls=((FORMAT, {}),),
                          expected_writes=(FORMAT,), evidence=(FORMAT,))
        target = self.conversations.create(1, "student")
        pending = self.chat("这篇先放进待办", conversation=target, selected=b, missing=("task_type",))["paper_tasks"]
        before = self.conversations.get(1, "student", target)["state"]
        records = self.client.get(f"/api/agent/conversations/{target}/reference-results",
                                  query_string={"q": "信号"}).json["data"]["items"]
        self.assertEqual([row["run_id"] for row in records], [later["task_id"], original["task_id"]])
        reference = {"conversation_id": self.conversation, "run_id": original["task_id"]}
        for offset in (0, 1):
            result = self.chat("请解读引用的检测结果，标题具体哪里错了", conversation=target, history_reference=reference,
                               kind="result_followup", calls=((DETAILS, {
                                   "section": "format_issues", "offset": offset, "limit": 1}),),
                               evidence=(DETAILS,))
            self.assertTrue(result["read_only_reference"])
            self.assertEqual(result["paper_tasks"], pending)
            self.assertEqual(self.conversations.get(1, "student", target)["state"], before)
            page = result["tool_result"]["detail_pages"][0]
            self.assertEqual(page["source"]["task_id"], original["task_id"])
            self.assertEqual(page["module"], "Title")
            self.assertEqual(page["external_reference"], reference)
        progress = self.client.get(f"/api/agent/requests/{result['request_id']}",
                                   headers={"X-Agent-Conversation": target})
        self.assertTrue(progress.json["read_only_reference"])
        self.assertEqual(self.conversations.get(1, "student", target)["state"], before)
        grant = self.payload["tool_grant"]
        self.assertEqual(self.details(a, grant=grant, history_run_id=later["task_id"]).status_code, 403)
        with self.assertRaises(ValueError):
            authorize_tool(grant, FORMAT, a)
        self.chat("聊个别的", conversation=target, kind="conversation",
                  paper_route={"action": "other", "task_id": None, "quote": ""})
        self.assertEqual(self.payload["result_history"], [])
        self.assertEqual(self.payload["available_files"][0]["file_id"], b)
        self.assertNotIn("external_history_reference", self.payload)

    def test_reference_rejects_wrong_owner_wrong_origin_and_new_execution(self):
        a = self.upload("引用原件.docx")["data"]["file_id"]
        original = self.chat("查格式", selected=a, scope=(FORMAT,), calls=((FORMAT, {}),),
                             expected_writes=(FORMAT,), evidence=(FORMAT,))
        target = self.conversations.create(1, "student")
        reference = {"conversation_id": self.conversation, "run_id": original["task_id"]}
        forbidden = self.send("引用不存在于这个来源的运行", conversation=target,
                              history_reference={**reference, "conversation_id": target})
        self.assertEqual(forbidden.status_code, 404)
        self.assertEqual(self.send("附一份新文件", conversation=target, upload=True, history_reference=reference).status_code, 400)
        self.assertEqual(self.send("选一份现有文件", conversation=target, selected=a, history_reference=reference).status_code, 400)
        self.model = ScriptedModel({"kind": "check", "goal": "重新查格式", "requested_checks": [FORMAT],
            "scope_source": "current_message", "scope_quote": "重新查格式"}, [], {})
        blocked = self.send("重新查格式", conversation=target, history_reference=reference).json
        self.assertEqual(blocked["status"], "awaiting_input")
        self.assertTrue(blocked["read_only_reference"])
        self.assertEqual(self.checks, [(FORMAT, a)])
        self.assertEqual(self.reads, [])
        self.assertEqual(self.conversations.get(1, "student", target)["state"], "{}")
        self.client.get("/test-login/2")
        other_target = self.conversations.create(2, "student")
        self.assertEqual(self.client.get(f"/api/agent/conversations/{other_target}/reference-results").json["data"]["items"], [])
        self.assertEqual(self.send("试图打开他人历史", conversation=other_target, history_reference=reference).status_code, 404)
        self.assertEqual(self.conversations.messages(2, "student", other_target), [])
        self.client.get("/test-login/1")
        removed = self.client.delete(f"/api/agent/conversations/{self.conversation}",
                                     headers={"X-Agent-Conversation": target})
        self.assertEqual(removed.status_code, 200)
        self.assertEqual(self.send("引用已删除的来源", conversation=target, history_reference=reference).status_code, 404)

    def test_chat_proposes_preference_without_saving_or_deleting_it(self):
        api = "/api/agent/preferences"
        for action, message, stored in (("enable_priority_three", "请记住：以后解读检测结果先列三项建议。", None),
                                        ("clear_priority_three", "请删除先列三项建议的偏好。", "priority_three")):
            if stored:
                self.client.put(api, json={"result_style": stored})
            self.model = ScriptedModel({"kind": "conversation", "goal": "Preference",
                "requested_checks": [], "scope_source": "unspecified", "scope_quote": "",
                "preference_request": action, "preference_quote": message}, [], {})
            response = self.send(message).json
            self.assertEqual(response["tool_result"]["preference_proposal"], action)
            self.assertFalse(self.model.finished)
            self.assertEqual(self.client.get(api).json["data"]["result_style"], stored)
        self.assertEqual(self.checks, [])

    def test_model_cannot_promote_a_one_turn_request_to_saved_preference(self):
        message = "这次解读结果先列三项修改建议。"
        forged = {"kind": "conversation", "goal": "Make a durable preference",
                  "requested_checks": [], "scope_source": "unspecified", "scope_quote": "",
                  "preference_request": "enable_priority_three", "preference_quote": message}
        self.model = ScriptedModel(forged, [], forged)
        response = self.send(message).json
        self.assertEqual(response["error_code"], "invalid_turn_state")
        self.assertNotIn("preference_proposal", response["tool_result"])
        self.assertIsNone(self.client.get("/api/agent/preferences").json["data"]["result_style"])
        self.assertEqual(self.checks, [])
        self.assertEqual(self.reads, [])

    def test_confirmed_preference_crosses_conversations_only_for_result_presentation(self):
        self.client.put("/api/agent/preferences", json={"result_style": "priority_three"})
        first = self.upload("旧检测.docx")["data"]["file_id"]
        original = self.chat("查旧稿格式", selected=first, scope=(FORMAT,), calls=((FORMAT, {}),),
                             expected_writes=(FORMAT,), evidence=(FORMAT,))
        self.assertNotIn("apply_answer_preference", [row["action"] for row in original["execution_trace"]])
        target = self.conversations.create(1, "student")
        response = self.chat("解读这条结果", conversation=target, kind="result_followup",
            history_reference={"conversation_id": self.conversation, "run_id": original["task_id"]},
            calls=((DETAILS, {"section": "format_issues"}),), evidence=(DETAILS,))
        self.assertEqual(self.payload["available_files"], [])
        self.assertEqual(self.payload["allowed_checks"], [])
        self.assertEqual(response["tool_result"]["detail_pages"][0]["source"]["task_id"], original["task_id"])
        self.assertIn("apply_answer_preference", [row["action"] for row in response["execution_trace"]])
        def has_style(invocation):
            contents = [item.get("content", "") if isinstance(item, dict) else getattr(item, "content", "")
                        for item in invocation.get("messages", [])]
            return any('"answer_style":' in str(content) for content in contents)

        self.assertFalse(has_style(self.model.invocations[0]))
        self.assertTrue(has_style(self.model.invocations[1]))
        self.assertEqual(self.conversations.get(1, "student", target)["state"], "{}")
        self.chat("聊一个新话题", conversation=target, kind="conversation")
        self.assertEqual(self.payload["result_history"], [])
        self.assertEqual(self.payload["available_files"], [])
        self.assertFalse(self.payload["context"]["last_result_summary"])
        self.assertFalse(has_style(self.model.invocations[1]))
        self.client.delete("/api/agent/preferences")
        followup = self.chat("解读这条结果", conversation=target, kind="result_followup",
            history_reference={"conversation_id": self.conversation, "run_id": original["task_id"]},
            calls=((DETAILS, {"section": "format_issues"}),), evidence=(DETAILS,))
        self.assertNotIn("apply_answer_preference", [row["action"] for row in followup["execution_trace"]])
        self.assertEqual(self.checks, [(FORMAT, first)])

    def test_bound_task_cannot_be_resumed_with_another_attachment(self):
        a = self.chat("帮我检查 A", upload=True, missing=("task_type",))["paper_tasks"][0]
        self.paper_route = {"action": "resume", "task_id": a["task_id"], "quote": "A"}
        reply = self.send("继续 A", upload=True).json
        self.assertEqual(reply["routed_by"], "paper_task_selection")
        self.assertFalse(reply["file_received"])
        self.assertEqual(reply["paper_tasks"], [a])
        self.assertIsNone(self.payload)

    def test_attachment_cannot_change_the_scope_of_an_unbound_task(self):
        from agent.dynamic_access import authorize_tool

        a = self.chat("A 只查格式", scope=(FORMAT,), missing=("file",))["paper_tasks"][0]
        self.paper_route = {"action": "resume", "task_id": a["task_id"], "quote": ""}
        message = "先查这份 B 的术语"
        self.model = ScriptedModel({"kind": "check", "goal": message, "scope_source": "current_message",
                                    "scope_quote": message, "requested_checks": [TERMS]}, (), {})
        reply = self.send(message, upload=True).json
        self.assertEqual(reply["routed_by"], "paper_task_selection")
        self.assertEqual(reply["paper_tasks"], [a])
        self.assertEqual(self.checks, [])
        file_id = self.payload["available_files"][0]["file_id"]
        with self.assertRaises(ValueError):
            authorize_tool(self.payload["tool_grant"], TERMS, file_id)


if __name__ == "__main__":
    unittest.main()

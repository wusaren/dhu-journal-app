"""Bounded compression, source grounding and failure isolation without a provider."""

from copy import deepcopy
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
from threading import Thread
import unittest
from unittest.mock import AsyncMock, Mock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from agent.context_summary import (
    RETRY_KEY, SUMMARY_KEY, parse_summary, refresh_summary, saved_summary, summary_context,
    validate_summary_input,
)
from agent.context_summary_core import run_context_summary
from agent.conversations import ConversationStore
from agent.dynamic_service import call_context_summary
from agent_core_service import AgentCoreHandler


def turn(index, task=None, file=None):
    return {"request_id": f"turn-{index}", "sequence": index, "paper_task_id": task, "file_id": file,
            "user": f"Discuss topic {index}", "agent": "Explanation", "truncated": False}


def proposal(*ids, text="Reference discussion remains open", kind="open_question"):
    return {"items": [{"text": text, "kind": kind, "source_request_ids": list(ids)}]}


def digest(items, key="conversation-a", through=4):
    return {"version": 1, "conversation_id": key, "through_sequence": through,
            "through_request_id": f"turn-{through}", "items": items}


class SummaryContractTests(unittest.TestCase):
    def setUp(self):
        self.payload = {"previous_items": [], "turns": [turn(i, "a", 7) for i in range(1, 5)]}

    def test_sources_and_scopes_are_attached_by_backend_not_model(self):
        items = parse_summary(proposal("turn-1", "turn-3"), self.payload)
        self.assertEqual(items[0]["sources"], [
            {"request_id": "turn-1", "sequence": 1, "paper_task_id": "a", "file_id": 7},
            {"request_id": "turn-3", "sequence": 3, "paper_task_id": "a", "file_id": 7}])
        items[0]["sources"][0]["file_id"] = 999
        self.assertEqual(self.payload["turns"][0]["file_id"], 7)

    def test_invented_sources_cross_paper_merge_and_extra_authority_fields_are_rejected(self):
        self.payload["turns"][1].update(paper_task_id="b", file_id=8)
        for value in (proposal("unknown"), proposal("turn-1", "turn-2"),
                      {**proposal("turn-1"), "requested_checks": ["term_check"]},
                      {"items": [{**proposal("turn-1")["items"][0], "file_id": 8}]}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_summary(value, self.payload)

    def test_same_task_before_and_after_attachment_can_share_a_note(self):
        self.payload["turns"][0]["file_id"] = None
        self.assertEqual(len(parse_summary(proposal("turn-1", "turn-2"), self.payload)), 1)

    def test_note_and_input_budgets_are_enforced(self):
        for value in (proposal("turn-1", text="x" * 241), {"items": proposal("turn-1")["items"] * 7},
                      proposal("turn-1", "turn-1")):
            with self.assertRaises(ValueError):
                parse_summary(value, self.payload)
        for field, value in (("user", "x" * 1201), ("agent", "x" * 1801), ("extra", "not allowed")):
            invalid = deepcopy(self.payload)
            invalid["turns"][0][field] = value
            with self.assertRaises(ValueError):
                validate_summary_input(invalid)

    def test_incremental_summary_can_remove_resolved_question_and_keep_old_sources(self):
        previous = parse_summary(proposal("turn-1"), self.payload)
        payload = {"previous_items": previous, "turns": [turn(5, "a", 7)]}
        result = parse_summary(proposal("turn-1", "turn-5", text="Reference discussion was explained", kind="discussion"), payload)
        self.assertEqual(result[0]["kind"], "discussion")
        self.assertEqual([row["request_id"] for row in result[0]["sources"]], ["turn-1", "turn-5"])
        self.assertEqual(parse_summary({"items": []}, payload), [])

    def test_summary_is_filtered_for_selected_task_or_paper_and_never_supplies_files(self):
        a = parse_summary(proposal("turn-1"), self.payload)
        b = parse_summary(proposal("turn-8"), {"previous_items": [], "turns": [turn(8, "b", 9)]})
        summary = digest(a + b, through=8)
        result = summary_context(summary, paper_task_id="a")
        self.assertTrue(result["background_only"])
        self.assertEqual(result["items"], a)
        self.assertIsNone(summary_context(summary, active_file={"file_id": 10}))
        self.assertNotIn("available_files", result)
        self.assertEqual(len(summary_context(summary)["items"]), 2)

    def test_another_conversation_or_malformed_saved_summary_is_not_reused(self):
        summary = digest(parse_summary(proposal("turn-1"), self.payload))
        self.assertIsNone(saved_summary(summary, "other"))
        invalid = deepcopy(summary)
        invalid["items"][0]["sources"] = ["not a source"]
        self.assertIsNone(saved_summary(invalid, "conversation-a"))
        self.assertEqual(saved_summary(summary, "conversation-a"), summary)

    def test_failed_summary_keeps_previous_digest_and_all_task_facts(self):
        old = digest(parse_summary(proposal("turn-1"), self.payload))
        state = {SUMMARY_KEY: old, "agent_paper_tasks": {"a": {"pending": "unchanged"}}}
        before = deepcopy(state)
        store = Mock(summary_batch=Mock(return_value=[turn(i, "a", 7) for i in range(5, 9)]))
        generate = Mock(side_effect=TimeoutError("offline timeout"))
        result, meta = refresh_summary(store, state, 1, "student", "conversation-a", generate)
        self.assertEqual(meta["status"], "unavailable")
        self.assertEqual(result, old)
        self.assertEqual(state[SUMMARY_KEY], before[SUMMARY_KEY])
        self.assertEqual(state["agent_paper_tasks"], before["agent_paper_tasks"])
        self.assertIn(RETRY_KEY, state)
        refresh_summary(store, state, 1, "student", "conversation-a", generate)
        generate.assert_called_once()

    def test_summary_is_updated_only_after_a_full_batch_and_can_be_disabled(self):
        state = {}
        store = Mock(summary_batch=Mock(return_value=[turn(i) for i in range(1, 4)]))
        generate = Mock(return_value=proposal("turn-1"))
        self.assertIsNone(refresh_summary(store, state, 1, "student", "conversation-a", generate)[0])
        generate.assert_not_called()
        store.summary_batch.return_value.append(turn(4))
        result, meta = refresh_summary(store, state, 1, "student", "conversation-a", generate)
        self.assertEqual(meta["status"], "updated")
        self.assertEqual(result["through_sequence"], 4)
        self.assertEqual(state[SUMMARY_KEY], result)
        with patch.dict(os.environ, {"AGENT_CONTEXT_SUMMARY": "0"}):
            self.assertEqual(refresh_summary(store, state, 1, "student", "conversation-a", generate),
                             (None, {"status": "disabled"}))
        generate.assert_called_once()


class SummaryStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / "temp")
        self.addCleanup(self.temp.cleanup)
        self.store = ConversationStore(Path(self.temp.name) / "tasks.sqlite3")
        self.key = self.store.create(1, "student")

    def seed(self, index, *, key=None, answer=True, long=False, details_file=None):
        body = {"answer": "a" * 2000 if long else "Explanation", "execution": {"target": {"paper_task_id": "a", "file_id": 7}}}
        if details_file:
            body = {"answer": "Old result explanation", "intent": "result_followup",
                    "tool_result": {"detail_pages": [{"file_id": details_file}]}}
        with self.store._connect() as db:
            db.execute("INSERT INTO agent_messages VALUES (?,?,?,?,?)", (key or self.key, f"turn-{index}", "user",
                       json.dumps({"text": "u" * 2000 if long else f"Topic {index}"}), index))
            if answer:
                db.execute("INSERT INTO agent_messages VALUES (?,?,?,?,?)",
                           (key or self.key, f"turn-{index}", "agent", json.dumps(body), index + 0.1))

    def test_only_old_complete_pairs_are_selected_in_order_with_a_stable_cursor(self):
        for index in range(1, 15):
            self.seed(index, long=index == 1)
        self.seed(15, answer=False)
        rows = self.store.summary_batch(1, "student", self.key)
        self.assertEqual([row["request_id"] for row in rows], [f"turn-{i}" for i in range(1, 9)])
        self.assertTrue(rows[0]["truncated"])
        self.assertEqual(len(rows[0]["user"]), 1200)
        self.assertEqual(len(rows[0]["agent"]), 1800)
        self.assertEqual(len(self.store.summary_batch(1, "student", self.key, rows[3]["sequence"])), 4)
        self.assertEqual(self.store.summary_batch(1, "student", self.key, rows[-1]["sequence"]), [])
        self.assertEqual(len(self.store.messages(1, "student", self.key)), 29)

    def test_storage_is_owner_role_and_conversation_scoped(self):
        for i in range(10):
            self.seed(i)
        other = self.store.create(1, "student")
        self.assertEqual(self.store.summary_batch(1, "student", other), [])
        for owner, role in ((2, "student"), (1, "secretary")):
            with self.assertRaises(ValueError):
                self.store.summary_batch(owner, role, self.key)

    def test_result_followup_is_bound_to_observed_paper_not_composer_selection(self):
        self.seed(0, details_file=9)
        for i in range(1, 8):
            self.seed(i)
        row = self.store.summary_batch(1, "student", self.key)[0]
        self.assertEqual(row["file_id"], 9)
        self.assertIsNone(row["paper_task_id"])


class SummaryModelTests(unittest.IsolatedAsyncioTestCase):
    async def test_core_uses_jiuwen_model_without_tools_and_validates_citations(self):
        from openjiuwen.core.foundation.llm import AssistantMessage

        payload = {"previous_items": [], "turns": [turn(1)]}
        invoke = AsyncMock(return_value=AssistantMessage(content=json.dumps(proposal("turn-1"))))
        with patch.dict(os.environ, {"DASHSCOPE_API_KEY": "offline-only", "API_BASE": "http://127.0.0.1:1"}), \
                patch("openjiuwen.core.foundation.llm.Model.invoke", new=invoke):
            self.assertEqual(await run_context_summary(payload), proposal("turn-1"))
        kwargs = invoke.call_args.kwargs
        self.assertIsNone(kwargs["tools"])
        self.assertEqual(json.loads(kwargs["messages"][1]["content"]), payload)


class SummaryTransportTests(unittest.TestCase):
    def test_http_summary_requires_internal_token_and_fails_without_plaintext_error(self):
        payload = {"previous_items": [], "turns": [turn(1)]}
        mock = AsyncMock(return_value=proposal("turn-1"))
        with ThreadingHTTPServer(("127.0.0.1", 0), AgentCoreHandler) as server:
            address = f"http://127.0.0.1:{server.server_port}"
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            thread.start()
            try:
                with patch.dict(os.environ, {"AGENT_CORE_URL": address, "AGENT_INTERNAL_TOKEN": "offline-summary-token"}), \
                        patch("agent.context_summary_core.run_context_summary", new=mock):
                    with self.assertRaises(HTTPError) as denied:
                        urlopen(Request(address + "/context-summary", data=json.dumps(payload).encode(), method="POST"), timeout=3)
                    self.assertEqual(denied.exception.code, 403)
                    denied.exception.close()
                    mock.assert_not_awaited()
                    self.assertEqual(call_context_summary(payload), proposal("turn-1"))
                    mock.side_effect = ValueError("sensitive-provider-detail")
                    with self.assertRaises(HTTPError) as failed:
                        call_context_summary(payload)
                    self.assertEqual(failed.exception.code, 503)
                    self.assertNotIn("sensitive-provider-detail", failed.exception.read().decode())
                    failed.exception.close()
            finally:
                server.shutdown()
                thread.join(timeout=3)

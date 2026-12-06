"""Task-focused context stays bounded, attributable and separate from tool grants."""

from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from agent.conversations import ConversationStore
from agent.task_context import build_task_context, detection_page_answer, workspace_snapshot


class TaskContextTests(unittest.TestCase):
    def test_page_answer_is_grounded_in_visible_state_not_a_chat_attachment(self):
        state = dict(kind='conversation', workspace_status_query=True)
        view = dict(area='论文检测', paper='原稿', phase='待开始', selection=['结构合理性'],
                    paper_state='local_selected', start_available=True)
        def answer(**changes):
            return detection_page_answer(state, {'workspace': {**view, **changes}})
        self.assertIn('无需再向聊天框上传', answer())
        self.assertIn('原稿', answer(paper_state='saved'))
        self.assertNotIn('点击', answer(phase='检测中', start_available=False))
        self.assertIn('还没有选择论文', answer(phase='待选论文', paper='', paper_state='none', start_available=False))
        self.assertIsNone(answer(area='写作指导'))
        self.assertIsNone(detection_page_answer({**state, 'kind':'check'}, {'workspace':view}))
        self.assertIsNone(detection_page_answer({**state, 'knowledge_query':True}, {'workspace':view}))

    def test_page_selection_is_bounded_display_data_not_a_task_or_grant(self):
        raw = {'area': '论文检测', 'phase': '待开始', 'paper': 'A' * 200,
               'selection': ['结构合理性'] * 20, 'role': 'secretary', 'file_id': 7,
               'requested_checks': ['structure_check'], 'run': True}
        view = workspace_snapshot(raw)
        self.assertEqual(set(view), {'area', 'phase', 'paper', 'selection'})
        self.assertEqual((len(view['paper']), len(view['selection'])), (120, 12))
        self.assertIsNone(workspace_snapshot({'area': 'invalid'}))
        result = build_task_context({'page_context': {'workspace': view}})
        self.assertIsNone(result['pending_task'])
        self.assertIsNone(result['task_reference'])

    def setUp(self):
        self.pending = {"task_kind": "paper_check", "goal": "Paper A format only",
                        "requested_checks": ["format_check"], "missing_slots": ["file"]}
        self.task = {"pending": self.pending, "file": None, "status": "awaiting_input"}
        self.source = {"pending_task": None, "recent_turns": [], "page_context": {},
                       "last_result_summary": {"file_id": 7, "title": "Paper B"},
                       "last_file_id": 7, "last_file_title": "Paper B", "recent_files": [{"file_id": 7}]}

    def test_saved_task_overrides_recent_task_and_does_not_mutate_storage(self):
        before = deepcopy(self.task)
        result = build_task_context(self.source, pending_task={"goal": "Paper B"},
                                    paper_task_id="task-a", paper_task=self.task)
        self.assertEqual(result["pending_task"], self.pending)
        self.assertEqual(result["task_reference"], {"paper_task_id": "task-a", "status": "awaiting_input", "file": None})
        result["pending_task"]["requested_checks"].append("term_check")
        result["page_context"]["other"] = True
        self.assertEqual(self.task, before)
        self.assertEqual(self.source["page_context"], {})
        for key in ("last_file_id", "last_file_title", "recent_files", "available_files"):
            self.assertNotIn(key, result)

    def test_retrieved_task_turns_reserve_space_without_exceeding_six_turns(self):
        self.source["recent_turns"] = [{"user": f"chat-{i}", "agent": "short reply"} for i in range(8)]
        archived = [{"request_id": f"old-{i}", "user": "u" * 150 + str(i), "agent": str(i) + "a" * 250}
                    for i in range(3)]
        result = build_task_context(self.source, paper_task_id="task-a", paper_task=self.task, task_turns=archived)
        self.assertEqual([row["request_id"] for row in result["relevant_task_turns"]], ["old-1", "old-2"])
        self.assertEqual([row["user"] for row in result["recent_turns"]], [f"chat-{i}" for i in range(4, 8)])
        for row in result["relevant_task_turns"]:
            self.assertEqual(len(row["user"]), 120)
            self.assertEqual(len(row["agent"]), 180)
        self.assertEqual(len(self.source["recent_turns"]), 8)

    def test_recent_duplicates_are_not_added_twice(self):
        self.source["recent_turns"] = [{"user": "same", "agent": "reply"}]
        result = build_task_context(self.source, paper_task_id="task-a", paper_task=self.task,
                                    task_turns=[{"request_id": "old", "user": "same", "agent": "reply"}])
        self.assertEqual(result["relevant_task_turns"][0]["request_id"], "old")
        self.assertEqual(result["recent_turns"], [])

    def test_task_related_turn_at_recent_boundary_is_not_lost_when_budget_is_reserved(self):
        self.source["recent_turns"] = [{"user": "task question", "agent": "task answer"}] + [
            {"user": f"chat-{i}", "agent": "short reply"} for i in range(5)]
        result = build_task_context(self.source, paper_task_id="task-a", paper_task=self.task,
            task_turns=[{"user": "older task", "agent": "older answer"}, self.source["recent_turns"][0]])
        self.assertEqual([row["user"] for row in result["relevant_task_turns"]], ["older task", "task question"])
        self.assertEqual(len(result["recent_turns"]), 4)

    def test_unbound_task_does_not_inherit_last_papers_result(self):
        result = build_task_context(self.source, paper_task_id="task-a", paper_task=self.task)
        self.assertIsNone(result["last_result_summary"])
        self.task["file"] = {"file_id": 7, "title": "Paper B"}
        result = build_task_context(self.source, paper_task_id="task-a", paper_task=self.task)
        self.assertEqual(result["last_result_summary"]["file_id"], 7)

    def test_no_task_means_no_retrieval_or_authority_from_history(self):
        result = build_task_context(self.source, task_turns=[{"user": "check both", "agent": "ok"}])
        self.assertIsNone(result["task_reference"])
        self.assertIsNone(result["pending_task"])
        self.assertEqual(result["relevant_task_turns"], [])
        self.assertEqual(result["last_result_summary"]["file_id"], 7)

    def test_new_file_does_not_inherit_another_papers_summary(self):
        result = build_task_context(self.source, active_file={"file_id": 8})
        self.assertIsNone(result["last_result_summary"])
        self.assertEqual(self.source["last_result_summary"]["file_id"], 7)


class TaskTurnStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / "temp")
        self.addCleanup(self.temp.cleanup)
        self.store = ConversationStore(Path(self.temp.name) / "tasks.sqlite3")
        self.key = self.store.create(1, "student")

    def seed(self, request, task, at, *, key=None, catalog_only=False):
        body = {"answer": f"reply-{request}", "paper_tasks": [{"task_id": task}]}
        if not catalog_only:
            body["execution"] = {"target": {"paper_task_id": task}}
        with self.store._connect() as db:
            db.execute("INSERT INTO agent_messages VALUES (?,?,?,?,?)",
                       (key or self.key, request, "user", json.dumps({"text": f"ask-{request}"}), at))
            db.execute("INSERT INTO agent_messages VALUES (?,?,?,?,?)",
                       (key or self.key, request, "agent", json.dumps(body), at + 0.1))

    def test_only_exact_task_execution_in_current_conversation_is_recalled(self):
        other = self.store.create(1, "student")
        self.seed("first", "a", 1)
        self.seed("second", "a", 2)
        self.seed("latest", "a", 3)
        self.seed("other-task", "b", 4)
        self.seed("merely-listed", "a", 5, catalog_only=True)
        self.seed("other-conversation", "a", 6, key=other)
        rows = self.store.task_turns(1, "student", self.key, "a")
        self.assertEqual([row["request_id"] for row in rows], ["second", "latest"])
        self.assertEqual(rows[-1]["user"], "ask-latest")
        self.assertEqual(self.store.task_turns(1, "student", self.key, "unknown"), [])

    def test_account_and_role_are_checked_before_retrieval(self):
        self.seed("private", "a", 1)
        for owner, role in ((2, "student"), (1, "secretary")):
            with self.subTest(owner=owner, role=role), self.assertRaises(ValueError):
                self.store.task_turns(owner, role, self.key, "a")

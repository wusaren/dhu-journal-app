import json
import os
from http.server import ThreadingHTTPServer
from threading import Thread
import unittest
from unittest.mock import AsyncMock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from agent.dynamic_service import call_paper_task_route
from agent.paper_task_routing import run_paper_task_route
from agent.paper_tasks import parse_task_route
from agent_core_service import AgentCoreHandler


class PaperTaskRouteTests(unittest.TestCase):
    def test_letter_label_matches_a_word_but_not_letters_inside_other_words(self):
        payload = {"message": "继续A稿，见附件", "tasks": [
            {"task_id": "aaa", "label": "A稿的格式检查", "goal": "check A format"},
            {"task_id": "bbb", "label": "B稿的术语检查", "goal": "check vocabulary"},
        ]}
        route = {"action": "resume", "task_id": "aaa", "quote": "A"}
        self.assertEqual(parse_task_route(route, payload), route)
        self.assertEqual(parse_task_route({**route, "task_id": "bbb"}, payload)["action"], "clarify")
        payload["tasks"][1]["goal"] = "compare A and B"
        self.assertEqual(parse_task_route(route, payload)["action"], "clarify")

    def test_conflicting_name_and_selected_file_require_clarification(self):
        payload = {"message": "继续 A 论文", "attachment": {"file_id": 9}, "tasks": [
            {"task_id": "aaa", "label": "A 论文", "file_id": 8},
            {"task_id": "bbb", "label": "B 论文", "file_id": 9},
        ]}
        self.assertEqual(parse_task_route({"action": "resume", "task_id": "bbb", "quote": "A 论文"}, payload)["action"], "clarify")

    def test_named_reference_suffix_does_not_invalidate_grounded_paper_name(self):
        tasks = [{"task_id": "aaa", "label": "光谱分析稿先做排版", "file_id": 8},
                 {"task_id": "bbb", "label": "传感器实验稿先核对术语", "file_id": 9}]
        for quote in ("光谱分析那份的排版", "光谱分析那项", "光谱分析的那一篇"):
            payload = {"message": "先处理" + quote + "。", "tasks": tasks}
            route = {"action": "resume", "task_id": "aaa", "quote": quote}
            self.assertEqual(parse_task_route(route, payload), route)
            self.assertEqual(parse_task_route({**route, "task_id": "bbb"}, payload)["action"], "clarify")
            self.assertEqual(parse_task_route(route, {**payload, "attachment": {"file_id": 9}})["action"], "clarify")
            duplicate = {**tasks[1], "label": "光谱分析的另一轮"}
            self.assertEqual(parse_task_route(route, {**payload, "tasks": [tasks[0], duplicate]})["action"], "clarify")
            with self.assertRaises(ValueError):
                parse_task_route(route, {**payload, "message": "继续那个"})

    def test_generic_or_compound_reference_cannot_create_named_evidence(self):
        tasks = [{"task_id": "aaa", "label": "前面说的那份：光谱分析"},
                 {"task_id": "bbb", "label": "传感器实验稿先核对术语"}]
        for quote in ("前面说的那份", "光谱分析那份的排版和传感器实验", "材料那份"):
            payload = {"message": "接着处理" + quote, "tasks": tasks}
            route = {"action": "resume", "task_id": "aaa", "quote": quote}
            self.assertEqual(parse_task_route(route, payload)["action"], "clarify")

    def test_model_guess_with_no_unique_evidence_is_not_accepted(self):
        target = {"task_id": "aaa", "label": "隔声试验稿", "file_id": 8}
        other = {"task_id": "bbb", "label": "湿度记录稿", "file_id": 9}
        payload = {"message": "我想把先前那份接下去", "tasks": [target, other], "active_task_id": "aaa"}
        resume = {"action": "resume", "task_id": "aaa", "quote": ""}
        self.assertEqual(parse_task_route(resume, payload)["action"], "clarify")
        self.assertEqual(parse_task_route(resume, {**payload, "attachment": {"file_id": 8}}), resume)
        self.assertEqual(parse_task_route(resume, {**payload, "tasks": [target]}), resume)

    def test_http_route_requires_internal_token(self):
        route = {"action": "new", "task_id": None, "quote": "开始另一项"}
        payload = {"message": "开始另一项", "tasks": []}
        mock = AsyncMock(return_value=route)
        with ThreadingHTTPServer(("127.0.0.1", 0), AgentCoreHandler) as server:
            address = f"http://127.0.0.1:{server.server_port}"
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            thread.start()
            try:
                with patch.dict(os.environ, {"AGENT_CORE_URL": address, "AGENT_INTERNAL_TOKEN": "test-route-token"}), \
                        patch("agent.paper_task_routing.run_paper_task_route", new=mock):
                    request = Request(address + "/paper-task-route", data=json.dumps(payload).encode(), method="POST")
                    with self.assertRaises(HTTPError) as denied:
                        urlopen(request, timeout=3)
                    self.assertEqual(denied.exception.code, 403)
                    denied.exception.close()
                    mock.assert_not_awaited()
                    self.assertEqual(call_paper_task_route(payload), route)
                    mock.assert_awaited_once_with(payload)
            finally:
                server.shutdown()
                thread.join(timeout=3)


class PaperTaskModelInputTests(unittest.IsolatedAsyncioTestCase):
    async def test_routing_model_gets_candidates_but_not_active_task_hint(self):
        from openjiuwen.core.foundation.llm import AssistantMessage

        payload = {"message": "帮我接着核对编号 #bbb 对应的稿件", "active_task_id": "aaa",
                   "tasks": [{"task_id": "aaa", "label": "隔声试验稿"}, {"task_id": "bbb", "label": "湿度记录稿"}],
                   "attachment": {"filename": "review.docx"}}
        route = {"action": "resume", "task_id": "bbb", "quote": "#bbb"}
        invoke = AsyncMock(return_value=AssistantMessage(content=json.dumps(route)))
        with patch.dict(os.environ, {"DASHSCOPE_API_KEY": "offline-fixture", "API_BASE": "http://127.0.0.1:1"}), \
                patch("openjiuwen.core.foundation.llm.Model.invoke", new=invoke):
            self.assertEqual(await run_paper_task_route(payload), route)
        model_input = json.loads(invoke.call_args.kwargs["messages"][1]["content"])
        self.assertEqual(model_input, {"task_context": {"tasks": payload["tasks"], "attachment": payload["attachment"]},
                                       "current_utterance": payload["message"]})

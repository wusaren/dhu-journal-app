import json
import os
import types
import unittest
from unittest.mock import AsyncMock, patch

from agent.dynamic_core import run_dynamic_agent
from agent.result_details import build_details_page


FORMAT = {"success": True, "data": {"summary": {"total_checks": 5, "failed_checks": 1}, "results": {
    "Title": {"checks": {"font": {"ok": False, "messages": ["标题未居中。", "标题字号为 12 pt。"]}}}}}}
OVERCLAIM = "可以查看论文原文片段和准确页码。"


class DetectorReplyGuardTests(unittest.IsolatedAsyncioTestCase):
    async def run_turn(self, answer, *, revised=None, rewrite_error=None, details=False):
        calls, detail_calls = [], []
        llm = AsyncMock(return_value=types.SimpleNamespace(content=json.dumps({"answer": revised})), side_effect=rewrite_error)
        message = "给我标题原文和准确页码" if details else "只检查格式"
        file = {"file_id": 7, "title": "synthetic"}
        data = {"message": message, "role": "student", "context": {}, "allowed_checks": ["format_check"],
                "available_files": [] if details else [file], "result_reference": file}
        action = "get_result_details" if details else "format_check"
        frame = {"kind": "result_followup" if details else "check", "goal": message,
                 "scope_source": "unspecified" if details else "current_message", "scope_quote": "" if details else message,
                 "requested_checks": [] if details else ["format_check"]}

        def tool_caller(name, file_id):
            calls.append((name, file_id))
            return FORMAT

        def detail_caller(file_id, section, module, offset, limit):
            detail_calls.append((file_id, section, module, offset, limit))
            return build_details_page(FORMAT, section, module, offset, limit, {"file_id": file_id, "task_id": "original"})

        def build(run, key):
            run.llm = types.SimpleNamespace(invoke=llm)

            async def dispatch(request):
                if details:
                    await run.get_result_details("format_issues", "Title", limit=1)
                else:
                    await run.check("format_check", 7)
                return {"result_type": "answer", "output": json.dumps({"action": "reply", "answer": answer,
                    "reply_kind": "tool_result", "evidence_tools": [action], "missing_slots": [], "requested_checks": []})}

            return types.SimpleNamespace(card=types.SimpleNamespace(id="detector-reply-test"), invoke=AsyncMock(side_effect=dispatch),
                                         clear_session=AsyncMock()), []

        with patch.dict(os.environ, {"DASHSCOPE_API_KEY": "offline-only"}), \
                patch("agent.dynamic_core.build_react_agent", side_effect=build), \
                patch("agent.dynamic_core.interpret_turn", new=AsyncMock(return_value=frame)):
            result = await run_dynamic_agent(data, tool_caller, detail_caller=detail_caller)
        self.assertEqual(result["status"], "completed", result)
        self.assertTrue(result["success"], result)
        self.assertEqual(calls, [] if details else [("format_check", 7)])
        self.assertEqual(detail_calls, [(7, "format_issues", "Title", 0, 1)] if details else [])
        return result, llm

    async def test_bad_count_and_unsupported_access_are_rewritten_once_without_tools(self):
        correct = "共检查 5 项规则，1 项未通过。只能查看已保存的诊断说明。"
        result, llm = await self.run_turn("共检查 2 项规则，2 项未通过。" + OVERCLAIM, revised=correct)
        self.assertEqual(result["answer"], correct)
        self.assertEqual(result["tool_result"]["format_check"], FORMAT)
        llm.assert_awaited_once()
        self.assertIsNone(llm.call_args.kwargs["tools"])
        self.assertIn("JSON", llm.call_args.kwargs["messages"][0]["content"])
        issues = next(row["issues"] for row in result["execution_trace"] if row["action"] == "repair_detector_reply")
        self.assertEqual(set(issues), {"incorrect_total_checks", "incorrect_failed_checks", "unsupported_paper_access"})

    async def test_second_bad_answer_uses_actual_page_and_never_redetects(self):
        result, llm = await self.run_turn(OVERCLAIM, revised="不能提供原文。请打开原稿，在第一页手动查看标题。", details=True)
        llm.assert_awaited_once()
        self.assertIn("标题未居中", result["answer"])
        self.assertIn("不能读取论文原文片段", result["answer"])
        self.assertNotIn("标题字号为 12 pt", result["answer"])
        self.assertEqual(result["tool_result"]["detail_pages"][0]["source"]["task_id"], "original")

    async def test_rewrite_api_failure_preserves_completed_check(self):
        result, llm = await self.run_turn(OVERCLAIM, rewrite_error=RuntimeError("model unavailable"))
        llm.assert_awaited_once()
        self.assertIn("共检查 5 项规则，1 项未通过", result["answer"])
        self.assertEqual(result["tool_result"]["format_check"], FORMAT)

    async def test_supported_pagination_reply_is_not_rewritten(self):
        answer = "本页返回 1 条，共 2 条诊断说明。可以继续分页查看检测说明。"
        result, llm = await self.run_turn(answer, details=True)
        llm.assert_not_awaited()
        self.assertEqual(result["answer"], answer)

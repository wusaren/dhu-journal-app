"""Standalone Jiuwen Core service for the paper agent.

Run this file with Python 3.11 and openjiuwen available on PYTHONPATH. The main
Flask backend can stay on its original Python environment and call this service
over HTTP.
"""

import asyncio
import ast
import json
import hmac
import os
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional
from urllib import request as urlrequest


WORKFLOW_DEFINITIONS = {
    "format_check": {
        "name": "论文格式检查",
        "description": "检查单篇 docx 论文的标题、摘要、正文、图表、公式、参考文献等格式规范。",
    },
    "term_check": {
        "name": "论文术语检查",
        "description": "检测单篇 docx 论文中的学术术语、新术语和术语使用规范性。",
    },
    "paper_check": {
        "name": "论文综合检查",
        "description": "同时执行论文格式检查和术语检查，适合用户笼统要求检查论文问题的场景。",
    },
    "batch_check": {
        "name": "批量论文检测",
        "description": "对多篇 docx 论文进行批量格式检测，生成批次任务和汇总结果。",
    },
    "mineru_extract": {
        "name": "MinerU论文信息提取",
        "description": "对 PDF 论文或期刊文件进行 MinerU 解析，提取论文标题、作者、摘要、图片等信息。",
    },
    "statistics": {
        "name": "论文检测统计查询",
        "description": "查询论文格式检查、批量检测、通过率、批次状态等统计数据。",
    },
}


@dataclass
class RouteResult:
    intent: str
    raw_result: str


class AgentCoreHandler(BaseHTTPRequestHandler):
    server_version = "PaperAgentCore/0.1"

    def do_GET(self):
        if self.path == "/health":
            self._send_json({"success": True, "status": "ok"})
            return
        self._send_json({"success": False, "message": "not found"}, 404)

    def do_POST(self):
        try:
            if self.path in {"/agent-run", "/paper-task-route", "/context-summary", "/writing-advice", "/text-embeddings", "/structure-report-question", "/structure-review", "/writing-advice-question", "/batch-page-question"}:
                token = self.headers.get("X-Agent-Internal-Token", "")
                expected = os.getenv("AGENT_INTERNAL_TOKEN", "dev-agent-internal-token")
                if self.client_address[0] not in {"127.0.0.1", "::1"} or not hmac.compare_digest(token, expected):
                    self._send_json({"success": False, "message": "forbidden"}, 403)
                    return
            if self.path == '/writing-advice' and not 0 < int(self.headers.get('Content-Length', '0')) <= 65536:
                self._send_json({'success': False, 'message': 'Invalid writing guidance request size'}, 413)
                return
            if self.path == '/text-embeddings' and not 0 < int(self.headers.get('Content-Length', '0')) <= 1024 * 1024:
                self._send_json({'success': False, 'message': 'Invalid embedding request size'}, 413)
                return
            if self.path == '/structure-review' and not 0 < int(self.headers.get('Content-Length', '0')) <= 131072:
                self._send_json({'message': 'Invalid structure review size'}, 413)
                return
            payload = self._read_json()
            if self.path == '/structure-review':
                from agent.structure_semantic_core import run_review
                try:
                    self._send_json(asyncio.run(run_review(payload)))
                except Exception:
                    self._send_json({'success': False, 'message': 'Structure review unavailable'}, 503)
                return
            if self.path == '/batch-page-question':
                from agent.batch_workspace import classify
                try:
                    self._send_json(asyncio.run(classify(payload)))
                except Exception:
                    self._send_json({'success': False, 'message': 'Batch question unavailable'}, 503)
                return
            if self.path == '/writing-advice-question':
                from agent.writing_advice_reader import classify
                try:
                    self._send_json(asyncio.run(classify(payload)))
                except Exception:
                    self._send_json({'success':False,'message':'Writing question unavailable'},503)
                return
            if self.path == '/structure-report-question':
                from agent.structure_report_reader import select_evidence
                try:
                    self._send_json(asyncio.run(select_evidence(payload)))
                except Exception:
                    self._send_json({'success': False, 'message': 'Report question unavailable'}, 503)
                return
            if self.path == '/text-embeddings':
                from agent.embedding_core import run_embeddings
                try:
                    result = asyncio.run(run_embeddings(payload))
                except ValueError:
                    self._send_json({'success': False, 'message': 'Invalid embedding request or response'}, 422)
                    return
                except Exception:
                    self._send_json({'success': False, 'message': 'Embedding service unavailable'}, 503)
                    return
                self._send_json(result)
                return
            if self.path == '/writing-advice':
                from agent.writing_advice_contract import EvidenceBasisError, OutlineClosureError, WRITING_MODEL_ERROR_STATUSES
                from agent.writing_advice_core import WritingModelProblem, run_writing_advice
                from agent.writing_chapter_layout import ChapterClaimError
                from agent.writing_outline_work import WorkOutlineError

                try:
                    result = asyncio.run(run_writing_advice(payload))
                except WritingModelProblem as exc:
                    self._send_json({'success': False, 'code': exc.code, 'message': 'Writing model request failed'},
                                    WRITING_MODEL_ERROR_STATUSES[exc.code])
                    return
                except EvidenceBasisError:
                    self._send_json({'success': False, 'code': 'advice_evidence_links',
                                     'message': 'Writing guidance has invalid evidence links'}, 422)
                    return
                except WorkOutlineError as exc:
                    self._send_json({'success': False, 'code': 'advice_work_mismatch',
                                     'missing': exc.missing, 'extra': exc.extra}, 422)
                    return
                except ChapterClaimError:
                    self._send_json({'success': False, 'code': 'advice_chapter_claim',
                                     'message': 'Chapter explanation could not be verified'}, 422)
                    return
                except OutlineClosureError:
                    self._send_json({'success': False, 'code': 'advice_outline_closure',
                                     'message': 'Writing guidance has no complete body outline'}, 422)
                    return
                except ValueError:
                    self._send_json({'success': False, 'message': 'Writing guidance could not be validated'}, 422)
                    return
                except Exception:
                    self._send_json({'success': False, 'message': 'Writing guidance unavailable'}, 503)
                    return
                self._send_json(result)
                return
            if self.path == "/context-summary":
                from agent.context_summary_core import run_context_summary

                try:
                    result = asyncio.run(run_context_summary(payload))
                except Exception:
                    self._send_json({"success": False, "message": "Context summary unavailable"}, 503)
                    return
                self._send_json({"success": True, **result})
                return
            if self.path == "/paper-task-route":
                from agent.paper_task_routing import run_paper_task_route

                try:
                    route = asyncio.run(run_paper_task_route(payload))
                except Exception:
                    self._send_json({"success": False, "message": "Paper task route could not be confirmed"}, 503)
                    return
                self._send_json({"success": True, "route": route})
                return
            if self.path == "/agent-run":
                from agent.dynamic_core import run_dynamic_agent

                result = asyncio.run(run_dynamic_agent(payload))
                self._send_json(result)
                return
            if self.path == "/route":
                result = asyncio.run(route_with_workflow_agent(payload))
                self._send_json({"success": True, "intent": result.intent, "raw_result": result.raw_result})
                return
            if self.path == "/statistics-tool":
                result = asyncio.run(run_statistics_tool_workflow())
                self._send_json(result)
                return
            if self.path == "/format-check-tool":
                result = asyncio.run(run_format_check_tool_workflow(payload))
                self._send_json(result)
                return
            if self.path == "/term-check-tool":
                result = asyncio.run(run_term_check_tool_workflow(payload))
                self._send_json(result)
                return
            if self.path == "/general-chat":
                result = run_general_chat(payload)
                self._send_json(result)
                return
            self._send_json({"success": False, "message": "not found"}, 404)
        except Exception as exc:
            self._send_json({"success": False, "message": str(exc)}, 500)

    def _read_json(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if self.path == '/text-embeddings' and not 0 < length <= 1024 * 1024:
            raise ValueError('Invalid embedding request size')
        body = self.rfile.read(length).decode("utf-8") if length else "{}"
        return json.loads(body or "{}")

    def _send_json(self, data: Dict[str, Any], status: int = 200):
        raw = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, format, *args):
        print(f"[agent-core] {self.address_string()} - {format % args}")


async def route_with_workflow_agent(payload: Dict[str, Any]) -> RouteResult:
    api_key = _api_key()
    if not api_key:
        raise RuntimeError("DASHSCOPE_API_KEY/BAILIAN_API_KEY/API_KEY is not configured")

    allowed_intents = payload.get("allowed_intents") or []
    intents = [intent for intent in allowed_intents if intent in WORKFLOW_DEFINITIONS]
    if not intents:
        raise RuntimeError("no allowed workflows")

    from openjiuwen.core.application.workflow_agent import WorkflowAgent, WorkflowAgentConfig
    from openjiuwen.core.foundation.llm import BaseModelInfo, ModelConfig
    from openjiuwen.core.runner.runner import Runner
    from openjiuwen.core.workflow import End, Start, Workflow, WorkflowCard

    model = ModelConfig(
        model_provider=os.getenv("MODEL_PROVIDER", "OpenAI"),
        model_info=BaseModelInfo(
            api_key=api_key,
            api_base=os.getenv("API_BASE", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
            model=os.getenv("MODEL_NAME", "qwen-plus"),
            temperature=float(os.getenv("AGENT_ROUTE_TEMPERATURE", "0.2")),
            top_p=float(os.getenv("AGENT_ROUTE_TOP_P", "0.8")),
            timeout=int(os.getenv("AGENT_ROUTE_TIMEOUT", "60")),
        ),
    )

    workflows = [_build_intent_workflow(intent, Workflow, WorkflowCard, Start, End) for intent in intents]
    agent = WorkflowAgent(
        WorkflowAgentConfig(
            id="paper_check_workflow_agent",
            version="0.1.0",
            description="论文检测系统智能体，根据用户角色、上传文件和请求选择合适工作流。",
            model=model,
        )
    )
    agent.add_workflows(workflows)

    query = _build_route_query(
        payload.get("message", ""),
        payload.get("role", ""),
        intents,
        payload.get("filenames") or [],
        payload.get("page_context") or {},
    )
    result = await Runner.run_agent(
        agent=agent,
        inputs={"query": query, "conversation_id": f"paper-agent-route-{payload.get('role', '')}"},
    )
    raw_result = json.dumps(_to_jsonable(result), ensure_ascii=False, default=str)
    intent = _extract_intent(raw_result, intents)
    if not intent:
        raise RuntimeError("WorkflowAgent did not return a known workflow")
    return RouteResult(intent=intent, raw_result=raw_result)


async def run_statistics_tool_workflow() -> Dict[str, Any]:
    from openjiuwen.core.foundation.tool import tool
    from openjiuwen.core.runner.runner import Runner
    from openjiuwen.core.workflow import End, Start, ToolComponent, ToolComponentConfig, Workflow, WorkflowCard

    @tool(
        name="paper_statistics_query",
        description="查询论文检测系统统计数据。",
        input_params={
            "type": "object",
            "properties": {"scope": {"type": "string", "description": "统计范围"}},
            "required": [],
        },
    )
    def paper_statistics_query(scope: str = "all") -> Dict[str, Any]:
        return _call_flask_statistics()

    flow = Workflow(
        card=WorkflowCard(
            id="paper_statistics_tool_workflow",
            name="论文统计工具工作流",
            version="1.0",
            description="通过 Jiuwen Core ToolComponent 调用论文检测系统统计工具。",
        )
    )
    flow.set_start_comp("start", Start(), inputs_schema={"scope": "${scope}"})
    flow.add_workflow_comp(
        "statistics_tool",
        ToolComponent(ToolComponentConfig()).bind_tool(paper_statistics_query),
        inputs_schema={"scope": "${start.scope}"},
    )
    flow.set_end_comp("end", End({"responseTemplate": "{{output}}"}), inputs_schema={"output": "${statistics_tool.data}"})
    flow.add_connection("start", "statistics_tool")
    flow.add_connection("statistics_tool", "end")

    result = await Runner.run_workflow(flow, {"scope": "all"})
    workflow_output = _to_jsonable(result)
    tool_payload = _extract_tool_payload(workflow_output)
    return {
        "success": bool(tool_payload.get("success", True)),
        "executed_by": "jiuwen_tool_component",
        "data": tool_payload.get("data", tool_payload),
        "workflow_output": workflow_output,
    }


async def run_format_check_tool_workflow(payload: Dict[str, Any]) -> Dict[str, Any]:
    from openjiuwen.core.foundation.tool import tool
    from openjiuwen.core.runner.runner import Runner
    from openjiuwen.core.workflow import End, Start, ToolComponent, ToolComponentConfig, Workflow, WorkflowCard

    @tool(
        name="paper_format_check",
        description="根据论文文件记录 ID 执行论文格式检查，并返回检查摘要、报告文件和批注文档信息。",
        input_params={
            "type": "object",
            "properties": {"file_id": {"type": "integer", "description": "论文文件记录 ID"}},
            "required": ["file_id"],
        },
    )
    def paper_format_check(file_id: int) -> Dict[str, Any]:
        return _call_flask_format_check(file_id)

    flow = Workflow(
        card=WorkflowCard(
            id="paper_format_check_tool_workflow",
            name="论文格式检查工具工作流",
            version="1.0",
            description="通过 Jiuwen Core ToolComponent 调用论文检测系统格式检查工具。",
        )
    )
    flow.set_start_comp("start", Start(), inputs_schema={"file_id": "${file_id}"})
    flow.add_workflow_comp(
        "format_check_tool",
        ToolComponent(ToolComponentConfig()).bind_tool(paper_format_check),
        inputs_schema={"file_id": "${start.file_id}"},
    )
    flow.set_end_comp("end", End({"responseTemplate": "{{output}}"}), inputs_schema={"output": "${format_check_tool.data}"})
    flow.add_connection("start", "format_check_tool")
    flow.add_connection("format_check_tool", "end")

    result = await Runner.run_workflow(flow, {"file_id": int(payload.get("file_id", 0))})
    workflow_output = _to_jsonable(result)
    tool_payload = _extract_tool_payload(workflow_output)
    return {
        "success": bool(tool_payload.get("success", True)),
        "executed_by": "jiuwen_tool_component",
        "data": tool_payload.get("data", tool_payload),
        "message": tool_payload.get("message"),
        "workflow_output": workflow_output,
    }


async def run_term_check_tool_workflow(payload: Dict[str, Any]) -> Dict[str, Any]:
    from openjiuwen.core.foundation.tool import tool
    from openjiuwen.core.runner.runner import Runner
    from openjiuwen.core.workflow import End, Start, ToolComponent, ToolComponentConfig, Workflow, WorkflowCard

    @tool(
        name="paper_term_check",
        description="根据论文文件记录 ID 执行论文术语检查，并返回候选术语、疑似新术语和相似术语对。",
        input_params={
            "type": "object",
            "properties": {"file_id": {"type": "integer", "description": "论文文件记录 ID"}},
            "required": ["file_id"],
        },
    )
    def paper_term_check(file_id: int) -> Dict[str, Any]:
        return _call_flask_term_check(file_id)

    flow = Workflow(
        card=WorkflowCard(
            id="paper_term_check_tool_workflow",
            name="论文术语检查工具工作流",
            version="1.0",
            description="通过 Jiuwen Core ToolComponent 调用论文检测系统术语检查工具。",
        )
    )
    flow.set_start_comp("start", Start(), inputs_schema={"file_id": "${file_id}"})
    flow.add_workflow_comp(
        "term_check_tool",
        ToolComponent(ToolComponentConfig()).bind_tool(paper_term_check),
        inputs_schema={"file_id": "${start.file_id}"},
    )
    flow.set_end_comp("end", End({"responseTemplate": "{{output}}"}), inputs_schema={"output": "${term_check_tool.data}"})
    flow.add_connection("start", "term_check_tool")
    flow.add_connection("term_check_tool", "end")

    result = await Runner.run_workflow(flow, {"file_id": int(payload.get("file_id", 0))})
    workflow_output = _to_jsonable(result)
    tool_payload = _extract_tool_payload(workflow_output)
    return {
        "success": bool(tool_payload.get("success", True)),
        "executed_by": "jiuwen_tool_component",
        "data": tool_payload.get("data", tool_payload),
        "message": tool_payload.get("message"),
        "workflow_output": workflow_output,
    }


def run_general_chat(payload: Dict[str, Any]) -> Dict[str, Any]:
    api_key = _api_key()
    if not api_key:
        raise RuntimeError("DASHSCOPE_API_KEY/BAILIAN_API_KEY/API_KEY is not configured")

    message = payload.get("message") or ""
    context = payload.get("context") or {}
    system_prompt = (
        "你是论文检测系统中的右侧智能体助手。"
        "你可以回答一般性问题，但回答应简洁、准确。"
        "如果用户的问题涉及论文检测、格式检查、术语检查、统计查询或文件处理，"
        "应提醒用户可以上传论文或使用系统检测能力。"
        "不要编造项目数据库中的统计数据。"
    )
    if context:
        system_prompt += f"\n当前会话上下文：{json.dumps(context, ensure_ascii=False, default=str)}"

    api_base = os.getenv("API_BASE", "https://dashscope.aliyuncs.com/compatible-mode/v1").rstrip("/")
    raw = json.dumps(
        {
            "model": os.getenv("MODEL_NAME", "qwen-plus"),
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": message},
            ],
            "temperature": float(os.getenv("AGENT_CHAT_TEMPERATURE", "0.4")),
            "top_p": float(os.getenv("AGENT_CHAT_TOP_P", "0.8")),
        },
        ensure_ascii=False,
    ).encode("utf-8")
    req = urlrequest.Request(
        f"{api_base}/chat/completions",
        data=raw,
        method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
    )
    with urlrequest.urlopen(req, timeout=float(os.getenv("AGENT_CHAT_TIMEOUT", "60"))) as response:
        data = json.loads(response.read().decode("utf-8"))
    answer = data.get("choices", [{}])[0].get("message", {}).get("content", "")
    return {
        "success": True,
        "executed_by": "core_llm_general_chat",
        "data": {"answer": answer},
        "workflow_output": data,
    }


def _build_intent_workflow(intent: str, Workflow, WorkflowCard, Start, End):
    info = WORKFLOW_DEFINITIONS[intent]
    flow = Workflow(
        card=WorkflowCard(
            id=f"paper_agent_{intent}",
            name=info["name"],
            version="1.0",
            description=f"{info['description']} 若用户请求符合该场景，请选择此工作流。",
            input_params={
                "type": "object",
                "properties": {"query": {"type": "string", "description": "用户请求"}},
                "required": ["query"],
            },
        )
    )
    flow.set_start_comp("start", Start(), inputs_schema={"query": "${query}"})
    flow.set_end_comp("end", End({"responseTemplate": intent}), inputs_schema={})
    flow.add_connection("start", "end")
    return flow


def _build_route_query(message: str, role: str, intents: list[str], filenames: list[str], page_context: Dict[str, Any]) -> str:
    page_name = page_context.get("name") or "未知页面"
    page_capability = page_context.get("capability") or "无"
    page_path = page_context.get("path") or ""
    return (
        f"用户角色：{role}\n"
        f"当前页面：{page_name}（{page_path}）\n"
        f"页面能力：{page_capability}\n"
        f"上传文件：{', '.join(filenames) if filenames else '无'}\n"
        f"可选工作流：{', '.join(intents)}\n"
        f"用户请求：{message or '用户未输入文字，仅上传文件'}\n"
        "请结合当前页面场景，只选择最匹配的一个工作流。"
    )


def _extract_intent(raw_result: str, intents: list[str]) -> Optional[str]:
    for intent in intents:
        if intent in raw_result:
            return intent
    return None


def _call_flask_statistics() -> Dict[str, Any]:
    url = os.getenv("FLASK_AGENT_STATISTICS_URL", "http://127.0.0.1:5000/api/agent/internal/statistics")
    token = os.getenv("AGENT_INTERNAL_TOKEN", "dev-agent-internal-token")
    req = urlrequest.Request(url, method="POST", headers={"X-Agent-Internal-Token": token})
    with urlrequest.urlopen(req, timeout=20) as response:
        return json.loads(response.read().decode("utf-8"))


def _call_flask_format_check(file_id: int) -> Dict[str, Any]:
    url = os.getenv("FLASK_AGENT_FORMAT_CHECK_URL", "http://127.0.0.1:5000/api/agent/internal/format-check")
    token = os.getenv("AGENT_INTERNAL_TOKEN", "dev-agent-internal-token")
    raw = json.dumps({"file_id": file_id}, ensure_ascii=False).encode("utf-8")
    req = urlrequest.Request(
        url,
        data=raw,
        method="POST",
        headers={"Content-Type": "application/json", "X-Agent-Internal-Token": token},
    )
    with urlrequest.urlopen(req, timeout=float(os.getenv("AGENT_FORMAT_CHECK_TIMEOUT", "300"))) as response:
        return json.loads(response.read().decode("utf-8"))


def _call_flask_term_check(file_id: int) -> Dict[str, Any]:
    url = os.getenv("FLASK_AGENT_TERM_CHECK_URL", "http://127.0.0.1:5000/api/agent/internal/term-check")
    token = os.getenv("AGENT_INTERNAL_TOKEN", "dev-agent-internal-token")
    raw = json.dumps({"file_id": file_id}, ensure_ascii=False).encode("utf-8")
    req = urlrequest.Request(
        url,
        data=raw,
        method="POST",
        headers={"Content-Type": "application/json", "X-Agent-Internal-Token": token},
    )
    with urlrequest.urlopen(req, timeout=float(os.getenv("AGENT_TERM_CHECK_TIMEOUT", "300"))) as response:
        return json.loads(response.read().decode("utf-8"))


def _extract_tool_payload(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        response = value.get("response")
        if isinstance(response, str):
            parsed = _parse_tool_response(response)
            if parsed is not None:
                return parsed
        for item in value.values():
            parsed = _extract_tool_payload(item)
            if parsed:
                return parsed
    if isinstance(value, list):
        for item in value:
            parsed = _extract_tool_payload(item)
            if parsed:
                return parsed
    return {}


def _parse_tool_response(response: str) -> Optional[Dict[str, Any]]:
    for parser in (json.loads, ast.literal_eval):
        try:
            parsed = parser(response)
        except Exception:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def _api_key() -> str:
    return os.getenv("DASHSCOPE_API_KEY") or os.getenv("BAILIAN_API_KEY") or os.getenv("API_KEY", "")


def _to_jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _to_jsonable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_to_jsonable(item) for item in value]
    if hasattr(value, "model_dump"):
        return value.model_dump()
    if hasattr(value, "__dict__"):
        return {key: _to_jsonable(item) for key, item in value.__dict__.items() if not key.startswith("_")}
    return value


def main():
    host = os.getenv("AGENT_CORE_HOST", "127.0.0.1")
    port = int(os.getenv("AGENT_CORE_PORT", "5055"))
    server = ThreadingHTTPServer((host, port), AgentCoreHandler)
    print(f"Paper Agent Core service listening on http://{host}:{port}")
    server.serve_forever()


if __name__ == "__main__":
    main()

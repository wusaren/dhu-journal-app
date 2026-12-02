"""Optional Jiuwen Core summarizer.

The paper checking tools must still work when Jiuwen Core or the model API key
is not configured, so this module imports Jiuwen lazily and fails softly.
"""

import asyncio
import json
import os
from typing import Any, Dict, Optional


def summarize_with_jiuwen(message: str, tool_result: Dict[str, Any]) -> Optional[str]:
    api_key = os.getenv("DASHSCOPE_API_KEY") or os.getenv("BAILIAN_API_KEY") or os.getenv("API_KEY")
    if not api_key:
        return None

    try:
        return asyncio.run(_summarize(message, tool_result, api_key))
    except Exception:
        return None


async def _summarize(message: str, tool_result: Dict[str, Any], api_key: str) -> Optional[str]:
    from openjiuwen.core.application.workflow_agent import WorkflowAgent
    from openjiuwen.core.foundation.llm import ModelClientConfig, ModelRequestConfig
    from openjiuwen.core.runner.runner import Runner
    from openjiuwen.core.single_agent.legacy import WorkflowAgentConfig
    from openjiuwen.core.workflow import (
        End,
        LLMCompConfig,
        LLMComponent,
        Start,
        Workflow,
        WorkflowCard,
        generate_workflow_key,
    )

    result_text = json.dumps(tool_result, ensure_ascii=False, default=str)[:12000]
    model_client_config = ModelClientConfig(
        client_provider=os.getenv("MODEL_PROVIDER", "openai"),
        api_key=api_key,
        api_base=os.getenv("API_BASE", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
        verify_ssl=os.getenv("LLM_SSL_VERIFY", "false").lower() == "true",
    )
    model_config = ModelRequestConfig(model=os.getenv("MODEL_NAME", "qwen-plus"))

    workflow_card = WorkflowCard(
        id="paper_agent_summary_workflow",
        name="paper_agent_summary",
        version="1.0",
        description="解释论文检测工具结果",
        input_params={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "tool_result": {"type": "string"},
            },
            "required": ["query", "tool_result"],
        },
    )
    flow = Workflow(card=workflow_card)
    start = Start()
    end = End({"responseTemplate": "{{output}}"})
    llm = LLMComponent(
        LLMCompConfig(
            model_client_config=model_client_config,
            model_config=model_config,
            template_content=[
                {
                    "role": "system",
                    "content": (
                        "你是论文检测系统的智能体。请基于工具结果，用中文简洁说明："
                        "执行了什么、关键结果、用户下一步该看什么。不要编造工具结果中没有的信息。"
                    ),
                },
                {
                    "role": "user",
                    "content": "用户问题：{{query}}\n\n工具结果：{{tool_result}}",
                },
            ],
            response_format={"type": "json"},
            output_config={
                "type": "object",
                "properties": {"output": {"type": "string"}},
                "required": ["output"],
            },
        )
    )

    flow.set_start_comp("start", start, inputs_schema={"query": "${query}", "tool_result": "${tool_result}"})
    flow.add_workflow_comp("llm", llm, inputs_schema={"query": "${start.query}", "tool_result": "${start.tool_result}"})
    flow.set_end_comp("end", end, inputs_schema={"output": "${llm.output}"})
    flow.add_connection("start", "llm")
    flow.add_connection("llm", "end")

    Runner.resource_mgr.add_workflow(
        WorkflowCard(id=generate_workflow_key(flow.card.id, flow.card.version)),
        lambda: flow,
    )
    agent = WorkflowAgent(WorkflowAgentConfig(id="paper_agent", version="0.1.0", description="论文检测智能体"))
    agent.add_workflows([flow])

    invoke_result = await Runner.run_agent(agent, {"query": message, "tool_result": result_text})
    output_result = invoke_result.get("output").result
    return output_result.get("response")


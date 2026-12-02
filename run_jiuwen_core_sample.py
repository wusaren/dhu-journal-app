import asyncio
import os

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


def build_agent() -> WorkflowAgent:
    api_key = os.getenv("DASHSCOPE_API_KEY") or os.getenv("API_KEY")
    if not api_key:
        raise RuntimeError("请先设置环境变量 DASHSCOPE_API_KEY，值为你的阿里云百炼 API Key。")

    model_client_config = ModelClientConfig(
        client_provider=os.getenv("MODEL_PROVIDER", "openai"),
        api_key=api_key,
        api_base=os.getenv("API_BASE", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
        verify_ssl=os.getenv("LLM_SSL_VERIFY", "false").lower() == "true",
    )
    model_config = ModelRequestConfig(model=os.getenv("MODEL_NAME", "qwen-plus"))

    workflow_card = WorkflowCard(
        id="generate_text_workflow",
        name="generate_text",
        version="1.0",
        description="根据用户输入生成文本",
        input_params={
            "type": "object",
            "properties": {"query": {"type": "string", "description": "用户输入"}},
            "required": ["query"],
        },
    )

    flow = Workflow(card=workflow_card)
    start = Start()
    end = End({"responseTemplate": "工作流输出文本: {{output}}"})

    llm_config = LLMCompConfig(
        model_client_config=model_client_config,
        model_config=model_config,
        template_content=[
            {"role": "system", "content": "你是一个AI助手。请直接回答，不要展开推理过程。"},
            {"role": "user", "content": "{{query}}"},
        ],
        response_format={"type": "json"},
        output_config={
            "type": "object",
            "description": "大模型输出schema",
            "properties": {
                "output": {
                    "type": "string",
                    "description": "大模型输出",
                }
            },
            "required": ["output"],
        },
    )
    llm = LLMComponent(llm_config)

    flow.set_start_comp("start", start, inputs_schema={"query": "${query}"})
    flow.add_workflow_comp("llm", llm, inputs_schema={"query": "${start.query}"})
    flow.set_end_comp("end", end, inputs_schema={"output": "${llm.output}"})
    flow.add_connection("start", "llm")
    flow.add_connection("llm", "end")

    Runner.resource_mgr.add_workflow(
        WorkflowCard(id=generate_workflow_key(flow.card.id, flow.card.version)),
        lambda: flow,
    )

    agent_config = WorkflowAgentConfig(
        id="hello_agent",
        version="0.1.1",
        description="第一个 Jiuwen Core WorkflowAgent",
    )
    workflow_agent = WorkflowAgent(agent_config)
    workflow_agent.add_workflows([flow])
    return workflow_agent


async def main() -> None:
    workflow_agent = build_agent()
    query = os.getenv("JIUWEN_SAMPLE_QUERY", "你好，请用一句话介绍 Jiuwen Core。")
    invoke_result = await Runner.run_agent(workflow_agent, {"query": query})
    output_result = invoke_result.get("output").result
    print(output_result.get("response"))


if __name__ == "__main__":
    asyncio.run(main())

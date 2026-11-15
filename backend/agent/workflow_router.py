"""Client for the standalone Jiuwen Core WorkflowAgent service."""

import os
import json
from dataclasses import dataclass
from typing import Iterable, Optional
from urllib import request as urlrequest


@dataclass
class WorkflowRoute:
    intent: str
    raw_result: str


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


def route_with_workflow_agent(message: str, role: str, allowed_intents: Iterable[str],
                              filenames: Iterable[str], page_context: dict = None) -> Optional[WorkflowRoute]:
    """Route a user request with the standalone Jiuwen Core service."""
    intents = [intent for intent in allowed_intents if intent in WORKFLOW_DEFINITIONS]
    if not intents:
        return None

    try:
        payload = {
            "message": message,
            "role": role,
            "allowed_intents": intents,
            "filenames": list(filenames),
            "page_context": page_context or {},
        }
        result = _post_json("/route", payload)
        if not result.get("success") or not result.get("intent"):
            return None
        return WorkflowRoute(intent=result["intent"], raw_result=result.get("raw_result", ""))
    except Exception:
        return None


def _post_json(path: str, payload: dict) -> dict:
    base_url = os.getenv("AGENT_CORE_URL", "http://127.0.0.1:5055").rstrip("/")
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urlrequest.Request(
        f"{base_url}{path}",
        data=raw,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urlrequest.urlopen(req, timeout=float(os.getenv("AGENT_CORE_TIMEOUT", "90"))) as response:
        return json.loads(response.read().decode("utf-8"))

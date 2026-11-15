"""Client helpers for Jiuwen Core tool workflows."""

import json
import os
from typing import Dict, Optional
from urllib import request as urlrequest


def run_statistics_workflow() -> Optional[Dict]:
    """Run statistics query through the standalone Jiuwen Core ToolComponent."""
    try:
        return _post_json("/statistics-tool", {})
    except Exception:
        return None


def run_format_check_workflow(file_id: int) -> Optional[Dict]:
    """Run format check through the standalone Jiuwen Core ToolComponent."""
    try:
        return _post_json("/format-check-tool", {"file_id": file_id})
    except Exception:
        return None


def run_term_check_workflow(file_id: int) -> Optional[Dict]:
    """Run term check through the standalone Jiuwen Core ToolComponent."""
    try:
        return _post_json("/term-check-tool", {"file_id": file_id})
    except Exception:
        return None


def run_general_chat_workflow(message: str, context: dict = None) -> Optional[Dict]:
    """Run a general chat response through the standalone Core LLM service."""
    try:
        return _post_json("/general-chat", {"message": message, "context": context or {}})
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

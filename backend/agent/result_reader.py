"""Read scoped detector artifacts from the journal or existing file record."""

import json
from pathlib import Path

from agent.result_details import SECTIONS, build_details_page, validate_detail_query
from agent.task_store import AgentTaskStore
from agent.format_profiles import FileFormatProfiles, result_profile


def read_result_details(owner_id, record, section, module="", offset=0, limit=5, result_runs=None):
    validate_detail_query(section, module, offset, limit)
    action = SECTIONS[section]
    task_id = (result_runs or {}).get(action)
    store = AgentTaskStore()
    if task_id is not None:
        saved = store.check_result_for_task(owner_id, record.id, action, task_id)
        if not saved:
            return {"success": False, "message": "会话关联的这次检测记录不可读取；未改用其他检测结果，也未重新检测。"}
    else:
        saved = store.latest_check_result(owner_id, record.id, action)
    source = {"file_id": record.id, "title": record.title, "action": action}
    if saved:
        result = saved["result"]
        source.update({"kind": "agent_tool_run", "task_id": saved["task_id"], "updated_at": saved["updated_at"]})
    else:
        stored_path = record.content_details_path if action == "format_check" else record.term_result_path
        if not stored_path:
            return {"success": False, "message": "这篇论文没有可读取的结构化检测明细；不会自动重新检测。"}
        path = Path(stored_path)
        try:
            if not path.is_file() or path.stat().st_size > 20 * 1024 * 1024:
                return {"success": False, "message": "检测明细文件不存在或过大，请查看已有报告。"}
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return {"success": False, "message": "已保存的检测明细无法读取。"}
        if action == "format_check":
            result = raw if isinstance(raw, dict) and "success" in raw else {"success": True, "data": {"results": raw}}
        else:
            result = raw
        source.update({"kind": "stored_detector_json", "artifact": "format_details" if action == "format_check" else "term_results"})
    if action == 'format_check':
        source['format_profile'] = result_profile(result) if saved else FileFormatProfiles().get(record.id)
    return build_details_page(result, section, module, offset, limit, source)

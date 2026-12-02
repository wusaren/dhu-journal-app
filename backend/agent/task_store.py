"""Persistent request and tool execution journal, separate from model reasoning."""

import json
import logging
import os
from contextlib import contextmanager
from pathlib import Path
import sqlite3
import time
from uuid import uuid4


logger = logging.getLogger(__name__)


class RequestConflict(ValueError):
    pass


class AgentTaskStore:
    def __init__(self, path=None):
        self.path = Path(path or os.getenv("AGENT_TASK_DB") or
                         Path(__file__).resolve().parents[1] / "instance" / "agent_tasks.sqlite3")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS agent_requests (
                task_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL,
                request_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
                status TEXT NOT NULL, file_json TEXT, response_json TEXT,
                created_at REAL NOT NULL, updated_at REAL NOT NULL,
                UNIQUE(owner_id, request_id))""")
            db.execute("""CREATE TABLE IF NOT EXISTS agent_tool_runs (
                task_id TEXT NOT NULL, action TEXT NOT NULL, file_id INTEGER NOT NULL,
                status TEXT NOT NULL, result_json TEXT, updated_at REAL NOT NULL,
                PRIMARY KEY(task_id, action, file_id))""")
            db.execute("""CREATE TABLE IF NOT EXISTS agent_check_plans (
                task_id TEXT PRIMARY KEY, plan_json TEXT NOT NULL)""")

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(str(self.path), timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def claim_request(self, owner_id, request_id, fingerprint):
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            return self._claim_request(db, owner_id, request_id, fingerprint)

    @staticmethod
    def _claim_request(db, owner_id, request_id, fingerprint):
        row = db.execute("SELECT * FROM agent_requests WHERE owner_id=? AND request_id=?",
                         (str(owner_id), request_id)).fetchone()
        if row:
            if row["fingerprint"] != fingerprint:
                raise RequestConflict("同一请求编号不能用于不同的消息或文件。")
            return row["task_id"], False
        task_id, now = uuid4().hex, time.time()
        db.execute("INSERT INTO agent_requests VALUES (?, ?, ?, ?, 'running', NULL, NULL, ?, ?)",
                   (task_id, str(owner_id), request_id, fingerprint, now, now))
        return task_id, True

    def bind_file(self, task_id, owner_id, file_info):
        with self._connect() as db:
            db.execute("UPDATE agent_requests SET file_json=?, updated_at=? WHERE task_id=? AND owner_id=?",
                       (json.dumps(file_info, ensure_ascii=False), time.time(), task_id, str(owner_id)))

    def finish_request(self, task_id, owner_id, response):
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            saved = db.execute("SELECT response_json FROM agent_requests WHERE task_id=? AND owner_id=? AND status='recovered'",
                               (task_id, str(owner_id))).fetchone()
            if saved:
                return json.loads(saved["response_json"])
            db.execute("UPDATE agent_requests SET status=?, response_json=?, updated_at=? "
                       "WHERE task_id=? AND owner_id=?",
                       (response.get("status") or "completed", json.dumps(response, ensure_ascii=False),
                        time.time(), task_id, str(owner_id)))
        return response

    def get_task(self, task_id, owner_id):
        with self._connect() as db:
            row = db.execute("SELECT * FROM agent_requests WHERE task_id=? AND owner_id=?",
                             (task_id, str(owner_id))).fetchone()
            if not row:
                return None
            return self._snapshot(db, row)

    def _snapshot(self, db, row):
        task_id = row["task_id"]
        tools = db.execute("SELECT * FROM agent_tool_runs WHERE task_id=? ORDER BY updated_at", (task_id,)).fetchall()
        plan_row = db.execute("SELECT plan_json FROM agent_check_plans WHERE task_id=?", (task_id,)).fetchone()
        plan = json.loads(plan_row["plan_json"]) if plan_row else None
        carried = {}
        for action, source in (plan or {}).get("carried", {}).items():
            result = self._carried_result(db, row["owner_id"], plan["file_id"], action, source)
            if result:
                carried[action] = result
        return {"task_id": task_id, "owner_id": row["owner_id"], "request_id": row["request_id"], "status": row["status"],
                "file": json.loads(row["file_json"]) if row["file_json"] else None,
                "response": json.loads(row["response_json"]) if row["response_json"] else None,
                "updated_at": row["updated_at"], "plan": plan, "carried": carried,
                "tools": [{"action": tool["action"], "file_id": tool["file_id"], "status": tool["status"],
                           "updated_at": tool["updated_at"],
                           "result": json.loads(tool["result_json"]) if tool["result_json"] else None}
                          for tool in tools]}

    @staticmethod
    def _carried_result(db, owner_id, file_id, action, source):
        row = db.execute("SELECT t.result_json FROM agent_tool_runs t JOIN agent_requests r ON r.task_id=t.task_id "
                         "WHERE t.task_id=? AND r.owner_id=? AND t.file_id=? AND t.action=? AND t.status='succeeded'",
                         (source, str(owner_id), file_id, action)).fetchone()
        return json.loads(row["result_json"]) if row and row["result_json"] else None

    def reconcile_request(self, task_id, owner_id, recover, stale_after=300, *, require_plan=True):
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM agent_requests WHERE task_id=? AND owner_id=?", (task_id, str(owner_id))).fetchone()
            if not row:
                return None
            snapshot = self._snapshot(db, row)
            if snapshot["status"] not in {"running", "partial", "uncertain", "unavailable"}:
                return snapshot
            response = recover(snapshot) if snapshot["plan"] or not require_plan else None
            if response is None and snapshot["status"] == "running" and time.time() - max(
                [snapshot["updated_at"], *(tool["updated_at"] for tool in snapshot["tools"])]
            ) >= stale_after:
                # Seal before classifying absent tools: late calls cannot reserve new runs.
                db.execute("UPDATE agent_requests SET status='uncertain',updated_at=? WHERE task_id=?", (time.time(), task_id))
                snapshot["status"] = "uncertain"
                response = recover(snapshot) if snapshot["plan"] or not require_plan else None
            if response is not None:
                db.execute("UPDATE agent_requests SET status='recovered',response_json=?,updated_at=? WHERE task_id=?",
                           (json.dumps(response, ensure_ascii=False), time.time(), task_id))
                snapshot.update(status="recovered", response=response)
            return snapshot

    def get_request(self, request_id, owner_id):
        with self._connect() as db:
            row = db.execute("SELECT task_id FROM agent_requests WHERE request_id=? AND owner_id=?",
                             (request_id, str(owner_id))).fetchone()
        return self.get_task(row["task_id"], owner_id) if row else None

    def running_tool_for_file(self, owner_id, file_id):
        with self._connect() as db:
            row = db.execute("SELECT r.task_id, r.request_id FROM agent_tool_runs t "
                             "JOIN agent_requests r ON r.task_id=t.task_id "
                             "WHERE r.owner_id=? AND t.file_id=? AND t.status IN ('running','uncertain') LIMIT 1",
                             (str(owner_id), file_id)).fetchone()
            if not row:
                row = self._unresolved_plan_for_file(db, owner_id, file_id)
        return dict(row) if row else None

    def _unresolved_plan_for_file(self, db, owner_id, file_id):
        from agent.request_recovery import check_outcomes

        rows = db.execute("SELECT DISTINCT r.* FROM agent_requests r "
                          "JOIN agent_check_plans p ON p.task_id=r.task_id "
                          "JOIN agent_tool_runs t ON t.task_id=r.task_id "
                          "WHERE r.owner_id=? AND t.file_id=? AND r.status='uncertain'",
                          (str(owner_id), file_id)).fetchall()
        for row in rows:
            if check_outcomes(self._snapshot(db, row)) is None:
                return {"task_id": row["task_id"], "request_id": row["request_id"]}
        return None

    def latest_check_result(self, owner_id, file_id, action):
        return self._check_result(owner_id, file_id, action)

    def check_result_for_task(self, owner_id, file_id, action, task_id):
        if not isinstance(task_id, str) or not task_id:
            return None
        return self._check_result(owner_id, file_id, action, task_id)

    def _check_result(self, owner_id, file_id, action, task_id=None):
        if type(file_id) is not int or action not in {"format_check", "term_check"}:
            return None
        scope = " AND t.task_id=?" if task_id is not None else ""
        params = (str(owner_id), file_id, action)
        if task_id is not None:
            params += (task_id,)
        with self._connect() as db:
            row = db.execute("SELECT t.result_json, t.task_id, t.updated_at FROM agent_tool_runs t "
                             "JOIN agent_requests r ON r.task_id=t.task_id WHERE r.owner_id=? AND t.file_id=? "
                             "AND t.action=? AND t.status='succeeded'" + scope + " ORDER BY t.updated_at DESC LIMIT 1",
                             params).fetchone()
        if not row:
            return None
        return {"result": json.loads(row["result_json"]), "task_id": row["task_id"], "updated_at": row["updated_at"]}

    def execute_tool_once(self, task_id, owner_id, action, file_id, execute, plan=None):
        key = (task_id, action, file_id or 0)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            task = db.execute("SELECT status,file_json FROM agent_requests WHERE task_id=? AND owner_id=?",
                              (task_id, str(owner_id))).fetchone()
            if not task:
                return {"success": False, "message": "未找到当前用户的任务。"}
            stored_plan = db.execute("SELECT plan_json FROM agent_check_plans WHERE task_id=?", (task_id,)).fetchone()
            if stored_plan:
                committed = json.loads(stored_plan["plan_json"])
                if (file_id != committed["file_id"] or action not in committed["checks"]
                        or (plan is not None and plan != committed)):
                    return {"success": False, "message": "本轮检查超出已确认的执行计划。"}
                if action in committed["carried"]:
                    return self._carried_result(db, owner_id, file_id, action, committed["carried"][action]) or {
                        "success": False, "message": "已完成的检查记录暂不可读取，不会重新检测。"}
            existing = db.execute("SELECT * FROM agent_tool_runs WHERE task_id=? AND action=? AND file_id=?", key).fetchone()
            if existing:
                if existing["result_json"]:
                    return json.loads(existing["result_json"])
                return {"success": False, "status": "in_progress", "recoverable": True,
                        "message": "该检查已经提交或仍在执行，请查询任务状态；不会重复启动。"}
            if task["status"] != "running":
                return {"success": False, "message": "该请求已结束，不能再启动新的工具。"}
            if plan is not None and not stored_plan:
                if (not task["file_json"] or json.loads(task["file_json"]).get("file_id") != file_id
                        or action not in plan["checks"] or action in plan["carried"]
                        or any(not self._carried_result(db, owner_id, file_id, name, source)
                               for name, source in plan["carried"].items())):
                    return {"success": False, "message": "检查计划与论文或历史结果不匹配。"}
            if action in {"format_check", "term_check"}:
                busy = db.execute("SELECT task_id FROM agent_tool_runs WHERE file_id=? "
                                  "AND action IN ('format_check', 'term_check') AND status IN ('running','uncertain') LIMIT 1",
                                  (file_id,)).fetchone()
                if busy or self._unresolved_plan_for_file(db, owner_id, file_id):
                    return {"success": False, "status": "in_progress", "recoverable": True,
                            "message": "这篇论文另有检查仍在处理，请先查询原任务状态。"}
            if plan is not None and not stored_plan:
                db.execute("INSERT INTO agent_check_plans VALUES (?, ?)", (task_id, json.dumps(plan, ensure_ascii=False)))
            db.execute("INSERT INTO agent_tool_runs VALUES (?, ?, ?, 'running', NULL, ?)", (*key, time.time()))
        # Do not keep the database write transaction open during paper processing.
        try:
            result = execute()
            if not isinstance(result, dict) or type(result.get("success")) is not bool:
                raise ValueError("invalid tool result")
            raw = json.dumps(result, ensure_ascii=False)
            outcome = "succeeded" if result["success"] else "failed"
            if not result["success"] and action == "start_batch_format" and result.get("status") == "in_progress":
                outcome = "uncertain"
        except Exception:
            logger.exception("Agent tool execution failed: task=%s action=%s", task_id, action)
            outcome = "uncertain" if plan is not None or stored_plan or action in {"start_batch_format", "start_pdf_extract", "export_batch_report"} else "failed"
            result = {"success": False, "status": outcome, "message": "工具未返回可确认的结果，请查看后端日志。"}
            raw = json.dumps(result, ensure_ascii=False)
        with self._connect() as db:
            db.execute("UPDATE agent_tool_runs SET status=?, result_json=?, updated_at=? "
                       "WHERE task_id=? AND action=? AND file_id=?",
                       (outcome, raw, time.time(), *key))
        return result


def successful_check_results(snapshot):
    if not snapshot:
        return {}
    known = (snapshot.get("response") or {}).get("tool_result") or {}
    results = dict(snapshot.get("carried") or {})
    results.update({action: known[action] for action in {"format_check", "term_check"}
                    if isinstance(known.get(action), dict) and known[action].get("success") is True})
    results.update({item["action"]: item["result"] for item in snapshot["tools"]
                    if item["action"] in {"format_check", "term_check"} and item["status"] == "succeeded"})
    return results

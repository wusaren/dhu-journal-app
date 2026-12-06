"""Jiuwen ReAct execution with request-scoped tools and observable actions."""

import asyncio
import copy
from datetime import datetime
import json
import logging
import os
import re
from typing import Literal, get_args
from urllib import error as urlerror
from urllib import request as urlrequest
from uuid import uuid4

from agent.paper_knowledge import get_format_rules, get_guidance, knowledge_index
from agent.knowledge_search import PaperKnowledge, knowledge_answer_issue
from agent.decision import CheckAction, DECISION_SCHEMA, InvalidAgentDecision, MissingSlot, parse_agent_decision
from agent.detector_reply import validate_detector_reply
from agent.turn_state import InvalidTurnState, interpret_turn
from agent.observations import summarize_terms
from agent.preferences import PRIORITY_THREE, PRIORITY_THREE_INSTRUCTION
from agent.format_profiles import DEFAULT_PROFILE, ENGLISH_PROFILE, validate_profile, result_profile
from agent.result_details import SECTIONS, build_details_page, explicit_read_module, validate_detail_query
from agent.result_context import HISTORY_CODE, history_code, resolve_history
from agent.prompts.paper_agent import SYSTEM_PROMPT


logger = logging.getLogger(__name__)




class DynamicRun:
    def __init__(self, payload, tool_caller=None, detail_caller=None, batch_caller=None):
        self.payload = payload
        self.context = dict(payload.get("context") or {})
        self.files = {item["file_id"]: item for item in payload.get("available_files", [])}
        pending = self.context.get("pending_task")
        if pending:
            pending = dict(pending)
            missing = list(pending.get("missing_slots") or [])
            if pending.get('task_kind') == 'work':
                missing = [slot for slot in missing if slot != 'task_type']
                pending['requested_checks'] = []
            if self.files and pending.get('task_kind') != 'work':
                missing = [slot for slot in missing if slot != "file"]
            if pending.get("requested_checks"):
                missing = [slot for slot in missing if slot != "task_type"]
            pending["missing_slots"] = missing
            self.context["pending_task"] = pending
        self.trace = []
        self.plan = {}
        self.waiting = None
        self.cancelled = False
        self.decision = None
        self.finalizing = False
        self.read_only = False
        self.recovery_reads = set()
        self.turn_state = None
        self.llm = None
        self.results = {}
        self.check_in_flight = False
        self.check_unconfirmed = False
        self.work_mutation_unconfirmed = False
        self.statistics_result = None
        self.result_reference = payload.get("result_reference")
        self.history_run = None
        self.history_read_grant = None
        self.history_waiting = False
        self.external_reference = payload.get("external_history_reference")
        self.preference_proposal = None
        self.read_observations = []
        self.detail_cache = {}
        self.checked_file_id = None
        self.previous_results = {}
        self.previous_file_id = None
        previous_id = payload.get("previous_file_id")
        if previous_id in self.files:
            self.previous_results = {action: result for action, result in (payload.get("previous_results") or {}).items()
                                     if action in payload.get("allowed_checks", []) and isinstance(result, dict)
                                     and result.get("success") is True}
            self.previous_file_id = previous_id
        self.lock = asyncio.Lock()
        self.tool_caller = tool_caller or self._call_flask
        self.detail_caller = detail_caller or self._call_flask_details
        self.batch_caller = batch_caller or self._call_flask_batch
        self.batch_observations = {}
        self.work_observations = {}
        self.attachment_scope_proposal = None
        self.active_format_profile = DEFAULT_PROFILE

    def apply_turn_state(self, value):
        pending_profile = (self.context.get('pending_task') or {}).get('format_profile') if value['kind'] == 'check' else None
        historical_profile = ((self.context.get('last_result_summary') or {}).get('format') or {}).get('format_profile') if value['kind'] == 'result_followup' else None
        file_profile = next(iter(self.files.values()), {}).get('format_profile')
        self.active_format_profile = validate_profile(value.get('format_profile') or pending_profile or historical_profile
            or self.payload.get('format_profile') or file_profile or DEFAULT_PROFILE)
        value = dict(value)
        if self.active_format_profile == ENGLISH_PROFILE:
            value['format_profile'] = ENGLISH_PROFILE
        previous = self.previous_results.get('format_check')
        removed_previous = False
        if previous and result_profile(previous) != self.active_format_profile:
            self.previous_results.pop('format_check', None)
            removed_previous = True
        if self.active_format_profile == ENGLISH_PROFILE and 'term_check' in self.previous_results:
            self.previous_results.pop('term_check', None)
            removed_previous = True
        if removed_previous:
            self.context['completed_checks'] = sorted(self.previous_results)
        self.turn_state = value
        self.trace.append({"action": "interpret_turn", **value})
        if value["kind"] == "result_followup" and not self.payload.get("history_lookup_available") and not self.external_reference:
            self.apply_history_reference(value)
        if value["kind"] == "check":
            pending = dict(self.context.get("pending_task") or {})
            checks = list(value["requested_checks"])
            missing = [] if self.files else ["file"]
            if not checks:
                missing.append("task_type")
            continuing = (value["scope_source"] != "current_message" and pending
                          and pending.get('task_kind') != 'work'
                          and (pending.get("task_kind") == "paper_check" or pending.get("requested_checks")
                               or {"file", "task_type"}.intersection(pending.get("missing_slots") or [])))
            self.context["pending_task"] = {
                "task_kind": "paper_check", "goal": (pending.get("goal") if continuing else None) or value["goal"],
                "requested_checks": checks, "missing_slots": missing,
            }
            if self.active_format_profile == ENGLISH_PROFILE:
                self.context['pending_task']['format_profile'] = ENGLISH_PROFILE

    def apply_history_reference(self, value, lookup=None):
        history = self.payload.get("result_history") or []
        cursor = self.payload.get("history_cursor")
        message = self.payload.get("message", "")
        if lookup is None:
            candidates = resolve_history(history, message, value, cursor)
        else:
            mode = lookup.get("mode")
            if mode == "default":
                return
            candidates = ([lookup["record"]] if mode == "selected"
                          else lookup.get("options", []) if mode == "ambiguous" else [])
            history = lookup.get("options", [])
            self.history_read_grant = lookup.get("read_grant")
        if candidates is None:
            return
        self.context["last_result_summary"] = None
        self.context["last_detail_page"] = None
        self.result_reference = None
        explicit_run = HISTORY_CODE.search(message) or (value.get("history_continue") and not value.get("history_quote")
                                                        and len(candidates) == 1
                                                        and candidates[0]["run_id"] == (cursor or {}).get("run_id"))
        require_number = bool(lookup is None and self.payload.get("result_history_limited") and not explicit_run)
        if len(candidates) == 1 and not require_number:
            row = candidates[0]
            self.bind_history_record(row)
            if (cursor or {}).get("run_id") == row["run_id"]:
                self.context["last_detail_page"] = cursor["page"]
            return
        self.history_waiting = True
        options = candidates or history
        if (lookup or {}).get("mode") == "unavailable":
            answer = "历史检测暂时无法查询。未改用最近结果，也未重新检测，请稍后再试。"
        elif options:
            types = {"format_check": "格式", "term_check": "术语", "structure_check": "结构", "numeric_check": "数值"}
            labels = [f"- {row['title'] or '论文 #' + str(row['file_id'])} | "
                      f"{datetime.fromtimestamp(row['updated_at']).strftime('%m-%d %H:%M')} | "
                      f"{'、'.join(types[check] for check in row['checks'])} | {history_code(row['run_id'])}"
                      for row in options[:6]]
            if require_number:
                prefix = "历史目录只列出最近的检测，不能自动确认是哪一轮。"
            else:
                prefix = "找到多条相关检测，尚不能确定是哪一轮。" if candidates else "没找到可确认的目标记录。"
            answer = prefix + "请回复要查看的记录编号：\n\n" + "\n".join(labels)
        else:
            answer = "当前对话没有可读取的历史检测记录。不会改用其他对话的结果或重新检测。"
        self.waiting = {"question": answer, "missing_slots": ["check_result"], "requested_checks": []}
        self.trace.append({"action": "select_history_result",
                           "status": (lookup or {}).get("mode") or ("ambiguous" if candidates else "not_found")})

    def bind_history_record(self, row):
        self.history_run = row
        self.result_reference = {"file_id": row["file_id"], "title": row["title"],
                                 "history_ref": history_code(row["run_id"]), "checks": row["checks"]}
        self.trace.append({"action": "select_history_result", "run_id": row["run_id"], "file_id": row["file_id"]})

    async def lookup_history(self, state):
        try:
            lookup = await asyncio.to_thread(self._call_flask_history, state)
            if lookup.get("mode") not in {"default", "selected", "ambiguous", "not_found"}:
                raise ValueError("invalid history lookup response")
            if lookup["mode"] == "selected" and (not isinstance(lookup.get("record"), dict)
                                                 or not isinstance(lookup.get("read_grant"), str)):
                raise ValueError("history selection has no read grant")
        except (ValueError, AttributeError, OSError):
            lookup = {"mode": "unavailable"}
        self.apply_history_reference(state, lookup)

    def _scope_error(self, action):
        if action in {'numeric_check', 'structure_check'} and self.active_format_profile == ENGLISH_PROFILE:
            return '该工具用于学位论文，不会对英文期刊模板执行。'
        if action == 'term_check' and self.active_format_profile == ENGLISH_PROFILE:
            return '本版没有接入英文专用术语检测，不会改用硕士论文术语检测。'
        if not self.turn_state:
            return None
        if self.turn_state["kind"] != "check":
            return "本轮不是启动检测的请求；按当前目标回答，不得执行检查。"
        if action not in self.turn_state["requested_checks"]:
            return "该检查不在已明确的任务范围内；范围未知时必须追问，不能默认综合检查。"
        return None

    def answer_style(self):
        if ((self.turn_state or {}).get("kind") == "result_followup"
                and self.payload.get("result_reply_style") == PRIORITY_THREE):
            return PRIORITY_THREE_INSTRUCTION
        return None

    def record_plan(self, goal, steps):
        if not isinstance(goal, str) or not isinstance(steps, list) or not all(isinstance(s, str) for s in steps):
            return {"success": False, "message": "计划需要文本目标和步骤列表。"}
        self.plan = {"goal": goal[:500], "steps": [s[:300] for s in steps[:8]]}
        self.trace.append({"action": "record_plan", **self.plan})
        return {"success": True, "plan": self.plan}

    def guidance(self, topic):
        result = get_guidance(topic, self.active_format_profile)
        self.trace.append({"action": "get_paper_guidance", "topic": topic, "success": result["success"],
                           'format_profile': self.active_format_profile})
        return result

    def search_knowledge(self, query, limit=6):
        result = PaperKnowledge().search(query, limit)
        self.read_observations.append({'action': 'search_paper_knowledge', 'result': result})
        self.trace.append({'action': 'search_paper_knowledge', 'query': query, 'success': result['success'],
                           'matches': len((result.get('data') or {}).get('matches', []))})
        return result

    def ask_user(self, question, missing_slots, requested_checks):
        slots = set(get_args(MissingSlot))
        if (not isinstance(question, str) or not question.strip() or not isinstance(missing_slots, list)
                or not missing_slots or any(s not in slots for s in missing_slots)
                or not isinstance(requested_checks, list)
                or any(s not in get_args(CheckAction) or s not in self.payload.get("allowed_checks", [])
                       for s in requested_checks)):
            return {"success": False, "message": "请给出问题、有效缺失信息和检查类型。"}
        missing_slots = list(missing_slots)
        check_turn = not self.turn_state or self.turn_state['kind'] == 'check'
        if check_turn and "file" in missing_slots and not requested_checks and "task_type" not in missing_slots:
            missing_slots.append("task_type")
        if self.turn_state:
            if self.turn_state['kind'] == 'work' and (requested_checks or 'task_type' in missing_slots):
                return {'success': False, 'message': '后台任务不需要选择单篇检查类型，请仅追问所缺附件或授权。'}
            if self.turn_state['kind'] == 'batch' and requested_checks:
                return {'success': False, 'message': '批次报告不授权执行单篇检测，requested_checks 必须为空。'}
            if self.turn_state["kind"] == "conversation":
                return {"success": False, "message": "本轮是普通交流，不应重新追问原检测任务。"}
            if self.turn_state["kind"] == "check":
                agreed = self.turn_state["requested_checks"]
                if set(requested_checks) != set(agreed) or (agreed and "task_type" in missing_slots):
                    return {"success": False, "message": "追问必须保留已确认的检查范围，不能重复确认类型或另选类型。"}
                expected_missing = (self.context.get("pending_task") or {}).get("missing_slots") or []
                if set(missing_slots) != set(expected_missing):
                    return {"success": False, "message": "请仅追问当前任务实际缺少的信息；文件和范围齐全时应继续已约定的检查。"}
            if self.turn_state["kind"] == "result_followup" and "check_result" in missing_slots and self.context.get("last_result_summary"):
                return {"success": False, "message": "当前已有结果，请先读取 get_last_result，不要要求重新检测。"}
            if self.turn_state["kind"] == "result_followup" and "check_result" in missing_slots and self.result_reference:
                attempts = [row for row in self.read_observations if row["action"] == "get_result_details"]
                if not attempts or any(row["result"].get("success") for row in attempts):
                    return {"success": False, "message": "当前有论文明细查询引用，请先调用 get_result_details 核实记录；摘要为空不表示未检测。"}
            if self.turn_state["kind"] == "result_followup" and (requested_checks or {"file", "task_type"}.intersection(missing_slots)):
                return {"success": False, "message": "结果追问只读取已有结果，不能转成新的检测任务。"}
        if check_turn and "file" in missing_slots and self.files:
            return {"success": False, "message": "当前任务已有 available_files，不能再次请求上传同一篇论文。"}
        if requested_checks and "task_type" in missing_slots:
            return {"success": False, "message": "已声明 requested_checks，不再缺少检查类型；按已明确范围继续。"}
        self.waiting = {"question": question[:1000], "missing_slots": list(dict.fromkeys(missing_slots)),
                        "requested_checks": list(dict.fromkeys(requested_checks)),
                        "goal": ((self.context.get("pending_task") or {}).get("goal") if check_turn else None)
                        or self.plan.get("goal") or self.payload.get("message", "")}
        if self.turn_state and self.turn_state["kind"] == "check":
            self.waiting["task_kind"] = "paper_check"
            if self.active_format_profile == ENGLISH_PROFILE:
                self.waiting['format_profile'] = ENGLISH_PROFILE
        elif self.turn_state and self.turn_state['kind'] == 'work':
            self.waiting.update(task_kind='work', work_action=self.turn_state['work_action'])
        self.trace.append({"action": "ask_user", **self.waiting})
        return {"success": True, "status": "awaiting_input", **self.waiting}

    async def work_tool(self, action):
        async with self.lock:
            return await self._work_tool(action)

    async def _work_tool(self, action):
        if action == 'start_batch_format' and self.active_format_profile == ENGLISH_PROFILE:
            return {'success': False, 'message': '本版英文期刊仅接入单篇格式检测，不会改用硕士论文批量检测。'}
        state = self.turn_state or {}
        work = self.payload.get('available_work')
        if (self.payload.get('role') != 'secretary' or state.get('kind') != 'work'
                or state.get('work_action') != action or not work or self.finalizing or self.waiting):
            return {'success': False, 'message': '本轮未授权该后台操作，或缺少已上传附件。'}
        if action in self.work_observations:
            return self.work_observations[action]
        base = os.getenv('FLASK_AGENT_BASE_URL', 'http://127.0.0.1:5000').rstrip('/')
        raw = json.dumps({'action': action, 'job_id': work['job_id'], 'grant': self.payload.get('tool_grant')}).encode()
        req = urlrequest.Request(base + '/api/agent/internal/work-tool', data=raw, method='POST',
            headers={'Content-Type': 'application/json', 'X-Agent-Internal-Token': os.getenv('AGENT_INTERNAL_TOKEN', 'dev-agent-internal-token')})
        def call():
            try:
                with urlrequest.urlopen(req, timeout=30) as response:
                    return json.loads(response.read().decode('utf-8'))
            except urlerror.HTTPError as exc:
                return json.loads(exc.read().decode('utf-8'))
        if action in {'start_batch_format', 'start_pdf_extract'}:
            self.work_mutation_unconfirmed = True
            try:
                result = await asyncio.to_thread(call)
                if not isinstance(result, dict) or type(result.get('success')) is not bool:
                    raise ValueError('Invalid background launch observation.')
            except Exception:
                result = {'success': False, 'status': 'uncertain', 'message': '后台任务启动状态待确认，请查询原请求。'}
            self.work_mutation_unconfirmed = result.get('status') in {'uncertain', 'in_progress'}
        else:
            result = await asyncio.to_thread(call)
        self.work_observations[action] = result
        self.trace.append({'action': action, 'success': result.get('success') is True})
        return result

    def get_last_result(self):
        if self.history_run:
            self.trace.append({"action": "get_last_result", "success": False})
            return {"success": False, "message": "已选定历史检测。请使用 get_result_details 读取这次的实际明细。"}
        result = self.context.get("last_result_summary")
        self.trace.append({"action": "get_last_result", "success": bool(result)})
        if not result:
            return {"success": False, "message": "当前会话没有检测摘要；这不代表所选论文没有历史结果。"
                    "有 result_reference 时请调用 get_result_details 查询已保存明细。"}
        return {"success": True, "data": result, "interpretation_limits": [
            "这里只是检测摘要；更多已保存内容可用 get_result_details 分页查询，仍不能读取论文全文或定位未返回的段落。",
            "仅解释实际返回的问题，不能猜测尚未读取的失败项。",
            "相似术语对仅供人工核对；新术语数量为零不代表全部术语正确、规范或已被术语库收录。",
            "修改建议要标明是建议，不得虚构术语定义、关系或未经检索的规范依据。",
        ]}

    def format_rules(self, module="", section="overview"):
        if self.finalizing or self.cancelled or self.waiting:
            return {"success": False, "message": "当前状态不能再查询规则。"}
        result = get_format_rules(module, section, self.active_format_profile)
        self.read_observations.append({"action": "get_format_rules", "result": result})
        self.trace.append({"action": "get_format_rules", "module": module, "section": section,
                           "success": bool(result.get("success")), "source": (result.get("data") or {}).get("source")})
        return result

    async def get_result_details(self, section, module="", offset=0, limit=5):
        try:
            validate_detail_query(section, module, offset, limit)
        except ValueError as exc:
            return {"success": False, "message": str(exc)}
        if self.external_reference and section == "format_issues":
            module = explicit_read_module(self.payload.get("message", "")) or module
        if self.finalizing or self.cancelled or self.waiting:
            return {"success": False, "message": "当前状态不能再读取检测明细。"}
        reference = self.result_reference or (self.files.get(self.checked_file_id) if self.checked_file_id else None)
        if not reference or type(reference.get("file_id")) is not int:
            result = {"success": False, "message": "当前没有可查询明细的论文引用；可先查看本会话已有摘要。"}
        else:
            file_id, action = reference["file_id"], SECTIONS[section]
            has_current_result = not self.history_run and self.checked_file_id == file_id and action in self.results
            key = (file_id, section, module, offset, limit, has_current_result)
            if key not in self.detail_cache:
                if has_current_result:
                    result = build_details_page(self.results[action], section, module, offset, limit,
                                                {"kind": "current_run", "file_id": file_id, "title": reference.get("title"),
                                                 "action": action})
                elif self.history_run and action not in self.history_run["checks"]:
                    result = {"success": False, "message": "这次历史检测没有保存该类明细；不会改用其他检测记录。"}
                else:
                    try:
                        args = (file_id, section, module, offset, limit)
                        if self.history_run:
                            args += (self.history_run["run_id"],)
                        result = await asyncio.to_thread(self.detail_caller, *args)
                        if not isinstance(result, dict) or type(result.get("success")) is not bool:
                            raise ValueError("invalid detail response")
                        if self.history_run and result["success"]:
                            source = (result.get("data") or {}).get("source") or {}
                            if source.get("task_id") != self.history_run["run_id"] or source.get("file_id") != file_id:
                                raise ValueError("history source does not match selected run")
                    except Exception:
                        result = {"success": False, "message": "明细暂时无法读取；本轮没有重新执行检测。"}
                self.detail_cache[key] = result
            result = self.detail_cache[key]
        self.read_observations.append({"action": "get_result_details", "result": result})
        data = result.get("data") or {}
        observed_profile = (data.get('source') or {}).get('format_profile')
        if (result.get('success') and observed_profile in {DEFAULT_PROFILE, ENGLISH_PROFILE}
                and (self.turn_state or {}).get('format_profile_source') != 'current_message'):
            self.active_format_profile = observed_profile
        self.trace.append({"action": "get_result_details", "section": section, "module": module, "offset": offset,
                           "success": bool(result.get("success")), "source": data.get("source"),
                           "item_ids": [item.get("item_id") for item in data.get("items", [])]})
        return result

    def cancel_task(self):
        if self.turn_state and self.turn_state["kind"] != "cancel":
            return {"success": False, "message": "本轮用户未取消任务，不能丢弃待完成目标。"}
        self.cancelled = True
        self.waiting = None
        self.trace.append({"action": "cancel_task"})
        return {"success": True, "status": "cancelled"}

    async def statistics(self):
        async with self.lock:
            if (self.finalizing or (self.read_only and "statistics" not in self.recovery_reads) or self.waiting or self.cancelled
                    or not self.payload.get("can_query_statistics")
                    or (self.turn_state and self.turn_state["kind"] != "other")):
                return {"success": False, "message": "当前任务不能查询统计。"}
            if self.statistics_result is None:
                try:
                    self.statistics_result = await asyncio.to_thread(self.tool_caller, "statistics", None)
                    if not isinstance(self.statistics_result, dict):
                        raise ValueError("invalid statistics result")
                except Exception:
                    self.statistics_result = {"success": False, "message": "统计查询工具调用失败。"}
                self.trace.append({"action": "statistics", "success": bool(self.statistics_result.get("success"))})
            return self.statistics_result

    async def check(self, action, file_id):
        # Serialize business writes, including when the model requests parallel tools.
        async with self.lock:
            if self.finalizing or self.read_only:
                return {"success": False, "message": "当前仅校验最终回复，不能再启动检查。"}
            if self.check_unconfirmed:
                return {"success": False, "status": "uncertain", "message": "已有检查结果待确认，本轮不启动下一项检查。"}
            if self.waiting or self.cancelled:
                return {"success": False, "message": "任务正在等待用户补充信息或已取消，不能执行检查。"}
            scope_error = self._scope_error(action)
            if scope_error:
                self.trace.append({"action": action, "status": "blocked", "reason": "turn_scope"})
                return {"success": False, "message": scope_error}
            if type(file_id) is not int or file_id not in self.files:
                result = {"success": False, "message": "该论文不在当前任务范围内，请请求用户上传或选择论文。"}
                self.trace.append({"action": action, "status": "blocked"})
                return result
            if action not in self.payload.get("allowed_checks", []):
                self.trace.append({"action": action, "status": "blocked"})
                return {"success": False, "message": "当前登录角色不允许该检查。"}
            if not self.results and file_id == self.previous_file_id:
                self.results.update({name: value for name, value in self.previous_results.items()
                                     if not self.turn_state or name in self.turn_state["requested_checks"]})
                self.trace.extend({"action": "reuse_result", "tool": name, "file_id": file_id,
                                   "success": True} for name in self.results)
                if self.results:
                    self.checked_file_id = file_id
            if action in self.results:
                return compact_observation(self.results[action])
            if self.checked_file_id is not None and self.checked_file_id != file_id:
                return {"success": False, "message": "本版本每个任务仅处理一篇论文。"}
            self.checked_file_id = file_id
            self.check_in_flight = True
            try:
                result = await asyncio.to_thread(self.tool_caller, action, file_id)
                if not isinstance(result, dict) or not isinstance(result.get("success"), bool):
                    raise ValueError("invalid tool result")
            except Exception:
                result = {"success": False, "status": "uncertain",
                          "message": "检查请求的结果未确认；请查看进度，本轮不自动重试。"}
            self.check_in_flight = False
            unconfirmed = result.get("status") in {"uncertain", "in_progress"}
            self.check_unconfirmed |= unconfirmed
            self.results[action] = result
            observation = compact_observation(result)
            self.trace.append({"action": action, "file_id": file_id, "success": result["success"],
                               "status": "uncertain" if unconfirmed else "succeeded" if result["success"] else "failed",
                               "observation": observation})
            return observation

    def _call_flask(self, action, file_id):
        base = os.getenv("FLASK_AGENT_BASE_URL", "http://127.0.0.1:5000").rstrip("/")
        data = {"action": action, "file_id": file_id, 'format_profile': self.active_format_profile,
                "grant": self.payload.get("tool_grant", "")}
        if action in get_args(CheckAction) and self.payload.get("record_check_plan") and self.turn_state:
            data["requested_checks"] = self.turn_state["requested_checks"]
        raw = json.dumps(data).encode("utf-8")
        req = urlrequest.Request(base + "/api/agent/internal/dynamic-tool", data=raw, method="POST",
                                 headers={"Content-Type": "application/json", "X-Agent-Internal-Token":
                                          os.getenv("AGENT_INTERNAL_TOKEN", "dev-agent-internal-token")})
        try:
            with urlrequest.urlopen(req, timeout=180) as response:
                return json.loads(response.read().decode("utf-8"))
        except urlerror.HTTPError as exc:
            return json.loads(exc.read().decode("utf-8"))

    def _call_flask_batch(self, action, batch_id):
        base = os.getenv('FLASK_AGENT_BASE_URL', 'http://127.0.0.1:5000').rstrip('/')
        raw = json.dumps({'grant': self.payload.get('tool_grant', ''), 'action': action, 'batch_id': batch_id}).encode('utf-8')
        req = urlrequest.Request(base + '/api/agent/internal/batch-tool', data=raw, method='POST',
                                 headers={'Content-Type': 'application/json', 'X-Agent-Internal-Token': os.getenv('AGENT_INTERNAL_TOKEN', 'dev-agent-internal-token')})
        try:
            with urlrequest.urlopen(req, timeout=90) as response:
                return json.loads(response.read().decode('utf-8'))
        except urlerror.HTTPError as exc:
            return json.loads(exc.read().decode('utf-8'))

    async def batch_tool(self, action, batch_id=None):
        if (not self.payload.get('can_query_batches') or self.payload.get('role') != 'secretary'
                or self.finalizing or (self.read_only and action not in self.recovery_reads) or self.waiting or self.cancelled
                or (self.turn_state or {}).get('kind') != 'batch'):
            return {'success': False, 'message': '当前轮不能访问批次工具。'}
        selected = (self.turn_state or {}).get('batch_id')
        if action != 'list_batches' and (type(batch_id) is not int or batch_id != selected):
            return {'success': False, 'message': '请先明确选择本轮要分析的批次。'}
        async with self.lock:
            key = (action, batch_id)
            if key not in self.batch_observations:
                if action == 'export_batch_report':
                    self.work_mutation_unconfirmed = True
                try:
                    result = await asyncio.to_thread(self.batch_caller, action, batch_id)
                    if not isinstance(result, dict) or type(result.get('success')) is not bool:
                        raise ValueError('Invalid batch observation.')
                except Exception:
                    result = {'success': False, 'message': '批次工具暂时不可用，本轮没有启动检测；可稍后查询原请求。'}
                    if action == 'export_batch_report':
                        result.update(status='uncertain', message='报告导出状态待确认，请查询原请求。')
                if action == 'export_batch_report':
                    self.work_mutation_unconfirmed = result.get('status') in {'uncertain', 'in_progress'}
                self.batch_observations[key] = result
                self.trace.append({'action': action, 'batch_id': batch_id, 'success': bool(result.get('success'))})
            result = self.batch_observations[key]
            # Bound the model observation; the downloadable report still covers all stored records.
            return compact_batch_observation(result)

    def _call_flask_history(self, state):
        base = os.getenv("FLASK_AGENT_BASE_URL", "http://127.0.0.1:5000").rstrip("/")
        query = {"grant": self.payload.get("tool_grant", ""), "message": self.payload.get("message", "")}
        for key in ("history_quote", "history_action", "history_continue", "history_order", "history_order_quote"):
            if key in state:
                query[key] = state[key]
        req = urlrequest.Request(base + "/api/agent/internal/result-history",
            data=json.dumps(query, ensure_ascii=False).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "X-Agent-Internal-Token":
                     os.getenv("AGENT_INTERNAL_TOKEN", "dev-agent-internal-token")})
        with urlrequest.urlopen(req, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))

    def _call_flask_details(self, file_id, section, module, offset, limit, history_run_id=None):
        base = os.getenv("FLASK_AGENT_BASE_URL", "http://127.0.0.1:5000").rstrip("/")
        query = {"grant": self.payload.get("tool_grant", ""), "file_id": file_id, "section": section,
                 "module": module, "offset": offset, "limit": limit}
        if history_run_id is not None:
            query["history_run_id"] = history_run_id
            if self.history_read_grant:
                query["grant"] = self.history_read_grant
        raw = json.dumps(query).encode("utf-8")
        req = urlrequest.Request(base + "/api/agent/internal/result-details", data=raw, method="POST",
                                 headers={"Content-Type": "application/json", "X-Agent-Internal-Token":
                                          os.getenv("AGENT_INTERNAL_TOKEN", "dev-agent-internal-token")})
        try:
            with urlrequest.urlopen(req, timeout=20) as response:
                return json.loads(response.read().decode("utf-8"))
        except urlerror.HTTPError as exc:
            return json.loads(exc.read().decode("utf-8"))

    def apply_decision(self, decision):
        if (self.turn_state or {}).get('kind') == 'work' and decision['action'] == 'reply' and self.payload.get('role') == 'secretary':
            expected = self.turn_state.get('work_action')
            if expected not in self.work_observations:
                raise InvalidAgentDecision('Read or execute the requested background tool before claiming its outcome.')
        if self.payload.get('can_query_batches') and (self.turn_state or {}).get('kind') == 'batch' and decision['action'] == 'reply':
            selected = self.turn_state.get('batch_id')
            if selected is not None and not any(a in {'get_batch_analysis', 'export_batch_report'} for a, _ in self.batch_observations):
                raise MissingBatchObservation('Read the selected batch before reporting its facts.')
            if selected is None and not self.batch_observations:
                raise MissingBatchCatalogObservation('List available batches before responding about batch availability.')
            if selected is None and any((r.get('data') or {}).get('batches') for (a, _), r in self.batch_observations.items() if a == 'list_batches'):
                raise InvalidAgentDecision('Available batches require a batch_id clarification, not an automatic selection.')
        if decision["action"] == "reply" and decision["requested_checks"]:
            agreed = self.turn_state["requested_checks"] if self.turn_state else []
            if set(decision["requested_checks"]) != set(agreed):
                raise InvalidAgentDecision("A reply may only restate the agreed check scope, not authorize new checks.")
        if self.turn_state:
            kind = self.turn_state["kind"]
            if (decision["action"] == "cancel") != (kind == "cancel"):
                raise InvalidAgentDecision("Cancellation must match the current user goal.")
            if kind == "result_followup":
                if (self.result_reference and not self.context.get("last_result_summary")
                        and not any(row["action"] == "get_result_details" for row in self.read_observations)):
                    raise MissingDetailsObservation("Query get_result_details before concluding that the selected paper has no saved results.")
                if not any(item["action"] in {"get_last_result", "get_result_details"} for item in self.trace):
                    raise MissingResultObservation("Read get_last_result before interpreting prior results.")
                has_details = any(row["action"] == "get_result_details" and row["result"].get("success")
                                  for row in self.read_observations)
                if ((self.context.get("last_result_summary") or has_details) and decision["action"] == "reply"
                        and not {"get_last_result", "get_result_details"}.intersection(decision["evidence_tools"])):
                    raise InvalidAgentDecision("Result follow-up must cite the actual result observation.")
            if kind == "check" and decision["action"] == "reply":
                checks = self.turn_state["requested_checks"]
                if not self.files or not checks:
                    raise InvalidAgentDecision("Missing file or scope requires a clarification decision.")
                if any(name not in self.results for name in checks):
                    raise InvalidAgentDecision("Agreed checks have not all been attempted; do not claim completion.")
        observed = {item["action"] for item in self.trace if item.get("success") is True}
        observed.update(action for action, result in self.results.items() if result.get("success") is True)
        if ("statistics" in decision["evidence_tools"] and "statistics" not in observed
                and self.payload.get("can_query_statistics") and not self.read_only
                and (self.turn_state or {}).get("kind") == "other"):
            raise MissingStatisticsObservation("Read statistics before reporting database counts.")
        if (decision['action'] == 'reply' and (self.turn_state or {}).get('knowledge_query')
                and 'search_paper_knowledge' not in observed):
            raise MissingKnowledgeObservation('The interpreted user goal requires an actual school-knowledge read before answering.')
        if 'search_paper_knowledge' in decision['evidence_tools'] and 'search_paper_knowledge' not in observed:
            raise MissingKnowledgeObservation('Read school knowledge before citing its passages or metadata.')
        if any(name not in observed for name in decision["evidence_tools"]):
            raise InvalidAgentDecision("Result evidence must come from successful tool observations.")
        knowledge = {match['citation_id']: match for row in self.read_observations
                     if row['action'] == 'search_paper_knowledge' and row['result'].get('success')
                     for match in (row['result'].get('data') or {}).get('matches', [])}
        # Citation typography is an output-adapter concern, not a new fact.
        # Normalize only IDs proven by this turn's observations; unknown IDs still fail.
        decision = dict(decision)
        marker = r'\[(?:citation_id\s*[:：]\s*)?(K[0-9a-f]{12})\]|【(K[0-9a-f]{12})】|(?<!\w)(K[0-9a-f]{12})(?!\w)'
        def canonical(match):
            key = next(group for group in match.groups() if group)
            return '[' + key + ']' if key in knowledge else match.group()
        decision['answer'] = re.sub(marker, canonical, decision['answer'])
        citations = set(re.findall(r'(?<!\w)(K[0-9a-f]{12})(?!\w)', decision['answer']))
        if citations - knowledge.keys():
            raise MissingKnowledgeObservation('Knowledge citations must refer to passages actually retrieved this turn. Re-search before citing prior-turn passages.')
        if citations and 'search_paper_knowledge' not in decision['evidence_tools']:
            raise InvalidAgentDecision('School citations require search_paper_knowledge as actual evidence.')
        if 'search_paper_knowledge' in decision['evidence_tools'] and knowledge and not citations:
            raise InvalidAgentDecision('Cite an actual [citation_id] when answering from retrieved school passages.')
        issue = knowledge_answer_issue(decision['answer'], list(knowledge.values()))
        if issue:
            raise InvalidAgentDecision(issue)
        if self.cancelled and decision["action"] != "cancel":
            raise InvalidAgentDecision("Cancelled tasks require a cancel decision.")
        if self.waiting and decision["action"] != "clarify":
            raise InvalidAgentDecision("A clarification tool result requires a clarify decision.")
        if decision["action"] == "clarify":
            if any(action not in self.payload.get("allowed_checks", []) for action in decision["requested_checks"]):
                raise InvalidAgentDecision("Requested checks are outside the granted scope.")
            result = self.ask_user(decision["answer"], decision["missing_slots"], decision["requested_checks"])
            if not result["success"]:
                raise InvalidAgentDecision("Clarification could not be persisted.")
            self.trace[-1]["source"] = "model_final_decision"
        elif decision["action"] == "cancel" and not self.cancelled:
            if not self.cancel_task()["success"]:
                raise InvalidAgentDecision("Cannot cancel an unrelated turn.")
            self.trace[-1]["source"] = "model_final_decision"
        self.decision = decision

    def response(self, model_result=None, error=None):
        model_result = model_result or {}
        tool_result = dict(self.results)
        if self.preference_proposal and not error:
            tool_result["preference_proposal"] = self.preference_proposal
        if self.work_observations:
            tool_result['background_job'] = next(reversed(self.work_observations.values())).get('data')
        batch_success = [(key, result) for key, result in self.batch_observations.items() if result.get('success')]
        batch_result = next((result for (action, _), result in reversed(batch_success) if action != 'list_batches'), None)
        if batch_result:
            batch_data = batch_result.get('data') or {}
            tool_result['batch_reference'] = {'batch_id': batch_data['batch_id']}
            exported = next((r['data'] for (a, _), r in reversed(batch_success) if a == 'export_batch_report'), None)
            analysis = next((r['data'] for (a, _), r in reversed(batch_success) if a == 'get_batch_analysis'), None)
            # When a running batch changes between reads, show the same snapshot as the exported report.
            if exported:
                analysis = exported
            if analysis:
                tool_result['batch_analysis'] = {**analysis, 'papers': analysis.get('papers', [])[:10],
                                                 'paper_sample_truncated': len(analysis.get('papers', [])) > 10}
            if exported:
                tool_result['batch_artifacts'] = exported['artifacts']
        catalog = next((r['data'].get('batches', []) for (a, _), r in reversed(batch_success) if a == 'list_batches'), [])
        if catalog and (self.turn_state or {}).get('batch_id') is None:
            tool_result['batch_choices'] = catalog
        if self.checked_file_id is not None:
            tool_result.update(self.files[self.checked_file_id])
        failed = any(not result.get("success") for result in self.results.values())
        if self.statistics_result is not None:
            tool_result["data"] = self.statistics_result.get("data") or {}
            failed = failed or not self.statistics_result.get("success")
        answer = self.decision["answer"] if self.decision else str(model_result.get("output") or "").strip()
        status = "completed"
        intent = "general_chat"
        if self.batch_observations:
            intent = 'batch_report'
            failed = failed or any(not r.get('success') for r in self.batch_observations.values())
        elif self.work_observations:
            intent = 'background_work'
            failed = failed or any(not r.get('success') for r in self.work_observations.values())
        elif self.results:
            intent = "paper_check" if len(self.results) > 1 else next(iter(self.results))
        elif self.statistics_result is not None:
            intent = "statistics"
        elif any(item["action"] in {"get_last_result", "get_result_details"} for item in self.trace):
            intent = "result_followup"
        if self.work_mutation_unconfirmed:
            status = "uncertain"
            answer = "后台任务操作状态尚未确认，请查看原请求进度，不要重新提交。"
        elif self.check_in_flight or self.check_unconfirmed:
            status = "uncertain"
            answer = "检测请求的完成状态尚未确认，请查看进度；不会自动重新检测。"
        elif error or model_result.get("result_type") == "error" or (not answer and not self.waiting and not self.cancelled):
            status = "partial" if self.results else "unavailable"
            if error == "model_account_unavailable":
                answer = "百炼模型服务因账户欠费或余额状态拒绝调用，请检查阿里云账户状态后再试。"
            elif error == "missing_model_key":
                answer = "模型服务未配置，请先检查服务配置。"
            elif error == "agent_timeout":
                answer = "智能体处理超时，暂未能生成答复。"
            elif error == "invalid_agent_decision":
                answer = "智能体回复的任务状态未通过校验，本轮未确认完成；请稍后重试。"
            elif error == "invalid_turn_state":
                answer = "这轮没能确认你的要求。请补充或换个说法再发。"
            else:
                answer = "动态智能体暂时未能完成回复。"
            if self.results:
                answer += "已调用的检查结果保留在下方，请查看报告；本轮没有重复执行检查。"
            elif error == "invalid_turn_state":
                answer += "本轮没有启动新的检查。"
                if self.files:
                    answer += "当前论文仍保留。"
            elif self.files:
                answer += "本轮没有执行检查，已上传论文仍保留在当前会话。请稍后重试。"
            else:
                answer += "本轮没有启动新的检查。请稍后重试。"
        elif self.waiting:
            intent, status, answer = "clarification", "awaiting_input", self.waiting["question"]
            tool_result.update({"recoverable": True, "next_action": "ask_user",
                               "missing_slots": self.waiting["missing_slots"]})
        elif self.cancelled:
            status, answer = "cancelled", "已取消当前待处理任务。"
        elif failed:
            status = "partial"
        tool_result["success"] = not failed
        sources = [{"tool": row["action"], **row["result"]["data"]["source"]}
                   for row in self.read_observations if row["result"].get("success")
                   and (row["result"].get("data") or {}).get("source")]
        if sources:
            tool_result["evidence_sources"] = sources
        answer_citations = set(re.findall(r'\[(K[0-9a-f]{12})\]', answer))
        knowledge_sources = {match['citation_id']: {'tool': 'search_paper_knowledge', **match}
                             for row in self.read_observations if row['action'] == 'search_paper_knowledge'
                             and row['result'].get('success') for match in (row['result'].get('data') or {}).get('matches', [])
                             if match['citation_id'] in answer_citations}
        if knowledge_sources:
            tool_result.setdefault('evidence_sources', []).extend(knowledge_sources.values())
        if batch_result:
            source_action = 'export_batch_report' if exported else 'get_batch_analysis'
            tool_result.setdefault('evidence_sources', []).append({'tool': source_action, **batch_result['data']['source']})
        pages = {}
        for row in self.read_observations:
            data = row["result"].get("data") or {}
            if row["action"] != "get_result_details" or not row["result"].get("success") or not data.get("page_summary"):
                continue
            source = data.get("source") or {}
            reference = self.result_reference or self.files.get(self.checked_file_id) or {}
            file_id = source.get("file_id", reference.get("file_id"))
            page = {key: data.get(key) for key in ("section", "module", "offset", "limit", "next_offset", "item_unit")}
            page.update(data["page_summary"])
            page.update({"file_id": file_id, "title": source.get("title", reference.get("title")), "source": source})
            if self.history_run:
                page["history_ref"] = history_code(self.history_run["run_id"])
            if self.external_reference:
                page["external_reference"] = {key: self.external_reference[key] for key in ("conversation_id", "run_id")}
            key = (file_id, page["section"], page["module"], page["offset"])
            pages.pop(key, None)
            pages[key] = page
        if pages:
            tool_result["detail_pages"] = list(pages.values())
        pending = self.context.get("pending_task")
        primary_check = pending and pending.get('task_kind') != 'work' and (pending.get("task_kind") == "paper_check" or pending.get("requested_checks")
                                     or {"file", "task_type"}.intersection(pending.get("missing_slots") or []))
        if self.waiting and not self.history_waiting and (
                not self.turn_state or self.turn_state["kind"] in {'check', 'work'} or not primary_check):
            pending = self.waiting
        if (status == 'completed' and self.work_observations and pending and pending.get('task_kind') == 'work'
                and pending.get('work_action') == (self.turn_state or {}).get('work_action')):
            pending = None
        if status == 'completed' and batch_result and not primary_check:
            pending = None
        if self.cancelled or (status == "completed" and self.results):
            pending = None
        return {"success": status in {"completed", "awaiting_input", "cancelled"} and not failed,
                "intent": intent, "answer": answer, "status": status, "tool_result": tool_result,
                "plan": self.plan, "execution_trace": self.trace, "pending_task": pending,
                "clarification": self.waiting, "turn_state": self.turn_state,
                "routed_by": "jiuwen_react_agent", "error_code": error, "decision": self.decision}


class MissingResultObservation(InvalidAgentDecision):
    tool_name = "get_last_result"


class MissingStatisticsObservation(MissingResultObservation):
    tool_name = "statistics"


class MissingDetailsObservation(MissingResultObservation):
    tool_name = "get_result_details"


class MissingBatchObservation(MissingResultObservation):
    tool_name = 'get_batch_analysis'


class MissingBatchCatalogObservation(MissingResultObservation):
    tool_name = 'list_batches'


class MissingKnowledgeObservation(MissingResultObservation):
    tool_name = 'search_paper_knowledge'


def compact_observation(result):
    data = result.get("data") or {}
    observation = {"success": bool(result.get("success")), "message": result.get("message", "")}
    from agent.observations import document_observation
    if summary := document_observation(data):
        return {**observation, **summary}
    if "summary" in data:
        for key in ('format_profile', 'format_profile_label', 'warnings', 'incomplete', 'module_errors', 'unavailable_checks',
                    'report_saved', 'annotated_saved', 'annotation_warning'):
            if key in data:
                observation[key] = data[key]
        observation["summary"] = data["summary"]
        failed = []
        for module, info in (data.get("results") or {}).items():
            for name, check in (info.get("checks") or {}).items():
                if isinstance(check, dict) and not check.get("ok", True):
                    failed.append({"module": module, "check": name, "messages": check.get("messages", [])[:3]})
        observation["failed_items"] = failed[:10]
        observation["interpretation_limits"] = [
            "failed_items 只列出实际返回的部分明细，不代表全部失败项；不能猜测未列出的错误。",
            "更多已保存明细可通过 get_result_details 分页查询，但不能据此读取全文或定位未返回的段落。",
        ]
    if "total_terms" in data:
        observation.update(summarize_terms(data))
        observation.setdefault("interpretation_limits", []).extend([
            "候选术语和相似术语对不是已判定的错误，需结合用户提供的原文人工核对。",
            "new_term_count 为零不代表全部术语正确、规范或已经在术语库中收录。",
            "没有定义检索结果时，不能断言某对术语同义、为变体或推荐某标准作为术语定义依据。",
            "分级数量只用 severity_counts；示例可能截断，不能从示例推算全量分级。",
        ])
    return observation


def compact_batch_observation(result):
    data = dict(result.get('data') or {})
    if isinstance(data.get('papers'), list):
        data['paper_sample_truncated'] = len(data['papers']) > 10
        data['papers'] = data['papers'][:10]
    if isinstance(data.get('module_statistics'), list):
        data['module_statistics_truncated'] = len(data['module_statistics']) > 30
        data['module_statistics'] = data['module_statistics'][:30]
    return {**result, 'data': data}


def build_react_agent(run, api_key):
    from agent.model_transport import paper_model_configs
    from openjiuwen.core.foundation.llm import Model
    from openjiuwen.core.foundation.tool import tool
    from openjiuwen.core.runner import Runner
    from openjiuwen.core.single_agent import AgentCard, ReActAgent, ReActAgentConfig

    run_id = "paper-react-" + uuid4().hex
    client_config, model_config = paper_model_configs(api_key)
    config = ReActAgentConfig(
        model_name=os.getenv("MODEL_NAME", "qwen-plus"),
        model_client_config=client_config, model_config_obj=model_config,
        max_iterations=6, prompt_template=[{"role": "system", "content": SYSTEM_PROMPT}],
    )
    agent = ReActAgent(AgentCard(id=run_id, name="paper_assistant", description="论文动态检查助手"))
    agent.configure(config)
    run.llm = Model(model_client_config=config.model_client_config, model_config=config.model_config_obj)
    agent.set_llm(run.llm)

    @tool(name="record_plan", description="记录或更新简短的任务目标和拟执行步骤。")
    def record_plan(goal: str, steps: list[str]) -> dict:
        return run.record_plan(goal, steps)

    @tool(name="get_paper_guidance", description="查询项目知识依据，topic 为 format、terms、submission 或 results。")
    def guidance(topic: Literal["format", "terms", "submission", "results"]) -> dict:
        return run.guidance(topic)

    @tool(name="ask_user", description="缺少必要信息时追问并保存待处理任务。缺文件用 file，缺检查类型用 task_type。"
          "补充文件后类型仍不明也必须调用本工具。requested_checks 仅填已明确的单篇检测工具；检查类型未确定时填空列表。")
    def ask_user(question: str, missing_slots: list[MissingSlot], requested_checks: list[CheckAction]) -> dict:
        return run.ask_user(question, missing_slots, requested_checks)

    @tool(name="get_last_result", description="读取当前会话最近的真实检测摘要用于结果追问；仅有摘要，不能读取全文、全部明细或定位段落，不执行新的检查。")
    def get_last_result() -> dict:
        return run.get_last_result()

    @tool(name="get_result_details", description="只读查询当前论文已保存的检测明细，不重新检测。"
          "section: format_issues 格式失败说明，term_pairs 相似术语，new_terms 疑似新术语，candidate_terms 候选术语。"
          "格式可按真实模块 ID 筛选；offset 从0起，limit为1至10，继续查询使用返回的 next_offset。")
    async def get_result_details(section: Literal["format_issues", "term_pairs", "new_terms", "candidate_terms"],
                                 module: str = "", offset: int = 0, limit: int = 5) -> dict:
        return await run.get_result_details(section, module, offset, limit)

    @tool(name="get_format_rules", description="只读查询本轮format_profile对应的项目格式模板并返回来源。module 为空时列目录，"
          "使用目录中的模块 ID。section 为 overview、format_rules、structure_rules 或 check_rules。不是目标期刊官方指南。")
    def format_rules(module: str = "", section: Literal["overview", "format_rules", "structure_rules", "check_rules"] = "overview") -> dict:
        return run.format_rules(module, section)

    @tool(name='search_paper_knowledge', description='只读检索已导入的学校研究生论文规范和模板，返回原文条款、章节、版本及citation_id。'
          '适用版本优先关系待确认，差异分别引用。query用简洁关键词，limit为2至8。无须上传论文，不执行检测。')
    def search_paper_knowledge(query: str, limit: int = 6) -> dict:
        return run.search_knowledge(query, limit)

    @tool(name="cancel_task", description="用户取消时结束待处理任务。")
    def cancel_task() -> dict:
        return run.cancel_task()

    @tool(name="format_check", description="检查当前任务已上传的一篇 docx 的格式；使用 available_files 中的 file_id。")
    async def format_check(file_id: int) -> dict:
        return await run.check("format_check", file_id)

    @tool(name="term_check", description="检查当前任务已上传的一篇 docx 的术语；使用 available_files 中的 file_id。")
    async def term_check(file_id: int) -> dict:
        return await run.check("term_check", file_id)

    @tool(name="structure_check", description="检查一篇学位论文 DOCX 的章节组织、目录对应关系，并与可用同类论文比较。")
    async def structure_check(file_id: int) -> dict:
        return await run.check("structure_check", file_id)

    @tool(name="numeric_check", description="核对中文学位论文 DOCX 的正文、表格中的数值是否一致；没有可比项不表示一致。")
    async def numeric_check(file_id: int) -> dict:
        return await run.check("numeric_check", file_id)

    @tool(name="statistics", description="查询实际数据库的累计论文检测总数及最近批次；不支持时间筛选，仅向教务秘书开放。")
    async def statistics() -> dict:
        return await run.statistics()

    @tool(name='list_batches', description='列出当前教务秘书自己已有的批次。不自动选择，未指定批次时列出后追问编号。')
    async def list_batches() -> dict:
        return await run.batch_tool('list_batches')

    @tool(name='get_batch_analysis', description='读取本轮明确选择的已有批次的真实统计与明细覆盖，不启动检测；batch_id 必须等于 turn_state.batch_id。')
    async def get_batch_analysis(batch_id: int) -> dict:
        return await run.batch_tool('get_batch_analysis', batch_id)

    @tool(name='export_batch_report', description='为本轮选中的已有批次生成可下载的分析Word及汇总Excel，后端按真实记录计算，不检测、不猜缺失明细。')
    async def export_batch_report(batch_id: int) -> dict:
        return await run.batch_tool('export_batch_report', batch_id)

    @tool(name='start_batch_format', description='启动当前已上传附件的异步批量格式检测，不包含术语。仅返回任务与进度，不代表已完成。')
    async def start_batch_format() -> dict:
        return await run.work_tool('start_batch_format')

    @tool(name='start_pdf_extract', description='将当前已获用户上传授权的PDF交给MinerU异步提取信息，不做格式检测。')
    async def start_pdf_extract() -> dict:
        return await run.work_tool('start_pdf_extract')

    @tool(name='get_work_status', description='读取当前后台批量或PDF任务的真实进度，不重新提交。')
    async def get_work_status() -> dict:
        return await run.work_tool('get_work_status')

    @tool(name='cancel_work', description='请求停止当前批量任务，已开始的单篇完成后停止后续论文；不能撤回已发送到MinerU的PDF。')
    async def cancel_work() -> dict:
        return await run.work_tool('cancel_work')

    tools = [record_plan, guidance, ask_user, get_last_result, get_result_details, format_rules, search_paper_knowledge, cancel_task]
    for action, item in [("format_check", format_check), ("term_check", term_check),
                         ("structure_check", structure_check), ("numeric_check", numeric_check)]:
        if action in run.payload.get("allowed_checks", []):
            tools.append(item)
    if run.payload.get("can_query_statistics"):
        tools.append(statistics)
    if run.payload.get('can_query_batches') and run.payload.get('role') == 'secretary':
        tools.extend([list_batches, get_batch_analysis, export_batch_report])
        tools.extend([start_batch_format, start_pdf_extract, get_work_status, cancel_work])
    # Unique resource IDs prevent closures from other requests replacing these tools.
    for item in tools:
        item.card.id = run_id + "-" + item.card.name
    Runner.resource_mgr.add_tool(tools, tag=run_id)
    agent.ability_manager.add([item.card for item in tools])
    return agent, [item.card.id for item in tools]


async def repair_final_decision(run, previous_output, validation_error):
    evidence = {name: compact_observation(value) for name, value in run.results.items() if value.get("success")}
    evidence.update({name: value for name, value in run.work_observations.items() if value.get('success')})
    for (action, _), value in run.batch_observations.items():
        if value.get('success'):
            evidence[action] = compact_batch_observation(value)
    if run.statistics_result and run.statistics_result.get("success"):
        evidence["statistics"] = run.statistics_result
    for item in run.trace:
        if item.get("success") and item["action"] == "get_last_result":
            evidence["get_last_result"] = run.context.get("last_result_summary")
        if item.get("success") and item["action"] == "get_paper_guidance":
            evidence["get_paper_guidance"] = get_guidance(item["topic"], item.get('format_profile', DEFAULT_PROFILE))
    for item in run.read_observations:
        if item["result"].get("success"):
            evidence.setdefault(item["action"], []).append(item["result"])
    data = {"previous_output": previous_output, "validation_error": str(validation_error),
            "waiting": run.waiting, "cancelled": run.cancelled, "successful_observations": evidence,
            "turn_state": run.turn_state, "pending_task": run.context.get("pending_task"),
            "available_files": list(run.files.values()), "message": run.payload.get("message", ""),
            "role": run.payload.get("role"), "last_result_available": bool(run.context.get("last_result_summary")),
            "result_reference": run.result_reference,
            "tool_outcomes": [{key: item[key] for key in ("action", "success", "status") if key in item}
                              for item in run.trace if "success" in item or "status" in item]}
    if style := run.answer_style():
        data["answer_style"] = style
    schema = copy.deepcopy(DECISION_SCHEMA)
    kind = (run.turn_state or {}).get("kind")
    # The formatter cannot choose a different task when repairing a plain-text answer.
    has_details = any(item["action"] == "get_result_details" and item["result"].get("success") for item in run.read_observations)
    unselected_batch_catalog = (kind == 'batch' and (run.turn_state or {}).get('batch_id') is None
                                and (evidence.get('list_batches', {}).get('data') or {}).get('batches'))
    if unselected_batch_catalog:
        schema['properties'].update({'action': {'const': 'clarify'}, 'reply_kind': {'const': 'tool_result'},
                                     'evidence_tools': {'const': ['list_batches']},
                                     'missing_slots': {'const': ['batch_id']}, 'requested_checks': {'const': []}})
    elif run.waiting:
        schema["properties"].update({"action": {"const": "clarify"}, "reply_kind": {"const": "conversation"},
                                     "evidence_tools": {"const": []},
                                     "missing_slots": {"const": run.waiting["missing_slots"]},
                                     "requested_checks": {"const": run.waiting["requested_checks"]}})
    elif kind == "conversation":
        schema["properties"].update({"action": {"const": "reply"}, "missing_slots": {"const": []},
                                     "requested_checks": {"const": []}})
        if evidence:
            schema["properties"].update({"reply_kind": {"const": "tool_result"},
                "evidence_tools": {"type": "array", "uniqueItems": True, "minItems": 1,
                                   "items": {"enum": sorted(evidence)}}})
    if not run.waiting and ((kind == "conversation" and not evidence) or (kind == "result_followup" and not data["last_result_available"] and not has_details)):
        schema["properties"].update({"action": {"const": "reply"}, "reply_kind": {"const": "conversation"},
                                     "evidence_tools": {"const": []}, "missing_slots": {"const": []},
                                     "requested_checks": {"const": []}})
    elif not run.waiting and kind == "check" and (run.context.get("pending_task") or {}).get("missing_slots"):
        schema["properties"].update({"action": {"const": "clarify"}, "reply_kind": {"const": "conversation"},
                                     "evidence_tools": {"const": []},
                                     "missing_slots": {"const": run.context["pending_task"]["missing_slots"]},
                                     "requested_checks": {"const": run.turn_state["requested_checks"]}})
    # JSON mode is safe here: this formatting call has no tools or new side effects.
    message = await run.llm.invoke(messages=[
        {"role": "system", "content": "仅修复最终 JSON 的结构与状态，不执行新任务、不改变检查范围。"
         "若需要补充信息 action=clarify，标明缺失字段；已取消则 action=cancel。"
         "报告检测或统计数据必须是 tool_result，并引用实际 successful_observations。"
         "批次未选择且目录非空时必须保持 clarify，缺失字段为 batch_id，引用 list_batches；不能在修复回复时自动选批次或假称已经生成报告。"
         "reply 的 missing_slots=[]，requested_checks 可为空或与 turn_state 已确认范围完全一致；cancel 两者均为空。"
         "没有证据不能生成数值、编造问题或改标 conversation 来绕过校验。"
         "明细数量必须保留 page_summary.display 的本页与总量口径，不能将诊断条数当作格式规则项数。"
         "如果提供 answer_style，仅在不改变用户本轮要求和实际证据的前提下遵循。"
         "只提供已保存的诊断说明；不承诺通过分页取得论文原文片段、准确页码或具体位置。"
         "turn_state.kind=conversation 时必须使用 action=reply 且 missing_slots=[]，即使 pending_task 缺资料也不变。用户只问附件是否收到时，按 available_files 直接回答。"
         "turn_state.kind=conversation 不等于 reply_kind=conversation；若已查询规则工具并依据它作答，reply_kind=tool_result，引用实际工具名。"
         "依据学校知识库条款回答时引用实际 search_paper_knowledge 返回的 [citation_id]，不能生成新编号。"
         "区分学校规范、模板示例和检测器现有配置。版本优先关系未确认时保留来源差异，查无依据不得猜测。"
         "只能称用户提供的学校资料，不能断言两份都已核验为正式现行文件。版本未定时不建议默认遵循某份文件，不推断替代关系。"
         "只回答当前规范问题，不主动邀请上传检测，不推断当前检测配置参考或覆盖了这些学校条款；不展示内部工具函数名。"
         "检索为空只说明本次没有检索到原文，不夸大为逐字核验全文，不编造其他校内文件或机构名称。"
         "会话摘要为空不等于论文未检测；get_result_details 的实际结果优先用于解释。查询失败时只说明未取得记录，不邀请直接开始检测。"
         "已完成的检查保留，不能重复执行。仅输出符合此 Schema 的 JSON：" + json.dumps(schema)},
        {"role": "user", "content": json.dumps(data, ensure_ascii=False, default=str)},
    ], tools=None, response_format={"type": "json_object"}, temperature=0.0, max_tokens=2500)
    return {"result_type": "answer", "output": message.content}


def constrain_check_tools(agent, run):
    """Advertise only model-confirmed, currently executable check capabilities."""
    state = run.turn_state or {}
    allowed = set(state.get('requested_checks') or []) & set(run.payload.get('allowed_checks') or [])
    if state.get('kind') != 'check' or not run.files:
        allowed = set()
    manager = getattr(agent, 'ability_manager', None)
    if manager is not None:
        if state.get('kind') == 'conversation':
            manager.remove('ask_user')
        work = run.payload.get('available_work') or {}
        for name in ('start_batch_format', 'start_pdf_extract', 'get_work_status', 'cancel_work'):
            permitted = state.get('kind') == 'work' and state.get('work_action') == name and bool(work)
            if name == 'start_pdf_extract' and (work.get('kind') != 'pdf_extract' or not work.get('extraction_consent')):
                permitted = False
            if name == 'start_batch_format' and work.get('kind') != 'batch_format':
                permitted = False
            if not permitted:
                manager.remove(name)
        for name in get_args(CheckAction):
            if name not in allowed:
                manager.remove(name)
        if state.get('kind') != 'batch':
            for name in ('list_batches', 'get_batch_analysis', 'export_batch_report'):
                manager.remove(name)
        else:
            for name in ('get_last_result', 'get_result_details', 'statistics'):
                manager.remove(name)
    return sorted(allowed)


async def run_dynamic_agent(payload, tool_caller=None, detail_caller=None, batch_caller=None):
    from openjiuwen.core.runner import Runner

    run = DynamicRun(payload, tool_caller=tool_caller, detail_caller=detail_caller, batch_caller=batch_caller)
    api_key = os.getenv("DASHSCOPE_API_KEY") or os.getenv("BAILIAN_API_KEY") or os.getenv("API_KEY")
    if not api_key:
        return run.response(error="missing_model_key")
    resource_ids = []
    agent = None
    try:
        agent, resource_ids = build_react_agent(run, api_key)
        async def invoke_and_validate():
            state = await interpret_turn(run)
            if run.external_reference and state["kind"] != "result_followup":
                run.apply_turn_state(state)
                run.history_waiting = True
                run.waiting = {"question": "这条引用只能解读已有检测结果，不能用来重新检测或执行其他操作。",
                               "missing_slots": ["check_result"], "requested_checks": []}
                run.trace.append({"action": "external_reference_read_only", "status": "blocked"})
                return {"result_type": "answer"}
            attachment_scope = payload.get("paper_attachment_scope")
            if attachment_scope and state["kind"] == "check" and set(state["requested_checks"]) != set(attachment_scope):
                if state["scope_source"] == "current_message":
                    run.attachment_scope_proposal = state["requested_checks"]
                run.trace.append({"action": "paper_attachment_scope_conflict"})
                return None
            run.apply_turn_state(state)
            if state.get("preference_request") and not run.external_reference:
                run.preference_proposal = state["preference_request"]
                answer = ("可以将「结果解读先列三项建议」保存为答复偏好。请确认后再保存。"
                          if run.preference_proposal == "enable_priority_three" else
                          "可以移除这项答复偏好。请确认后再移除。")
                run.trace.append({"action": "propose_answer_preference", "status": "awaiting_confirmation"})
                return {"result_type": "answer", "output": answer}
            if run.external_reference:
                run.bind_history_record(run.external_reference)
            elif state.get('workspace_status_query'):
                from agent.task_context import detection_page_answer
                answer = detection_page_answer(state, run.context.get('page_context'))
                if answer:
                    run.trace.append({'action': 'read_page_selection', 'status': 'read_only'})
                    return {'result_type': 'answer', 'output': answer}
            if state["kind"] == "result_followup" and payload.get("history_lookup_available"):
                await run.lookup_history(state)
            if run.history_waiting:
                return {"result_type": "answer"}
            executable_checks = constrain_check_tools(agent, run)
            model_context = dict(run.context)
            last_result = model_context.pop("last_result_summary", None)
            model_context["last_result_available"] = bool(last_result)
            if last_result:
                model_context["last_result_reference"] = {key: last_result.get(key) for key in ("file_id", "title")}
            request = {"message": payload.get("message", ""), "role": payload.get("role"),
                       'format_profile': run.active_format_profile,
                       "available_files": list(run.files.values()), "context": model_context,
                       "result_reference": run.result_reference,
                       "executable_checks": executable_checks,
                       'batch_reference': payload.get('batch_reference'),
                       'available_work': payload.get('available_work'),
                       "turn_state": run.turn_state, "knowledge_index": knowledge_index()}
            if style := run.answer_style():
                request["answer_style"] = style
                run.trace.append({"action": "apply_answer_preference", "style": PRIORITY_THREE})
            query = json.dumps(request, ensure_ascii=False, default=str)
            result = await agent.invoke({"query": query, "conversation_id": agent.card.id})
            if result.get("result_type") == "error":
                return result
            validation_error = None
            try:
                if (run.turn_state["kind"] == "result_followup" and run.result_reference
                        and not run.context.get("last_result_summary")
                        and not any(row["action"] == "get_result_details" for row in run.read_observations)):
                    raise MissingDetailsObservation("Query get_result_details before concluding that the selected paper has no saved results.")
                if (run.turn_state["kind"] == "result_followup"
                        and not any(item["action"] in {"get_last_result", "get_result_details"} for item in run.trace)):
                    raise MissingResultObservation("Read get_last_result before interpreting prior results.")
                run.apply_decision(parse_agent_decision(result.get("output")))
            except InvalidAgentDecision as exc:
                validation_error = exc
            async def recover_read(error):
                # At most one read-only continuation, including after JSON formatting.
                if run.recovery_reads:
                    raise error
                run.read_only = True
                tool_name = error.tool_name
                run.recovery_reads = {tool_name}
                run.trace.append({"action": "recover_result_read", "tool": tool_name, "reason": str(error)})
                feedback = {**request, "validation_feedback": str(error), "read_only": True,
                            "instruction": f"先真正调用 {tool_name}，再据观察回答。当前禁止执行新的检测。"}
                return await agent.invoke({"query": json.dumps(feedback, ensure_ascii=False, default=str),
                                           "conversation_id": agent.card.id})
            if isinstance(validation_error, MissingResultObservation):
                result = await recover_read(validation_error)
                if result.get("result_type") == "error":
                    return result
                try:
                    run.apply_decision(parse_agent_decision(result.get("output")))
                    validation_error = None
                except InvalidAgentDecision as exc:
                    validation_error = exc
            if validation_error:
                # A separate formatting call cannot execute or repeat business tools.
                run.finalizing = True
                run.trace.append({"action": "repair_decision", "reason": str(validation_error)})
                result = await repair_final_decision(run, result.get("output"), validation_error)
                try:
                    run.apply_decision(parse_agent_decision(result.get("output")))
                except MissingKnowledgeObservation as missing:
                    result = await recover_read(missing)
                    if result.get('result_type') == 'error':
                        return result
                    try:
                        run.apply_decision(parse_agent_decision(result.get('output')))
                    except InvalidAgentDecision as formatting:
                        run.trace.append({'action': 'repair_decision', 'reason': str(formatting)})
                        result = await repair_final_decision(run, result.get('output'), formatting)
                        run.apply_decision(parse_agent_decision(result.get('output')))
            return result

        result = await asyncio.wait_for(invoke_and_validate(), timeout=240)
        if result is None:
            response = run.response(error="paper_attachment_scope_conflict")
            if run.attachment_scope_proposal:
                response["proposed_checks"] = run.attachment_scope_proposal
            return response
        await validate_detector_reply(run, compact_observation)
        return run.response(result)
    except InvalidTurnState as exc:
        run.trace.append({"action": "invalid_turn_state", "reason": str(exc)})
        return run.response(error="invalid_turn_state")
    except InvalidAgentDecision as exc:
        run.trace.append({"action": "invalid_final_decision", "reason": str(exc)})
        return run.response(error="invalid_agent_decision")
    except Exception as exc:
        reason = re.sub(r"sk-[A-Za-z0-9_-]+", "[REDACTED]", str(exc).replace(api_key, "[REDACTED]"))
        logger.warning("Dynamic Agent execution failed (%s): %s", type(exc).__name__, reason[:1000])
        code = ("model_account_unavailable" if re.search(r"\bArrearage\b", reason, re.IGNORECASE) else
                "agent_timeout" if isinstance(exc, (TimeoutError, asyncio.TimeoutError)) else "agent_execution_failed")
        return run.response(error=code)
    finally:
        if resource_ids:
            Runner.resource_mgr.remove_tool(tool_id=resource_ids)
        if agent is not None:
            await agent.clear_session(session_id=agent.card.id)

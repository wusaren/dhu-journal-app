"""Agent orchestration service for the first backend MVP."""

import os
from typing import Any, Dict, List

from flask import session
from agent.observations import summarize_terms
from werkzeug.datastructures import FileStorage

from agent.intents import (
    clarification_payload,
    detect_intent,
    has_explicit_check_type,
    is_result_followup,
    is_business_related,
    is_upload_confirmation,
    missing_file_payload,
    needs_clarification,
    references_previous_file,
)
from agent.jiuwen_client import summarize_with_jiuwen
from agent.role_policy import allowed_intents, can_use_intent, display_role, normalize_role
from agent.tools import (
    get_statistics,
    run_batch_check,
    run_format_check,
    run_mineru_extract,
    run_term_check,
    save_format_file,
)
from agent.workflow_router import route_with_workflow_agent
from agent.core_workflows import (
    run_format_check_workflow,
    run_general_chat_workflow,
    run_statistics_workflow,
    run_term_check_workflow,
)
from models import FormatCheckFile


class PaperAgentService:
    def handle(self, user, message: str, files: List[FileStorage], page_context: Dict[str, Any] = None,
               request_id: str = None, file_selection=None) -> Dict[str, Any]:
        page_context = page_context or {}
        role = normalize_role([role.name for role in getattr(user, "roles", [])])
        if os.getenv("AGENT_MODE", "react").lower() == "react":
            from agent.dynamic_service import handle_dynamic_chat

            return handle_dynamic_chat(self, user, role, message, files, page_context,
                                       request_id=request_id, file_selection=file_selection)
        if file_selection and file_selection.get("file_id") is not None:
            return self._response(role, "unknown", 0.0, False,
                                  "已有论文选择仅用于动态 Agent，请启用 AGENT_MODE=react。")
        filenames = [file.filename for file in files if file and file.filename]
        intent = None
        confidence = 0.0
        routed_by = "rules_fallback"
        route_trace = None

        pending_response = self._handle_pending_task(message, files, filenames, role, page_context)
        if pending_response:
            return pending_response

        if needs_clarification(message, filenames):
            return self._response(
                role=role,
                intent="clarification",
                confidence=0.55,
                success=True,
                answer="我还不确定你希望我怎么处理这篇论文。请选择要执行的任务：格式检查、术语检查，或综合检查。",
                tool_result=clarification_payload(),
                routed_by="clarification_guard",
                page_context=page_context,
            )

        if is_result_followup(message) and session.get("agent_last_result_summary"):
            intent = "result_followup"
            confidence = 0.88
            routed_by = "result_memory_guard"
            route_trace = None
        elif is_result_followup(message):
            return self._response(
                role=role,
                intent="result_followup",
                confidence=0.7,
                success=False,
                answer="我还没有可追问的检测结果。你可以先上传论文并执行格式检查、术语检查或综合检查，然后再问我哪里有问题、怎么修改。",
                tool_result={
                    "missing_slots": ["check_result"],
                    "next_action": "ask_user_to_run_check_first",
                    "suggested_prompts": ["帮我综合检查这篇论文", "帮我检查论文格式", "帮我检查论文术语"],
                },
                routed_by="result_memory_guard",
                page_context=page_context,
            )

        if intent == "result_followup":
            pass
        elif not is_business_related(message, filenames):
            intent = "general_chat"
            confidence = 0.75
            routed_by = "general_chat_guard"
            route_trace = None
        else:
            workflow_route = route_with_workflow_agent(message, role, allowed_intents(role), filenames, page_context)
            if workflow_route:
                intent = workflow_route.intent
                confidence = 0.95
                routed_by = "jiuwen_workflow_agent"
                route_trace = workflow_route.raw_result
            else:
                intent, confidence = detect_intent(message, filenames)
                routed_by = "rules_fallback"
                route_trace = None

        if intent == "unknown":
            return self._response(
                role,
                intent,
                confidence,
                False,
                "我还不能确定你想做哪类操作。你可以说：检查论文格式、检测术语、批量检测、提取 PDF 论文信息或查看统计。",
                page_context=page_context,
            )

        if not can_use_intent(role, intent):
            return self._response(role, intent, confidence, False, f"{display_role(role)}暂不支持该操作。", page_context=page_context)

        try:
            tool_result = self._run_tool(intent, message, files, page_context)
        except Exception as exc:
            tool_result = {"success": False, "message": str(exc)}

        if intent == "result_followup":
            answer = tool_result.get("answer") or self._fallback_answer(intent, tool_result)
        else:
            answer = summarize_with_jiuwen(message, tool_result) or self._fallback_answer(intent, tool_result)
        self._remember_turn(message, answer, intent, bool(tool_result.get("success")))

        return self._response(
            role=role,
            intent=intent,
            confidence=confidence,
            success=bool(tool_result.get("success")),
            answer=answer,
            tool_result=tool_result,
            routed_by=routed_by,
            route_trace=route_trace,
            page_context=page_context,
        )

    def _run_tool(self, intent: str, message: str, files: List[FileStorage], page_context: Dict[str, Any]) -> Dict[str, Any]:
        if intent == "general_chat":
            context = self._conversation_context(page_context)
            result = run_general_chat_workflow(message, context) or {
                "success": False,
                "message": "通用问答暂时不可用，请稍后重试。",
            }
            if result.get("success"):
                result["answer"] = (result.get("data") or {}).get("answer", "")
            return result

        if intent == "result_followup":
            return self._answer_result_followup(message, page_context)

        if intent == "statistics":
            return run_statistics_workflow() or get_statistics()

        if intent == "batch_check":
            if not files:
                self._remember_pending_task(intent, ["files"])
                return {
                    "success": False,
                    "message": "批量检测需要先上传多篇 .docx 论文文件。",
                    "recoverable": True,
                    "missing_slots": ["files"],
                    "next_action": "ask_user_to_upload_multiple_files",
                    "required_file_type": "docx",
                    "suggested_prompts": ["上传多篇论文后进行批量检测", "查看最近论文检测统计"],
                }
            return run_batch_check(files)

        if intent == "mineru_extract":
            if not files:
                self._remember_pending_task(intent, ["file"])
                return {
                    "success": False,
                    "message": "请上传需要提取信息的 PDF 文件。",
                    "recoverable": True,
                    **missing_file_payload("pdf"),
                    "suggested_prompts": ["上传 PDF 后提取论文信息", "介绍一下 MinerU 提取能力"],
                }
            return run_mineru_extract(files[0])

        file_record = self._resolve_file_record(files, message)
        if not file_record:
            missing_slots = ["file"] if has_explicit_check_type(message) else ["file", "task_type"]
            pending_intent = intent if has_explicit_check_type(message) else "paper_check_uncertain"
            self._remember_pending_task(pending_intent, missing_slots)
            return {
                "success": False,
                "message": "可以的，请先在右侧聊天框点击“添加论文”，上传需要检查的 .docx 文件。上传后如果还没有明确检查类型，我会继续询问你要做格式检查、术语检查还是综合检查。",
                "recoverable": True,
                **missing_file_payload("docx"),
                "missing_slots": missing_slots,
                "recent_files": session.get("agent_recent_files") or [],
                "suggested_prompts": ["上传论文后做综合检查", "上传论文后检查格式", "上传论文后检查术语"],
            }

        self._remember_file(file_record, intent)
        results: Dict[str, Any] = {
            "success": True,
            "file_id": file_record.id,
            "title": file_record.title,
        }

        if intent in {"format_check", "paper_check"}:
            results["format_check"] = run_format_check_workflow(file_record.id) or run_format_check(file_record)
            results["success"] = results["success"] and bool(results["format_check"].get("success"))

        if intent in {"term_check", "paper_check"}:
            results["term_check"] = run_term_check_workflow(file_record.id) or run_term_check(file_record)
            results["success"] = results["success"] and bool(results["term_check"].get("success"))

        if results.get("success"):
            session.pop("agent_pending_task", None)
            self._remember_result(intent, results)
            results["suggested_prompts"] = self._next_step_prompts(intent)

        return results

    def _fallback_answer(self, intent: str, tool_result: Dict[str, Any]) -> str:
        if not tool_result.get("success"):
            return tool_result.get("message") or "操作没有成功，请查看工具返回结果。"

        if any(key in tool_result for key in ('structure_check', 'numeric_check')):
            from agent.observations import document_observation
            return '；'.join(
                document_observation(item.get('data') or {}).get('overview') or item.get('message') or label + '已完成'
                for key, label in [('structure_check', '结构合理性检测'), ('numeric_check', '数值一致性检测'),
                                   ('format_check', '格式检测'), ('term_check', '术语检测')]
                if (item := tool_result.get(key)))

        if intent == "statistics":
            data = tool_result.get("data", {})
            return (
                f"已查询统计数据：格式检查文件共 {data.get('format_files', {}).get('total', 0)} 个，"
                f"已完成 {data.get('format_files', {}).get('completed', 0)} 个。"
                "你可以继续问我最近批次情况，或上传论文开始新的检测。"
            )
        if intent == "general_chat":
            return tool_result.get("answer") or (tool_result.get("data") or {}).get("answer") or "我可以继续帮你。"
        if intent == "result_followup":
            return tool_result.get("answer") or "我已经根据最近一次检测结果整理了说明。"
        if intent == "batch_check":
            return f"已启动批量检测任务，批次 ID：{tool_result.get('batch_id')}，共 {tool_result.get('total_papers')} 篇论文。"
        if intent == "mineru_extract":
            return "MinerU 论文信息提取已完成或已提交处理，请查看返回的解析结果。"
        if intent == "term_check":
            data = (tool_result.get("term_check") or {}).get("data", {})
            if data:
                return f"术语检测已完成：{self._term_summary(data)}。你可以继续问我相似术语对是什么意思，或哪些术语需要重点核对。"
            return "术语检测已完成，请查看术语检测结果。你也可以继续追问术语问题。"
        if intent == "format_check":
            summary = (tool_result.get("format_check") or {}).get("data", {}).get("summary", {})
            if summary:
                return f"格式检查已完成：{self._format_summary(summary)}。你可以继续问我哪里错了、哪些问题要优先修改。"
            return "格式检查已完成，请查看检测报告和批注文档。你也可以继续追问具体修改建议。"
        if intent == "paper_check":
            format_summary = (tool_result.get("format_check") or {}).get("data", {}).get("summary", {})
            term_data = (tool_result.get("term_check") or {}).get("data", {})
            parts = []
            if format_summary:
                parts.append(f"格式检查：{self._format_summary(format_summary)}")
            if term_data:
                parts.append(f"术语检测：{self._term_summary(term_data)}")
            if parts:
                return "综合检查已完成。" + "；".join(parts) + "。你可以继续问我哪里错了、怎么改，或解释术语检测结果。"
        return "论文检查已完成，请查看格式检查和术语检测结果。你可以继续追问具体问题。"

    def _resolve_file_record(self, files: List[FileStorage], message: str) -> FormatCheckFile:
        if files:
            return save_format_file(files[0])

        if not references_previous_file(message):
            return None

        last_file_id = session.get("agent_last_file_id")
        if not last_file_id:
            return None
        return FormatCheckFile.query.get(last_file_id)

    def _remember_file(self, file_record: FormatCheckFile, intent: str) -> None:
        session["agent_last_file_id"] = file_record.id
        session["agent_last_file_title"] = file_record.title
        session["agent_last_intent"] = intent
        recent_files = session.get("agent_recent_files") or []
        current = {
            "file_id": file_record.id,
            "title": file_record.title,
            "last_intent": intent,
        }
        recent_files = [item for item in recent_files if item.get("file_id") != file_record.id]
        session["agent_recent_files"] = [current, *recent_files][:5]

    def _remember_result(self, intent: str, tool_result: Dict[str, Any]) -> None:
        session.pop("agent_result_binding", None)
        session["agent_last_result_summary"] = self._build_result_summary(intent, tool_result)

    def _remember_pending_task(self, intent: str, missing_slots: List[str]) -> None:
        session["agent_pending_task"] = {
            "intent": intent,
            "missing_slots": missing_slots,
        }

    def _handle_pending_task(
        self,
        message: str,
        files: List[FileStorage],
        filenames: List[str],
        role: str,
        page_context: Dict[str, Any],
    ) -> Dict[str, Any]:
        pending = session.get("agent_pending_task") or {}
        if not pending or not files:
            return None

        pending_intent = pending.get("intent")
        missing_slots = pending.get("missing_slots") or []
        if "file" not in missing_slots and "files" not in missing_slots:
            return None

        if "task_type" in missing_slots and not has_explicit_check_type(message):
            return self._response(
                role=role,
                intent="clarification",
                confidence=0.72,
                success=True,
                answer="我已收到论文文件。你希望我执行哪类检查：格式检查、术语检查，还是综合检查？",
                tool_result={
                    **clarification_payload("用户已补充论文文件，但上一个待完成任务仍缺少检查类型。"),
                    "pending_task": pending,
                    "uploaded_files": filenames,
                },
                routed_by="pending_task_guard",
                page_context=page_context,
            )

        if is_upload_confirmation(message) and pending_intent in {"format_check", "term_check", "paper_check"}:
            if not can_use_intent(role, pending_intent):
                return self._response(role, pending_intent, 0.8, False, f"{display_role(role)}暂不支持该操作。", page_context=page_context)
            tool_result = self._run_tool(pending_intent, message, files, page_context)
            answer = summarize_with_jiuwen(message, tool_result) or self._fallback_answer(pending_intent, tool_result)
            self._remember_turn(message, answer, pending_intent, bool(tool_result.get("success")))
            return self._response(
                role=role,
                intent=pending_intent,
                confidence=0.86,
                success=bool(tool_result.get("success")),
                answer=answer,
                tool_result=tool_result,
                routed_by="pending_task_guard",
                page_context=page_context,
            )

        return None

    def _remember_turn(self, message: str, answer: str, intent: str, success: bool) -> None:
        turns = session.get("agent_recent_turns") or []
        turns.append({
            "user": (message or "")[:120],
            "agent": (answer or "")[:180],
            "intent": intent,
            "success": success,
        })
        session["agent_recent_turns"] = turns[-6:]

    def _conversation_context(self, page_context: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "last_intent": session.get("agent_last_intent"),
            "last_file_id": session.get("agent_last_file_id"),
            "last_file_title": session.get("agent_last_file_title"),
            "recent_files": session.get("agent_recent_files") or [],
            "recent_turns": session.get("agent_recent_turns") or [],
            "last_result_summary": session.get("agent_last_result_summary"),
            "pending_task": session.get("agent_pending_task"),
            "page_context": page_context,
        }

    def _answer_result_followup(self, message: str, page_context: Dict[str, Any]) -> Dict[str, Any]:
        summary = session.get("agent_last_result_summary")
        if not summary:
            return {
                "success": False,
                "message": "我还没有可追问的检测结果。请先上传论文并完成一次检测。",
                "missing_slots": ["check_result"],
                "next_action": "ask_user_to_run_check_first",
            }

        context = self._conversation_context(page_context)
        prompt = (
            "请只根据最近一次论文检测结果回答用户追问。"
            "如果摘要里没有具体条目，就说明目前只能看到统计摘要，并建议用户打开检测报告查看详情。"
            f"\n用户追问：{message}"
        )
        llm_result = run_general_chat_workflow(prompt, context)
        answer = None
        if llm_result and llm_result.get("success"):
            answer = (llm_result.get("data") or {}).get("answer")

        return {
            "success": True,
            "answer": answer or self._fallback_result_followup(message, summary),
            "data": summary,
            "suggested_prompts": ["哪些问题最严重？", "给我修改建议", "解释一下术语检测结果"],
        }

    def _build_result_summary(self, intent: str, tool_result: Dict[str, Any]) -> Dict[str, Any]:
        summary: Dict[str, Any] = {
            "intent": intent,
            "file_id": tool_result.get("file_id"),
            "title": tool_result.get("title"),
        }

        format_result = tool_result.get("format_check") or {}
        format_data = format_result.get("data") or {}
        if format_data:
            summary["format"] = {
                "summary": format_data.get("summary") or {},
                "failed_items": self._collect_failed_format_items(format_data.get("results") or {}),
            }
            for key in ('format_profile', 'format_profile_label', 'warnings', 'incomplete'):
                if key in format_data:
                    summary['format'][key] = format_data[key]

        term_result = tool_result.get("term_check") or {}
        term_data = term_result.get("data") or {}
        if term_data:
            summary["term"] = summarize_terms(term_data)
        from agent.observations import document_observation
        for key in ('structure_check', 'numeric_check'):
            if (item := tool_result.get(key)) and item.get('success'):
                summary[key] = document_observation(item.get('data') or {})

        return summary

    def _collect_failed_format_items(self, results: Dict[str, Any]) -> List[Dict[str, Any]]:
        failed_items: List[Dict[str, Any]] = []
        for module_name, module_result in results.items():
            checks = (module_result or {}).get("checks") or {}
            for check_name, check_result in checks.items():
                if not isinstance(check_result, dict) or check_result.get("ok", True):
                    continue
                messages = check_result.get("messages") or []
                failed_items.append({
                    "module": module_name,
                    "check": check_name,
                    "messages": self._limit_list(messages, 3),
                })
                if len(failed_items) >= 10:
                    return failed_items
        return failed_items

    def _fallback_result_followup(self, message: str, summary: Dict[str, Any]) -> str:
        title = summary.get("title") or "最近这篇论文"
        parts = [f"根据最近一次检测结果，{title} 的情况如下："]

        format_info = summary.get("format") or {}
        format_summary = format_info.get("summary") or {}
        failed_items = format_info.get("failed_items") or []
        if format_summary:
            parts.append(
                f"格式检查共 {format_summary.get('total_checks', 0)} 项，"
                f"通过 {format_summary.get('passed_checks', 0)} 项，"
                f"未通过 {format_summary.get('failed_checks', 0)} 项，"
                f"通过率 {format_summary.get('pass_rate', 0)}%。"
            )
        if failed_items:
            item_lines = []
            for item in failed_items[:5]:
                messages = "；".join(str(msg) for msg in item.get("messages", [])[:2])
                item_lines.append(f"{item.get('module')} / {item.get('check')}：{messages or '该项未通过'}")
            parts.append("优先关注这些格式问题：" + "；".join(item_lines) + "。")
        elif format_summary and format_summary.get("failed_checks", 0):
            parts.append("当前摘要里只有未通过数量，没有展开到具体条目；你可以点击检测报告或批注文档查看详细位置。")

        term_info = summary.get("term") or {}
        if term_info:
            new_count = term_info.get('new_term_count', len(term_info.get('new_terms') or []))
            parts.append(
                f"术语检测共识别 {term_info.get('total_terms', 0)} 个候选术语，"
                + (f"疑似新术语 {new_count} 个，" if new_count is not None else "")
                + f"相似术语对 {term_info.get('similar_pair_count', len(term_info.get('similar_pairs') or []))} 组。"
            )
            similar_pairs = term_info.get("similar_pairs") or []
            if similar_pairs:
                parts.append(f"建议优先核对相似术语对，例如：{similar_pairs[:3]}。")

        return "\n".join(parts)

    def _next_step_prompts(self, intent: str) -> List[str]:
        if intent == "format_check":
            return ["哪里格式错了？", "哪些问题要优先修改？", "给我格式修改建议"]
        if intent == "term_check":
            return ["解释一下相似术语对", "哪些术语需要重点核对？", "给我术语修改建议"]
        if intent == "paper_check":
            return ["刚才哪里错了？", "哪些问题最严重？", "怎么修改比较好？"]
        if intent == "statistics":
            return ["最近批次情况怎么样？", "通过率情况如何？"]
        return []

    def _limit_list(self, value: List[Any], limit: int) -> List[Any]:
        return list(value[:limit]) if isinstance(value, list) else []

    def _format_summary(self, summary: Dict[str, Any]) -> str:
        return (
            f"共检查 {summary.get('total_checks', 0)} 项，"
            f"通过 {summary.get('passed_checks', 0)} 项，未通过 {summary.get('failed_checks', 0)} 项"
        )

    def _term_summary(self, data: Dict[str, Any]) -> str:
        report_new = (data.get('runtime') or {}).get('new_term_detection_supported') is not False
        return (
            f"共识别 {data.get('total_terms', 0)} 个候选术语，"
            + (f"疑似新术语 {len(data.get('new_terms') or [])} 个，" if report_new else "")
            + f"相似术语对 {len(data.get('similar_pairs') or [])} 组"
        )

    def _response(
        self,
        role: str,
        intent: str,
        confidence: float,
        success: bool,
        answer: str,
        tool_result: Dict[str, Any] = None,
        routed_by: str = "rules_fallback",
        route_trace: str = None,
        page_context: Dict[str, Any] = None,
    ) -> Dict[str, Any]:
        return {
            "success": success,
            "role": role,
            "role_name": display_role(role),
            "intent": intent,
            "confidence": confidence,
            "routed_by": routed_by,
            "answer": answer,
            "tool_result": tool_result or {},
            "route_trace": route_trace,
            "page_context": page_context or {},
        }

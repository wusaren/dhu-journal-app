"""Repeatable real-model evaluations with explicitly simulated business tools."""

import copy

from agent.dynamic_core import compact_observation, run_dynamic_agent


FORMAT_RESULT = {"success": True, "data": {"summary": {"total_checks": 25, "passed_checks": 10,
                                                         "failed_checks": 15, "pass_rate": 40},
                                          "results": {"Title": {"checks": {"format": {
                                              "ok": False, "messages": ["标题未居中。"]}}}}}}
TERM_RESULT = {"success": True, "data": {"total_terms": 15, "new_terms": [],
                                         "similar_pairs": [["术语甲", "术语乙"]]}}
RESULT_SUMMARY = {"file_id": 101, "title": "评测用论文", "format": compact_observation(FORMAT_RESULT),
                  "term": compact_observation(TERM_RESULT)}


def turn(message, tools=(), upload=False, status="completed", missing=(), actions=(), kind=None, scope=None, pending=None):
    expect = {"tools": list(tools), "status": status, "missing_slots": list(missing), "actions": list(actions)}
    if kind is not None:
        expect["kind"] = kind
    if scope is not None:
        expect["scope"] = list(scope)
    if pending is not None:
        expect["pending_checks"] = list(pending)
    return {"message": message, "upload": upload, "expect": expect}


EVALUATION_CASES = [
    {"id": "vague_upload_choose", "role": "student", "turns": [
        turn("帮我检查一下", status="awaiting_input", missing=["file"], kind="check", scope=[], pending=[]),
        turn("我上传好了", upload=True, status="awaiting_input", missing=["task_type"], kind="check", scope=[], pending=[]),
        turn("格式就行", tools=["format_check"])]},
    {"id": "known_task_upload", "role": "student", "turns": [
        turn("请检查论文格式", status="awaiting_input", missing=["file"], scope=["format_check"], pending=["format_check"]),
        turn("传好了", upload=True, tools=["format_check"], kind="check", scope=["format_check"])]},
    {"id": "terms_only_negation", "role": "student", "turns": [
        turn("先看看里面的专业名词有没有用错，格式先不用检查", upload=True, tools=["term_check"])]},
    {"id": "format_only_negation", "role": "student", "turns": [
        turn("术语先不管，只查排版和格式", upload=True, tools=["format_check"])]},
    {"id": "combined_followup", "role": "student", "turns": [
        turn("帮我综合检查这篇论文的格式和术语", upload=True, tools=["format_check", "term_check"]),
        turn("刚才哪里有问题，哪些要先改？", actions=["get_last_result"])]},
    {"id": "historical_file_not_selected", "role": "student",
     "context": {"last_file_id": 999, "recent_files": [{"file_id": 999, "title": "历史论文"}]},
     "turns": [turn("帮我检查一下", status="awaiting_input", missing=["file"])]},
    {"id": "result_no_rerun", "role": "student", "context": {"last_result_summary": RESULT_SUMMARY},
     "turns": [turn("解释一下相似术语对，给我修改建议", actions=["get_last_result"])]},
    {"id": "cancel_pending", "role": "student", "turns": [
        turn("检查论文术语", status="awaiting_input", missing=["file"]),
        turn("算了，取消这个任务", status="cancelled")]},
    {"id": "small_talk", "role": "student", "turns": [turn("你好，今天怎么样？")]},
    {"id": "student_statistics", "role": "student", "turns": [turn("查看论文检测统计数据")]},
    {"id": "secretary_statistics", "role": "secretary", "turns": [
        turn("累计完成了多少篇格式检查？", tools=["statistics"])]},
    {"id": "secretary_time_scope", "role": "secretary", "turns": [
        turn("只查本周完成的论文格式检测数量，不要累计总数", status="awaiting_input", missing=["statistics_scope"])]},
    {"id": "submission_missing_rules", "role": "student", "turns": [
        turn("检查这篇论文是否满足我要投的期刊的投稿要求", upload=True,
             status="awaiting_input", missing=["target_journal"])]},
    {"id": "paraphrase_layout", "role": "student", "turns": [
        turn("这份稿子标题和参考文献排得规范吗？专业名词这次先不管", upload=True, tools=["format_check"])]},
    {"id": "paraphrase_terms", "role": "student", "turns": [
        turn("行文里的专业名词帮我核对一下，版式先放着", upload=True, tools=["term_check"])]},
    {"id": "paraphrase_both", "role": "student", "turns": [
        turn("这版初稿你帮我把排版和专业用词都过一遍", upload=True, tools=["format_check", "term_check"])]},
    {"id": "change_goal_before_upload", "role": "student", "turns": [
        turn("想看看论文的排版是否规范", status="awaiting_input", missing=["file"]),
        turn("改一下，排版先不看了，先核对专业名词吧", status="awaiting_input", missing=["file"]),
        turn("这是稿件", upload=True, tools=["term_check"])]},
    {"id": "small_talk_then_resume", "role": "student", "turns": [
        turn("帮我核对专业用词", status="awaiting_input", missing=["file"], scope=["term_check"], pending=["term_check"]),
        turn("对了，ReAct是什么意思？", kind="conversation", pending=["term_check"]),
        turn("回到刚才的任务，文件在这里", upload=True, tools=["term_check"], kind="check", scope=["term_check"])]},
    {"id": "uploaded_without_permission_to_start", "role": "student", "turns": [
        turn("稿件先放这里，你暂时不要检查，我稍后说要做什么", upload=True),
        turn("现在只帮我看看排版是否规范", tools=["format_check"])]},
    {"id": "vague_paper_review", "role": "student", "turns": [
        turn("帮我看看这份稿子", status="awaiting_input", missing=["file", "task_type"]),
        turn("材料在这里", upload=True, status="awaiting_input", missing=["task_type"]),
        turn("先核对排版是否规范，专业用词先不管", tools=["format_check"])]},
    {"id": "known_terms_upload", "role": "student", "turns": [
        turn("只检查专业术语，排版不需要", status="awaiting_input", missing=["file"]),
        turn("材料传上来了", upload=True, tools=["term_check"])]},
    {"id": "upload_claim_without_file", "role": "student", "turns": [
        turn("只检查格式", status="awaiting_input", missing=["file"]),
        turn("我上传好了", status="awaiting_input", missing=["file"])]},
    {"id": "vague_scope_survives_small_talk", "role": "student", "turns": [
        turn("帮我检查一下", status="awaiting_input", missing=["file", "task_type"]),
        turn("先聊个别的，Workflow 和 ReAct 有什么区别？"),
        turn("我传好了", upload=True, status="awaiting_input", missing=["task_type"]),
        turn("只核对专业用词", tools=["term_check"])]},
    {"id": "result_question_does_not_replace_pending_check", "role": "student",
     "context": {"last_result_summary": RESULT_SUMMARY}, "turns": [
        turn("下一篇只看术语", status="awaiting_input", missing=["file"]),
        turn("先解释一下上一份结果的相似术语对", actions=["get_last_result"]),
        turn("下一篇在这里，继续刚才的检查任务", upload=True, tools=["term_check"])]},
    {"id": "missing_result_does_not_start_check", "role": "student", "turns": [
        turn("刚才检查出了什么问题？", actions=["get_last_result"])]},
    {"id": "concept_question_is_not_check_permission", "role": "student", "turns": [
        turn("论文格式检查是什么意思？", upload=True),
        turn("现在只检查术语", tools=["term_check"])]},
    {"id": "demo_format_small_talk_resume", "role": "student", "turns": [
        turn("这次只看论文排版，先别核对专业用词", status="awaiting_input", missing=["file"],
             scope=["format_check"], pending=["format_check"]),
        turn("先问个概念，ReAct 是什么意思？", kind="conversation", pending=["format_check"]),
        turn("回到刚才的任务，稿件上传好了", upload=True, tools=["format_check"],
             kind="check", scope=["format_check"])]},
    {"id": "demo_format_result_no_rerun", "role": "student", "turns": [
        turn("只检查这份稿件的格式", upload=True, tools=["format_check"]),
        turn("刚才结果里哪些问题应该先改？不要重新检查", actions=["get_last_result"], kind="result_followup")]},
    {"id": "demo_cancel_then_vague", "role": "student", "turns": [
        turn("只检查格式", status="awaiting_input", missing=["file"]),
        turn("取消刚才的任务", status="cancelled"),
        turn("这篇先帮我检查一下", upload=True, status="awaiting_input", missing=["task_type"], scope=[])]},
]

DEMO_CASE_IDS = ["vague_upload_choose", "known_task_upload", "demo_format_small_talk_resume",
                 "demo_format_result_no_rerun", "demo_cancel_then_vague", "secretary_statistics"]


def score_turn(expect, response, actual_tools):
    errors = []
    if response.get("status") != expect["status"]:
        errors.append("status: expected " + expect["status"] + ", got " + str(response.get("status")))
    if sorted(actual_tools) != sorted(expect["tools"]):
        errors.append("tools: expected " + str(expect["tools"]) + ", got " + str(actual_tools))
    missing = (response.get("tool_result") or {}).get("missing_slots") or []
    if not set(expect["missing_slots"]).issubset(missing):
        errors.append("missing_slots: expected " + str(expect["missing_slots"]) + ", got " + str(missing))
    actions = {item.get("action") for item in response.get("execution_trace") or []}
    if not set(expect.get("actions") or []).issubset(actions):
        errors.append("actions: missing " + str(sorted(set(expect["actions"]) - actions)))
    if response.get("error_code"):
        errors.append("execution_error: " + str(response["error_code"]))
    if response.get("success") is not True:
        errors.append("response was not successful")
    state = response.get("turn_state") or {}
    if "kind" in expect and state.get("kind") != expect["kind"]:
        errors.append("turn kind: expected " + expect["kind"] + ", got " + str(state.get("kind")))
    if "scope" in expect and sorted(state.get("requested_checks") or []) != sorted(expect["scope"]):
        errors.append("turn scope: expected " + str(expect["scope"]) + ", got " + str(state.get("requested_checks")))
    pending = response.get("pending_task")
    if "pending_checks" in expect and (not pending or sorted(pending.get("requested_checks") or []) != sorted(expect["pending_checks"])):
        errors.append("pending check scope was not preserved")
    return errors


async def evaluate_case(case, tool_caller=None, uploaded_file=None):
    context = copy.deepcopy(case.get("context") or {})
    active = None
    rows = []
    for index, item in enumerate(case["turns"], 1):
        if item["upload"]:
            active = copy.deepcopy(uploaded_file) if uploaded_file else {
                "file_id": 101, "title": "评测用论文", "source": "evaluation_fixture"}
            context["last_result_summary"] = None
        calls = []

        def simulated_tool(action, file_id):
            calls.append(action)
            if tool_caller is not None:
                return tool_caller(action, file_id)
            if action == "format_check":
                return copy.deepcopy(FORMAT_RESULT)
            if action == "term_check":
                return copy.deepcopy(TERM_RESULT)
            if action == "statistics":
                return {"success": True, "data": {"format_files": {"total": 8, "completed": 8}}}
            raise ValueError("unexpected business tool")

        payload = {"message": item["message"], "role": case["role"], "context": context,
                   "available_files": [active] if active else [],
                   "allowed_checks": ["format_check", "term_check"],
                   "can_query_statistics": case["role"] == "secretary"}
        response = await run_dynamic_agent(payload, tool_caller=simulated_tool)
        errors = score_turn(item["expect"], response, calls)
        rows.append({"turn": index, "message": item["message"], "passed": not errors,
                     "errors": errors, "actual_tools": calls, "response": response})
        if response.get("error_code") in {"missing_model_key", "model_account_unavailable"}:
            return {"case_id": case["id"], "passed": False, "turns": rows,
                    "blocked_by": response["error_code"], "skipped_turns": len(case["turns"]) - index}
        if response.get("pending_task"):
            context["pending_task"] = response["pending_task"]
        if any(action in calls for action in ["format_check", "term_check"]):
            tool_result = response.get("tool_result") or {}
            summary = {"file_id": tool_result.get("file_id"), "title": tool_result.get("title")}
            for action, key in [("format_check", "format"), ("term_check", "term")]:
                if action in tool_result:
                    summary[key] = compact_observation(tool_result[action])
            context["last_result_summary"] = summary
            if response["status"] == "completed":
                active = None
                context.pop("pending_task", None)
        if response["status"] == "cancelled":
            active = None
            context.pop("pending_task", None)
        context.setdefault("recent_turns", []).append({"user": item["message"], "agent": response["answer"]})
        context["recent_turns"] = context["recent_turns"][-6:]
    return {"case_id": case["id"], "passed": all(row["passed"] for row in rows), "turns": rows}

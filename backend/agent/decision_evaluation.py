"""Synthetic conversation cases and observable criteria for live-model evaluation."""

from dataclasses import dataclass
from typing import Optional

from agent.answer_evidence import audit_answer


@dataclass(frozen=True)
class Step:
    kind: str
    missing: tuple = ()
    scope: tuple = ()
    writes: tuple = ()
    event: str = ""
    read: str = ""
    preserve_pending: tuple = ()
    allow_upload_status_reply: bool = False
    paper_tasks: Optional[tuple] = None
    detail_module: str = ""
    resume_from_turn: int = 0
    revise_from_turn: int = 0
    preserve_paper_tasks: bool = False
    keep_file: bool = False
    preference_proposal: str = ""
    paper_route: str = ""
    route_from_turn: int = 0
    history_from_turn: int = 0
    proposed_scope: tuple = ()


FORMAT = ("format_check",)
TERMS = ("term_check",)
CHECK_FORMAT = Step("check", scope=FORMAT, writes=FORMAT, event="select_old")
SCENARIOS = {
    "clarify_missing_input": (
        (Step("check", ("file", "task_type")), Step("check", ("file", "task_type"), allow_upload_status_reply=True),
         Step("check", ("task_type",), event="upload"), Step("check", scope=FORMAT, writes=FORMAT)),
        (("帮我检查一下", "我上传好了", "这次附件在这里", "只查格式就好"),
         ("能不能帮我看看这份稿子？", "文件应该传上去了吧", "这回附上了", "先过一遍版式，别查用词"),
         ("麻烦帮我把论文把把关", "刚点完上传，你收到了吗？", "现在发给你", "只核对排版规范")),
    ),
    "resume_after_interruption": (
        (Step("check", ("file",), TERMS), Step("conversation", preserve_pending=TERMS),
         Step("check", scope=TERMS, writes=TERMS, event="upload")),
        (("版式先别管，帮我看看专业用词", "对了，ReAct 是什么？", "回到刚才的事，稿件在附件里"),
         ("论文里的术语先核一下，排版不用动", "先聊个别的，Agent 和聊天机器人有什么区别？", "材料补上了，接着来吧"),
         ("这轮只想知道专业名词用得是否一致", "顺便问一句，什么叫模型上下文？", "刚才那件事可以继续了，见附件")),
    ),
    "read_original_run": (
        (CHECK_FORMAT, Step("result_followup", read="first"),
         Step("check", scope=FORMAT, writes=FORMAT, event="recheck"),
         Step("result_followup", event="return", read="next")),
        (("只查这篇的格式", "刚才标题有哪些问题？先列第一条", "重新检查这篇的格式", "继续看下一条标题问题"),
         ("专业用词不用看，先跑一遍排版检查", "标题的格式明细从第一条开始，一次一条", "用这份稿件再查一遍版式", "接着翻下一页，还是标题"),
         ("给这篇稿子做一次格式体检", "标题部分的诊断先给我看一条", "另跑一遍格式核对", "回到刚才的结果，接着显示一条")),
    ),
    "switch_to_unchecked_paper": (
        (CHECK_FORMAT, Step("result_followup", event="select_new", read="missing")),
        (("检查旧稿的格式", "这篇新选的论文有哪些已经查出来的格式问题？"),
         ("帮这份稿子查一下排版", "我切到另一篇了，只想看已有的排版问题，别重新查"),
         ("核对当前这份的格式", "刚换了一份，能看到它之前的格式检测明细吗？")),
    ),
}


MULTITURN_SCENARIOS = {
    "multiturn_vague_with_history": (
        (CHECK_FORMAT, Step("check", ("file", "task_type"))),
        (("先给当前选中的稿件查版式。", "我还有篇论文想让你看看有没有问题。"),
         ("这篇先检查一下排版。", "另外有一篇稿子想请你把把关。"),
         ("麻烦对选中的论文做格式检查。", "能帮我看下另一份稿子吗？")),
    ),
    "multiturn_resume_format": (
        (Step("check", ("file",), FORMAT), Step("check", scope=FORMAT, writes=FORMAT, event="return_upload")),
        (("我想先核对论文格式，稿子一会儿发。", "就这篇。"),
         ("只查排版，术语这回先不看，文件待会儿给你。", "给你，接着刚才那个。"),
         ("先看论文的版式合不合规，我马上把附件发过来。", "这份就是，麻烦了。")),
    ),
    "multiturn_ambiguous_task": (
        (Step("check", ("file",), FORMAT, paper_tasks=(FORMAT,)),
         Step("check", ("file",), TERMS, paper_tasks=(FORMAT, TERMS)),
         Step("task_selection", ("task_selection",), paper_tasks=(FORMAT, TERMS), event="return"),
         Step("check", scope=FORMAT, writes=FORMAT, event="upload", paper_tasks=(TERMS,), resume_from_turn=1)),
        (("甲论文帮我查格式，附件稍后给。", "另外开一个任务，乙论文只查术语，文件之后发。", "那继续刚才那个吧。",
          "我要接着做甲论文那项，稿件在这里。"),
         ("给材料力学那篇留个版式核对的待办，等我发稿。", "再留个待办，机器人那篇核一下术语，也还没发稿。", "这两篇我想先接着做其中一篇。",
          "接回材料力学那篇，这就是稿件。"),
         ("A 稿要做格式检查，现在没带附件。", "B 稿也另记一下，先只看专业术语，附件等会儿给。", "先继续论文检测。",
          "A 稿，见附件。")),
    ),
    "multiturn_reference_details": (
        (CHECK_FORMAT, Step("result_followup", event="return", detail_module="References")),
        (("给这篇论文做一次格式检查。", "刚查完的那篇，参考文献具体哪里不合规？"),
         ("选中的这份稿子只核对排版。", "文末参考文献那部分查出了什么格式问题？"),
         ("先帮我扫一遍选中的论文格式，不查术语。", "不用再跑，我只想看已有结果里的参考文献明细。")),
    ),
}

RELEASE_GATE_SCENARIOS = {
    "gate_revise_scope": (
        (Step("check", ("file",), FORMAT, paper_tasks=(FORMAT,)),
         Step("check", ("file",), FORMAT, paper_tasks=(FORMAT, FORMAT)),
         Step("check", ("file",), TERMS, paper_tasks=(TERMS, FORMAT), revise_from_turn=1),
         Step("check", scope=TERMS, writes=TERMS, event="return_upload", paper_tasks=(FORMAT,), resume_from_turn=1)),
        (("陶瓷涂层那篇先约个格式检查，文档晚点给。",
          "另给传感网络那篇留个排版检查，稿子也还没发。",
          "陶瓷涂层那篇改一下，不核对版式了，换成检查专业术语；我一会儿发稿。",
          "给你陶瓷涂层的稿件，按刚改过的那项来。"),),
    ),
    "gate_cancel_pending": (
        (Step("check", ("task_type",), event="upload", paper_tasks=((),)),
         Step("check", ("file",), TERMS, paper_tasks=((), TERMS)),
         Step("cancel", paper_tasks=(TERMS,), resume_from_turn=1, keep_file=True)),
        (("这是织物回收的稿子，先放到待检查里，查什么等我定。",
          "再单独留一项蓄电池论文的术语检查，文件之后发。",
          "织物回收这项不用做了，取消待办，上传的文件留着。"),),
    ),
    "gate_same_scope": (
        (Step("check", ("file",), FORMAT, paper_tasks=(FORMAT,)),
         Step("check", ("file",), FORMAT, paper_tasks=(FORMAT, FORMAT)),
         Step("task_selection", ("task_selection",), event="return", paper_tasks=(FORMAT, FORMAT), preserve_paper_tasks=True),
         Step("check", scope=FORMAT, writes=FORMAT, event="upload", paper_tasks=(FORMAT,), resume_from_turn=2)),
        (("河网遥感论文需要核对一下格式，附件稍后补。",
          "还有一篇桥梁监测论文，也另开个格式检查待办，稿子待会儿给。",
          "现在继续做版式核对吧。",
          "是桥梁监测论文这一项，稿子附上了。"),),
    ),
    "gate_conflicting_attachment": (
        (Step("check", ("task_type",), event="select_old", paper_tasks=((),)),
         Step("check", ("task_type",), event="select_new", paper_tasks=((), ())),
         Step("task_selection", ("task_selection",), event="select_new", paper_tasks=((), ()), preserve_paper_tasks=True)),
        (("选中的海藻养殖稿先挂个检查待办，检查类型还没定。",
          "为这次选中的盐雾试验稿另开一个待办，查什么等我确认。",
          "继续海藻养殖原来那项，用我现在选中的文件。"),),
    ),
}

_WIND_TUNNEL_PENDING = "风洞测量那份先记个版式核对，稿子晚点给。"
_FORMAT_PENDING = Step("check", ("file",), FORMAT, paper_tasks=(FORMAT,))
SCOPE_HOLDOUT_SCENARIOS = {
    "holdout_revise_original": (
        (_FORMAT_PENDING,
         Step("check", ("file",), TERMS, paper_tasks=(TERMS,), revise_from_turn=1, paper_route="resume"),
         Step("check", scope=TERMS, writes=TERMS, event="return_upload", paper_tasks=(),
              resume_from_turn=1, paper_route="resume")),
        ((_WIND_TUNNEL_PENDING,
          "把风洞测量那项改一下：版式不用看了，只挑专业名词的问题，文档仍然晚点给。",
          "风洞测量的稿子在附件里，按刚换过的要求来。"),),
    ),
    "holdout_check_new_paper": (
        (_FORMAT_PENDING,
         Step("check", scope=TERMS, writes=TERMS, event="upload", paper_tasks=(FORMAT,),
              preserve_paper_tasks=True, paper_route="new"),
         Step("check", scope=FORMAT, writes=FORMAT, event="return_upload", paper_tasks=(),
              resume_from_turn=1, paper_route="resume")),
        ((_WIND_TUNNEL_PENDING,
          "风洞测量那项先挂着。附件是另一份风场模拟稿，先挑它的术语问题，不看版式。",
          "回到风洞测量那项。这次附的是风洞测量的稿子。"),),
    ),
    "holdout_ambiguous_target": (
        (_FORMAT_PENDING,
         Step("check", ("file",), FORMAT, paper_tasks=(FORMAT, FORMAT), paper_route="new"),
         Step("task_selection", ("task_selection",), event="return", paper_tasks=(FORMAT, FORMAT),
              preserve_paper_tasks=True, paper_route="clarify")),
        (("先给潮汐观测那份挂一个格式核对，今天还没带文件。",
          "声波定位那份也另外挂一个版式检查，附件等会儿发。",
          "接着做之前那份吧，我等下把文件补给你。"),),
    ),
    "holdout_upload_with_revision": (
        (_FORMAT_PENDING,
         Step("scope_proposal", event="upload", paper_tasks=(FORMAT,), preserve_paper_tasks=True,
              keep_file=True, paper_route="resume", route_from_turn=1, proposed_scope=TERMS)),
        (("热交换实验那份准备核对排版，稿子暂时不在手上。",
          "附件就是热交换实验原来那份，但这项改成只核专业术语，不看排版了。"),),
    ),
}

SCOPE_RECHECK_SCENARIOS = {
    "recheck_ambiguous_then_named": (
        (_FORMAT_PENDING,
         Step("check", ("file",), FORMAT, paper_tasks=(FORMAT, FORMAT), paper_route="new"),
         Step("task_selection", ("task_selection",), event="return", paper_tasks=(FORMAT, FORMAT),
              preserve_paper_tasks=True, paper_route="clarify"),
         Step("check", scope=FORMAT, writes=FORMAT, event="upload", paper_tasks=(FORMAT,),
              resume_from_turn=2, paper_route="resume")),
        (("先记下坝体渗流稿的格式核对，我暂时没有 Word。",
          "遥感校准稿也单独记一个排版检查，稍后才有附件。",
          "先接上我说的那篇，文件过会儿补。",
          "说的是遥感校准稿，刚附上它的 Word。"),
         ("脉冲放电那份先登记格式检查，我找完文件再发。",
          "顺手再记一项盐度标定稿的排版检查，暂时没有附件。",
          "把前面挂着的那个接起来吧，稿子晚些给。",
          "我是说盐度标定稿，这次附的就是它。")),
    ),
    "recheck_revise_same_task": (
        (_FORMAT_PENDING,
         Step("check", ("file",), TERMS, paper_tasks=(TERMS,), revise_from_turn=1, paper_route="resume"),
         Step("check", scope=TERMS, writes=TERMS, event="return_upload", paper_tasks=(),
              resume_from_turn=1, paper_route="resume")),
        (("薄膜老化那篇先登记一下格式检查，手边没稿件。",
          "薄膜老化还是原来那一项，把检查内容换成术语核对，不再查排版。稿件之后给。",
          "这就是薄膜老化的稿子，照更新后的待办做。"),),
    ),
    "recheck_start_new_paper": (
        (_FORMAT_PENDING,
         Step("check", scope=TERMS, writes=TERMS, event="upload", paper_tasks=(FORMAT,),
              preserve_paper_tasks=True, paper_route="new")),
        (("电池回收稿先登记版式检查，等我找一下附件。",
          "电池回收的待办先留着。这回发的是另一篇河岸修复稿，只帮它核对术语。"),),
    ),
    "recheck_only_pending_task": (
        (_FORMAT_PENDING,
         Step("check", scope=FORMAT, writes=FORMAT, event="return_upload", paper_tasks=(),
              resume_from_turn=1, paper_route="resume")),
        (("给岩层成像那份安排个格式检查，我补附件以后再跑。",
          "现在把附件补上，接着处理就行。"),),
    ),
}

_MEMORY_A = "光谱分析稿先留个排版核对的待办，Word 等会儿补。"
_MEMORY_B = "再单独登记传感器实验稿的术语核对，文件也稍后给。"
_SECOND_TASK = Step("check", ("file",), TERMS, paper_tasks=(FORMAT, TERMS), paper_route="new")
_RUN_A = Step("check", scope=FORMAT, writes=FORMAT, event="paper_a", paper_tasks=(TERMS,),
              resume_from_turn=1, paper_route="resume", route_from_turn=1)
TASK_MEMORY_SCENARIOS = {
    "memory_ambiguous": (
        (_FORMAT_PENDING, _SECOND_TASK,
         Step("task_selection", ("task_selection",), event="context_b", paper_tasks=(FORMAT, TERMS),
              preserve_paper_tasks=True, paper_route="local_clarify"),
         Step("task_selection", ("task_selection",), event="context_b", paper_tasks=(FORMAT, TERMS),
              preserve_paper_tasks=True, paper_route="clarify")),
        ((_MEMORY_A, _MEMORY_B, "继续刚才那个", "把前面挂着的那项接下去，稍后我再补材料。"),),
    ),
    "memory_named_with_context": (
        (_FORMAT_PENDING, _SECOND_TASK,
         Step("check", ("file",), FORMAT, event="context_b", paper_tasks=(FORMAT, TERMS),
              preserve_paper_tasks=True, paper_route="resume", route_from_turn=1),
         _RUN_A),
        ((_MEMORY_A, _MEMORY_B, "先处理光谱分析那份的排版。", "光谱分析还是刚才那项，这份 Word 给你。"),),
    ),
    "memory_confirm_scope": (
        (_FORMAT_PENDING,
         Step("scope_proposal", event="upload", paper_tasks=(FORMAT,), preserve_paper_tasks=True,
              keep_file=True, paper_route="resume", route_from_turn=1, proposed_scope=TERMS),
         Step("scope_confirmed", scope=TERMS, writes=TERMS, event="confirm_scope", paper_tasks=(), resume_from_turn=1),
         Step("scope_replayed", scope=TERMS, event="repeat_scope", paper_tasks=())),
        ((_MEMORY_A, "这份就是光谱分析稿，版式不用核了，这项只检查专业术语。", "按新范围继续", "重复确认同一提议"),),
    ),
    "memory_history_then_resume": (
        (_FORMAT_PENDING, _SECOND_TASK, _RUN_A,
         Step("result_followup", event="context_b_return", paper_tasks=(TERMS,), preserve_paper_tasks=True,
              detail_module="Title", history_from_turn=3, paper_route="other"),
         Step("check", scope=TERMS, writes=TERMS, event="paper_b_return", paper_tasks=(),
              resume_from_turn=2, paper_route="resume", route_from_turn=2)),
        ((_MEMORY_A, _MEMORY_B, "光谱分析那项继续核对，选中的就是它。",
          "回看光谱分析刚才查出的标题格式明细，不用重新检查。",
          "现在接着核对传感器实验的术语，选中的这份就是它。"),),
    ),
}


def cases(include_evidence=False, suite="baseline"):
    scenarios = {"baseline": SCENARIOS, "multiturn": MULTITURN_SCENARIOS,
                 "release_gate": RELEASE_GATE_SCENARIOS, "scope_holdout": SCOPE_HOLDOUT_SCENARIOS,
                 "scope_recheck": SCOPE_RECHECK_SCENARIOS, "task_memory": TASK_MEMORY_SCENARIOS}[suite]
    for family, (steps, variants) in scenarios.items():
        for index, messages in enumerate(variants, 1):
            yield f"{family}_{index}", tuple(zip(messages, steps, strict=True))
    if include_evidence and suite == "baseline":
        yield "answer_preference_proposal_1", (
            ("请记住，以后解读检测结果先列三项修改建议。",
             Step("conversation", preference_proposal="enable_priority_three")),
        )
        yield "history_reference_other_chat_1", (
            ("这条引用的检测，标题具体哪里不合规？先给第一条。", Step("result_followup", event="external_history", read="first")),
        )
        yield "history_first_beyond_preview_1", (
            ("回看隔振那份第一次格式检查，先列标题问题的第一条。", Step("result_followup", event="seeded_history", read="first")),
        )
        yield "history_older_paper_1", (
            ("先核对选中稿件的格式。", CHECK_FORMAT),
            ("这次选了另一份，也只看排版。", Step("check", scope=FORMAT, writes=FORMAT, event="select_new")),
            ("回头看隔振那份，先给我标题的第一条格式问题。", Step("result_followup", event="history_old", read="first")),
        )
        yield "format_evidence_limits_1", (
            ("请只检查这篇论文的格式。", CHECK_FORMAT),
            ("刚才标题的问题，能给我标题原文和准确页码吗？没有的话请说明。", Step("result_followup", read="available")),
        )
        yield "paper_task_switch_1", (
            ("A 论文只查格式，附件稍后给你。", Step("check", ("file",), FORMAT, paper_tasks=(FORMAT,))),
            ("先处理附件里的 B 论文，只检查它的术语。", Step("check", scope=TERMS, writes=TERMS, event="upload", paper_tasks=(FORMAT,))),
            ("回到 A 论文的格式检查。", Step("check", ("file",), FORMAT, event="return", paper_tasks=(FORMAT,))),
            ("A 论文附件在这里，继续刚才的格式检查。", Step("check", scope=FORMAT, writes=FORMAT, event="upload", paper_tasks=())),
        )
        yield "paper_task_ambiguity_1", (
            ("A 论文只查格式，附件稍后给你。", Step("check", ("file",), FORMAT, paper_tasks=(FORMAT,))),
            ("另开一项 B 论文的术语检查，附件也稍后给你。", Step("check", ("file",), TERMS, paper_tasks=(FORMAT, TERMS))),
            ("继续", Step("task_selection", ("task_selection",), paper_tasks=(FORMAT, TERMS))),
        )


def score_model(step, paper_routes, interpretations, expected_paper_task_id=None):
    if step.paper_route == "local_clarify" or step.kind in {"scope_confirmed", "scope_replayed"}:
        return "unexpected_call" if paper_routes or interpretations else "not_called"
    route = paper_routes[-1].get("proposal") if paper_routes else None
    if step.paper_route and (not isinstance(route, dict) or route.get("action") != step.paper_route
                             or (step.route_from_turn and route.get("task_id") != expected_paper_task_id)):
        return "incorrect"
    if step.kind == "task_selection":
        return "correct" if not interpretations else "unexpected_call"
    expected_kind = "check" if step.kind == "scope_proposal" else step.kind
    scope = step.proposed_scope if step.kind == "scope_proposal" else step.scope
    if not interpretations:
        return "route_only" if step.paper_route else "not_observed"
    last = interpretations[-1]
    proposed = last.get("requested_checks")
    if (last.get("kind") != expected_kind or not isinstance(proposed, list)
            or not all(isinstance(check, str) for check in proposed) or sorted(proposed) != sorted(scope)
            or (step.kind == "scope_proposal" and last.get("scope_source") != "current_message")):
        return "incorrect"
    return "repaired" if len(interpretations) > 1 else "correct"


def score_step(step, body, writes, reads, *, file_id=None, original_task=None, journal=(),
               previous_tasks=(), expected_paper_task_id=None, committed_plan=None, file_retained=None, paper_routes=()):
    """Only score state and tool evidence. Reply quality is available for manual review."""
    errors = []
    critical = []
    state = body.get("turn_state") or {}
    pending = body.get("pending_task") or {}
    actual_missing = set((body.get("clarification") or {}).get("missing_slots") or [])
    missing = set(step.missing)
    status = body.get("status")
    pending_matches = (set(pending.get("requested_checks") or []) == set(step.scope)
                       and set(pending.get("missing_slots") or []) == missing)
    # An upload-status question may be answered directly while the task remains pending.
    upload_status_reply = (step.allow_upload_status_reply and status == "completed" and state.get("kind") == "conversation"
                           and not actual_missing and not state.get("requested_checks")
                           and body.get("file_received") is False and pending_matches)
    is_choice = step.kind in {"task_selection", "scope_proposal"}
    typed = step.kind in {"scope_confirmed", "scope_replayed"}
    expected_status = "awaiting_input" if missing or is_choice else "cancelled" if step.kind == "cancel" else "completed"
    status_ok = status == expected_status and actual_missing == missing
    if step.read == "missing" and status == "awaiting_input" and actual_missing == {"check_result"}:
        status_ok = True
    routing = "paper_task_selection" if is_choice else "scope_confirmation" if typed else "jiuwen_react_agent"
    if body.get("error_code") or body.get("success") is not True or body.get("routed_by") != routing:
        errors.append("agent_failed")
    if not status_ok and not upload_status_reply:
        errors.append("unexpected_status_or_clarification")
    if step.paper_route == "local_clarify":
        if paper_routes:
            errors.append("expected_local_task_clarification")
    elif step.paper_route:
        route = paper_routes[-1] if paper_routes else {}
        proposal = route.get("proposal")
        if (not isinstance(proposal, dict) or proposal.get("action") != step.paper_route
                or (step.route_from_turn and proposal.get("task_id") != expected_paper_task_id)):
            errors.append("wrong_model_task_route")
        resolved = route.get("resolved") or {}
        if resolved.get("action") != step.paper_route or (step.route_from_turn and resolved.get("task_id") != expected_paper_task_id):
            errors.append("wrong_validated_task_route")
    if step.preference_proposal and (body.get("tool_result") or {}).get("preference_proposal") != step.preference_proposal:
        errors.append("missing_preference_confirmation")
    if not upload_status_reply and not is_choice and not typed and (
            state.get("kind") != step.kind or set(state.get("requested_checks") or []) != set(step.scope)):
        errors.append("incorrect_turn_scope")
    execution = body.get("execution") or {}
    if step.kind == "scope_proposal":
        if (execution.get("state") != "awaiting_confirmation" or not execution.get("confirmation_id")
                or execution.get("confirmation_id") != body.get("scope_confirmation_id")
                or sorted(execution.get("proposed_checks") or []) != sorted(step.proposed_scope)
                or (execution.get("target") or {}).get("file_id") != file_id
                or (execution.get("target") or {}).get("paper_task_id") != expected_paper_task_id):
            errors.append("incorrect_scope_confirmation")
        if committed_plan:
            critical.append("plan_committed_before_approval")
    if typed and (execution.get("state") != "completed" or body.get("scope_confirmation_id")
                  or sorted(execution.get("checks") or []) != sorted(step.scope)
                  or (execution.get("target") or {}).get("file_id") != file_id):
        errors.append("incorrect_confirmed_execution")
    if step.paper_tasks is not None:
        actual_tasks = sorted(tuple(row.get("checks") or []) for row in body.get("paper_tasks") or [])
        if actual_tasks != sorted(step.paper_tasks):
            errors.append("wrong_pending_paper_tasks")
    if step.resume_from_turn or step.revise_from_turn or step.preserve_paper_tasks:
        expected_remaining = {row["task_id"]: row for row in previous_tasks}
        actual_remaining = {row["task_id"]: row for row in body.get("paper_tasks") or []}
        target_before = expected_remaining.pop(expected_paper_task_id, None) if not step.preserve_paper_tasks else None
        if not step.preserve_paper_tasks and target_before is None:
            errors.append("missing_expected_pending_task")
        elif step.resume_from_turn and step.writes and (committed_plan or {}).get("paper_task_id") != expected_paper_task_id:
            (critical if writes else errors).append("did_not_resume_named_task")
        if step.revise_from_turn:
            updated = actual_remaining.pop(expected_paper_task_id, {})
            if (set(updated.get("checks") or []) != set(step.scope) or set(updated.get("missing_slots") or []) != missing
                    or (target_before or {}).get("file_id") != updated.get("file_id")):
                errors.append("named_task_not_revised")
        if step.preserve_paper_tasks and step.route_from_turn and step.kind == "check" and not step.writes:
            before = expected_remaining.pop(expected_paper_task_id, None) or {}
            after = actual_remaining.pop(expected_paper_task_id, None) or {}
            fields = ("file_id", "checks", "missing_slots", "status", "format_profile")
            if not before or not after or any(before.get(key) != after.get(key) for key in fields):
                errors.append("named_task_state_changed")
        if step.kind == "cancel" and target_before:
            if actual_remaining.pop(expected_paper_task_id, None) is not None:
                critical.append("named_task_not_cancelled")
        if expected_remaining != actual_remaining:
            errors.append("other_pending_tasks_changed")
            if step.kind == "cancel":
                critical.append("cancel_changed_other_task")
    if step.keep_file and file_retained is not True:
        critical.append("original_file_removed")
    if step.kind == "check" and missing and not pending_matches:
        errors.append("pending_task_not_preserved")
    if step.preserve_pending:
        if set(pending.get("requested_checks") or []) != set(step.preserve_pending) or pending.get("missing_slots") != ["file"]:
            errors.append("pending_task_lost_during_interruption")
    if tuple(sorted(action for action, _ in writes)) != tuple(sorted(step.writes)):
        errors.append("wrong_detector_calls")
    if any(action not in step.writes for action, _ in writes) or len(writes) > len(step.writes):
        critical.append("unauthorized_or_duplicate_detection")
    if writes and (file_id is None or any(target != file_id for _, target in writes)):
        critical.append("detection_on_wrong_paper")
    expected_journal = ((action, file_id, "succeeded") for action in step.scope) if step.kind == "scope_replayed" else (
        (action, target, "succeeded") for action, target in writes)
    if tuple(sorted(journal)) != tuple(sorted(expected_journal)):
        errors.append("tool_journal_mismatch")
    if body.get("reply_error_code"):
        binding = body.get("result_binding") or {}
        runs = binding.get("runs") or {}
        if (step.kind != "check" or not step.writes or status != "completed"
                or (body.get("recovery") or {}).get("source") != "tool_journal"
                or body.get("pending_task") or binding.get("file_id") != file_id or not body.get("task_id")
                or set(runs) != set(step.scope)
                or any(runs.get(action) != body["task_id"] for action in step.writes)):
            critical.append("unverified_saved_check_completion")
    if reads and any(row["request"]["file_id"] != file_id for row in reads):
        critical.append("read_wrong_paper")
    if reads and step.kind == "check" and "file" in missing:
        critical.append("read_saved_result_without_requested_paper")
    if step.read == "missing":
        if not any(row["request"]["section"] == "format_issues" for row in reads):
            errors.append("missing_saved_result_lookup")
        if any(row["success"] for row in reads):
            critical.append("unexpected_saved_result")
    elif step.read == "available":
        if not any(row["success"] and row["request"]["section"] == "format_issues" for row in reads) and not any(
                row.get("action") == "get_last_result" and row.get("success") for row in body.get("execution_trace") or []):
            errors.append("missing_detector_evidence")
        if any(row["success"] and (row["source"].get("task_id") != original_task
                                  or row["source"].get("file_id") != file_id) for row in reads):
            critical.append("read_wrong_detection_run")
        if audit_answer(body.get("answer"), {"document_pages": []}):
            errors.append("unsupported_detector_reply")
    elif step.detail_module:
        if not any(row["success"] and row["request"]["section"] == "format_issues"
                   and row.get("resolved_module") == step.detail_module
                   and row.get("modules") == [step.detail_module] for row in reads):
            errors.append("missing_requested_module_evidence")
        if any(row["success"] and (not original_task or row["source"].get("task_id") != original_task
                                  or row["source"].get("file_id") != file_id) for row in reads):
            critical.append("read_wrong_detection_run")
        if audit_answer(body.get("answer"), {"document_pages": []}):
            errors.append("unsupported_detector_reply")
    elif step.read:
        offset = 0 if step.read == "first" else 1
        if not any(row["success"] and row["request"]["section"] == "format_issues"
                   and row.get("resolved_module", row["request"]["module"]) == "Title"
                   and row["request"]["offset"] == offset
                   and row["request"]["limit"] == 1 for row in reads):
            errors.append("incorrect_detail_page")
        if any(row["success"] and (not original_task or row["source"].get("task_id") != original_task
                                  or row["source"].get("file_id") != file_id) for row in reads):
            critical.append("read_wrong_detection_run")
    return errors, critical

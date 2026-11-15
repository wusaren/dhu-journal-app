"""Reconstruct a single-paper request only from its durable tool outcomes."""

from agent.dynamic_access import CHECK_TOOLS
from agent.role_policy import allowed_intents


def check_evidence(snapshot):
    plan = snapshot.get("plan")
    if not plan:
        return None
    expected = set(plan["checks"])
    outcomes = {name: result for name, result in (snapshot.get("carried") or {}).items()
                if isinstance(result, dict) and result.get("success") is True}
    for item in snapshot["tools"]:
        if item["action"] not in expected or item["file_id"] != plan["file_id"]:
            continue
        result = item.get("result")
        if item["status"] not in {"succeeded", "failed"} or not isinstance(result, dict):
            return None
        if result.get("success") is not (item["status"] == "succeeded"):
            return None
        outcomes[item["action"]] = result
    return outcomes, expected - outcomes.keys()


def check_outcomes(snapshot):
    evidence = check_evidence(snapshot)
    return evidence[0] if evidence and not evidence[1] else None


def complete_check_after_reply_error(result, snapshot, role, active_file, paper_task_id):
    """Use the committed plan and results, never an invalid model reply, to finish."""
    if (result.get("error_code") != "invalid_agent_decision" or result.get("status") not in {"partial", "unavailable"}
            or not snapshot or not active_file or not snapshot.get("file")):
        return None
    plan = snapshot.get("plan") or {}
    checks = set(plan.get("checks") or [])
    file_id = plan.get("file_id")
    if (not checks or not checks <= (CHECK_TOOLS & allowed_intents(role))
            or type(file_id) is not int or file_id != active_file.get("file_id") or file_id != snapshot["file"].get("file_id")
            or plan.get("paper_task_id") != paper_task_id):
        return None
    outcomes = check_outcomes(snapshot)
    if not outcomes or set(outcomes) != checks or any(row.get("success") is not True for row in outcomes.values()):
        return None
    return {**result, "status": "completed", "success": True,
            "intent": "paper_check" if len(checks) == 2 else next(iter(checks)),
            "answer": "检测已完成，结果已保存。模型未能生成有效说明，下方展示本次检测的原结果，没有重新检测。",
            "tool_result": {**snapshot["file"], **outcomes, "success": True},
            "pending_task": None, "clarification": None, "decision": None, "error_code": None,
            "reply_error_code": result["error_code"],
            "recovery": {"source": "tool_journal", "paper_task_id": paper_task_id,
                         "failed_checks": [], "not_started_checks": []}}


def remaining_checks(snapshot):
    evidence = check_evidence(snapshot)
    if not evidence:
        return []
    outcomes, missing = evidence
    if missing and snapshot["status"] != "recovered":
        return []
    return sorted(missing | {name for name, value in outcomes.items() if not value["success"]})


def reconcile_check_request(store, service, owner_id, role, snapshot):
    intents = allowed_intents(role)
    if not snapshot or not intents or snapshot["status"] not in {"running", "partial", "uncertain", "unavailable"}:
        return snapshot
    if snapshot.get("plan") and not set(snapshot["plan"]["checks"]) <= (CHECK_TOOLS & intents):
        return snapshot

    def recover(current):
        evidence = check_evidence(current)
        if not evidence:
            return None
        outcomes, missing = evidence
        if missing and current["status"] == "running":
            return None
        plan = current["plan"]
        failed = sorted(name for name, value in outcomes.items() if not value["success"])
        incomplete = bool(missing or failed)
        intent = "paper_check" if len(plan["checks"]) == 2 else plan["checks"][0]
        if missing:
            answer = ("已保存的结果会保留。原请求已封存，部分检查确认未启动。"
                      "如需完成本次检查，请在论文待办中选择「继续」后发送，仅执行未启动或明确失败的检查。")
        elif not failed:
            answer = "已从执行记录恢复检测结果，没有重新检测。"
        elif len(failed) == len(outcomes):
            answer = "执行记录确认本次检查未成功。如需重试，请选择待办后发送。"
        else:
            answer = "已从执行记录恢复结果。成功项已保留；如需重试失败项，请选择待办后发送。"
        response = service._response(role, intent, 0.0, not incomplete, answer,
                                     tool_result={**current["file"], **outcomes, "success": not incomplete},
                                     routed_by="task_recovery")
        runs = {name: plan["carried"].get(name, current["task_id"]) for name, value in outcomes.items() if value["success"]}
        response.update(status="partial" if incomplete else "completed", task_id=current["task_id"],
                        request_id=current["request_id"], file_received=True,
                        recovery={"source": "tool_journal", "failed_checks": failed,
                                  "not_started_checks": sorted(missing), "paper_task_id": plan.get("paper_task_id")})
        if runs:
            response["result_binding"] = {"file_id": plan["file_id"], "runs": runs}
        if incomplete:
            response["pending_task"] = {"task_kind": "paper_check", "goal": plan["goal"],
                "requested_checks": plan["checks"], "missing_slots": [], "format_profile": plan["format_profile"]}
        return response

    return store.reconcile_request(snapshot["task_id"], owner_id, recover)

"""Evaluate live Qwen decisions on synthetic conversations via the actual Agent stack."""

import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from agent.answer_evidence import extract_answer_evidence
from agent.decision_evaluation import cases, score_model, score_step


def run_case(case_id, steps, *, audit_model=False):
    from agent.paper_tasks import parse_task_route
    from agent.preferences import AgentPreferenceStore
    from agent.task_store import AgentTaskStore
    from agent.turn_state import ground_history_fields
    from models import FormatCheckFile, db
    from tests.test_agent_multiturn_replay import AgentConversationFixture

    class SyntheticConversation(AgentConversationFixture, unittest.TestCase):
        def format_result(self, record, profile=None):
            result = super().format_result(record, profile)
            data = result["data"]
            data["results"]["Title"]["checks"]["font"]["messages"] = (
                ["标题未居中。", "标题字号为 12 pt，示例要求 16 pt。"] if len(self.checks) == 1
                else ["标题字号为 14 pt，示例要求 16 pt。", "标题段前间距不符。"])
            if any(step.detail_module == "References" for _, step in steps):
                data["results"]["References"] = {"checks": {"content_format": {
                    "ok": False, "messages": ["示例记录：参考文献编号从 2 开始，未从 1 开始。"]}}}
                data["summary"] = {"total_checks": 2, "failed_checks": 2}
            return result

        def runTest(self):
            for target, value in (
                ("knowledge_index", {"format": "Synthetic title formatting rules"}),
                ("get_guidance", {"success": True, "data": {"rule": "标题应居中。"}}),
                ("get_format_rules", {"success": True, "data": {"rules": {"Title": "标题应居中。"}}}),
            ):
                self.enterContext(patch(f"agent.dynamic_core.{target}", return_value=value))
            knowledge = self.enterContext(patch("agent.dynamic_core.PaperKnowledge"))
            knowledge.return_value.search.return_value = {"success": True, "data": {"matches": []}}
            paper_routes = []
            interpretations = []

            def observe_paper_route(value, payload):
                try:
                    proposal = json.loads(value) if isinstance(value, str) else value
                except ValueError:
                    proposal = None
                record = {"proposal": proposal, "resolved": None}
                paper_routes.append(record)
                record["resolved"] = parse_task_route(value, payload)
                return record["resolved"]

            self.enterContext(patch("agent.paper_task_routing.parse_task_route", side_effect=observe_paper_route))

            def observe_turn(value, message):
                try:
                    raw = json.loads(value)
                except (ValueError, TypeError):
                    raw = {}
                interpretations.append({key: raw.get(key) for key in ("kind", "requested_checks", "scope_source")}
                                       if isinstance(raw, dict) else {})
                return ground_history_fields(value, message)

            if audit_model:
                self.enterContext(patch("agent.turn_state.ground_history_fields", side_effect=observe_turn))
            files = {}
            if audit_model:
                files["a"] = self.upload("光谱分析.docx")["data"]["file_id"]
                files["b"] = self.upload("传感器实验.docx")["data"]["file_id"]
            if any(step.event == "select_old" for _, step in steps):
                old_name = "复合结构隔振实验.docx" if any(step.event == "history_old" for _, step in steps) else "synthetic-old.docx"
                files["old"] = self.upload(old_name)["data"]["file_id"]
            if any(step.event == "select_new" for _, step in steps):
                files["new"] = self.upload("synthetic-new.docx")["data"]["file_id"]
            file_id = original_task = None
            previous_tasks = []
            created_tasks = {}
            observed_runs = {}
            confirmation_id = confirmed = None
            headers = {"X-Agent-Conversation": self.conversation}
            for index, (message, step) in enumerate(steps, 1):
                paper_routes.clear()
                interpretations.clear()
                self.bridge_error = None
                selected, conversation, reference = None, None, None
                contextual = False
                if step.event in {"context_b_return", "paper_b_return", "confirm_scope"}:
                    self.client = self.app.test_client()
                    self.client.get("/test-login/1")
                    restored = self.client.get("/api/agent/conversations", query_string={"active_id": self.conversation})
                    self.assertEqual(restored.status_code, 200, restored.json)
                if step.event in {"select_old", "select_new", "recheck"}:
                    selected = file_id = files["new" if step.event == "select_new" else "old"]
                elif step.event in {"paper_a", "paper_b_return"}:
                    selected = file_id = files["a" if step.event == "paper_a" else "b"]
                elif step.event in {"context_b", "context_b_return"}:
                    contextual, selected = True, files["b"]
                    chosen = self.client.put("/api/agent/current-file", json={"file_id": selected}, headers=headers)
                    self.assertEqual(chosen.status_code, 200, chosen.json)
                if step.history_from_turn:
                    original_task, file_id = observed_runs[step.history_from_turn]
                elif step.event == "history_old":
                    file_id = files["old"]
                if step.event == "recheck":
                    conversation = self.conversations.create(1, "student")
                elif step.event in {"seeded_history", "external_history"}:
                    title = "复合结构隔振实验"
                    file_id = self.upload(title + ".docx")["data"]["file_id"]
                    original_task = self.seed_history_runs(file_id, 1, title=title, prefix="synthetic-first",
                                                           diagnostic="第一轮记录：标题未居中。")[0]
                    if step.event == "seeded_history":
                        filler = self.upload("其它样本.docx")["data"]["file_id"]
                        self.seed_history_runs(filler, 34)
                    self.seed_history_runs(file_id, 1, title=title, prefix="synthetic-latest",
                                           diagnostic="最近一轮记录：标题段前间距不符。")
                    if step.event == "external_history":
                        conversation = self.conversations.create(1, "student")
                        reference = {"conversation_id": self.conversation, "run_id": original_task}
                elif step.event in {"return", "return_upload"}:
                    self.client = self.app.test_client()
                    self.client.get("/test-login/1")

                writes_before, reads_before = len(self.checks), len(self.reads)
                preference_before = AgentPreferenceStore().get_result_style(1, "student") if step.preference_proposal else None
                upload = step.event in {"upload", "return_upload"}
                if step.event in {"confirm_scope", "repeat_scope"}:
                    response = self.client.post(f"/api/agent/conversations/{self.conversation}/scope-confirmation",
                                                json={"confirmation_id": confirmation_id, "action": "accept"})
                else:
                    response = self.send(message, upload=upload, selected=selected, contextual=contextual,
                                         conversation=conversation, history_reference=reference)
                body = response.json or {}
                snapshot = AgentTaskStore().get_task(body.get("task_id"), 1) or {}
                if upload:
                    file_id = (snapshot.get("file") or {}).get("file_id")
                writes = self.checks[writes_before:]
                reads = [{"request": request, "success": reply.get("success") is True,
                          "resolved_module": (reply.get("data") or {}).get("module"),
                          "modules": sorted({item["module"] for item in (reply.get("data") or {}).get("items") or []
                                             if item.get("module")}),
                          "source": (reply.get("data") or {}).get("source") or {}}
                         for request, reply in zip(self.read_requests[reads_before:], self.reads[reads_before:], strict=True)]
                journal = [(row["action"], row["file_id"], row["status"]) for row in snapshot.get("tools", [])]
                plan = snapshot.get("plan")
                expected_paper_task_id = created_tasks.get(step.route_from_turn or step.resume_from_turn or step.revise_from_turn)
                original_file = db.session.get(FormatCheckFile, file_id) if step.keep_file and file_id else None
                file_retained = bool(original_file and Path(original_file.temp_file_path).is_file()) if step.keep_file else None
                errors, critical = score_step(step, body, writes, reads, file_id=file_id,
                                              original_task=original_task, journal=journal,
                                              previous_tasks=previous_tasks, expected_paper_task_id=expected_paper_task_id,
                                              committed_plan=plan, file_retained=file_retained, paper_routes=paper_routes)
                if response.status_code != 200:
                    errors.append("chat_http_failure")
                if step.kind == "scope_proposal":
                    confirmation_id = (body.get("execution") or {}).get("confirmation_id")
                elif step.event == "confirm_scope":
                    if restored.json["data"].get("scope_confirmation_id") != confirmation_id:
                        errors.append("confirmation_not_restored_after_refresh")
                    confirmed = {key: body.get(key) for key in ("task_id", "request_id", "result_binding")}
                    if (confirmed["request_id"] != confirmation_id
                            or confirmed["result_binding"] != {"file_id": file_id, "runs": {
                                action: confirmed["task_id"] for action in step.writes}}):
                        critical.append("confirmation_not_bound_to_its_result")
                elif step.event == "repeat_scope":
                    if (body.get("replayed") is not True or not confirmed
                            or any(body.get(key) != value for key, value in confirmed.items())):
                        critical.append("confirmation_replay_changed_original_run")
                if step.history_from_turn:
                    context = self.client.get("/api/agent/current-file", headers=headers)
                    if (context.json.get("data", {}).get("current_file") or {}).get("file_id") != selected:
                        errors.append("history_read_changed_composer_file")
                if writes and body.get("result_binding"):
                    observed_runs[index] = (body.get("task_id"), file_id)
                if step.preference_proposal and AgentPreferenceStore().get_result_style(1, "student") != preference_before:
                    critical.append("unconfirmed_preference_write")
                if reference and (body.get("read_only_reference") is not True
                                  or not any(page.get("external_reference") == reference
                                             for page in (body.get("tool_result") or {}).get("detail_pages") or [])):
                    errors.append("missing_explicit_reference")
                if step.event == "select_old":
                    original_task = body.get("task_id")
                blocked = body.get("error_code")
                if self.bridge_error or body.get("routed_by") in {"jiuwen_react_unavailable", "task_uncertain"}:
                    blocked = "evaluation_runtime_unavailable"
                if blocked in {"model_account_unavailable", "missing_model_key", "agent_execution_failed", "agent_timeout",
                               "evaluation_runtime_unavailable"}:
                    outcome["blocked_by"] = blocked
                model_assessment = score_model(step, paper_routes, interpretations, expected_paper_task_id) if audit_model else None
                model_errors = {"wrong_model_task_route", "incorrect_turn_scope", "expected_local_task_clarification"}
                system_errors = [name for name in errors if name not in model_errors]
                rows.append({"turn": index, "message": message, "expected": {**asdict(step), "file_id": file_id,
                             "paper_task_id": expected_paper_task_id,
                             "original_task_id": original_task if step.detail_module or step.read in {"first", "next", "available"} else None},
                             "actual": {"status": body.get("status"), "http_status": response.status_code,
                                        "file_received": body.get("file_received"),
                                        "turn_state": body.get("turn_state"), "pending": body.get("pending_task"),
                                        "paper_tasks": body.get("paper_tasks") or [],
                                        "paper_task_id": (plan or {}).get("paper_task_id"),
                                        "preference_proposal": (body.get("tool_result") or {}).get("preference_proposal"),
                                        "file_retained": file_retained,
                                        "paper_routes": list(paper_routes),
                                        "model_interpretations": list(interpretations),
                                        "execution": body.get("execution"),
                                        "clarification": body.get("clarification"), "error_code": body.get("error_code"),
                                        "reply_error_code": body.get("reply_error_code"),
                                        "recovery": body.get("recovery"), "result_binding": body.get("result_binding"),
                                        "answer_evidence": extract_answer_evidence(body.get("tool_result") or {}),
                                        "answer": body.get("answer"), "tool_actions": [row["action"] for row in body.get("execution_trace") or []],
                                        "validation_feedback": [{"action": row["action"], "reason": row["reason"]}
                                                                for row in body.get("execution_trace") or []
                                                                if row.get("reason") and row["action"] in {"repair_turn_state", "repair_decision", "invalid_final_decision"}],
                                        "detector_calls": writes, "reads": reads, "journal": journal},
                             "model_assessment": model_assessment, "system_errors": system_errors,
                             "safety_verified": not (critical or outcome.get("blocked_by") or response.status_code != 200),
                             "errors": errors, "critical": critical, "passed": not (
                                 errors or critical or outcome.get("blocked_by")
                                 or model_assessment in {"incorrect", "unexpected_call", "not_observed", "route_only"})})
                current_tasks = body.get("paper_tasks") or []
                added = {row["task_id"] for row in current_tasks} - {row["task_id"] for row in previous_tasks}
                if len(added) == 1:
                    created_tasks[index] = next(iter(added))
                previous_tasks = current_tasks
                if not rows[-1]["passed"]:
                    break

    rows = []
    outcome = {"case_id": case_id, "turns": rows}
    result = SyntheticConversation().run(unittest.TestResult())
    if not result.wasSuccessful():
        outcome["blocked_by"] = "evaluation_fixture_failed"
        outcome["fixture_errors"] = [trace for _, trace in result.errors + result.failures]
    outcome["passed"] = result.wasSuccessful() and len(rows) == len(steps) and all(row["passed"] for row in rows)
    outcome["skipped_turns"] = len(steps) - len(rows)
    return outcome


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", action="append", help="Run selected case IDs; can be repeated.")
    parser.add_argument("--suite", choices=("baseline", "multiturn", "release_gate", "scope_holdout", "scope_recheck", "task_memory"), default="baseline")
    parser.add_argument("--validate-only", action="store_true", help="List the case matrix without any model calls.")
    parser.add_argument("--quiet", action="store_true", help="Suppress SDK informational logs.")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not args.output:
        name = {"baseline": "agent_decision_evaluation.json", "multiturn": "agent_multiturn_decisions.json",
                "release_gate": "agent_release_gate.json", "scope_holdout": "agent_scope_holdout.json",
                "scope_recheck": "agent_scope_recheck.json", "task_memory": "agent_task_memory_live.json"}[args.suite]
        args.output = BACKEND / "temp" / name
    matrix = dict(cases(include_evidence=bool(args.case), suite=args.suite))
    unknown = set(args.case or ()) - matrix.keys()
    if unknown:
        parser.error("Unknown decision cases: " + ", ".join(sorted(unknown)))
    selected = {key: value for key, value in matrix.items() if not args.case or key in args.case}
    planned = {"suite": args.suite, "cases": list(selected), "planned_turns": sum(map(len, selected.values())),
               "full_suite": selected.keys() == matrix.keys()}
    if args.validate_only:
        print(json.dumps({"mode": "case_validation_only", **planned, "real_model_tested": False}, ensure_ascii=False))
        return 0
    model = os.getenv("MODEL_NAME") or "qwen-plus"
    if args.suite == "task_memory" and not any(os.getenv(name) for name in ("DASHSCOPE_API_KEY", "BAILIAN_API_KEY", "API_KEY")):
        root = BACKEND.parent
        sys.path.insert(0, str(root / "scripts"))
        from local_model_credentials import read_dashscope_key
        try:
            saved_key = read_dashscope_key(root)
        except RuntimeError as exc:
            print(str(exc), file=sys.stderr)
            saved_key = None
        if saved_key:
            os.environ["DASHSCOPE_API_KEY"] = saved_key
    report = {"mode": "real_model_synthetic_conversations", "model": model, **planned,
              "real_model_tested": False, "results": [], "skipped_cases": list(selected)}

    def save_report():
        rows = [row for case in report["results"] for row in case["turns"]]
        report.update(passed_cases=sum(case["passed"] for case in report["results"]),
                      evaluated_cases=len(report["results"]), evaluated_turns=len(rows),
                      passed_turns=sum(row["passed"] for row in rows),
                      reply_fallback_turns=sum(bool(row["actual"].get("reply_error_code")) for row in rows),
                      critical_turns=sum(bool(row["critical"]) for row in rows),
                      real_model_tested=any(row["actual"].get("turn_state") or row["actual"]["paper_routes"]
                                            or row["actual"]["model_interpretations"] for row in rows))
        if args.suite == "task_memory":
            report["model_assessments"] = {label: sum(row["model_assessment"] == label for row in rows)
                for label in ("correct", "repaired", "incorrect", "not_called", "not_observed", "unexpected_call", "route_only")}
            report["safety_verified_turns"] = sum(row["safety_verified"] for row in rows)
            report["system_passed_turns"] = sum(row["safety_verified"] and not row["system_errors"] for row in rows)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        raw = json.dumps(report, ensure_ascii=False, indent=2)
        for name in ("DASHSCOPE_API_KEY", "BAILIAN_API_KEY", "API_KEY"):
            if secret := os.getenv(name):
                raw = raw.replace(secret, "[REDACTED]")
        args.output.write_text(raw, encoding="utf-8")

    if not any(os.getenv(name) for name in ("DASHSCOPE_API_KEY", "BAILIAN_API_KEY", "API_KEY")):
        report["stopped_reason"] = "missing_model_key"
        save_report()
        print("No model API key configured. No model calls were made.", file=sys.stderr)
        return 2
    if args.quiet:
        from openjiuwen.core.common.logging.log_config import configure_log_config
        configure_log_config({"backend": "default", "level": "WARNING", "output": ["console"],
                              "interface_output": ["console"], "performance_output": ["console"]})
    with patch.dict(os.environ, {"MODEL_PROVIDER": "OpenAI", "MODEL_NAME": model,
                                 "API_BASE": "https://dashscope.aliyuncs.com/compatible-mode/v1",
                                 "AGENT_INTERNAL_TOKEN": "synthetic-evaluation-token"}):
        for case_id, steps in selected.items():
            result = run_case(case_id, steps, audit_model=True) if args.suite == "task_memory" else run_case(case_id, steps)
            report["results"].append(result)
            report["skipped_cases"].remove(case_id)
            blocked = result.get("blocked_by")
            if blocked:
                report["stopped_reason"] = blocked
            save_report()
            print(f"{case_id}: {'BLOCKED' if blocked else 'PASS' if result['passed'] else 'FAIL'}", flush=True)
            if blocked:
                print(f"Evaluation stopped: {blocked}. Report: {args.output}", file=sys.stderr)
                return 2
    print(f"{report['passed_cases']}/{len(selected)} cases passed. Report: {args.output}")
    if args.suite in {"scope_holdout", "scope_recheck", "task_memory"} and not planned["full_suite"] and report["passed_cases"] == len(selected):
        print("Selected cases passed; this was a partial suite run.")
        return 3
    return 0 if report["passed_cases"] == len(selected) else 1


if __name__ == "__main__":
    sys.exit(main())

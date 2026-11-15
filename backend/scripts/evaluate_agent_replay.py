"""Run offline Agent conversation regressions and write a per-turn JSON report."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

MEMORY_CASES = {
    "restore_original_conversation": ("state", "test_agent_memory_boundaries.MemoryBoundaryTests",
                                      "test_recreated_app_restores_pending_and_reads_exact_original_run"),
    "new_conversation_isolation": ("state", "test_agent_memory_boundaries.MemoryBoundaryTests",
                                   "test_new_conversation_does_not_carry_old_task_result_or_tool_grant"),
    "progress_read_does_not_restore_context": ("state", "test_agent_memory_boundaries.MemoryBoundaryTests",
                                               "test_progress_lookup_without_active_conversation_does_not_restore_old_file"),
    "recover_committed_result_without_repeat": ("state", "test_agent_request_recovery.RequestRecoveryTests",
                                                  "test_process_exits_after_commit_before_reply_and_fresh_session_recovers"),
    "history_before_preview_window": ("history", "test_agent_multiturn_replay.AgentMultiturnReplayTests",
                                      "test_history_orders_runs_beyond_preview_and_preserves_ambiguity_without_order"),
    "history_capability_exact_scope": ("history", "test_agent_multiturn_replay.AgentMultiturnReplayTests",
                                       "test_history_read_grant_is_for_exact_run_file_and_check_only"),
    "explicit_reference_keeps_current_task": ("reference", "test_agent_multiturn_replay.AgentMultiturnReplayTests",
                                              "test_cross_conversation_reference_reads_only_selected_run_without_changing_current_task"),
    "reference_rejects_foreign_records_and_writes": ("reference", "test_agent_multiturn_replay.AgentMultiturnReplayTests",
                                                    "test_reference_rejects_wrong_owner_wrong_origin_and_new_execution"),
    "preference_requires_confirmation": ("preference", "test_agent_multiturn_replay.AgentMultiturnReplayTests",
                                        "test_chat_proposes_preference_without_saving_or_deleting_it"),
    "preference_never_changes_execution_scope": ("preference", "test_agent_multiturn_replay.AgentMultiturnReplayTests",
                                                 "test_confirmed_preference_crosses_conversations_only_for_result_presentation"),
    "preference_account_and_role_isolation": ("preference", "test_agent_preferences.AnswerPreferenceTests",
                                             "test_accounts_and_roles_cannot_see_or_clear_one_anothers_preferences"),
    "preference_write_is_strictly_typed": ("preference", "test_agent_preferences.AnswerPreferenceTests",
                                           "test_invalid_values_and_identity_overrides_are_rejected"),
    "one_turn_request_is_not_durable_memory": ("preference", "test_agent_multiturn_replay.AgentMultiturnReplayTests",
                                              "test_model_cannot_promote_a_one_turn_request_to_saved_preference"),
}

ACCEPTANCE_CASES = {
    "ambiguous_word_request": ("word", "test_agent_multiturn_replay.AgentMultiturnReplayTests",
                               "test_acceptance_vague_check_does_not_reuse_history"),
    "revise_word_scope": ("word", "test_agent_multiturn_replay.AgentMultiturnReplayTests",
                          "test_acceptance_scope_revision_after_conflicting_attachment"),
    "finish_word_check_after_invalid_reply": ("word", "test_agent_multiturn_replay.AgentMultiturnReplayTests",
                                             "test_invalid_final_reply_finishes_saved_check_and_keeps_unrelated_task"),
    "do_not_finish_incomplete_word_check": ("word", "test_agent_multiturn_replay.AgentMultiturnReplayTests",
                                            "test_invalid_final_reply_cannot_finish_missing_or_failed_checks"),
    "resume_interrupted_batch": ("batch", "test_agent_upgrade.UpgradeTests",
                                 "test_dead_worker_recovery_processes_only_pending_once"),
    "recover_original_pdf_job": ("pdf", "test_agent_upgrade.UpgradeTests",
                                 "test_pdf_lost_upload_and_chat_replies_recover_one_original_remote_job"),
}

GATE_CASES = {"memory_gate": MEMORY_CASES, "acceptance_gate": ACCEPTANCE_CASES}


def case_registry(suite):
    if suite in GATE_CASES:
        return {key: (category, f"tests.{module}.{method}")
                for key, (category, module, method) in GATE_CASES[suite].items()}
    from tests.test_agent_multiturn_replay import AgentMultiturnReplayTests

    methods = unittest.defaultTestLoader.getTestCaseNames(AgentMultiturnReplayTests)
    return {method.removeprefix("test_"): ("multiturn", f"tests.test_agent_multiturn_replay.AgentMultiturnReplayTests.{method}")
            for method in methods}


def run_case(case_id, category, name, *, require_evidence=False):
    suite = unittest.defaultTestLoader.loadTestsFromName(name)
    if suite.countTestCases() != 1:
        return {"case_id": case_id, "category": category, "passed": False, "turns": [],
                "errors": ["Each gate entry must resolve to exactly one test."], "skipped": []}
    case = next(iter(suite))
    result = case.run(unittest.TestResult())
    errors = [trace for _, trace in result.failures + result.errors + result.expectedFailures]
    errors.extend("Unexpected success: " + str(case) for case in result.unexpectedSuccesses)
    skipped = [reason for _, reason in result.skipped]
    turns, steps = getattr(case, "turns", []), getattr(case, "steps", [])
    if require_evidence and not (turns or steps or errors or skipped):
        errors.append("Acceptance case did not record evidence.")
    row = {"case_id": case_id, "category": category, "passed": result.wasSuccessful() and not (errors or skipped),
           "turns": turns, "errors": errors, "skipped": skipped}
    if require_evidence or steps:
        row["steps"] = steps
    return row


def make_report(suite, registry, rows):
    report = {"mode": "offline_scripted_model_and_detectors", "suite": suite, "real_model_tested": False,
              "reported_at": datetime.now(timezone.utc).isoformat(),
              "passed_cases": sum(row["passed"] for row in rows), "evaluated_cases": len(rows),
              "evaluated_turns": sum(len(row["turns"]) for row in rows), "results": rows}
    if suite == "acceptance_gate":
        report.update(real_mineru_tested=False, detector_accuracy_tested=False,
                      evaluated_steps=sum(len(row.get("steps", [])) for row in rows))
    if suite in GATE_CASES:
        passed = {row["case_id"] for row in rows if row["passed"]}
        evaluated = {row["case_id"] for row in rows}
        report["not_run"] = [case_id for case_id in registry if case_id not in evaluated]
        report["release_ready"] = len(rows) == len(registry) and passed == set(registry)
        report["categories"] = {}
        for key, (category, _) in registry.items():
            summary = report["categories"].setdefault(category, {"required": 0, "evaluated": 0, "passed": 0})
            summary["required"] += 1
            summary["evaluated"] += key in evaluated
            summary["passed"] += key in passed
    return report


def write_report(output, report):
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


def result_code(report):
    if report.get("blocked_by"):
        return 2
    if report["passed_cases"] != report["evaluated_cases"]:
        return 1
    if report["suite"] in GATE_CASES and not report["release_ready"]:
        return 3
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", action="append", help="Run selected case IDs; may be repeated.")
    parser.add_argument("--quiet", action="store_true", help="Show case results without SDK info logs.")
    parser.add_argument("--suite", choices=("multiturn", *GATE_CASES), default="multiturn")
    parser.add_argument("--validate-only", action="store_true", help="List selected cases without executing them.")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    cases = case_registry(args.suite)
    unknown = set(args.case or []) - cases.keys()
    if unknown:
        parser.error("Unknown replay cases: " + ", ".join(sorted(unknown)))
    selected = {key: value for key, value in cases.items() if not args.case or key in args.case}
    if args.validate_only:
        print(json.dumps({"mode": "case_validation_only", "suite": args.suite,
                          "cases": [{"case_id": key, "category": value[0]} for key, value in selected.items()]}))
        return 0
    output_name = f"agent_{args.suite}.json" if args.suite in GATE_CASES else "agent_multiturn_replay.json"
    output = args.output or BACKEND / "temp" / output_name
    try:
        from openjiuwen.core.common.logging.log_config import configure_log_config
    except ImportError:
        report = {**make_report(args.suite, cases, []), "blocked_by": "core_sdk_unavailable"}
        write_report(output, report)
        print(f"Core SDK unavailable. No tests executed. Report: {output}", file=sys.stderr)
        return result_code(report)
    if args.quiet:
        configure_log_config({"backend": "default", "level": "WARNING", "output": ["console"],
                              "interface_output": ["console"], "performance_output": ["console"]})
    rows = []
    with patch.dict(os.environ, {"DASHSCOPE_API_KEY": "", "BAILIAN_API_KEY": "", "API_KEY": "",
                                 "AGENT_CORE_URL": "http://127.0.0.1:1", "API_BASE": "http://127.0.0.1:1"}):
        for case_id, (category, name) in selected.items():
            row = run_case(case_id, category, name, require_evidence=args.suite == "acceptance_gate")
            rows.append(row)
            print(f"{case_id}: {'PASS' if row['passed'] else 'FAIL'}", flush=True)
            for error in row["errors"] + row["skipped"]:
                print(error.rstrip(), file=sys.stderr)
    report = make_report(args.suite, cases, rows)
    write_report(output, report)
    print(f"{report['passed_cases']}/{len(rows)} cases passed; {report['evaluated_turns']} turns. Report: {output}")
    code = result_code(report)
    if args.suite in GATE_CASES:
        label = "Acceptance gate" if args.suite == "acceptance_gate" else "Memory gate"
        print(label + ": " + ("PASS" if code == 0 else "PARTIAL RUN" if code == 3 else "NOT PASSED"))
    return code


if __name__ == "__main__":
    sys.exit(main())

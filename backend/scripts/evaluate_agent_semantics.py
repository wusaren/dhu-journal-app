"""Run the real Jiuwen/Qwen decision loop with simulated paper tool results."""

import argparse
import asyncio
from datetime import datetime
import getpass
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.evaluation import DEMO_CASE_IDS, EVALUATION_CASES, evaluate_case


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validate-only", action="store_true", help="Validate cases without a model call.")
    parser.add_argument("--quiet", action="store_true", help="Show case results without SDK info logs.")
    parser.add_argument("--case", action="append", help="Run selected case IDs; can be repeated.")
    parser.add_argument("--demo", action="store_true", help="Run six format/context demo cases; business tools remain simulated.")
    parser.add_argument("--prompt-key", action="store_true", help="If missing, request a hidden API key for this process only.")
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parents[1] / "temp" / "agent_evaluation.json")
    args = parser.parse_args()
    if args.demo and args.case:
        parser.error('--demo cannot be combined with --case.')
    if args.demo:
        args.case = DEMO_CASE_IDS
    known = {case["id"] for case in EVALUATION_CASES}
    if args.case and set(args.case) - known:
        parser.error("Unknown cases: " + ", ".join(set(args.case) - known))
    cases = [case for case in EVALUATION_CASES if not args.case or case["id"] in args.case]
    if args.validate_only:
        print(json.dumps({"mode": "case_validation_only", "cases": [case["id"] for case in cases],
                          "turns": sum(len(case["turns"]) for case in cases),
                          "real_model_tested": False}, ensure_ascii=False))
        return 0
    if args.prompt_key and not any(os.getenv(name) for name in ["DASHSCOPE_API_KEY", "BAILIAN_API_KEY", "API_KEY"]):
        key = getpass.getpass('DashScope API Key (hidden; not saved): ').strip()
        if key:
            os.environ['DASHSCOPE_API_KEY'] = key
    if not any(os.getenv(name) for name in ["DASHSCOPE_API_KEY", "BAILIAN_API_KEY", "API_KEY"]):
        print("No model API key configured. No model calls were made.", file=sys.stderr)
        return 2
    if args.quiet:
        from openjiuwen.core.common.logging.log_config import configure_log_config
        configure_log_config({"backend": "default", "level": "WARNING", "output": ["console"],
                              "interface_output": ["console"], "performance_output": ["console"]})

    async def evaluate():
        results = []
        for case in cases:
            result = await evaluate_case(case)
            results.append(result)
            label = "BLOCKED" if result.get("blocked_by") else "PASS" if result["passed"] else "FAIL"
            print(case["id"] + ": " + label, flush=True)
            report = {"mode": "real_model_simulated_business_tools", "model": os.getenv("MODEL_NAME", "qwen-plus"),
                      "generated_at": datetime.now().astimezone().isoformat(), "results": results,
                      "passed_cases": sum(row["passed"] for row in results), "evaluated_cases": len(results),
                      "requested_cases": len(cases)}
            if result.get("blocked_by"):
                report.update({"stopped_reason": result["blocked_by"],
                               "skipped_cases": [item["id"] for item in cases[len(results):]]})
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            if result.get("blocked_by"):
                print("Evaluation stopped: " + result["blocked_by"] + ". Remaining cases were not run.", flush=True)
                return 2
        return 0 if all(row["passed"] for row in results) else 1

    return asyncio.run(evaluate())


if __name__ == "__main__":
    sys.exit(main())

"""Use the real Agent to explain recorded original term results without rerunning a detector."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.evaluation import evaluate_case, turn
from agent.observations import summarize_terms


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not any(os.getenv(name) for name in ("DASHSCOPE_API_KEY", "BAILIAN_API_KEY", "API_KEY")):
        parser.error("Model API key is required in the process environment.")
    record = json.loads(args.record.read_text(encoding="utf-8"))
    result = next(row["response"]["tool_result"] for row in record["responses"]
                  if row["response"].get("intent") == "term_check")
    summary = summarize_terms(result["term_check"]["data"])
    from openjiuwen.core.common.logging.log_config import configure_log_config
    configure_log_config({"backend": "default", "level": "WARNING", "output": ["console"],
                          "interface_output": ["console"], "performance_output": ["console"]})
    case = {"id": "recorded_real_terms_severity_followup", "role": "student", "context": {
        "last_result_summary": {"file_id": result["file_id"], "title": result.get("title"), "term": summary}},
        "turns": [turn("请根据刚才的检测结果，分别告诉我高、中、低风险相似术语对各有多少组，不要重新检测。",
                       actions=["get_last_result"], kind="result_followup")]}

    def forbid_execution(*args):
        raise RuntimeError("This read-only audit must never execute a detector or database query.")

    evaluation = asyncio.run(evaluate_case(case, tool_caller=forbid_execution))
    report = {"mode": "real_model_recorded_original_term_results_no_detector_rerun",
              "source_record": str(args.record), "expected_severity_counts": summary["severity_counts"],
              "evaluation": evaluation}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Behavior: " + ("PASS" if evaluation["passed"] else "FAIL"))
    print("Source counts: " + json.dumps(summary["severity_counts"], ensure_ascii=False))
    print(evaluation["turns"][0]["response"]["answer"])
    return 0 if evaluation["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())

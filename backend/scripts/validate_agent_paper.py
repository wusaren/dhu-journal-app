"""Real Core/Qwen + original format detector; no Flask login or database writes."""

import argparse
import asyncio
from contextlib import redirect_stdout
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.evaluation import evaluate_case, turn


def file_hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--docx", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    source = args.docx.resolve()
    output = args.output_dir.resolve()
    if source.suffix.lower() != ".docx" or not source.is_file():
        parser.error("A readable original .docx file is required.")
    if not any(os.getenv(name) for name in ["DASHSCOPE_API_KEY", "BAILIAN_API_KEY", "API_KEY"]):
        print("No model key configured. No model calls were made.", file=sys.stderr)
        return 2
    output.mkdir(parents=True, exist_ok=True)
    before = file_hash(source)
    staged = output / "input" / source.name
    staged.parent.mkdir(parents=True, exist_ok=True)
    if staged.resolve() == source:
        parser.error("Output must not overwrite the original paper.")
    # Uploads contain document bytes, not the original Windows read-only attribute.
    shutil.copyfile(source, staged)
    from openjiuwen.core.common.logging.log_config import configure_log_config
    configure_log_config({"backend": "default", "level": "WARNING", "output": ["console"],
                          "interface_output": ["console"], "performance_output": ["console"]})
    # Old checkers print extracted content. Keep it local, not in console output.
    with (output / "detector.log").open("w", encoding="utf-8") as log, redirect_stdout(log):
        from services.paper_format_service import ChinesePaperFormatService
        detector = ChinesePaperFormatService()
    results = {}

    def original_tool(action, file_id):
        if action != "format_check" or file_id != 101:
            return {"success": False, "message": "This integration test only executes format checking on the supplied paper."}
        if action in results:
            return {"success": False, "message": "The original detector has already run; inspect the existing result."}
        with (output / "detector.log").open("a", encoding="utf-8") as log, redirect_stdout(log):
            result = detector.check_all(str(staged), reports_dir=str(output / "reports"),
                                        annotate_dir=str(output / "annotations"))
        results[action] = result
        return result

    case = {"id": "real_word_format_and_followup", "role": "student", "turns": [
        turn("帮我看看这份稿子", status="awaiting_input", missing=["file"]),
        turn("材料在这里", upload=True, status="awaiting_input", missing=["task_type"]),
        turn("先核对排版是否规范，专业用词先不管", tools=["format_check"]),
        turn("刚才有哪些问题？我应该先改哪些？", actions=["get_last_result"]),
    ]}
    result = asyncio.run(evaluate_case(case, tool_caller=original_tool, uploaded_file={
        "file_id": 101, "title": source.stem, "source": "local_docx_integration"}))
    after = file_hash(source)
    report = {"mode": "real_model_original_format_detector_no_flask_database",
              "generated_at": datetime.now().astimezone().isoformat(), "model": os.getenv("MODEL_NAME", "qwen-plus"),
              "source": str(source), "original_unchanged": before == after,
              "flask_login_tested": False, "database_tested": False, "term_detector_tested": False,
              "result": result, "original_tool_results": results}
    (output / "evaluation.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for row in result["turns"]:
        print("Turn " + str(row["turn"]) + ": " + ("PASS" if row["passed"] else "FAIL") +
              "; business tools=" + str(row["actual_tools"]), flush=True)
    print("Original unchanged: " + str(report["original_unchanged"]))
    print("Report: " + str(output / "evaluation.json"))
    return 0 if result["passed"] and before == after else 1


if __name__ == "__main__":
    sys.exit(main())

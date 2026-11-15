"""Audit a saved decision evaluation report without calling a model."""

import argparse
import json
from pathlib import Path
import sys

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from agent.answer_evidence import audit_decision_report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--output", type=Path, default=BACKEND / "temp" / "agent_answer_audit.json")
    args = parser.parse_args()
    if args.report.resolve() == args.output.resolve():
        parser.error("Audit output must not overwrite the source report.")
    source = json.loads(args.report.read_text(encoding="utf-8-sig"))
    audit = audit_decision_report(source)
    audit["source_report"] = str(args.report)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Flagged {audit['flagged_turns']}/{audit['evaluated_turns']} detector replies; "
          f"{audit['count_evidence_turns']} had count evidence. Report: {args.output}")
    if not audit["evaluated_turns"]:
        return 2
    return 1 if audit["flagged_turns"] else 0


if __name__ == "__main__":
    sys.exit(main())

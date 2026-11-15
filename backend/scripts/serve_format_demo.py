"""Real Agent and real detector on artificial papers, isolated from MySQL."""

import argparse
from datetime import datetime
import json
from pathlib import Path
import shutil

from serve_agent_acceptance import create_app


def seed_batch(app, output, papers):
    from models import BatchJob, PaperCheckResult, User, db
    from services.paper_format_service import ChinesePaperFormatService
    root = output / "batch_check"
    folder = root / "batch_1"
    folder.mkdir(parents=True)
    app.config.update(BATCH_ARTIFACT_ROOT=str(root), AGENT_BATCH_REPORT_FOLDER=str(output / "batch_reports"))
    with app.app_context():
        owner = User.query.filter_by(username="acceptance_secretary").one()
        batch = BatchJob(operator_id=owner.id, directory_path=str(root), output_path=str(folder),
                         total_papers=len(papers), status="running", started_at=datetime.utcnow(), pass_threshold=85)
        db.session.add(batch)
        db.session.commit()
        evidence = []
        for i, source in enumerate(papers, 1):
            per_paper = folder / str(i)
            per_paper.mkdir()
            original = per_paper / source.name
            shutil.copy2(source, original)
            result = ChinesePaperFormatService().check_all(str(original), reports_dir=str(per_paper),
                        annotate_dir=str(per_paper), enable_figure_api=False, enable_classification_api=False)
            if result.get("success") is not True:
                raise RuntimeError("Real example-paper detection failed: " + str(result.get("message")))
            data = result["data"]
            (per_paper / "actual_detection.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            row = PaperCheckResult(batch_job_id=batch.id, student_id=f"DEMO{i:03}", student_name=f"示例作者{i}",
                original_filename=source.name, original_path=str(original),
                report_path=str(per_paper / data["report_filename"]),
                annotated_path=str(per_paper / data["annotated_filename"]),
                details_json={"results": data["results"]}, check_status="completed", review_status="pending",
                pass_rate=data["summary"]["pass_rate"], completed_at=datetime.utcnow())
            db.session.add(row)
            db.session.commit()
            evidence.append({"paper_id": row.id, "filename": source.name, "summary": data["summary"]})
        batch.processed, batch.passed, batch.failed = len(papers), len(papers), 0
        batch.status, batch.completed_at = "completed", datetime.utcnow()
        db.session.commit()
        (output / "batch_evidence.json").write_text(json.dumps({"batch_id": batch.id,
            "method": "Real detector run sequentially in isolated app context; not the production async batch worker.",
            "papers": evidence}, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--papers-dir", type=Path, required=True)
    parser.add_argument("--port", type=int, default=5060)
    args = parser.parse_args()
    output = args.output_dir.resolve()
    papers_dir = args.papers_dir.resolve()
    if not papers_dir.is_relative_to(output):
        raise ValueError("Artificial papers must be inside this acceptance folder.")
    papers = sorted(papers_dir.glob("*.docx"))
    if len(papers) != 2:
        raise ValueError("Expected exactly two artificial papers.")
    app = create_app(output, "http://127.0.0.1:5175")
    seed_batch(app, output, papers)
    app.run(host="127.0.0.1", port=args.port, debug=False, use_reloader=False, threaded=True)

"""Serve original Agent routes against an isolated acceptance database.

This is a local test harness, not a replacement production app or a mock API.
"""

import argparse
import ast
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import secrets
import sys

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))


def create_app(output, frontend_origin, seed_record=None, secretary_name="acceptance_secretary"):
    from flask import Flask, jsonify, request, send_file
    from flask_cors import CORS
    from flask_security import Security, auth_required, current_user, hash_password, logout_user
    from flask_session import Session
    from agent.task_store import AgentTaskStore
    from blueprints.agent import agent_bp
    from blueprints.knowledge import knowledge_bp
    from blueprints.paper_references import paper_references_bp
    from models import FormatCheckFile, Role, User, db, user_datastore
    from services.journal_service import JournalService
    from services.word_file_service import save_word_file

    output = output.resolve()
    if not output.is_relative_to((BACKEND / "temp").resolve()):
        raise ValueError("Acceptance artifacts must stay within backend/temp.")
    database = output / "acceptance.sqlite3"
    if database.exists():
        raise ValueError("Use a new output directory; existing acceptance databases are never overwritten.")
    output.mkdir(parents=True, exist_ok=True)
    os.environ["AGENT_TASK_DB"] = str(output / "tasks.sqlite3")
    os.environ["AGENT_MODE"] = "react"
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=secrets.token_hex(32), SECURITY_PASSWORD_SALT=secrets.token_hex(16),
        SQLALCHEMY_DATABASE_URI="sqlite:///" + database.as_posix(),
        SQLALCHEMY_TRACK_MODIFICATIONS=False, WTF_CSRF_ENABLED=False,
        SECURITY_PASSWORD_HASH="pbkdf2_sha512", SECURITY_REGISTERABLE=False,
        SESSION_TYPE="filesystem", SESSION_FILE_DIR=str(output / "sessions"), SESSION_PERMANENT=False,
    )
    for name, folder in [("TEMP", "uploads"), ("REPORTS", "reports"), ("ANNOTATE", "annotations"), ("TERM", "terms")]:
        target = output / folder
        target.mkdir(exist_ok=True)
        app.config["FORMAT_CHECK_" + name + "_FOLDER"] = str(target)
    db.init_app(app)
    Session(app)
    Security(app, user_datastore)
    CORS(app, origins=[frontend_origin], supports_credentials=True)
    app.register_blueprint(agent_bp)
    from blueprints.english_format import english_format_bp
    app.register_blueprint(english_format_bp)
    from blueprints.numeric_consistency import numeric_consistency_bp
    app.register_blueprint(numeric_consistency_bp)
    app.config.update(AGENT_KNOWLEDGE_DIR=str(output / 'school_sources'),
                      WRITING_ADVICE_HISTORY_DB=str(output / 'writing_advice_history.sqlite3'),
                      KNOWLEDGE_TERM_DIR=str(output / 'term_sources'),
                      KNOWLEDGE_PAPER_DIR=str(output / 'paper_sources'),
                      KNOWLEDGE_CATALOG_DB=str(output / 'knowledge.sqlite3'),
                      KNOWLEDGE_UPLOAD_FOLDER=str(output / 'knowledge_files'))
    app.register_blueprint(knowledge_bp)
    app.config['PAPER_REFERENCE_DB'] = str(output / 'paper_references.sqlite3')
    app.register_blueprint(paper_references_bp)
    from blueprints.supervision import supervision_bp
    app.config['SUPERVISION_DB'] = str(output / 'supervision.sqlite3')
    app.register_blueprint(supervision_bp)

    # Load the original small routes without importing app.py's production DB,
    # Redis configuration, default-user creation or unrelated service startup.
    selected = {"login", "logout", "get_current_user", "get_journals", "get_format_check_files", "save_temp_file",
                "get_comprehensive_report", "open_original_document", "open_report_by_id", "open_annotated_by_id",
                "get_report_text", "get_term_result"}
    source = BACKEND / "app.py"
    nodes = [node for node in ast.parse(source.read_text(encoding="utf-8")).body
             if isinstance(node, ast.FunctionDef) and node.name in selected]
    if {node.name for node in nodes} != selected:
        raise ValueError("Acceptance route selection no longer matches app.py.")
    namespace = dict(app=app, request=request, jsonify=jsonify, send_file=send_file, current_user=current_user,
                     auth_required=auth_required, logout_user=logout_user, user_datastore=user_datastore,
                     FormatCheckFile=FormatCheckFile, db=db, JournalService=JournalService,
                     save_word_file=save_word_file, datetime=datetime, os=os, json=json,
                     logger=logging.getLogger(__name__))
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source), "exec"), namespace)
    with app.app_context():
        db.create_all()
        for name in ("student", "secretary"):
            role = Role(name=name)
            db.session.add(User(username=secretary_name if name == "secretary" else "acceptance_student",
                                password=hash_password("acceptance-only-password"),
                                email=name + "@acceptance.invalid", fs_uniquifier=secrets.token_hex(16),
                                active=True, roles=[role]))
        db.session.commit()
        if seed_record:
            from werkzeug.datastructures import FileStorage
            source = seed_record.resolve()
            if not source.is_relative_to((BACKEND / "temp").resolve()):
                raise ValueError("Seed records must be existing local acceptance artifacts.")
            saved = json.loads(source.read_text(encoding="utf-8"))
            papers = list((source.parent / "uploads").glob("*.docx"))
            if len(papers) != 1:
                raise ValueError("Seed record must have exactly one staged original paper.")
            with papers[0].open("rb") as handle:
                record = save_word_file(FileStorage(stream=handle, filename="acceptance-paper.docx"))
            results = {}
            for row in saved["responses"]:
                for action in ("format_check", "term_check"):
                    result = (row["response"].get("tool_result") or {}).get(action)
                    if result and result.get("success") is True:
                        results[action] = result
            store = AgentTaskStore()
            task_id, _ = store.claim_request(1, "seed-recorded-results", "acceptance-fixture")
            store.bind_file(task_id, 1, {"file_id": record.id, "title": record.title})
            for action, result in results.items():
                # Only store existing detector data; no algorithm is invoked here.
                store.execute_tool_once(task_id, 1, action, record.id, lambda value=result: value)
            store.finish_request(task_id, 1, {"status": "completed", "success": True, "intent": "paper_check",
                "answer": "验收环境已装载此前真实检测结果，未重新检测。", "routed_by": "acceptance_seed",
                "tool_result": {"file_id": record.id, "title": record.title, **results}})

    @app.get("/acceptance/health")
    def health():
        return jsonify({"mode": "isolated_real_agent_acceptance", "database": str(database)})

    @app.get("/acceptance/snapshot")
    @auth_required()
    def snapshot():
        AgentTaskStore()
        # Read-only inspection of test artifacts; never exposed by the production app.
        import sqlite3
        with sqlite3.connect(os.environ["AGENT_TASK_DB"]) as conn:
            conn.row_factory = sqlite3.Row
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            tools = []
            if "agent_tool_runs" in tables:
                tools = [dict(row) for row in conn.execute("SELECT action, file_id, status FROM agent_tool_runs")]
        terms = sys.modules.get("services.term_detector")
        return jsonify({"files": FormatCheckFile.query.count(), "tool_runs": tools,
                        "reports": len(list((output / "reports").glob("*"))),
                        "annotations": len(list((output / "annotations").glob("*"))),
                        "term_capabilities": {name: bool(getattr(terms, "_" + name + "_available", False))
                                              for name in ("transformers", "spacy", "sklearn")}})

    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--port", type=int, default=5060)
    parser.add_argument("--frontend-origin", default="http://127.0.0.1:5175")
    parser.add_argument("--secretary-name", default="acceptance_secretary", help="Display name in the isolated database.")
    parser.add_argument("--seed-record", type=Path, help="Seed prior original detector output; does not execute a detector.")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)
    app = create_app(args.output_dir, args.frontend_origin, args.seed_record, args.secretary_name)
    app.run(host="127.0.0.1", port=args.port, debug=False, use_reloader=False, threaded=True)


if __name__ == "__main__":
    main()

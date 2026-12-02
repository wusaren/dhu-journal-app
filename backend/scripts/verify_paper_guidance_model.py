"""Five artificial writing cases. Paid calls require --allow-paid-model; default prepares locally."""

import argparse
from contextvars import ContextVar
from hashlib import sha256
from http.server import ThreadingHTTPServer
from io import BytesIO
import json
import logging
import os
from pathlib import Path
import secrets
import sys
import threading
import time
from unittest.mock import patch
from uuid import uuid4

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND)); sys.path.insert(0, str(ROOT / 'scripts'))


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def prepare(output):
    from docx import Document
    from werkzeug.datastructures import FileStorage
    from serve_agent_acceptance import create_app
    from blueprints.writing_requirements import writing_requirements_bp
    from services.knowledge_catalog import KnowledgeCatalog
    from services.paper_reference_index import PaperReferenceIndex
    from services.writing_advice import prepare_payload
    from models import User, db
    from agent.writing_advice_evaluation import guidance_cases, artificial_reference_sections

    app = create_app(output, 'http://127.0.0.1:1')
    app.register_blueprint(writing_requirements_bp)
    app.config['WRITING_DRAFT_DB'] = str(output / 'private_drafts.sqlite3')
    samples = output / 'samples'; samples.mkdir()
    with app.app_context():
        assert db.engine.url.drivername == 'sqlite' and Path(db.engine.url.database).resolve().is_relative_to(output)
        uploader = User.query.filter_by(username='acceptance_secretary').one().id
        reader = User.query.filter_by(username='acceptance_student').one().id
        catalog, index = KnowledgeCatalog(), PaperReferenceIndex()
        for outcome in ('application', 'algorithm', 'hybrid'):
            document = Document(); document.add_heading('人工论文：校园图书预约研究', 0)
            sections = artificial_reference_sections(outcome)
            for title, text in sections:
                document.add_heading(title, 1); document.add_paragraph(text)
            stream = BytesIO(); document.save(stream); content = stream.getvalue()
            (samples / (outcome + '.docx')).write_bytes(content)
            resource = catalog.upload(uploader, dict(category='templates', kind='excellent_paper',
                title='人工预约研究-' + outcome, source='人工编写的验收资料，非真实优秀论文', version='人工生成质量验收版', shared='true'),
                FileStorage(BytesIO(content), filename=outcome + '.docx'))
            detail = index.parse(uploader, resource['id'], resource['sha256'])
            evidence = next(row for row in detail['chunks'] if row['section'].startswith('摘要'))
            profile = {**detail['profile'], 'discipline': '计算机技术', 'research_question': '校园图书预约研究',
                'methods': sections[0][1], 'outcome_type': outcome, 'evidence_ids': [evidence['citation_id']]}
            index.update(uploader, resource['id'], dict(sha256=detail['sha256'], revision=detail['revision'], profile=profile))
        cases = guidance_cases()
        for case in cases:
            case['payload'] = prepare_payload(reader, case['fields'])
            if bool(case['payload']['sources']) != case['requires_reference']:
                raise RuntimeError('Artificial retrieval fixture does not match expected source scope: ' + case['id'])
            assert all(source['content_kind'] == 'paper_reference' and source['title'].startswith('人工')
                and source['source'].startswith('人工') for source in case['payload']['sources'])
    return app, cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--allow-paid-model', action='store_true')
    mode.add_argument('--review-existing', help='Offline analysis of an existing acceptance folder under backend/temp')
    parser.add_argument('--cases', nargs='+', choices=['application', 'algorithm', 'hybrid', 'unspecified', 'no_reference'])
    args = parser.parse_args()
    from agent.writing_advice_evaluation import comparison, contract_diagnostics, evidence_sheet, render_review
    from agent.writing_advice_core import ADVICE_PROMPT
    if args.review_existing:
        folder = Path(args.review_existing).resolve()
        if not folder.is_relative_to((BACKEND / 'temp').resolve()):
            parser.error('Existing acceptance must be under backend/temp')
        path = folder / 'acceptance.json'
        if path.stat().st_size > 2 * 1024 * 1024:
            parser.error('Acceptance record is too large')
        record = json.loads(path.read_text(encoding='utf-8'))
        for case in record['cases']:
            case['contract_diagnostics'] = contract_diagnostics(case)
            if case.get('result'):
                case['review'] = evidence_sheet(case, case['payload'], case['result']['advice'])
        record['metadata']['offline_analysis_only'] = True
        record['metadata']['comparison'] = comparison(record['cases'])
        (folder / 'offline_review.json').write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
        (folder / 'offline_review.md').write_text(render_review(record['cases'], record['metadata']), encoding='utf-8')
        print(json.dumps({'offline_analysis': True, 'new_model_invocations': 0,
            'diagnostics': {case['id']: case['contract_diagnostics'] for case in record['cases']}, 'output': str(folder)}), flush=True)
        return
    output = BACKEND / 'temp' / ('paper_guidance_quality_20261116_' + uuid4().hex[:8]); output.mkdir(parents=True)
    logging.disable(logging.CRITICAL)
    app, cases = prepare(output)
    if args.cases:
        cases = [case for case in cases if case['id'] in args.cases]
    metadata = dict(mode='live_jiuwen_model' if args.allow_paid_model else 'prepared_without_model',
        artificial_data_only=True, production_mysql_used=False, real_school_files_used=False, real_papers_used=False,
        paid_call_limit=len(cases), model_invocations=0, prompt_sha256=sha256(ADVICE_PROMPT.encode()).hexdigest(),
        semantic_review_status='requires_review', embedding_calls=0)

    def save():
        for case in cases:
            case['contract_diagnostics'] = contract_diagnostics(case)
        metadata['comparison'] = comparison(cases)
        (output / 'acceptance.json').write_text(json.dumps({'metadata': metadata, 'cases': cases}, ensure_ascii=False, indent=2), encoding='utf-8')
        (output / 'review.md').write_text(render_review(cases, metadata), encoding='utf-8')
    save()
    if not args.allow_paid_model:
        print(json.dumps({'prepared': True, 'model_invocations': 0, 'cases': len(cases), 'output': str(output)}), flush=True)
        return

    from local_model_credentials import read_dashscope_key
    key = read_dashscope_key(ROOT)
    if not key:
        raise RuntimeError('No saved project key. No cloud request was made; preparation retained at ' + str(output))
    os.environ.update(DASHSCOPE_API_KEY=key, MODEL_PROVIDER='OpenAI', MODEL_NAME='qwen-plus',
        API_BASE='https://dashscope.aliyuncs.com/compatible-mode/v1', AGENT_INTERNAL_TOKEN=secrets.token_hex(24))
    from agent_core_service import AgentCoreHandler
    from openjiuwen.core.foundation.llm import Model
    import agent.writing_advice_core as core
    original_run, original_invoke = core.run_writing_advice, Model.invoke
    active_case = ContextVar('artificial_guidance_case', default=None)
    allowed = {digest(case['payload']): case for case in cases}
    submitted, lock = set(), threading.Lock()

    async def tracked_run(payload):
        identifier = digest(payload)
        with lock:
            if identifier not in allowed or identifier in submitted or len(submitted) >= metadata['paid_call_limit']:
                raise RuntimeError('Acceptance only permits one invocation per pre-approved artificial case')
            case = allowed[identifier]; submitted.add(identifier)
        token = active_case.set(case)
        try:
            return await original_run(payload)
        finally:
            active_case.reset(token)

    async def tracked_invoke(model, *positional, **kwargs):
        case = active_case.get()
        if case is None:
            raise RuntimeError('No artificial case active')
        metadata['model_invocations'] += 1
        started = time.monotonic()
        try:
            reply = await original_invoke(model, *positional, **kwargs)
            case['raw_model_reply'] = reply.content
            return reply
        except Exception as exc:
            case['model_error_type'] = type(exc).__name__
            raise
        finally:
            case['elapsed_seconds'] = round(time.monotonic() - started, 2)

    server = ThreadingHTTPServer(('127.0.0.1', 0), AgentCoreHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    os.environ['AGENT_CORE_URL'] = 'http://127.0.0.1:' + str(server.server_port)
    try:
        client = app.test_client()
        assert client.post('/api/login', json={'username': 'acceptance_student', 'password': 'acceptance-only-password'}).status_code == 200
        with patch.object(core, 'run_writing_advice', tracked_run), patch.object(Model, 'invoke', tracked_invoke):
            for case in cases:
                root = '/api/writing-requirements/advice'
                preview_reply = client.post(root + '/preview', json={'fields': case['fields']})
                if preview_reply.status_code != 200:
                    raise RuntimeError('Artificial preview failed')
                preview = preview_reply.json['data']
                assert {'fields': preview['fields'], 'sources': preview['sources']} == case['payload']
                before = metadata['model_invocations']
                body = dict(fields=case['fields'], preview_token=preview['preview_token'], consent=True)
                response = client.post(root + '/generate', json=body)
                case['http_status'] = response.status_code
                if response.status_code != 200:
                    case['error'] = response.json.get('message', 'Model result unavailable')
                    save()
                    print(json.dumps({'case': case['id'], 'http_status': response.status_code, 'completed': False}), flush=True)
                    if response.status_code == 503:
                        metadata['blocked_by'] = 'model_service_unavailable'
                        break
                    continue
                result = response.json['data']
                assert result['sources'] == preview['sources'] and result['executed_by'] == 'jiuwen_writing_advice'
                assert metadata['model_invocations'] == before + 1
                case['result'] = {key: value for key, value in result.items() if key != 'save_token'}
                case['review'] = evidence_sheet(case, case['payload'], result['advice'])
                replay = client.post(root + '/generate', json=body)
                assert replay.status_code == 200 and replay.json['data'] == result
                assert metadata['model_invocations'] == before + 1
                saved = client.post(root + '/history', json={'save_token': result['save_token']})
                assert saved.status_code == 200 and saved.json['data']['fields'] == case['fields']
                restored = client.get(root + '/history/' + saved.json['data']['id'])
                assert restored.status_code == 200 and restored.json['data']['result']['advice'] == result['advice']
                case['history_snapshot_verified'] = True; case['replay_did_not_reinvoke_model'] = True
                save()
                print(json.dumps({'case': case['id'], 'completed': True, 'automated_checks_passed': case['review']['automated_checks_passed'],
                    'citations_require_semantic_review': True}), flush=True)
        metadata['automated_checks_passed'] = all(case.get('review', {}).get('automated_checks_passed', False) for case in cases)
        assert not (output / 'private_drafts.sqlite3').exists()
        save()
        print(json.dumps({'automated_checks_passed': metadata['automated_checks_passed'], 'model_invocations': metadata['model_invocations'],
            'semantic_review_status': metadata['semantic_review_status'], 'output': str(output)}), flush=True)
        if not metadata['automated_checks_passed']:
            raise SystemExit(1)
    finally:
        save()
        server.shutdown(); server.server_close(); thread.join(timeout=5)


if __name__ == '__main__':
    main()

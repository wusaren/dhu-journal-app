"""Isolated reference-paper acceptance. --live-embedding sends ONLY generated artificial texts."""

import argparse
import asyncio
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
from uuid import uuid4

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
FRONT = ROOT / 'front/dhu-Journal-app'
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(ROOT / 'scripts'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live-embedding', action='store_true')
    args = parser.parse_args()
    output = BACKEND / 'temp' / ('paper_research_20261116_' + uuid4().hex[:8]); output.mkdir(parents=True)
    from serve_agent_acceptance import create_app
    from blueprints.writing_requirements import writing_requirements_bp
    from services.knowledge_catalog import KnowledgeCatalog
    from services.paper_reference_index import PaperReferenceIndex
    from services.writing_requirements import empty_fields
    from services.writing_resource_matches import match_writing_resources
    from models import User
    from tests.test_paper_references import artificial_paper, stub_embedding
    from werkzeug.datastructures import FileStorage
    app = create_app(output, 'http://127.0.0.1:5182')
    app.register_blueprint(writing_requirements_bp)
    app.config.update(WRITING_DRAFT_DB=str(output / 'drafts.sqlite3'), WRITING_ATTACHMENT_FOLDER=str(output / 'draft_files'))
    fixtures, all_segments, groups = [], [], []
    samples = output / 'samples'; samples.mkdir()
    with app.app_context():
        owner = User.query.filter_by(username='acceptance_secretary').one().id
        reader = User.query.filter_by(username='acceptance_student').one().id
        store = PaperReferenceIndex()
        for outcome in ('application', 'algorithm', 'hybrid'):
            content = artificial_paper(outcome)
            (samples / (outcome + '.docx')).write_bytes(content)
            resource = KnowledgeCatalog().upload(owner, dict(category='templates', kind='excellent_paper', title='人工验证论文-' + outcome,
                source='人工编写的验收论文，非正式优秀论文', version='人工验收版', shared='true'),
                FileStorage(BytesIO(content), filename=outcome + '.docx'))
            detail = store.parse(owner, resource['id'], resource['sha256'])
            profile = {**detail['profile'], 'discipline': '计算机技术', 'research_question': '图书预约研究',
                'outcome_type': outcome, 'methods': '人工原文中的设计、实验与验证', 'evidence_ids': [next(c['citation_id'] for c in detail['chunks'] if c['section'].startswith('摘要'))]}
            detail = store.update(owner, resource['id'], dict(sha256=detail['sha256'], revision=detail['revision'], profile=profile))
            _, segments, _ = store.embedding_inputs(owner, resource['id'])
            groups.append((resource, detail, segments)); all_segments.extend(s['text'] for s in segments)
            fixtures.append(resource)
        (output / 'fixtures.json').write_text(json.dumps(fixtures, ensure_ascii=False, indent=2), encoding='utf-8')
        if not args.live_embedding:
            from services.writing_advice import prepare_payload
            from services.writing_advice_history import WritingAdviceHistory, issue_save_receipt
            from tests.test_writing_advice import legacy_fake_model
            fields = {**empty_fields(), 'title': '图书预约研究（人工旧版历史）'}
            payload = prepare_payload(reader, fields)
            legacy = legacy_fake_model(payload)
            legacy['advice']['suggestions'][0]['text'] = '旧版人工样例：此建议沿用按段引用。'
            result = {key: value for key, value in legacy.items() if key != 'success'}
            result.update(sources=payload['sources'], generated_at='2026-11-16T00:00:00+00:00', model_used=True,
                detector_linked=False, requirements_saved=False, attachment_included=False)
            scope = User.query.filter_by(id=reader).one().fs_uniquifier
            token = issue_save_receipt(scope, uuid4().hex, fields, result)
            saved, _ = WritingAdviceHistory().save(scope, token)
            (output / 'legacy_fixture.json').write_text(json.dumps(saved, ensure_ascii=False, indent=2), encoding='utf-8')
        if args.live_embedding:
            from local_model_credentials import read_dashscope_key
            from agent.embedding_core import run_embeddings
            key = read_dashscope_key(ROOT)
            if not key:
                raise RuntimeError('No saved launcher key. No cloud request was sent.')
            os.environ['EMBEDDING_API_KEY'] = key
            os.environ['EMBEDDING_API_BASE'] = 'https://dashscope.aliyuncs.com/compatible-mode/v1'
            os.environ['EMBEDDING_MODEL'] = 'text-embedding-v4'
            async def acceptance():
                corpus = await run_embeddings({'texts': all_segments})
                queries = ['希望研究图书预约系统，重点是系统实现和用户场景测试。',
                           '希望研究图书预约排序算法，重点是基线比较和消融实验。',
                           '希望结合图书预约算法与预约平台，兼顾算法实验及系统验证。']
                vectors = await run_embeddings({'texts': queries})
                return corpus, vectors
            corpus, queries = asyncio.run(acceptance())
            cursor, evidence = 0, []
            for resource, detail, segments in groups:
                store.save_vectors(owner, resource['id'], detail['revision'], corpus['model'], corpus['vectors'][cursor:cursor + len(segments)], segments)
                cursor += len(segments)
            for index, outcome in enumerate(('application', 'algorithm', 'hybrid')):
                fields = {**empty_fields(), 'title': '图书预约研究', 'outcome_type': outcome}
                matches = match_writing_resources(reader, fields, {'papers': 1, 'standards': 1}, 4,
                    query_vector={'model': queries['model'], 'vector': queries['vectors'][index]})
                assert matches['embedding_used'] and matches['groups']['papers']['items']
                evidence.append({'outcome': outcome, 'matches': matches['groups']['papers']['items']})
            (output / 'live_embedding_verification.json').write_text(json.dumps(dict(passed=True, artificial_sources_only=True,
                production_mysql_used=False, jiuwen_sdk=True, model=corpus['model'], dimension=corpus['dimension'],
                corpus_segments=len(all_segments), query_segments=3, results=evidence), ensure_ascii=False, indent=2), encoding='utf-8')
            print(json.dumps({'passed': True, 'mode': 'live_artificial_embeddings', 'output': str(output)}), flush=True)
            return

    import services.paper_embedding_service as embeddings
    import services.writing_advice as guidance
    from tests.test_writing_advice import fake_model
    from agent.writing_research import OUTCOME_LABELS
    embeddings.call_embedding_core = stub_embedding
    def artificial_guidance(payload):
        result = fake_model(payload)
        result['advice']['summary'] = '人工模型替身验收：' + OUTCOME_LABELS[payload['fields'].get('outcome_type', 'unspecified')]
        result['advice']['suggestions'][0]['text'] = '可参考所列人工论文的研究问题与章节组织，不能视作学校强制规范。'
        return result
    guidance.call_writing_core = artificial_guidance
    from werkzeug.serving import make_server
    server = make_server('127.0.0.1', 5064, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    env = os.environ.copy()
    for name in ('DASHSCOPE_API_KEY', 'EMBEDDING_API_KEY', 'BAILIAN_API_KEY', 'API_KEY', 'OPENAI_API_KEY'):
        env.pop(name, None)
    env.update(WORKSPACE_LIVE_FRONT_PORT='5182', WORKSPACE_LIVE_BACK_PORT='5064', WORKSPACE_LIVE_OUTPUT=str(output),
        WORKSPACE_LIVE_BASE='http://127.0.0.1:5182', NO_PROXY='127.0.0.1,localhost')
    node = shutil.which('node')
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0
    frontend = None
    try:
        with (output / 'frontend.log').open('w', encoding='utf-8') as log:
            frontend = subprocess.Popen([node, str(FRONT / 'scripts/serve_workspace_live.cjs')], cwd=FRONT, env=env,
                stdout=log, stderr=subprocess.STDOUT, creationflags=flags)
            from urllib.request import urlopen
            for _ in range(90):
                if frontend.poll() is not None: raise RuntimeError('Acceptance frontend exited')
                try:
                    with urlopen(env['WORKSPACE_LIVE_BASE'], timeout=1): break
                except OSError: time.sleep(.5)
            else: raise RuntimeError('Acceptance frontend was not ready')
            result = subprocess.run([node, str(FRONT / 'scripts/test_paper_research_live.cjs')], cwd=FRONT, env=env,
                timeout=300, capture_output=True, text=True, encoding='utf-8', creationflags=flags)
            (output / 'browser.log').write_text(result.stdout + '\n' + result.stderr, encoding='utf-8')
            if result.returncode: raise RuntimeError('Browser verification failed: ' + result.stderr[-3000:])
        print(json.dumps({'passed': True, 'mode': 'isolated_ui_with_explicit_model_stubs', 'output': str(output)}), flush=True)
    finally:
        if frontend and frontend.poll() is None:
            frontend.terminate()
            try: frontend.wait(timeout=15)
            except subprocess.TimeoutExpired: frontend.kill(); frontend.wait(timeout=10)
        server.shutdown(); server.server_close(); thread.join(timeout=10)


if __name__ == '__main__':
    main()

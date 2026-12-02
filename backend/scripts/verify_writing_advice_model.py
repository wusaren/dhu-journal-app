"""Opt-in paid verification: artificial writing data through Flask -> Core -> Jiuwen Model.

Reads the existing project credential without printing or saving it. Never imports
the production app, real school files, papers, or user conversations.
"""

import argparse
from hashlib import sha256
from http.server import ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import secrets
import sys
import threading
from urllib import error as urlerror, request as urlrequest
from uuid import uuid4

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND)); sys.path.insert(0, str(ROOT / 'scripts'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--allow-paid-model', action='store_true')
    parser.add_argument('--allow-repair', action='store_true', help='Allow one additional paid call only for invalid evidence links.')
    args = parser.parse_args()
    if not args.allow_paid_model:
        parser.error('Explicit --allow-paid-model required.')
    from local_model_credentials import read_dashscope_key
    key = os.getenv('DASHSCOPE_API_KEY') or os.getenv('BAILIAN_API_KEY') or os.getenv('API_KEY') or read_dashscope_key(ROOT)
    if not key:
        raise RuntimeError('No configured project model key; no model call was made.')
    os.environ.update(DASHSCOPE_API_KEY=key, MODEL_PROVIDER='OpenAI', MODEL_NAME='qwen-plus',
        API_BASE='https://dashscope.aliyuncs.com/compatible-mode/v1', AGENT_INTERNAL_TOKEN=secrets.token_hex(24))
    logging.disable(logging.CRITICAL)
    from serve_agent_acceptance import create_app
    from openjiuwen.core.foundation.llm import Model
    from agent.knowledge_search import install_documents
    from blueprints.writing_requirements import writing_requirements_bp
    from agent_core_service import AgentCoreHandler
    import agent.writing_advice_core as core
    output = BACKEND / 'temp' / ('writing_advice_model_' + uuid4().hex[:8])
    output.mkdir(parents=True)
    app = create_app(output, 'http://127.0.0.1:1')
    app.register_blueprint(writing_requirements_bp)
    app.config.update(WRITING_DRAFT_DB=str(output / 'private_drafts.sqlite3'))
    text = '人工示例规范：正文包括研究问题说明、研究方法与验证、总结。中文摘要应简洁陈述目的、方法、结果与结论。此资料仅用于测试。'
    raw = text.encode('utf-8')
    install_documents(output / 'school_sources', [{'metadata': dict(id='artificial-writing-source',
        title='人工写作规范', source='人工验收资料', category='standards', kind='writing_standard', kind_name='论文写作规范',
        version='人工版本', scope='人工写作验收', description='人工论文结构与摘要规范', filename='artificial.txt',
        size=len(raw), sha256=sha256(raw).hexdigest(), created_at='2026-11-15T00:00:00Z'),
        'asset': raw, 'blocks': [dict(section='论文结构与摘要', text=text, content_kind='requirement')]}])
    calls, model_calls = [], []
    original_invoke = Model.invoke
    call_limit = 2 if args.allow_repair else 1

    async def counted_invoke(self, *args, **kwargs):
        if len(model_calls) >= call_limit:
            raise RuntimeError('Paid model call limit reached')
        model_calls.append(True)
        return await original_invoke(self, *args, **kwargs)

    original = core.run_writing_advice
    async def tracked(payload):
        if calls:
            raise RuntimeError('This acceptance permits only one paid model invocation')
        calls.append({'field_keys': sorted(payload['fields']), 'source_count': len(payload['sources'])})
        return await original(payload)
    core.run_writing_advice = tracked
    server = ThreadingHTTPServer(('127.0.0.1', 0), AgentCoreHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    os.environ['AGENT_CORE_URL'] = 'http://127.0.0.1:' + str(server.server_port)
    Model.invoke = counted_invoke
    try:
        request = urlrequest.Request(os.environ['AGENT_CORE_URL'] + '/writing-advice', data=b'{}', method='POST', headers={'Content-Type': 'application/json'})
        try:
            urlrequest.urlopen(request, timeout=3)
            raise AssertionError('Internal token must be required')
        except urlerror.HTTPError as exc:
            assert exc.code == 403
        client = app.test_client()
        login = client.post('/api/login', json={'username': 'acceptance_student', 'password': 'acceptance-only-password'})
        assert login.status_code == 200
        fields = dict(title='校园资源预约系统的设计与验证', discipline='计算机技术', direction='校园预约系统',
                      requirements='请参考人工规范给出论文结构和摘要写作准备建议，不编造实验结果。')
        preview_response = client.post('/api/writing-requirements/advice/preview', json={'fields': fields})
        assert preview_response.status_code == 200
        preview = preview_response.json['data']
        assert calls == [] and preview['sources'] and preview['model_used'] is False
        body = dict(fields=fields, preview_token=preview['preview_token'], consent=True)
        response = client.post('/api/writing-requirements/advice/generate', json=body)
        (output / 'response.json').write_text(json.dumps(response.json, ensure_ascii=False, indent=2), encoding='utf-8')
        if response.status_code != 200:
            raise RuntimeError('Model guidance did not complete: HTTP ' + str(response.status_code) + '; see sanitized response.json')
        result = response.json['data']
        assert result['executed_by'] == 'jiuwen_writing_advice' and len(calls) == 1
        assert result['sources'] == preview['sources']
        assert client.post('/api/writing-requirements/advice/generate', json=body).json['data'] == result
        invoke_count = len(model_calls)
        assert len(calls) == 1 and len(model_calls) == invoke_count and not (output / 'private_drafts.sqlite3').exists()
        cited = [row['citation_id'] for row in result['advice']['evidence']]
        assert cited, 'A source-based example should include at least one validated citation'
        report = dict(passed=True, model_invocations=invoke_count, artificial_data_only=True, real_core_http=True,
            real_jiuwen_model=True, internal_auth_verified=True, replay_did_not_reinvoke_model=True,
            source_citations=cited, production_mysql_used=False, real_school_files_used=False,
            real_papers_used=False, requirements_saved=False, output=str(output))
        (output / 'acceptance.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(report, ensure_ascii=False))
    finally:
        Model.invoke = original_invoke
        server.shutdown(); server.server_close(); thread.join(timeout=3)


if __name__ == '__main__':
    main()

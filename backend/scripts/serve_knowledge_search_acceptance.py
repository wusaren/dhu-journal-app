"""Isolated browser acceptance with real sources/SDK and an explicitly scripted LLM."""

import argparse
import asyncio
import json
import os
from pathlib import Path
from shutil import copy2

from serve_agent_acceptance import create_app
from serve_knowledge_capture import local_connections_only


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output-dir', required=True, type=Path)
    parser.add_argument('--term-root', type=Path, help='Read-only corpus-resource index for UI acceptance.')
    parser.add_argument('--paper-root', type=Path, help='Read-only thesis originals for UI acceptance.')
    args = parser.parse_args()
    from agent.knowledge_search import PaperKnowledge
    original_store = PaperKnowledge()
    root = args.output_dir.resolve()
    snapshot = root / 'school_sources'
    snapshot.mkdir(parents=True, exist_ok=False)
    copy2(original_store.database, snapshot / 'index.sqlite3')
    (snapshot / 'sources').mkdir()
    for document in original_store.documents():
        _, asset = original_store.asset(document['id'])
        copy2(asset, snapshot / 'sources' / asset.name)
    os.environ.update(AGENT_KNOWLEDGE_DIR=str(snapshot), DASHSCOPE_API_KEY='offline-local-only',
        AGENT_INTERNAL_TOKEN='knowledge-search-local-only', FLASK_AGENT_BASE_URL='http://127.0.0.1:5060')
    app = create_app(root, 'http://127.0.0.1:5175')
    app.config['AGENT_KNOWLEDGE_DIR'] = str(snapshot)
    if args.term_root:
        app.config['KNOWLEDGE_TERM_DIR'] = str(args.term_root.resolve())
    if args.paper_root:
        app.config['KNOWLEDGE_PAPER_DIR'] = str(args.paper_root.resolve())
    import agent.dynamic_core as core
    import agent.dynamic_service as service
    from openjiuwen.core.foundation.llm import AssistantMessage, ToolCall
    original_build = core.build_react_agent

    class Model:
        def __init__(self, run):
            self.run, self.round = run, 0
        async def invoke(self, **kwargs):
            self.round += 1
            if self.round == 1:
                return AssistantMessage(content=json.dumps({'kind': 'conversation', 'goal': '本地知识检索验收',
                    'scope_source': 'unspecified', 'scope_quote': '', 'requested_checks': []}, ensure_ascii=False))
            if not self.run.read_observations:
                return AssistantMessage(content='', tool_calls=[ToolCall(id='local-kb', type='function',
                    name='search_paper_knowledge', arguments=json.dumps({'query': self.run.payload['message'], 'limit': 4}, ensure_ascii=False))])
            hits = self.run.read_observations[-1]['result']['data']['matches']
            text = '本地离线验收：以下是实际检索原文，不代表真实千问回答质量。\n\n'
            text += '\n\n'.join(hit['title'] + ' · ' + hit['section'] + '\n' + hit['excerpt'][:400]
                                + ' [' + hit['citation_id'] + ']' for hit in hits[:2]) if hits else '未检索到相关条款。'
            text += '\n\n两份资料的适用版本与优先关系待确认；检测规则未改变。'
            return AssistantMessage(content=json.dumps({'action': 'reply', 'answer': text, 'reply_kind': 'tool_result',
                'evidence_tools': ['search_paper_knowledge'], 'missing_slots': [], 'requested_checks': []}, ensure_ascii=False))

    def build(run, key):
        agent, ids = original_build(run, key)
        run.llm = Model(run); agent.set_llm(run.llm)
        return agent, ids
    core.build_react_agent = build
    service.call_dynamic_core = lambda payload: asyncio.run(core.run_dynamic_agent(payload))
    local_connections_only()
    print('OFFLINE: real source snapshot/FTS5/Core SDK; scripted LLM; loopback only; isolated database.', flush=True)
    app.run(host='127.0.0.1', port=5060, threaded=True, use_reloader=False)


if __name__ == '__main__':
    main()

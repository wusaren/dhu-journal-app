"""Offline UI acceptance: artificial papers, real Core/checker, scripted LLM."""

import argparse
import json
import os
from io import BytesIO
from pathlib import Path

from docx import Document
from docx.shared import Pt
from werkzeug.datastructures import FileStorage

from serve_agent_acceptance import create_app
from serve_upgrade_acceptance import install_scripted_adapters
from serve_knowledge_capture import local_connections_only


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output-dir', required=True, type=Path)
    root = parser.parse_args().output_dir.resolve()
    os.environ.update(DASHSCOPE_API_KEY='offline-scripted-model-only',
        FLASK_AGENT_BASE_URL='http://127.0.0.1:5060', AGENT_INTERNAL_TOKEN='english-acceptance-only')
    app = create_app(root, 'http://127.0.0.1:5175')
    from services.word_file_service import save_word_file
    with app.app_context():
        document = Document()
        document.add_paragraph('Artificial master thesis fixture')
        stream = BytesIO(); document.save(stream); stream.seek(0)
        save_word_file(FileStorage(stream, filename='artificial-master.docx'))
    document = Document()
    for text in ('Reliable Agents for Journal Paper Review', 'ZHANG San',
        'College of Computer Science, Artificial University, Shanghai 200000, China',
        'Abstract: This artificial example describes a local method for reliable document review. '
        'It evaluates a synthetic document and reports reproducible results for software testing.',
        'Keywords: agent; document review; software testing', 'CLC number: TP391',
        '0 Introduction', 'This artificial introduction is used only for local software testing.',
        '1 Materials and Methods', 'This paragraph describes an artificial local test method.',
        'Table 1 Artificial evaluation results'):
        paragraph = document.add_paragraph(text)
        for run in paragraph.runs:
            run.font.name = 'Times New Roman'; run.font.size = Pt(11)
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = 'Method'; table.cell(0, 1).text = 'Score'
    table.cell(1, 0).text = 'Artificial'; table.cell(1, 1).text = '1'
    document.save(root / 'artificial-english-journal.docx')

    install_scripted_adapters()
    import agent.dynamic_core as core
    from openjiuwen.core.foundation.llm import AssistantMessage
    build = core.build_react_agent

    def build_english_fixture(run, key):
        agent, ids = build(run, key)
        invoke = run.llm.invoke

        async def scripted(**kwargs):
            reply = await invoke(**kwargs)
            if run.llm.round == 1:
                value = run.llm.value
                message = run.payload.get('message', '')
                pending = (run.payload.get('context') or {}).get('pending_task') or {}
                if '英文期刊' in message:
                    value.update(format_profile='english_journal', format_profile_source='current_message',
                                 format_profile_quote='英文期刊')
                elif pending.get('format_profile') == 'english_journal':
                    value.update(kind='check', requested_checks=pending.get('requested_checks', ['format_check']),
                        scope_source='pending_task', scope_quote='', format_profile='english_journal',
                        format_profile_source='pending_task', format_profile_quote='')
                reply = AssistantMessage(content=json.dumps(value, ensure_ascii=False))
            return reply
        run.llm.invoke = scripted
        return agent, ids

    core.build_react_agent = build_english_fixture
    local_connections_only()
    print('OFFLINE: isolated DB; artificial DOCX; real UI/Core/checker; scripted model; loopback only.', flush=True)
    app.run(host='127.0.0.1', port=5060, threaded=True, use_reloader=False)


if __name__ == '__main__':
    main()

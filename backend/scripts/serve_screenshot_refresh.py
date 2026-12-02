"""Re-capture current UI locally; scripted LLM/MinerU, real routes/Core/detector.

Never imports the production Flask app or contacts an external service.
"""

import argparse
import asyncio
import json
import os
from pathlib import Path
import re
from shutil import copy2

from serve_agent_acceptance import create_app
from serve_format_demo import seed_batch
from serve_knowledge_capture import local_connections_only
from serve_upgrade_acceptance import install_scripted_adapters


def install_screenshot_model():
    import agent.dynamic_core as core
    import agent.dynamic_service as service
    from openjiuwen.core.foundation.llm import AssistantMessage, ToolCall

    # Install only the existing explicitly artificial MinerU/parser fixture.
    original_build = core.build_react_agent
    install_scripted_adapters()

    class ScreenshotModel:
        def __init__(self, run):
            self.run, self.round = run, 0

        def call(self, name, **arguments):
            return AssistantMessage(content='', tool_calls=[ToolCall(
                id='screenshot-' + str(self.round), type='function', name=name,
                arguments=json.dumps(arguments, ensure_ascii=False))])

        def reply(self, answer, evidence=None, action='reply', missing=None, checks=None):
            return AssistantMessage(content=json.dumps({
                'action': action, 'answer': answer,
                'reply_kind': 'tool_result' if evidence else 'conversation',
                'evidence_tools': evidence or [], 'missing_slots': missing or [],
                'requested_checks': checks or [],
            }, ensure_ascii=False))

        async def invoke(self, **kwargs):
            self.round += 1
            run, message = self.run, self.run.payload.get('message', '')
            work = run.payload.get('available_work')
            if self.round == 1:
                value = {'kind': 'conversation', 'goal': message or '本地截图验收',
                         'scope_source': 'unspecified', 'scope_quote': '', 'requested_checks': []}
                if '批次' in message or '批量分析' in message:
                    match = re.search(r'#(\d+)', message)
                    reference = run.payload.get('batch_reference') or {}
                    value.update(kind='batch', batch_id=int(match[1]) if match else reference.get('batch_id'),
                                 batch_quote=match[0] if match else '')
                elif '已保存' in message or '不要重新检测' in message:
                    value['kind'] = 'result_followup'
                elif work:
                    operation = 'get_work_status' if '进度' in message else (
                        'start_pdf_extract' if work['kind'] == 'pdf_extract' else 'start_batch_format')
                    value.update(kind='work', work_action=operation, work_quote=message,
                                 work_source='current_message')
                elif '格式' in message:
                    value.update(kind='check', requested_checks=['format_check'],
                                 scope_source='current_message', scope_quote=message)
                else:
                    value['knowledge_query'] = True
                self.value = value
                return AssistantMessage(content=json.dumps(value, ensure_ascii=False))

            if run.waiting:
                return self.reply(run.waiting['question'], action='clarify',
                                  missing=run.waiting['missing_slots'], checks=run.waiting['requested_checks'])
            kind = self.value['kind']
            if kind == 'check':
                if not run.files:
                    return self.call('ask_user', question='已明确只检查格式。请上传原始 .docx 论文，上传后继续本次任务。',
                                     missing_slots=['file'], requested_checks=['format_check'])
                if not run.results:
                    return self.call('format_check', file_id=next(iter(run.files)))
                summary = run.results['format_check']['data']['summary']
                return self.reply('格式检测已完成：共检查 {total_checks} 项，通过 {passed_checks} 项，'
                                  '未通过 {failed_checks} 项。可预览检测报告或下载批注文档。'.format(**summary),
                                  ['format_check'])
            if kind == 'result_followup':
                observations = [row for row in run.read_observations if row['action'] == 'get_result_details']
                if not observations:
                    return self.call('get_result_details', section='format_issues', offset=0, limit=3)
                data = observations[-1]['result']['data']
                text = '以下原样引用已保存的检测记录，本轮没有重新检测。\n\n'
                text += '\n\n'.join(str(i) + '. ' + row['message'] for i, row in enumerate(data['items'], 1))
                text += '\n\n' + data['page_summary']['display']
                return self.reply(text, ['get_result_details'])
            if kind == 'batch':
                selected = self.value['batch_id']
                if selected is None:
                    if not run.batch_observations:
                        return self.call('list_batches')
                    return self.reply('已查询当前账号的已有批次。请选择要分析的批次，不会自动选择或重新检测。',
                                      ['list_batches'], action='clarify', missing=['batch_id'])
                for name in ('get_batch_analysis', 'export_batch_report'):
                    if (name, selected) not in run.batch_observations:
                        return self.call(name, batch_id=selected)
                return self.reply('已读取所选批次的实际检测记录，并生成分析报告 Word 和汇总 Excel。'
                                  '本轮没有重新检测；完成检测不等于格式合格。', ['get_batch_analysis', 'export_batch_report'])
            if kind == 'work':
                if work['kind'] == 'pdf_extract' and not work['extraction_consent']:
                    return self.call('ask_user', question='此 PDF 仅进行论文信息提取，不做格式检测。'
                                     '请先点击下方按钮授权交给 MinerU 处理。',
                                     missing_slots=['external_processing'], requested_checks=[])
                operation = self.value['work_action']
                if operation not in run.work_observations:
                    return self.call(operation)
                return self.reply('已取得当前后台任务状态，是否完成以下方真实进度为准。'
                                  '本次截图使用人工样例和离线 MinerU 适配器，未调用远端服务。', [operation])
            if not run.read_observations:
                return self.call('search_paper_knowledge', query=message, limit=4)
            hits = run.read_observations[-1]['result']['data']['matches']
            text = '本地离线截图：以下引用实际检索到的学校资料，不代表真实千问回答质量。\n\n'
            text += '\n\n'.join(hit['title'] + ' · ' + hit['section'] + '\n' + hit['excerpt'][:260]
                                + ' [' + hit['citation_id'] + ']' for hit in hits[:2])
            text += '\n\n适用版本及优先关系待确认；检测器规则未改变。'
            return self.reply(text, ['search_paper_knowledge'])

    def build(run, key):
        agent, ids = original_build(run, key)
        run.llm = ScreenshotModel(run)
        agent.set_llm(run.llm)
        return agent, ids

    core.build_react_agent = build
    service.call_dynamic_core = lambda payload: asyncio.run(core.run_dynamic_agent(payload))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', required=True, type=Path)
    args = parser.parse_args()
    from agent.knowledge_search import PaperKnowledge
    source = PaperKnowledge()
    root = args.output_dir.resolve()
    # Validate the acceptance root before creating any files.
    if not root.is_relative_to((Path(__file__).resolve().parents[1] / 'temp').resolve()):
        raise ValueError('Screenshot service must stay inside backend/temp.')
    snapshot = root / 'school_sources'
    snapshot.mkdir(parents=True, exist_ok=False)
    copy2(source.database, snapshot / 'index.sqlite3')
    (snapshot / 'sources').mkdir()
    for document in source.documents():
        _, asset = source.asset(document['id'])
        copy2(asset, snapshot / 'sources' / asset.name)
    os.environ.update(AGENT_KNOWLEDGE_DIR=str(snapshot), DASHSCOPE_API_KEY='offline-screenshot-only',
                      AGENT_INTERNAL_TOKEN='screenshot-refresh-only', FLASK_AGENT_BASE_URL='http://127.0.0.1:5060')
    app = create_app(root, 'http://127.0.0.1:5175')
    app.config.update(AGENT_WORK_FOLDER=str(root / 'work'))
    install_screenshot_model()
    from services.paper_format_service import ChinesePaperFormatService
    original = ChinesePaperFormatService.check_all

    def check(service, *args, **kwargs):
        kwargs.update(enable_figure_api=False, enable_classification_api=False)
        return original(service, *args, **kwargs)

    ChinesePaperFormatService.check_all = check
    local_connections_only()
    papers = sorted((Path(__file__).resolve().parents[2] / 'demo_outputs_20261024' / 'papers').glob('*.docx'))
    if len(papers) != 2:
        raise ValueError('Expected two existing artificial example papers.')
    seed_batch(app, root, papers)
    print('OFFLINE SCREENSHOTS: scripted LLM/MinerU; real Core, routes, detector, KB and report downloads. '
          'Isolated SQLite; external connections blocked.', flush=True)
    app.run(host='127.0.0.1', port=5060, threaded=True, use_reloader=False)


if __name__ == '__main__':
    main()

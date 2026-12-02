"""Isolated acceptance only: real Flask/Core SDK/detectors, scripted LLM and MinerU."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import re

from serve_agent_acceptance import create_app


def install_scripted_adapters():
    import agent.dynamic_core as core
    import agent.dynamic_service as service
    import services.mineru_service as mineru
    import services.pdf_parser as parser
    from openjiuwen.core.foundation.llm import AssistantMessage, ToolCall
    original = core.build_react_agent

    class Model:
        def __init__(self, run):
            self.run, self.round = run, 0

        async def invoke(self, **kwargs):
            self.round += 1
            run, message = self.run, self.run.payload.get('message', '')
            work = run.payload.get('available_work')
            if self.round == 1:
                value = {'kind': 'conversation', 'goal': message or '演示对话', 'scope_source': 'unspecified',
                         'scope_quote': '', 'requested_checks': []}
                batch = re.search(r'#(\d+)', message)
                if batch and '批次' in message:
                    value.update(kind='batch', batch_id=int(batch.group(1)), batch_quote=batch.group())
                elif '提取' in message and ('PDF' in message or '期刊' in message):
                    value.update(kind='work', work_action='start_pdf_extract', work_quote=message, work_source='current_message')
                elif message == '帮我检查一下':
                    value.update(kind='check')
                elif '格式' in message and '批量' not in message and not work:
                    value.update(kind='check', requested_checks=['format_check'], scope_source='current_message', scope_quote=message)
                elif work and '保存' not in message and '暂不' not in message:
                    operation = 'get_work_status' if '进度' in message else ('start_pdf_extract' if work['kind'] == 'pdf_extract' else 'start_batch_format')
                    value.update(kind='work', work_action=operation, work_quote=message, work_source='current_message')
                self.value = value
                return AssistantMessage(content=json.dumps(value, ensure_ascii=False))
            if run.waiting:
                return self.reply('clarify', run.waiting['question'], missing=run.waiting['missing_slots'], checks=run.waiting['requested_checks'])
            if self.value['kind'] == 'work':
                if not work:
                    return self.call('ask_user', {'question': '请选择或上传PDF原件，以提取期刊论文信息。',
                        'missing_slots': ['file'], 'requested_checks': []})
                if work['kind'] == 'pdf_extract' and not work['extraction_consent']:
                    return self.call('ask_user', {'question': '请先通过页面授权将当前PDF交给MinerU服务处理。',
                        'missing_slots': ['external_processing'], 'requested_checks': []})
                name = self.value['work_action']
                if name not in run.work_observations:
                    return self.call(name, {})
                return self.reply('reply', '已取得本轮后台任务状态。检测完成情况以下方真实进度为准。', evidence=[name])
            if self.value['kind'] == 'batch':
                for name in ('get_batch_analysis', 'export_batch_report'):
                    if not any(key[0] == name for key in run.batch_observations):
                        return self.call(name, {'batch_id': self.value['batch_id']})
                return self.reply('reply', '已读取该批次的检测记录并生成报告，未重新检测。', evidence=['export_batch_report'])
            if self.value['kind'] == 'check':
                if not self.value['requested_checks']:
                    return self.call('ask_user', {'question': '请补充检查类型和论文文件。',
                        'missing_slots': ['task_type'] if run.files else ['file', 'task_type'], 'requested_checks': []})
                if not run.files:
                    return self.call('ask_user', {'question': '请上传原始.docx论文。', 'missing_slots': ['file'], 'requested_checks': ['format_check']})
                if not run.results:
                    return self.call('format_check', {'file_id': next(iter(run.files))})
                return self.reply('reply', '格式检查工具已返回，请查看真实结果与报告。', evidence=['format_check'])
            return self.reply('reply', '这是离线验收对话，尚未启动任何检测。')

        def call(self, name, arguments):
            return AssistantMessage(content='', tool_calls=[ToolCall(id='offline-' + str(self.round), type='function',
                    name=name, arguments=json.dumps(arguments, ensure_ascii=False))])

        def reply(self, action, answer, evidence=None, missing=None, checks=None):
            return AssistantMessage(content=json.dumps({'action': action, 'answer': answer,
                'reply_kind': 'tool_result' if evidence else 'conversation', 'evidence_tools': evidence or [],
                'missing_slots': missing or [], 'requested_checks': checks or []}, ensure_ascii=False))

    def build(run, key):
        agent, ids = original(run, key)
        run.llm = Model(run)
        agent.set_llm(run.llm)
        return agent, ids

    class MinerU:
        def process_local_file(self, path, **kwargs):
            folder = Path(self.output_dir)
            folder.mkdir(parents=True)
            content = folder / 'offline_content_list.json'
            content.write_text('[]', encoding='utf-8')
            return {'success': True, 'content_list_json_path': str(content)}

    core.build_react_agent = build
    service.call_dynamic_core = lambda payload: asyncio.run(core.run_dynamic_agent(payload))
    mineru.MinerUService = MinerU
    parser.parse_pdf_from_mineru_json = lambda *args, **kwargs: [{'title': '人工PDF验收样例',
        'authors': '示例作者', 'abstract': '这是模拟MinerU的人工内容，不代表远端提取准确率。', 'keywords': ['人工样例']}]


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output-dir', required=True, type=Path)
    args = parser.parse_args()
    os.environ['DASHSCOPE_API_KEY'] = 'offline-scripted-model-only'
    os.environ['FLASK_AGENT_BASE_URL'] = 'http://127.0.0.1:5060'
    os.environ['AGENT_INTERNAL_TOKEN'] = 'upgrade-acceptance-only'
    app = create_app(args.output_dir, 'http://127.0.0.1:5175')
    app.config.update(AGENT_WORK_FOLDER=str(args.output_dir.resolve() / 'work'),
                      BATCH_ARTIFACT_ROOT=str(args.output_dir.resolve() / 'batches'),
                      AGENT_BATCH_REPORT_FOLDER=str(args.output_dir.resolve() / 'batch_reports'))
    install_scripted_adapters()
    print('OFFLINE ACCEPTANCE: scripted model/MinerU; real local Core, routes, detector and report files.', flush=True)
    app.run(host='127.0.0.1', port=5060, threaded=True, use_reloader=False)

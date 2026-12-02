"""Real Qwen / real local knowledge. No paper uploads or business DB access."""

import argparse
import asyncio
from datetime import datetime
import getpass
import json
import os
from pathlib import Path
import re
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.knowledge_evaluation import CASES, evaluate_knowledge_case
from agent.knowledge_search import PaperKnowledge


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case', action='append')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--prompt-key', action='store_true')
    parser.add_argument('--validate-only', action='store_true')
    parser.add_argument('--max-model-calls', type=int, default=48)
    args = parser.parse_args()
    known = {case['id'] for case in CASES}
    if args.case and set(args.case) - known:
        parser.error('Unknown cases.')
    cases = [case for case in CASES if not args.case or case['id'] in args.case]
    if args.validate_only:
        print(json.dumps({'cases': [case['id'] for case in cases], 'turns': sum(len(case['turns']) for case in cases),
                          'real_model_called': False, 'indexed_sources': len(PaperKnowledge().documents())}))
        return 0
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[1] / '.env')
    key = os.getenv('DASHSCOPE_API_KEY') or os.getenv('BAILIAN_API_KEY') or os.getenv('API_KEY')
    if not key and args.prompt_key:
        key = getpass.getpass('DashScope API Key (hidden, process only): ').strip()
        if key:
            os.environ['DASHSCOPE_API_KEY'] = key
    if not key:
        print('No key configured; no calls made.'); return 2
    base = os.getenv('API_BASE', 'https://dashscope.aliyuncs.com/compatible-mode/v1').rstrip('/')
    if base != 'https://dashscope.aliyuncs.com/compatible-mode/v1':
        print('Unexpected model endpoint; stopped without a call.'); return 2
    sources = PaperKnowledge().documents()
    if {doc['id'] for doc in sources} != {'school-template', 'school-requirements'}:
        print('Expected the two reviewed school sources; stopped without a call.'); return 2
    os.environ.setdefault('MODEL_NAME', 'qwen-plus')
    os.environ.setdefault('MODEL_PROVIDER', 'OpenAI')
    from openjiuwen.core.common.logging.log_config import configure_log_config
    configure_log_config({'backend': 'default', 'level': 'ERROR', 'output': ['console'],
        'interface_output': ['console'], 'performance_output': ['console']})
    from openjiuwen.core.foundation.llm import Model
    original = Model.invoke
    calls = 0
    async def counted(instance, *positional, **kwargs):
        nonlocal calls
        if calls >= args.max_model_calls:
            raise RuntimeError('Model call budget reached; remaining evaluation stopped.')
        calls += 1
        result = await original(instance, *positional, **kwargs)
        report['model_observations'].append({'call': calls, 'content': str(getattr(result, 'content', ''))[:12000],
            'tool_calls': [getattr(item, 'name', '') for item in getattr(result, 'tool_calls', []) or []]})
        return result
    report = {'mode': 'real_qwen_real_local_school_sources_no_business_execution',
        'model': os.environ['MODEL_NAME'], 'generated_at': datetime.now().astimezone().isoformat(),
        'sources': [{k: doc[k] for k in ('id', 'title', 'version', 'sha256')} for doc in sources],
        'production_database_used': False, 'original_paper_used': False, 'results': [], 'model_observations': [],
        'requested_cases': len(cases), 'max_model_calls': args.max_model_calls,
        'assessment_limit': 'Automatic behavior/fact checks plus separate human review; not a universal semantic-quality guarantee.'}
    def save():
        report['model_calls'] = calls
        report['passed_cases'] = sum(row['passed'] for row in report['results'])
        raw = json.dumps(report, ensure_ascii=False, indent=2).replace(key, '[REDACTED]')
        raw = re.sub(r'sk-[A-Za-z0-9_-]+', '[REDACTED]', raw)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(raw, encoding='utf-8')
    async def evaluate():
        with patch.object(Model, 'invoke', counted):
            for case in cases:
                print('RUN ' + case['id'], flush=True)
                result = await evaluate_knowledge_case(case)
                report['results'].append(result)
                save()
                print(('PASS ' if result['passed'] else 'FAIL ') + case['id'] + ' (model calls: ' + str(calls) + ')', flush=True)
                if result.get('blocked_by') or calls >= args.max_model_calls:
                    report['stopped_reason'] = result.get('blocked_by', 'model_call_budget')
                    save(); return 2
        return 0 if all(row['passed'] for row in report['results']) else 1
    try:
        return asyncio.run(evaluate())
    finally:
        save()


if __name__ == '__main__':
    sys.exit(main())

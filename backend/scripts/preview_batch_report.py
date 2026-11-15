"""Render-QA sample using the production builder, without importing Flask or any DB."""

import ast
from io import BytesIO
from pathlib import Path
import sys

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from agent.batch_analysis import analyze_batch


def main():
    source = BACKEND / 'services' / 'agent_batch_service.py'
    node = next(n for n in ast.parse(source.read_text(encoding='utf-8')).body
                if isinstance(n, ast.FunctionDef) and n.name == '_document')
    namespace = {'BytesIO': BytesIO}
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(source), 'exec'), namespace)
    papers = [{'paper_id': i, 'filename': f'人工样例论文{i} 仅用于排版验收.docx',
               'check_status': 'failed' if i == 5 else 'completed', 'pass_rate': 0 if i == 2 else 90 if i % 3 else 50,
               'module_checks': None if i in (4, 5) else {'Title': [i % 3 == 0, True], 'English_Abstract': [False, True]}}
              for i in range(1, 13)]
    data = analyze_batch({'batch_id': 901, 'status': 'completed', 'declared_total': 12, 'pass_threshold': 85,
                          'created_at': '2026-10-24T12:00:00+08:00'}, papers)
    data.update(generated_at='人工样例 2026-10-24', snapshot_sha256='a' * 64)
    output = BACKEND / 'temp' / 'agent_batch_report_qa_20261024'
    output.mkdir(parents=True, exist_ok=True)
    path = output / 'synthetic_batch_analysis.docx'
    path.write_bytes(namespace['_document'](data))
    print(path)


if __name__ == '__main__':
    main()

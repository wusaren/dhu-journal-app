"""Measure repeated local term lookups while checking exact suggestion parity."""

import argparse
from contextlib import nullcontext
import json
import os
from pathlib import Path
from statistics import median
import sys
from time import monotonic
from unittest.mock import patch

from flask import current_app

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from scripts.evaluate_local_paper_embeddings import block_network
from scripts.evaluate_writing_references import isolated_catalog
from services.knowledge_papers import DEFAULT_ROOT
from services.knowledge_terms import DEFAULT_ROOT as DEFAULT_TERMS
from services.local_paper_embeddings import DEFAULT_MODEL, INDEX_FILENAME, _encoder, _reference_vectors, encode_local, load_local_semantics
from services.paper_reference_index import PaperReferenceIndex
from services.writing_evidence_review import preview_evidence_conditions, suggest_evidence_terms
from services.writing_requirements import empty_fields


QUERIES = (
    ('robot-object', '机器人拿起物体并投到指定区域', '机器人拿起物体', 'object'),
    ('robot-action', '机器人拿起物体并投到指定区域', '投到指定区域', 'method'),
    ('robot-validation', '机器人拿起物体并投到指定区域', '在硬件上测试', 'validation'),
    ('plant-labeling', '三维相机扫一株植物，保留枝叶的形状', '在三维图里给每片叶子编号', 'method'),
)


def measure(rounds):
    _, _, model_dir, stamp = load_local_semantics(PaperReferenceIndex())
    encode_local(model_dir, stamp, ['人工离线验收预热'])
    encoder = _encoder(model_dir, stamp)
    scope = 'offline-writing-term-cache-benchmark'
    cases = []
    for name, title, text, kind in QUERIES:
        fields = {**empty_fields(), 'title': title}
        token = preview_evidence_conditions(scope, {'fields': fields})['preview_token']
        cases.append((name, {'fields': fields, 'preview_token': token,
                             'condition': {'text': text, 'kind': kind, 'mode': 'required', 'terms': []}}))
    runs = {'uncached': [], 'cached': []}
    _reference_vectors.cache_clear()
    with patch.object(encoder, 'encode', wraps=encoder.encode) as inferred:
        for round_index in range(rounds):
            modes = ('uncached', 'cached') if round_index % 2 == 0 else ('cached', 'uncached')
            for name, body in cases:
                for mode in modes:
                    override = patch('services.writing_term_suggestions.encode_reference_texts', encode_local) if mode == 'uncached' else nullcontext()
                    with override:
                        inferred.reset_mock()
                        begin = monotonic()
                        reply = suggest_evidence_terms(1, scope, body)
                        elapsed = round(monotonic() - begin, 3)
                        if reply['status'] != 'available' or reply['external_model_used']:
                            raise RuntimeError('Expected local suggestions for ' + name)
                        runs[mode].append({'round': round_index + 1, 'case': name, 'seconds': elapsed, 'result': reply,
                                           'encoded_texts': sum(len(call.args[0]) for call in inferred.call_args_list)})
            for mode, rows in runs.items():
                print(mode, 'round', round_index + 1, [(row['case'], row['seconds']) for row in rows[-len(cases):]], flush=True)
    parity = all(first['result'] == second['result'] for first, second in zip(runs['uncached'], runs['cached']))
    summary = {}
    for mode, rows in runs.items():
        warm = [row for row in rows if row['round'] > 1]
        summary[mode] = {'first_three_seconds': round(sum(row['seconds'] for row in rows[:3]), 3),
                         'repeat_three_seconds': median(round(sum(row['seconds'] for row in warm
                             if row['round'] == n and row['case'].startswith('robot-')), 3) for n in range(2, rounds + 1)),
                         'repeat_median_seconds': median(row['seconds'] for row in warm),
                         'repeat_encoded_texts': sum(row['encoded_texts'] for row in warm)}
    return {'note': 'Model warmed before both modes. Timing is measured on this machine.', 'network_allowed': False,
            'external_model_calls': 0, 'candidate_and_citation_parity': parity, 'summary': summary, 'runs': runs}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, default=BACKEND / 'instance/paper_references.sqlite3')
    parser.add_argument('--paper-dir', type=Path, default=DEFAULT_ROOT)
    parser.add_argument('--index', type=Path, default=BACKEND / 'instance' / INDEX_FILENAME)
    parser.add_argument('--model-dir', type=Path, default=DEFAULT_MODEL)
    parser.add_argument('--term-dir', type=Path, default=DEFAULT_TERMS)
    parser.add_argument('--rounds', type=int, choices=range(2, 6), default=2)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    os.environ.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1', TOKENIZERS_PARALLELISM='false')
    sys.addaudithook(block_network)
    import torch
    torch.set_num_threads(4)
    torch.set_num_interop_threads(1)
    with isolated_catalog(args.database, args.paper_dir, args.output.parent):
        current_app.config.update(SECRET_KEY='offline-cache-benchmark-only', LOCAL_PAPER_SEMANTIC_INDEX=args.index.resolve(),
            LOCAL_PAPER_EMBEDDING_MODEL=args.model_dir.resolve(), KNOWLEDGE_TERM_DIR=args.term_dir.resolve())
        report = measure(args.rounds)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, indent=2, ensure_ascii=False)
    print(json.dumps(report['summary']), flush=True)
    print('Exact suggestions and citations preserved:', report['candidate_and_citation_parity'])
    print('Report:', args.output.resolve())
    return int(not report['candidate_and_citation_parity'])


if __name__ == '__main__':
    raise SystemExit(main())

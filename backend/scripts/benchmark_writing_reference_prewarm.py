"""Run one fresh-process measurement of the first local reference lookup."""

import argparse
import json
import os
from pathlib import Path
import sys
from time import monotonic, sleep

from flask import current_app

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from scripts.evaluate_local_paper_embeddings import block_network
from scripts.evaluate_writing_references import isolated_catalog
from services.knowledge_papers import DEFAULT_ROOT
from services.knowledge_terms import DEFAULT_ROOT as DEFAULT_TERMS
from services.local_paper_embeddings import DEFAULT_MODEL, INDEX_FILENAME, start_reference_model_prewarm
from services.writing_evidence_review import preview_evidence_conditions, suggest_evidence_terms
from services.writing_requirements import empty_fields


def measure(prewarm, review_seconds):
    scope = 'offline-cold-reference-benchmark'
    title = '在三维图里给每片叶子编号'
    fields = {**empty_fields(), 'title': title}
    started = monotonic()
    draft = preview_evidence_conditions(scope, {'fields': fields})
    scheduled = start_reference_model_prewarm() if prewarm else False
    preview_seconds = monotonic() - started
    if prewarm and not scheduled:
        raise RuntimeError('The fresh process did not schedule the background warmup.')
    sleep(review_seconds)
    state = current_app.extensions.get('paper_reference_prewarm')
    ready_at_lookup = bool(state and state.ready)
    clicked = monotonic()
    condition = {key: value for key, value in draft['conditions'][0].items() if key != 'source'}
    reply = suggest_evidence_terms(1, scope, {'fields': fields, 'preview_token': draft['preview_token'], 'condition': condition})
    lookup_seconds = monotonic() - clicked
    total_seconds = monotonic() - started
    end = monotonic() + 20
    while state and state.running and monotonic() < end:
        sleep(.05)
    if state and (state.running or not state.ready):
        raise RuntimeError('The background warmup did not finish successfully.')
    if reply['status'] != 'available' or reply['external_model_used']:
        raise RuntimeError('Expected local term suggestions in the cold measurement.')
    return {'prewarm_enabled': prewarm, 'model_ready_when_lookup_started': ready_at_lookup, 'simulated_review_seconds': review_seconds,
            'draft_response_seconds': round(preview_seconds, 4), 'lookup_seconds_after_click': round(lookup_seconds, 3),
            'seconds_from_draft_to_result': round(total_seconds, 3), 'network_allowed': False, 'suggestion_reply': reply}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prewarm', action='store_true')
    parser.add_argument('--review-seconds', type=float, default=5)
    parser.add_argument('--database', type=Path, default=BACKEND / 'instance/paper_references.sqlite3')
    parser.add_argument('--paper-dir', type=Path, default=DEFAULT_ROOT)
    parser.add_argument('--index', type=Path, default=BACKEND / 'instance' / INDEX_FILENAME)
    parser.add_argument('--model-dir', type=Path, default=DEFAULT_MODEL)
    parser.add_argument('--term-dir', type=Path, default=DEFAULT_TERMS)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if not 0 <= args.review_seconds <= 30:
        parser.error('--review-seconds must be in [0, 30]')
    os.environ.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1', TOKENIZERS_PARALLELISM='false',
                      OMP_NUM_THREADS='4', MKL_NUM_THREADS='4')
    sys.addaudithook(block_network)
    with isolated_catalog(args.database, args.paper_dir, args.output.parent):
        current_app.config.update(SECRET_KEY='offline-cold-benchmark-only', LOCAL_PAPER_SEMANTIC_INDEX=args.index.resolve(),
            LOCAL_PAPER_EMBEDDING_MODEL=args.model_dir.resolve(), KNOWLEDGE_TERM_DIR=args.term_dir.resolve())
        result = measure(args.prewarm, args.review_seconds)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(result, stream, indent=2, ensure_ascii=False)
    print(json.dumps({key: value for key, value in result.items() if key != 'suggestion_reply'}), flush=True)
    print('Report:', args.output.resolve())


if __name__ == '__main__':
    main()

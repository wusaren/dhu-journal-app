"""Offline lexical vs BGE retrieval with optional full-text evidence selection."""

import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys
from time import monotonic

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from scripts.evaluate_writing_references import LOCATION, audit_citation, compact, isolated_catalog, recommendation
from services.knowledge_papers import DEFAULT_ROOT
from services.local_paper_embeddings import DEFAULT_MODEL, LEXICAL_BONUS, MODEL_ID, MODEL_REVISION, QUERY_PREFIX, LocalBgeEncoder, build_corpus
from services.paper_reference_index import PaperReferenceIndex
from services.writing_evidence import tidy
from services.writing_requirements import empty_fields, validate_fields


DATA = Path(__file__).parent / 'data'
PASSAGE_WINDOW = 280
PASSAGE_STRIDE = 230
NON_BODY_SECTIONS = ('摘要', 'abstract', '目录', '章节标题索引', '参考文献', 'references', 'bibliography',
                     '致谢', 'acknowledgements', '附录', 'appendix', '学位论文原创性声明', '攻读学位期间')


def block_network(event, args):
    if event in {'socket.connect', 'socket.getaddrinfo', 'socket.gethostbyname', 'socket.gethostbyaddr', 'socket.sendto'}:
        raise RuntimeError('Networking is disabled during the local embedding experiment.')


class LocalEncoder(LocalBgeEncoder):
    def __init__(self, model_dir, threads):
        os.environ.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1', TOKENIZERS_PARALLELISM='false')
        sys.addaudithook(block_network)
        import torch
        torch.set_num_threads(threads)
        torch.set_num_interop_threads(1)
        super().__init__(model_dir)


def prepare_cases(cases, encoder, docs, vectors):
    prepared, queries = [], []
    for case in cases:
        fields = validate_fields({**empty_fields(), **{k: case[k] for k in ('title', 'direction', 'outcome_type', 'requirements') if k in case}})
        keyword = recommendation(fields)
        lexical = [{'id': item['resource']['id'], 'citation_ids': [quote['citation_id'] for quote in item['excerpts']]}
                   for item in keyword]
        query = tidy('。'.join(part for part in (fields['title'], fields['direction']) if part.strip()))
        offset = len(queries) if query else None
        if query:
            queries.append(QUERY_PREFIX + query)
        prepared.append({'case': case, 'lexical': lexical, 'offset': offset})
    query_vectors = encoder.encode(queries) if queries else []
    scores_by_query = query_vectors @ vectors.T if queries else []
    for row in prepared:
        lexical = {item['id'] for item in row['lexical']}
        candidates = []
        if row['offset'] is not None:
            scores = scores_by_query[row['offset']]
            row['query_vector'] = query_vectors[row['offset']]
            for key, parts in docs.items():
                title_score = float(scores[parts['title_at']])
                if parts['windows']:
                    best = max(range(len(parts['windows'])), key=lambda i: scores[parts['windows'][i]])
                    abstract_score = float(scores[parts['windows'][best]])
                    ranked_score = .4 * title_score + .6 * abstract_score
                    citation_ids = [parts['citations'][best]]
                else:
                    ranked_score = title_score
                    citation_ids = []
                candidates.append({'id': key, 'cosine_score': ranked_score, 'lexical': key in lexical, 'citation_ids': citation_ids})
        row['semantic'] = sorted(candidates, key=lambda item: (-item['cosine_score'], item['id']))
    return prepared


def combine(candidates, lexical_min, semantic_min):
    eligible = [row for row in candidates if row['cosine_score'] >= (lexical_min if row['lexical'] else semantic_min)]
    return sorted(eligible, key=lambda row: (-(row['cosine_score'] + (LEXICAL_BONUS if row['lexical'] else 0)), row['id']))


def rank_of(items, expected):
    return next((i for i, item in enumerate(items, 1) if item['id'] == expected), None)


def fulltext_windows(chunks):
    for chunk in chunks:
        mark = LOCATION.search(chunk['section'])
        if mark is None or int(mark.group(1)) <= 3:
            continue
        section = compact(chunk['section'][:mark.start()])
        if section.startswith(NON_BODY_SECTIONS):
            continue
        text = tidy(chunk['text'])
        if len(text) < 55 or compact(text[:40]).startswith(NON_BODY_SECTIONS):
            continue
        tail = max(0, len(text) - PASSAGE_WINDOW)
        for start in (*range(0, tail, PASSAGE_STRIDE), tail):
            yield chunk['citation_id'], text[start:start + PASSAGE_WINDOW]


def attach_fulltext_evidence(index, rows, encoder, rule):
    """Use the frozen first-stage shortlist; only evidence can change."""
    from collections import defaultdict

    by_paper = defaultdict(list)
    for row in rows:
        results = combine(row['semantic'], rule['lexical_min'], rule['semantic_min'])
        row['fulltext'] = [{**item, 'evidence_scope': 'abstract_fallback'} for item in results]
        for item in row['fulltext'][:3]:
            by_paper[item['id']].append((row['query_vector'], item))
    counts = {}
    for key, uses in sorted(by_paper.items()):
        passages = list(fulltext_windows(index.get(1, key)['chunks']))
        counts[key] = len(passages)
        if not passages:
            continue
        vectors = encoder.encode([text for _, text in passages], max_length=320)
        for query_vector, item in uses:
            scores = vectors @ query_vector
            best = int(scores.argmax())
            item.update(citation_ids=[passages[best][0]], evidence_scope='fulltext', passage_score=float(scores[best]))
        print(f'Selected full-text evidence for {key}: {len(passages)} windows', flush=True)
    return counts


def calibrate(rows):
    """Prefer rejecting out-of-catalog queries, then maximize positive recall and top-one accuracy."""
    candidates = range(45, 96)
    best = None
    for lexical_int in candidates:
        for semantic_int in range(lexical_int, 96):
            lexical_min, semantic_min = lexical_int / 100, semantic_int / 100
            controls = top3 = top1 = 0
            for row in rows:
                items = combine(row['semantic'], lexical_min, semantic_min)
                expected = row['case'].get('expected')
                rank = rank_of(items, expected)
                controls += not expected and bool(items)
                top3 += rank in (1, 2, 3)
                top1 += rank == 1
            objective = (-controls, top3, top1, -semantic_min, lexical_min)
            if best is None or objective > best[0]:
                best = objective, {'lexical_min': lexical_min, 'semantic_min': semantic_min,
                    'calibration_control_hits': controls, 'calibration_top3': top3, 'calibration_top1': top1}
    return best[1]


def summarize(rows):
    result = {}
    for mode in dict.fromkeys(row['mode'] for row in rows):
        selected = [row for row in rows if row['mode'] == mode]
        result[mode] = {'cases': len(selected)}
        variants = ('lexical', 'bge_rank_only', 'hybrid') + (('hybrid_fulltext',) if 'hybrid_fulltext' in selected[0] else ())
        for variant in variants:
            results = [row[variant] for row in selected]
            result[mode][variant] = {'top1': sum(row['rank'] == 1 for row in results),
                'top3': sum(row['rank'] in (1, 2, 3) for row in results),
                'has_recommendation': sum(bool(row['top3']) for row in results),
                'topic_cue': sum(row['expected_topic_cue'] for row in results)}
    return result


def assessment(index, rows, rule):
    output, checked = [], {}
    with ExitStack() as stack:
        pdfs, pages = {}, {}
        for row in rows:
            case = row['case']
            expected = case.get('expected')
            sample = {key: case[key] for key in ('id', 'mode', 'title', 'direction', 'outcome_type')}
            sample.update(expected=expected, pair=case.get('pair'))
            variants = [('lexical', row['lexical']), ('bge_rank_only', row['semantic']),
                        ('hybrid', combine(row['semantic'], rule['lexical_min'], rule['semantic_min']))]
            if 'fulltext' in row:
                variants.append(('hybrid_fulltext', row['fulltext']))
            for variant, results in variants:
                shown, cue = [], False
                for item in results[:3]:
                    evidence = []
                    for citation in item['citation_ids']:
                        if citation not in checked:
                            quote = index.excerpt(1, citation)
                            checked[citation] = audit_citation(index, quote, stack, pdfs, pages), compact(quote['excerpt'])
                        audit, excerpt = checked[citation]
                        evidence.append(audit)
                        if item['id'] == expected and audit['kind'] == 'verbatim':
                            cue |= any(compact(anchor) in excerpt for anchor in case['anchors'])
                    shown.append({**item, 'evidence': evidence})
                sample[variant] = {'rank': rank_of(results, expected), 'top3': shown, 'expected_topic_cue': cue}
            output.append(sample)
    return output, {kind: sum(audit['kind'] == kind for audit, _ in checked.values()) for kind in ('verbatim', 'outline')}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model-dir', type=Path, default=DEFAULT_MODEL)
    parser.add_argument('--database', type=Path, default=BACKEND / 'instance/paper_references.sqlite3')
    parser.add_argument('--paper-dir', type=Path, default=DEFAULT_ROOT)
    parser.add_argument('--calibration-cases', type=Path, default=DATA / 'writing_reference_acceptance.json')
    parser.add_argument('--holdout-cases', type=Path, default=DATA / 'writing_reference_holdout.json')
    parser.add_argument('--near-boundary-cases', type=Path, help='Additional held-out cases, not used to choose thresholds.')
    parser.add_argument('--fulltext', action='store_true', help='Select evidence from full text after ranking papers.')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--threads', type=int, default=6, choices=range(1, 13))
    args = parser.parse_args()
    calibration = json.loads(args.calibration_cases.read_text(encoding='utf-8'))
    holdout = json.loads(args.holdout_cases.read_text(encoding='utf-8'))
    extra = json.loads(args.near_boundary_cases.read_text(encoding='utf-8')) if args.near_boundary_cases else []
    cases = calibration + holdout + extra
    if len({row['id'] for row in cases}) != len(cases):
        raise ValueError('Calibration and test case IDs must be distinct.')
    started = monotonic()
    encoder = LocalEncoder(args.model_dir.resolve(), args.threads)
    with isolated_catalog(args.database, args.paper_dir, args.output.parent):
        index = PaperReferenceIndex()
        docs, vectors = build_corpus(index, encoder)
        if {row['expected'] for row in cases if row.get('expected')} - docs.keys():
            raise ValueError('The evaluation snapshot is missing a reference paper.')
        print(f'Encoded {len(docs)} papers into {len(vectors)} in-memory vectors', flush=True)
        rule = calibrate(prepare_cases(calibration, encoder, docs, vectors))
        print('Calibrated on the older cases:', rule, flush=True)
        prepared = prepare_cases(holdout + extra, encoder, docs, vectors)
        counts = attach_fulltext_evidence(index, prepared, encoder, rule) if args.fulltext else None
        results, audits = assessment(index, prepared, rule)
    report = {'model': MODEL_ID, 'model_revision': MODEL_REVISION, 'device': 'cpu', 'network_allowed': False,
        'production_mutation': False, 'corpus': 'title and up to two citation-backed abstract chunks per paper',
        'combine': {'title_weight': .4, 'best_abstract_weight': .6, 'lexical_bonus': LEXICAL_BONUS, **rule},
        'articles': {key: {'sha256': doc['sha256'], 'abstract_windows': len(doc['windows'])} for key, doc in docs.items()},
        'calibration_size': len(calibration), 'holdout_size': len(holdout), 'near_boundary_size': len(extra),
        'fulltext_evidence_windows': counts, 'unique_citations': audits,
        'elapsed_seconds': round(monotonic() - started, 2), 'summary': summarize(results), 'cases': results}
    with args.output.open('x', encoding='utf-8') as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
    print(json.dumps(report['summary'], ensure_ascii=False, indent=2), flush=True)
    print('Report:', args.output)


if __name__ == '__main__':
    main()

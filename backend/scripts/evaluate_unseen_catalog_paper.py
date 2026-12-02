"""Add an unseen PDF to an isolated knowledge catalog and score a frozen rubric."""

import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from shutil import copy2, copytree
import sys
from tempfile import TemporaryDirectory
from unicodedata import normalize

from flask import current_app

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from scripts.evaluate_confirmed_writing_evidence import evaluate as evaluate_search
from scripts.evaluate_local_paper_embeddings import LocalEncoder, block_network
from scripts.evaluate_real_catalog_outline import evaluate as evaluate_outline, supports_span
from scripts.evaluate_writing_references import isolated_catalog
from services.knowledge_papers import DEFAULT_ROOT, file_hash
from services.local_paper_embeddings import DEFAULT_MODEL, build_corpus, bundle_fingerprints, model_stamp, save_index
from services.paper_outline_refinement import prepare_outline_refinement
from services.paper_reference_index import PaperReferenceIndex
from services.paper_writing_guide import paper_writing_guide


def heading_key(title):
    return ''.join(normalize('NFKC', title).split())


def outline_cases(cases, paper, digest, *, recommend=False):
    choices, ready, rubric = [], [], {}
    for item in cases:
        if not (target := item.get('outline')) and not (recommend and item['expected'].get('overall_status') == 'no_match'):
            continue
        guide = paper_writing_guide(1, paper, digest, item['outcome_type'], subject=item['title'] if recommend else None)
        if not target:
            results = guide['recommendation']['items']
            choices.append({'id': item['id'], 'should_abstain': True, 'passed': not results, 'recommendations': results})
            continue
        matches = [row for row in guide['sections'] if heading_key(row['title']) == heading_key(target['heading'])
                   and row['location'].startswith(f"第{target['page']}页第")]
        entry = {'id': item['id'], 'expected_heading': target['heading'], 'page': target['page'],
                 'status': 'not_offered' if not matches else 'ambiguous' if len(matches) > 1 else 'offered'}
        choices.append(entry)
        if recommend:
            results = guide['recommendation']['items']
            keys = {row['citation_id'] for row in matches}
            rank = next((i for i, row in enumerate(results, 1) if row['citation_id'] in keys), None)
            candidate = False
            if rank is not None:
                selection = {'subject': item['title'], 'expected_sha256': digest, 'outcome_type': item['outcome_type'],
                             'citation_ids': [row['citation_id'] for row in results]}
                _, _, payload = prepare_outline_refinement(1, paper, selection)
                action_rules = [payload.get(bucket, {}).get(target['kind'], {}).get(target['action'], {})
                                for bucket in ('actions', 'review')]
                evidence_ids = {key for rule in action_rules for key in rule.get('evidence_ids', ())}
                candidate = any(row['evidence_id'] in evidence_ids and row['citation_id'] in keys and supports_span(row['excerpt'], target['anchors'])
                                for row in payload['sources'])
            entry.update(recommended_rank=rank, expected_candidate_prepared=candidate, passed=candidate, recommendations=results)
        if len(matches) != 1:
            continue
        citation = matches[0]['citation_id']
        entry.update(citation_id=citation, offered_kind=matches[0]['kind'])
        case = deepcopy(item)
        action = target['action']
        case['sections'] = [{'id': citation, 'page': target['page'], 'kind': target['kind'], 'expected': [action], 'blocked': []}]
        if recommend:
            case['selection_citation_ids'] = [row['citation_id'] for row in entry['recommendations']]
        rubric[item['id'], citation, action] = target['anchors']
        ready.append(case)
    return choices, ready, rubric


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pdf', type=Path, required=True)
    parser.add_argument('--fixture', type=Path, default=BACKEND / 'scripts/data/real_catalog_unseen_glass.json')
    parser.add_argument('--database', type=Path, default=BACKEND / 'instance/paper_references.sqlite3')
    parser.add_argument('--paper-dir', type=Path, default=DEFAULT_ROOT)
    parser.add_argument('--output', type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--generate-local', action='store_true', help='Run chapter and evidence scoring with the loopback model only.')
    mode.add_argument('--recommend-sections', action='store_true', help='Score local chapter ranking without building vectors or calling a model.')
    parser.add_argument('--from-recommendations', action='store_true', help='With --generate-local, send only the automatically recommended sections.')
    args = parser.parse_args()
    if args.from_recommendations and not args.generate_local:
        parser.error('--from-recommendations requires --generate-local.')
    if args.output.exists():
        parser.error('Output already exists.')
    raw = args.fixture.read_bytes()
    fixture = json.loads(raw)
    entry, digest = {**fixture['paper'], 'filename': args.pdf.name}, fixture['sha256']
    paper = entry['id']
    if file_hash(args.pdf) != digest:
        parser.error('PDF does not match the frozen rubric.')
    cases = deepcopy(fixture['cases'])
    for item in cases:
        if 'max_rank' in item['expected']:
            item.update(sha256=digest)
            item['expected']['paper'] = paper
    if not args.generate_local:
        sys.addaudithook(block_network)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=args.output.parent) as stage:
        isolated = Path(stage) / 'papers'
        copytree(args.paper_dir / 'pdf', isolated / 'pdf')
        copy2(args.paper_dir / 'resources.json', isolated / 'resources.json')
        with isolated_catalog(args.database, isolated, Path(stage)):
            current_app.secret_key = 'offline-unseen-writing-acceptance'
            index = PaperReferenceIndex()
            if not index.add_catalog_pdf(entry, args.pdf):
                raise RuntimeError('This PDF was already present in the source catalog.')
            data, _ = index.pdf_asset(paper)
            result = {'fixture_sha256': sha256(raw).hexdigest(), 'pdf_sha256': digest,
                      'pages': data['page_count'], 'chunks': len(index.get(1, paper)['chunks']),
                      'production_mutation': False, 'external_model_calls': 0}
            choices, generation_cases, rubric = outline_cases(cases, paper, digest, recommend=args.recommend_sections or args.from_recommendations)
            result['chapter_entries'] = choices
            result['used_recommendations'] = args.from_recommendations
            if args.recommend_sections:
                result['summary'] = {'total': len(choices), 'passed': sum(row['passed'] for row in choices),
                                     'first_place': sum(row.get('recommended_rank') == 1 for row in choices)}
            else:
                result['outline'] = evaluate_outline(generation_cases, args.generate_local, rubric)
            if not args.generate_local and not args.recommend_sections:
                model = DEFAULT_MODEL.resolve()
                encoder = LocalEncoder(model, 4)
                docs, vectors = build_corpus(index, encoder)
                vector_index = Path(stage) / 'semantic.npz'
                save_index(vector_index, docs, vectors, bundle_fingerprints(model, model_stamp(model)))
                current_app.config.update(LOCAL_PAPER_SEMANTIC_INDEX=vector_index, LOCAL_PAPER_EMBEDDING_MODEL=model)
                result['search'] = evaluate_search(cases)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
    print('Chapter entries:', json.dumps(choices, ensure_ascii=False), flush=True)
    if args.recommend_sections:
        print('Section recommendation:', result['summary'], flush=True)
        return int(result['summary']['passed'] != result['summary']['total'])
    print('Outline:', result['outline']['summary'], flush=True)
    if args.generate_local:
        return int(result['outline']['summary']['passed'] != sum(not row.get('should_abstain') for row in choices)
                   or any(row.get('passed') is False for row in choices))
    print('Search:', result['search']['summary'], flush=True)
    return int(any(row['passed'] != row['total'] for row in result['search']['summary'].values())
               or result['outline']['summary']['candidate_checks_passed'] != len(choices))


if __name__ == '__main__':
    raise SystemExit(main())

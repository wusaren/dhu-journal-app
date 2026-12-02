"""Check explicit writing requirements against a frozen shortlist and local PDF evidence."""

import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import sys

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from scripts.evaluate_writing_references import audit_citation, isolated_catalog
from services.knowledge_papers import DEFAULT_ROOT
from services.paper_reference_index import PaperReferenceIndex
from services.writing_evidence import Passage, compact, compile_alias, linked, passages, supported_alias


FACETS = ('object', 'method', 'validation')
STATES = ('direct', 'borrow', 'no_match')


def conditions_by_case(rows):
    profiles = {}
    for row in rows:
        if set(row) != {'cases', *FACETS} or not row['cases']:
            raise ValueError('An evidence profile needs case IDs and the three required conditions.')
        profile = {}
        for field in FACETS:
            label, words = row[field]
            if not isinstance(label, str) or not label.strip() or not isinstance(words, list) or not 1 <= len(words) <= 12:
                raise ValueError('A condition needs a label and bounded aliases.')
            if any(not isinstance(word, str) or not 2 <= len(compact(word)) <= 60 for word in words):
                raise ValueError('Invalid evidence alias.')
            profile[field] = {'label': label, 'aliases': [(value, *compile_alias(value)) for value in words]}
        for case_id in row['cases']:
            if case_id in profiles:
                raise ValueError('Duplicate evidence profile: ' + case_id)
            profiles[case_id] = profile
    return profiles


def judge(units, profile):
    seen, primary, core = {}, {}, []
    for unit in units:
        hits = {}
        for field, facet in profile.items():
            alias = supported_alias(unit.text, facet['aliases'])
            if alias:
                hits[field] = (unit, alias)
                seen.setdefault(field, hits[field])
                if unit.primary:
                    primary.setdefault(field, []).append(hits[field])
        if unit.primary and {'object', 'method'} <= hits.keys():
            core.append(hits)
    for hit in core:
        unit = hit['object'][0]
        for support in primary.get('validation', []):
            if linked(unit, support[0]):
                return 'direct', {**hit, 'validation': support}, []
    basis = {field: primary[field][0] if field in primary else match for field, match in seen.items()}
    missing = [profile[field]['label'] for field in FACETS if field not in primary]
    if not missing:
        missing = ['对象、方法与验证尚未找到相互关联的原文证据']
    state = 'borrow' if {'object', 'method'} & basis.keys() else 'no_match'
    return state, basis if state == 'borrow' else {}, missing


def evaluate(candidate_report, profiles):
    index = PaperReferenceIndex()
    documents, audited, results = {}, {}, []
    with ExitStack() as checked:
        pdfs, page_cache = {}, {}
        for case in candidate_report['cases']:
            case_id = case['id']
            frozen = case['hybrid_fulltext']['top3']
            profile = profiles.get(case_id)
            if frozen and profile is None:
                raise ValueError('Missing conditions for a case with candidates: ' + case_id)
            candidates = []
            for paper in frozen:
                key = paper['id']
                if key not in documents:
                    detail = index.get(1, key)
                    if detail['sha256'] != candidate_report['articles'][key]['sha256']:
                        raise ValueError('The candidate PDF has changed since the shortlist was captured: ' + key)
                    documents[key] = list(passages(detail['chunks']))
                status, found, missing = judge(documents[key], profile)
                proof = {}
                for field, (source, alias) in found.items():
                    citation = source.citation_id
                    if citation not in audited:
                        quote = index.excerpt(1, citation)
                        audit = audit_citation(index, quote, checked, pdfs, page_cache)
                        if audit['kind'] != 'verbatim':
                            raise ValueError('Evidence must link to verbatim PDF text: ' + citation)
                        audited[citation] = {'citation_id': citation, 'section': quote['section'], 'pages': audit['pages']}
                    proof[field] = {'condition': profile[field]['label'], 'matched_alias': alias, **audited[citation]}
                candidates.append({'id': key, 'status': status, 'evidence': proof, 'unverified_conditions': missing})
            candidates.sort(key=lambda item: STATES.index(item['status']))
            status = candidates[0]['status'] if candidates else 'no_match'
            results.append({'id': case_id, 'mode': case['mode'], 'title': case['title'], 'expected': case['expected'],
                'frozen_rank': [row['id'] for row in frozen], 'status': status, 'candidates': candidates})
    summary = {}
    for mode in dict.fromkeys(row['mode'] for row in results):
        group = [row for row in results if row['mode'] == mode]
        summary[mode] = {'cases': len(group), 'prior_recommendations': sum(bool(row['frozen_rank']) for row in group),
            **{state: sum(row['status'] == state for row in group) for state in STATES},
            'expected_direct': sum(row['expected'] is not None and any(item['id'] == row['expected'] and item['status'] == 'direct'
                               for item in row['candidates']) for row in group)}
    return {'scope': 'explicit_requirements_only', 'formal_catalog_changed': False, 'model_calls': 0,
            'unique_verified_citations': len(audited), 'summary': summary, 'cases': results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidates', type=Path, required=True)
    parser.add_argument('--conditions', type=Path, default=Path(__file__).parent / 'data/writing_reference_evidence_conditions.json')
    parser.add_argument('--database', type=Path, default=BACKEND / 'instance/paper_references.sqlite3')
    parser.add_argument('--paper-dir', type=Path, default=DEFAULT_ROOT)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    candidate_report = json.loads(args.candidates.read_text(encoding='utf-8'))
    profiles = conditions_by_case(json.loads(args.conditions.read_text(encoding='utf-8')))
    with isolated_catalog(args.database, args.paper_dir, args.output.parent):
        report = evaluate(candidate_report, profiles)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    print(json.dumps(report['summary'], ensure_ascii=False, indent=2))
    print('Verified PDF citations:', report['unique_verified_citations'])
    print('Report:', args.output)


if __name__ == '__main__':
    main()

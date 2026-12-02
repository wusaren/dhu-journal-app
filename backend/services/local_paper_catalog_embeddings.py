"""Title and discipline embeddings for public catalog discovery, never citation evidence."""

from hashlib import sha256
from pathlib import Path

from flask import current_app

from services.local_paper_embeddings import (
    DIMENSION, QUERY_PREFIX, LocalIndexUnavailable, configured_index_model, encode_local, load_index_file,
)
from services.writing_evidence import tidy


CATALOG_INDEX_FILENAME = 'reference_catalog_semantic_local.npz'
CATALOG_RECIPE = 'bge-zh-catalog-title-discipline-v1'
MIN_SCORE = .48
MAX_RESULTS = 12


def catalog_inputs(curated):
    inputs = {}
    for row in curated:
        paper = row.get('paper') or {}
        # The catalog retains public bibliographic metadata only, never user uploads or PDF passages.
        title = tidy(row['title'])
        text = '\n'.join(filter(None, (title, tidy(paper.get('discipline') or ''))))
        inputs[row['id']] = (text, sha256(text.encode('utf-8')).hexdigest())
    return inputs


def build_catalog_corpus(curated, encoder):
    inputs = catalog_inputs(curated)
    if not inputs:
        raise LocalIndexUnavailable('no_catalog_papers')
    vectors = encoder.encode([text for text, _ in inputs.values()])
    if vectors.shape != (len(inputs), DIMENSION):
        raise ValueError('Unexpected catalog vector shape.')
    return {key: {'sha256': digest, 'title_at': i, 'windows': [], 'citations': []}
            for i, (key, (_, digest)) in enumerate(inputs.items())}, vectors


def catalog_semantic_matches(database, curated, eligible_ids, query):
    if current_app.config.get('LOCAL_PAPER_SEMANTIC_ENABLED', True) is not True:
        return []
    path = Path(current_app.config.get('LOCAL_PAPER_CATALOG_SEMANTIC_INDEX', database.parent / CATALOG_INDEX_FILENAME))
    data, vectors = load_index_file(path, recipe=CATALOG_RECIPE)
    documents = data['documents']
    if ({key: digest for key, (_, digest) in catalog_inputs(curated).items()}
            != {key: row['sha256'] for key, row in documents.items()}):
        raise LocalIndexUnavailable('catalog_index_stale')
    model_dir, stamp = configured_index_model(data)
    query_vector = encode_local(model_dir, stamp, [QUERY_PREFIX + tidy(query)])[0]
    scores = query_vector @ vectors.T
    ranked = sorted(((float(scores[documents[key]['title_at']]), key) for key in eligible_ids.intersection(documents)),
                    key=lambda item: (-item[0], item[1]))
    floor = max(MIN_SCORE, ranked[0][0] - .08) if ranked else MIN_SCORE
    return [key for score, key in ranked[:MAX_RESULTS] if score >= floor]

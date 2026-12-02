"""Build an offline BGE index for reference papers, their body blocks, or public catalog metadata."""

import argparse
from pathlib import Path
import sys

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from scripts.evaluate_local_paper_embeddings import LocalEncoder
from scripts.evaluate_writing_references import isolated_catalog
from services.knowledge_papers import DEFAULT_ROOT
from services.local_paper_catalog_embeddings import CATALOG_INDEX_FILENAME, CATALOG_RECIPE, build_catalog_corpus
from services.local_paper_embeddings import DEFAULT_MODEL, INDEX_FILENAME, RECIPE, build_corpus, bundle_fingerprints, model_stamp, read_index, save_index
from services.paper_reference_index import PaperReferenceIndex
from services.writing_body_evidence import BODY_INDEX_FILENAME, BODY_RECIPE, build_body_corpus


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, default=BACKEND / 'instance/paper_references.sqlite3')
    parser.add_argument('--paper-dir', type=Path, default=DEFAULT_ROOT)
    parser.add_argument('--model-dir', type=Path, default=DEFAULT_MODEL)
    parser.add_argument('--output', type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--catalog', action='store_true', help='Index public titles and disciplines, not PDF references.')
    modes.add_argument('--body', action='store_true', help='Index locatable PDF prose blocks for writing evidence.')
    parser.add_argument('--threads', type=int, default=6, choices=range(1, 13))
    args = parser.parse_args()
    database, model_dir = args.database.resolve(), args.model_dir.resolve()
    name, recipe, noun, contents = (
        (CATALOG_INDEX_FILENAME, CATALOG_RECIPE, 'catalog records', 'title/discipline') if args.catalog else
        (BODY_INDEX_FILENAME, BODY_RECIPE, 'PDFs', 'body/title') if args.body else
        (INDEX_FILENAME, RECIPE, 'PDFs', 'title/abstract'))
    output = (args.output or database.parent / name).resolve()
    if output.suffix.lower() != '.npz':
        parser.error('The derived local index must be a .npz file.')
    if output.name.lower() in {INDEX_FILENAME, CATALOG_INDEX_FILENAME, BODY_INDEX_FILENAME} - {name}:
        parser.error('The reference, body and title catalog indexes must use separate files.')
    stamp = model_stamp(model_dir)
    fingerprints = bundle_fingerprints(model_dir, stamp)
    encoder = LocalEncoder(model_dir, args.threads)
    with isolated_catalog(database, args.paper_dir, output.parent):
        index = PaperReferenceIndex()
        docs, vectors = (build_catalog_corpus(index.curated_papers(), encoder) if args.catalog else
                         build_body_corpus(index, encoder) if args.body else build_corpus(index, encoder))
    if model_stamp(model_dir) != stamp:
        raise RuntimeError('Model files changed during indexing; nothing was published.')
    save_index(output, docs, vectors, fingerprints, recipe=recipe)
    stat = output.stat()
    read_index(output, stat.st_mtime_ns, stat.st_size, recipe=recipe)
    print(f'{len(docs)} {noun}; {len(vectors)} {contents} vectors; on-device only')
    print('Local index:', output)


if __name__ == '__main__':
    main()

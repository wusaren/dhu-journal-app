"""Read previously indexed academic papers on loopback only, with per-packet checkpoints."""
import argparse
import sys
from pathlib import Path

from flask import Flask

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from services.local_outline_model import outline_model_destination
from services.paper_reference_index import PaperReferenceIndex
from services.reference_reading import local_reader, read_one


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--paper-id')
    p.add_argument('--limit', type=int, default=1, help='Maximum number of pending papers')
    p.add_argument('--max-batches', type=int, help='Maximum model calls this run, across all papers')
    args = p.parse_args()
    if args.limit < 1 or (args.max_batches is not None and args.max_batches < 1):
        p.error('limits must be positive')
    app = Flask(__name__)
    import os
    app.config.update(LOCAL_OUTLINE_MODEL_URL=os.getenv('LOCAL_OUTLINE_MODEL_URL','http://127.0.0.1:11557/v1'),
                      LOCAL_OUTLINE_MODEL=os.getenv('LOCAL_OUTLINE_MODEL','qwen3-4b-outline'))
    with app.app_context():
        dest = outline_model_destination()
        if not dest:
            raise ValueError('Configure a valid loopback model')
        store = PaperReferenceIndex()
        active = {p['id'] for p in store.curated_papers()}
        with store.connect() as db:
            rows = db.execute('''SELECT s.document_id,s.sha256 FROM reference_structure_v1 s JOIN reference_pdf_sources p
                USING(document_id,sha256) WHERE s.read_state='pending' ORDER BY p.page_count,s.document_id''').fetchall()
        selected = [(k,d) for k,d in rows if k in active and (not args.paper_id or k==args.paper_id)]
        if not selected:
            print('No matching active paper pending.')
        remaining = args.max_batches
        for key,digest in selected[:args.limit]:
            state, count = read_one(store,key,digest,lambda pack:local_reader(dest,pack),remaining)
            print(key,state,'new verified batches:',count,flush=True)
            if remaining is not None:
                remaining -= count
                if not remaining:
                    break


if __name__=='__main__':
    main()

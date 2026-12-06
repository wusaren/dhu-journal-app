"""Back up and migrate only the configured reference catalog, never uploaded student drafts."""
import argparse
from pathlib import Path
import sys

from flask import Flask

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.link_reference_pdfs import backup_database
from services.paper_reference_index import PaperReferenceIndex, reference_database_path
from services.reference_structure import store_structure


PRIOR = {
    '本科选文·仅本地教学检索': '本科选文·结构分析与确认后的模型参考',
    '2026-11-29 user-provided Nankai PDFs for the local knowledge catalog; in-system indexing and local reference only; no original downloads or external model excerpts.': '用户提供南开论文·结构分析与确认后的模型参考',
    '2026-11-29 reviewed public degree PDFs requested for the local catalog. No original downloads or external model excerpts.': '已审核学位论文·结构分析与确认后的模型参考',
}


def migrate():
    database = reference_database_path()
    if not database.is_file():
        raise ValueError('Reference database is missing')
    print('Verified backup:', backup_database(database), flush=True)
    store = PaperReferenceIndex()
    keys = {r['id'] for r in store.curated_papers()}
    changed = linked = 0
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        for key, digest in db.execute('SELECT document_id,sha256 FROM reference_pdf_sources').fetchall():
            if key not in keys:
                continue
            for old, new in PRIOR.items():
                changed += db.execute('''UPDATE reference_notice_pdf_permissions SET authorization_ref=?,model_excerpts=1
                    WHERE document_id=? AND sha256=? AND authorization_ref=? AND model_excerpts=0''',
                    (new,key,digest,old)).rowcount
            if not db.execute('SELECT 1 FROM reference_structure_v1 WHERE document_id=? AND sha256=?',(key,digest)).fetchone():
                store_structure(db,key,digest)
                linked += 1
    print('Updated excerpt policies:',changed,'; initialized structures:',linked)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', required=True)
    parser.parse_args()
    with Flask(__name__).app_context():
        migrate()

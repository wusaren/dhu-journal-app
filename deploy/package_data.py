"""Export the active knowledge base and local model assets, never journal or user history."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import tarfile
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
INSTANCE = ROOT / "backend/instance"
SERVICES = ROOT / "backend/services"


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def checked(path, root):
    if not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"Missing or unsafe source: {path.name}")
    return path


def snapshot(src, dst):
    with closing(sqlite3.connect(checked(src, INSTANCE).as_uri() + "?mode=ro", uri=True)) as a:
        with closing(sqlite3.connect(dst)) as b:
            a.backup(b)


def trim_references(path):
    # Only operate on a fresh backup. The application's catalog defaults to excluding open English papers.
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA secure_delete=ON")
        inactive = "SELECT id FROM reference_open_publication"
        db.execute(f"DELETE FROM reference_fts WHERE rowid IN (SELECT id FROM reference_chunks WHERE document_id IN ({inactive}))")
        for table in ("chunks", "vectors", "pdf_sources", "notice_pdf_permissions", "outcome_reviews", "structure_v1", "chapter_profiles_v1"):
            db.execute(f"DELETE FROM reference_{table} WHERE document_id IN ({inactive})")
        for table in ("documents", "pdf_catalog", "cohort_metadata"):
            db.execute(f"DELETE FROM reference_{table} WHERE id IN ({inactive})")
        db.execute("DELETE FROM reference_open_publication")
        db.execute("DELETE FROM reference_read_batches")
        db.execute("UPDATE reference_outcome_reviews SET reviewer_scope='catalog-import'")
        db.commit()
        db.execute("VACUUM")
        if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise ValueError("Exported reference database failed integrity check")
        return list(db.execute("SELECT sha256,size FROM reference_pdf_sources ORDER BY sha256"))


def resources(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))["resources"]


def paper_blob(folder, sha, suffix, size):
    if not re.fullmatch("[0-9a-f]{64}", sha):
        raise ValueError("Invalid content hash")
    path = checked(folder / (sha + suffix), INSTANCE)
    if path.stat().st_size != size or digest(path) != sha:
        raise ValueError(f"Knowledge original mismatch: {sha[:12]}")
    return path


def model_assets(folder):
    names = ("model.safetensors", "config.json", "special_tokens_map.json", "tokenizer.json",
             "tokenizer_config.json", "vocab.txt", "1_Pooling/config.json", "modules.json",
             "sentence_bert_config.json", "config_sentence_transformers.json")
    for required in ("model.safetensors", "config.json", "vocab.txt"):
        checked(folder / required, ROOT / "backend")
    for name in names:
        if (folder / name).exists():
            yield checked(folder / name, ROOT / "backend"), name


def build(out):
    out.mkdir(parents=True, exist_ok=False)
    bundle = out / "knowledge-and-models.tar"
    partial = bundle.with_suffix(".tar.partial")
    count = 0
    with TemporaryDirectory(dir=out) as work, tarfile.open(partial, "x") as tar:
        def add(path, target):
            nonlocal count
            info = tar.gettarinfo(str(path), arcname="data/" + target)
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            info.mode = 0o600
            if not info.isfile():
                raise ValueError("Only regular files may be exported")
            with path.open("rb") as stream:
                tar.addfile(info, stream)
            count += 1

        tmp = Path(work)
        refs = "paper_references.sqlite3"
        snapshot(INSTANCE / refs, tmp / refs)
        pdfs = trim_references(tmp / refs)
        add(tmp / refs, "instance/" + refs)
        archive = INSTANCE / "excellent_papers"
        for name in ("resources.json", "catalog_visibility.json"):
            add(checked(archive / name, INSTANCE), "instance/excellent_papers/" + name)
        for sha, size in pdfs:
            p = paper_blob(archive / "pdf", sha, ".pdf", size)
            add(p, "instance/excellent_papers/pdf/" + p.name)
        for row in resources(archive / "resources.json"):
            if not row["size"] and not row.get("filename"):
                continue
            if row["file_type"] != "CAJ":
                raise ValueError("Unknown archive original type")
            p = paper_blob(archive / "sources", row["sha256"], ".caj", row["size"])
            add(p, "instance/excellent_papers/sources/" + p.name)
        for name, table in (("paper_knowledge", "documents"), ("term_knowledge", "resources")):
            dest = tmp / (name + ".sqlite3")
            snapshot(INSTANCE / name / "index.sqlite3", dest)
            add(dest, f"instance/{name}/index.sqlite3")
            with closing(sqlite3.connect(dest)) as conn:
                for metadata, in conn.execute("SELECT metadata FROM " + table):
                    row = json.loads(metadata)
                    p = paper_blob(INSTANCE/name/"sources", row["sha256"], Path(row["filename"]).suffix.lower(), row["size"])
                    add(p, f"instance/{name}/sources/{p.name}")
        for name in ("reference_body_semantic_local", "reference_catalog_semantic_local", "reference_semantic_local"):
            p = checked(INSTANCE / (name + ".npz"), INSTANCE)
            add(p, "instance/" + p.name)
        for folder, target in [(INSTANCE/"models/bge-small-zh-v1.5", "instance/models/bge-small-zh-v1.5"),
                               (SERVICES/".term-models/scibert", "term/scibert"),
                               (SERVICES/"all-MiniLM-L6-v2", "term/mini"),
                               (SERVICES/"spanner/roberta-cnki-mlm", "term/roberta"),
                               (SERVICES/"spanner/text2vec-base-chinese", "term/text2vec")]:
            for p, name in model_assets(folder):
                add(p, target + "/" + name)
        for name in ("sner_terms.ckpt", "computer_science_idf.json"):
            add(checked(SERVICES/"spanner"/name, SERVICES), "term/" + name)
    with tarfile.open(partial) as tar:
        names = tar.getnames()
        if len(names) != count or len(set(names)) != count:
            raise ValueError("Archive member count or uniqueness check failed")
    partial.rename(bundle)
    (out/"SHA256SUMS").write_bytes(f"{digest(bundle)}  {bundle.name}\n".encode("ascii"))
    print(f"Verified {len(pdfs)} active PDFs, {count} files, {bundle.stat().st_size:,} bytes: {bundle}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path, help="New directory inside .release")
    output = parser.parse_args().output.absolute().resolve()
    if output == ROOT/".release" or not output.is_relative_to(ROOT/".release"):
        parser.error("Use a new child directory of .release")
    build(output)

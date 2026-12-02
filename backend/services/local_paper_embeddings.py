"""A version-bound, on-device BGE index for the public reference catalog only."""

from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from threading import Lock, Thread
from time import monotonic
from zipfile import BadZipFile, ZipFile

from flask import current_app
from services.knowledge_papers import file_hash
from services.writing_evidence import tidy


MODEL_ID = 'BAAI/bge-small-zh-v1.5'
MODEL_REVISION = '7999e1d3359715c523056ef9478215996d62a620'
WEIGHTS_SHA256 = '354763b9b1357bc9c44f62c6be2276321081ed2567773608c0d0785b61d5a026'
DEFAULT_MODEL = Path(__file__).resolve().parents[1] / 'instance/models/bge-small-zh-v1.5'
INDEX_FILENAME = 'reference_semantic_local.npz'
DIMENSION = 512
RECIPE = 'bge-zh-title-abstract-v1'
SEMANTIC_MIN = .45
LEXICAL_BONUS = .025
ABSTRACT = re.compile(r'^(摘\s*要|abstract)\s* · 第([0-9]+)页', re.I)
QUERY_PREFIX = '为这个句子生成表示以用于检索相关文章：'
MODEL_FILES = ('config.json', 'tokenizer.json', 'tokenizer_config.json', 'special_tokens_map.json', 'vocab.txt', 'model.safetensors')
ENCODER_LOCK = Lock()
REFERENCE_VECTOR_LIMIT = 2048
PREWARM_LOCK = Lock()
PREWARM_RETRY_SECONDS = 60


class LocalIndexUnavailable(ValueError):
    pass


class LocalBgeEncoder:
    def __init__(self, model_dir):
        if file_hash(model_dir / 'model.safetensors') != WEIGHTS_SHA256:
            raise ValueError('The local BGE weights do not match the recorded revision.')
        import torch
        from transformers import AutoModel, AutoTokenizer

        self.torch = torch
        self.tokenizer = AutoTokenizer.from_pretrained(str(model_dir), local_files_only=True, trust_remote_code=False)
        self.model = AutoModel.from_pretrained(str(model_dir), local_files_only=True, trust_remote_code=False, use_safetensors=True).eval()

    def encode(self, texts, *, max_length=384):
        import numpy as np

        outputs = []
        for start in range(0, len(texts), 12):
            batch = self.tokenizer(texts[start:start + 12], padding=True, truncation=True, max_length=max_length, return_tensors='pt')
            with self.torch.inference_mode():
                hidden = self.model(**batch).last_hidden_state[:, 0]
                outputs.append(self.torch.nn.functional.normalize(hidden, p=2, dim=1).cpu().numpy())
        return np.concatenate(outputs, axis=0)


def active_pdfs(store):
    rows = store.curated_papers()
    states = store.states(rows)
    return {row['id']: {'title': row['title'], 'sha256': states[row['id']]['reference_pdf']['sha256']}
            for row in rows if states.get(row['id'], {}).get('reference_pdf')}


def build_corpus(store, encoder):
    texts, documents = [], {}
    for key, active in active_pdfs(store).items():
        detail = store.get(1, key)
        if detail['sha256'] != active['sha256']:
            raise LocalIndexUnavailable('index_stale')
        title = tidy(active['title'])
        title_at = len(texts)
        texts.append(title)
        abstracts = []
        for chunk in detail['chunks']:
            match = ABSTRACT.match(chunk['section'])
            if match and int(match.group(2)) <= 9 and len(tidy(chunk['text'])) >= 100:
                abstracts.append((match.group(1).lower() == 'abstract', chunk))
        windows, citations = [], []
        for _, chunk in sorted(abstracts, key=lambda item: item[0])[:2]:
            passage = tidy(chunk['text'])
            for start in range(0, len(passage), 270):
                windows.append(len(texts))
                citations.append(chunk['citation_id'])
                texts.append(title + '\n' + passage[start:start + 330])
        documents[key] = {**active, 'title_at': title_at, 'windows': windows, 'citations': citations}
    if not texts:
        raise LocalIndexUnavailable('no_archived_pdfs')
    vectors = encoder.encode(texts)
    if vectors.shape != (len(texts), DIMENSION):
        raise ValueError('Unexpected local BGE vector shape.')
    return documents, vectors


def model_stamp(model_dir):
    return tuple((model_dir / name).stat().st_mtime_ns for name in MODEL_FILES)


@lru_cache(maxsize=2)
def bundle_fingerprints(model_dir, stamp):
    return {name: file_hash(model_dir / name) for name in MODEL_FILES}


def save_index(path, documents, vectors, fingerprints, *, recipe=RECIPE):
    import numpy as np

    data = {'recipe': recipe, 'model_revision': MODEL_REVISION, 'files': fingerprints, 'documents': documents}
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with NamedTemporaryFile(dir=path.parent, suffix='.tmp', delete=False) as stream:
            temp = Path(stream.name)
            np.savez_compressed(stream, vectors=np.asarray(vectors, dtype=np.float32), metadata=json.dumps(data, ensure_ascii=False))
        stamp = temp.stat()
        read_index(temp, stamp.st_mtime_ns, stamp.st_size, recipe=recipe)
        temp.replace(path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


@lru_cache(maxsize=4)
def read_index(path, mtime, size, *, recipe=RECIPE):
    import numpy as np

    try:
        with ZipFile(path) as archive:
            if size > 16 * 1024 * 1024 or set(archive.namelist()) != {'metadata.npy', 'vectors.npy'} or sum(row.file_size for row in archive.infolist()) > 20 * 1024 * 1024:
                raise ValueError('Unexpected local index size or entries.')
        with np.load(path, allow_pickle=False) as stored:
            data, vectors = json.loads(stored['metadata'].item()), stored['vectors']
        if (data['recipe'] != recipe or data['model_revision'] != MODEL_REVISION or data['files']['model.safetensors'] != WEIGHTS_SHA256
                or vectors.dtype != np.float32 or vectors.ndim != 2 or vectors.shape[1] != DIMENSION
                or not 1 <= len(vectors) <= 4096 or not np.isfinite(vectors).all()
                or not np.allclose(np.linalg.norm(vectors, axis=1), 1, atol=.003)):
            raise ValueError('Invalid index metadata or vectors.')
        ordinals = []
        for row in data['documents'].values():
            if len(row['windows']) != len(row['citations']):
                raise ValueError('Mismatched abstract passages.')
            ordinals.extend([row['title_at'], *row['windows']])
        if any(type(value) is not int for value in ordinals) or sorted(ordinals) != list(range(len(vectors))):
            raise ValueError('Invalid local vector ordinals.')
        vectors.flags.writeable = False
        return data, vectors
    except (OSError, ValueError, KeyError, TypeError, AttributeError, BadZipFile) as exc:
        raise LocalIndexUnavailable('index_invalid') from exc


@lru_cache(maxsize=1)
def _encoder(model_dir, stamp):
    return LocalBgeEncoder(model_dir)


def score_documents(documents, scores):
    result = {}
    for key, parts in documents.items():
        title = float(scores[parts['title_at']])
        if parts['windows']:
            abstract = max(float(scores[i]) for i in parts['windows'])
            result[key] = .4 * title + .6 * abstract
        else:
            result[key] = title
    return result


def _configured_index(database):
    if current_app.config.get('LOCAL_PAPER_SEMANTIC_ENABLED', True) is not True:
        raise LocalIndexUnavailable('disabled')
    path = Path(current_app.config.get('LOCAL_PAPER_SEMANTIC_INDEX', database.parent / INDEX_FILENAME))
    return load_index_file(path)


def load_index_file(path, *, recipe=RECIPE):
    path = path.resolve()
    if not path.is_file():
        raise LocalIndexUnavailable('index_missing')
    status = path.stat()
    return read_index(path, status.st_mtime_ns, status.st_size, recipe=recipe)


def configured_index_model(data):
    model_dir = Path(current_app.config.get('LOCAL_PAPER_EMBEDDING_MODEL', DEFAULT_MODEL)).resolve()
    if not model_dir.is_dir():
        raise LocalIndexUnavailable('model_missing')
    stamp = model_stamp(model_dir)
    if bundle_fingerprints(model_dir, stamp) != data['files']:
        raise LocalIndexUnavailable('model_changed')
    return model_dir, stamp


def load_local_semantics(store):
    data, vectors = _configured_index(store.database)
    documents = data['documents']
    if active_pdfs(store) != {key: {name: row[name] for name in ('title', 'sha256')} for key, row in documents.items()}:
        raise LocalIndexUnavailable('index_stale')
    model_dir, stamp = configured_index_model(data)
    return documents, vectors, model_dir, stamp


def encode_local(model_dir, stamp, texts):
    with ENCODER_LOCK:
        return _encoder(model_dir, stamp).encode(texts)


@dataclass
class _ReferencePrewarm:
    running: bool = False
    ready: bool = False
    retry_after: float = 0.0


def _warm_configured_reference_model():
    from services.paper_reference_index import reference_database_path

    # Resolve the configured index without constructing a store or opening its database.
    data, _ = _configured_index(reference_database_path())
    model_dir, stamp = configured_index_model(data)
    encode_local(model_dir, stamp, ['本地参考论文检索'])


def _finish_reference_prewarm(state, ready):
    with PREWARM_LOCK:
        state.running, state.ready = False, ready
        state.retry_after = 0.0 if ready else monotonic() + PREWARM_RETRY_SECONDS


def _run_reference_prewarm(app, state):
    ready = False
    try:
        with app.app_context():
            _warm_configured_reference_model()
        ready = True
    except Exception:
        app.logger.debug('Local reference model could not be prepared in the background')
    finally:
        _finish_reference_prewarm(state, ready)


def start_reference_model_prewarm():
    """Prepare the local model once per app run, without waiting or taking request data."""
    app = current_app._get_current_object()
    if (app.config.get('LOCAL_PAPER_SEMANTIC_ENABLED', True) is not True
            or app.config.get('LOCAL_PAPER_SEMANTIC_PREWARM', not app.testing) is not True):
        return False
    with PREWARM_LOCK:
        state = app.extensions.setdefault('paper_reference_prewarm', _ReferencePrewarm())
        if state.running or state.ready or monotonic() < state.retry_after:
            return False
        state.running = True
    try:
        Thread(target=_run_reference_prewarm, args=(app, state), name='local-reference-prewarm', daemon=True).start()
    except (RuntimeError, OSError):
        _finish_reference_prewarm(state, False)
        return False
    return True


@lru_cache(maxsize=1)
def _reference_vectors(model_dir, stamp):
    return OrderedDict()


def encode_reference_texts(model_dir, stamp, texts):
    """Reuse vectors for published corpus phrases only. Never pass user inputs here."""
    import numpy as np

    if not texts:
        return np.empty((0, DIMENSION), dtype=np.float32)
    with ENCODER_LOCK:
        cache = _reference_vectors(model_dir, stamp)
        needed, result = [], {}
        for text in dict.fromkeys(texts):
            if text in cache:
                result[text] = cache[text]
                cache.move_to_end(text)
            else:
                needed.append(text)
        if needed:
            for text, vector in zip(needed, _encoder(model_dir, stamp).encode(needed)):
                # Do not let a single retained row pin the full inference batch in memory.
                cache[text] = result[text] = vector.copy()
            while len(cache) > REFERENCE_VECTOR_LIMIT:
                cache.popitem(last=False)
        return np.stack([result[text] for text in texts])


def local_semantic_scores(store, positive_text):
    documents, vectors, model_dir, stamp = load_local_semantics(store)
    encoded = encode_local(model_dir, stamp, [QUERY_PREFIX + tidy(positive_text)])
    return {key: (score, documents[key]['sha256']) for key, score in score_documents(documents, encoded[0] @ vectors.T).items()}

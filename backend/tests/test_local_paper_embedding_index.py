"""Runtime index isolation, validation and fusion without running the model."""

from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest
from unittest.mock import Mock, patch

from flask import Flask, current_app, has_request_context
import numpy as np

from services.local_paper_catalog_embeddings import (
    CATALOG_INDEX_FILENAME, CATALOG_RECIPE, build_catalog_corpus, catalog_semantic_matches,
)
from services.local_paper_embeddings import (INDEX_FILENAME, WEIGHTS_SHA256, LocalIndexUnavailable, encode_local,
                                              encode_reference_texts, local_semantic_scores, read_index, save_index,
                                              start_reference_model_prewarm)
from services.writing_evidence_review import fused_shortlist


class LocalPaperEmbeddingIndexTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / 'temp')
        self.root = Path(self.temp.name)
        self.path = self.root / INDEX_FILENAME
        self.documents = {'archived': {'title': 'Artificial paper', 'sha256': 'a' * 64, 'title_at': 0, 'windows': [1], 'citations': ['K000000000000']}}
        self.files = {'model.safetensors': WEIGHTS_SHA256}

    def tearDown(self):
        self.temp.cleanup()

    def test_index_replacement_refuses_an_invalid_vector_without_overwriting(self):
        vectors = np.eye(512, dtype=np.float32)[:2]
        save_index(self.path, self.documents, vectors, self.files)
        original = self.path.read_bytes()
        with self.assertRaises(LocalIndexUnavailable):
            save_index(self.path, self.documents, np.zeros((2, 512)), self.files)
        self.assertEqual(self.path.read_bytes(), original)
        stat = self.path.stat()
        data, actual = read_index(self.path, stat.st_mtime_ns, stat.st_size)
        self.assertEqual(data['documents'], self.documents)
        self.assertFalse(actual.flags.writeable)

    def test_catalog_vectors_are_bound_to_title_and_discipline_and_not_reference_evidence(self):
        rows = [{'id': 'title-only', 'title': '多模态文本分析', 'paper': {'discipline': '软件工程', 'author': 'Unused'}},
                {'id': 'pdf', 'title': '人工文本检测论文', 'paper': {'discipline': '计算机技术'}}]
        enc = Mock()
        enc.encode.return_value = np.eye(512, dtype=np.float32)[:2]
        docs, vectors = build_catalog_corpus(rows, enc)
        enc.encode.assert_called_once_with(['多模态文本分析\n软件工程', '人工文本检测论文\n计算机技术'])
        self.assertTrue(all(not row['citations'] and not row['windows'] for row in docs.values()))
        path = self.root / CATALOG_INDEX_FILENAME
        save_index(path, docs, vectors, self.files, recipe=CATALOG_RECIPE)
        stat = path.stat()
        with self.assertRaises(LocalIndexUnavailable):
            read_index(path, stat.st_mtime_ns, stat.st_size)
        app = Flask(__name__)
        with app.app_context(), patch('services.local_paper_catalog_embeddings.configured_index_model', return_value=(self.root, (1,))), \
                patch('services.local_paper_catalog_embeddings.encode_local', return_value=vectors[:1]) as query:
            self.assertEqual(catalog_semantic_matches(self.path, rows, {'pdf', 'title-only'}, '同义查询'), ['title-only'])
            self.assertEqual(catalog_semantic_matches(self.path, rows, {'pdf'}, '同义查询'), [])
            changed = [{**rows[0], 'paper': {'discipline': '数据科学'}}, rows[1]]
            with self.assertRaisesRegex(LocalIndexUnavailable, 'catalog_index_stale'):
                catalog_semantic_matches(self.path, changed, {'title-only'}, '同义查询')
            self.assertEqual(query.call_count, 2)

    def test_a_changed_pdf_version_or_title_never_invokes_the_encoder(self):
        save_index(self.path, self.documents, np.eye(512, dtype=np.float32)[:2], self.files)
        app = Flask(__name__)
        app.config['LOCAL_PAPER_SEMANTIC_INDEX'] = self.path
        archive = type('SyntheticStore', (), {'database': self.root / 'references.sqlite3'})()
        with app.app_context(), patch('services.local_paper_embeddings._encoder') as encoder:
            for current in ({'title': 'Revised title', 'sha256': 'a' * 64}, {'title': 'Artificial paper', 'sha256': 'b' * 64}):
                with patch('services.local_paper_embeddings.active_pdfs', return_value={'archived': current}):
                    with self.assertRaisesRegex(LocalIndexUnavailable, 'index_stale'):
                        local_semantic_scores(archive, 'Synthetic request')
            encoder.assert_not_called()

    def test_fusion_adds_semantic_candidates_without_losing_first_keyword_result(self):
        scores = {'a': (.54, 'a'), 'b': (.61, 'b'), 'c': (.55, 'c'), 'd': (.50, 'd'), 'weak': (.40, 'e')}
        rows = fused_shortlist(['keyword'], scores)
        self.assertEqual(rows, [('b', 'semantic'), ('c', 'semantic'), ('a', 'semantic'), ('keyword', 'lexical')])
        self.assertEqual(fused_shortlist(['keyword'], {}), [('keyword', 'lexical')])

    def test_reference_vectors_reuse_rows_and_preserve_requested_order(self):
        with patch('services.local_paper_embeddings._encoder') as factory:
            encoder = factory.return_value
            encoder.encode.side_effect = lambda texts: np.array([[ord(text), 1] for text in texts], dtype=np.float32)
            first = encode_reference_texts(self.root, (1,), ['a', 'b', 'a'])
            first[1, 0] = -1
            second = encode_reference_texts(self.root, (1,), ['b', 'c', 'b'])
            np.testing.assert_array_equal(second, [[ord('b'), 1], [ord('c'), 1], [ord('b'), 1]])
            self.assertEqual([call.args[0] for call in encoder.encode.call_args_list], [['a', 'b'], ['c']])

    def test_reference_vector_limit_evicts_old_rows_and_the_model_stamp_invalidates_all(self):
        with patch('services.local_paper_embeddings.REFERENCE_VECTOR_LIMIT', 2), patch('services.local_paper_embeddings._encoder') as factory:
            encoder = factory.return_value
            encoder.encode.side_effect = lambda texts: np.ones((len(texts), 2), dtype=np.float32)
            encode_reference_texts(self.root, (1,), ['a', 'b', 'c'])
            encode_reference_texts(self.root, (1,), ['c'])
            encode_reference_texts(self.root, (1,), ['a'])
            encode_reference_texts(self.root, (2,), ['c', 'a'])
            self.assertEqual([call.args[0] for call in encoder.encode.call_args_list], [['a', 'b', 'c'], ['a'], ['c', 'a']])

    def test_private_queries_are_never_cached_by_the_reference_cache(self):
        with patch('services.local_paper_embeddings._encoder') as factory:
            encoder = factory.return_value
            encoder.encode.side_effect = lambda texts: np.ones((len(texts), 2), dtype=np.float32)
            encode_reference_texts(self.root, (1,), ['synthetic same text'])
            encode_local(self.root, (1,), ['synthetic same text'])
            encode_local(self.root, (1,), ['synthetic same text'])
            self.assertEqual([call.args[0] for call in encoder.encode.call_args_list], [['synthetic same text']] * 3)

    def test_prewarm_returns_while_worker_runs_and_is_single_flight(self):
        app = Flask(__name__)
        app.config.update(TESTING=True, LOCAL_PAPER_SEMANTIC_PREWARM=True)
        entered, release = Event(), Event()
        worker_context, workers = [], []

        def warm():
            worker_context.append((current_app._get_current_object(), has_request_context()))
            entered.set()
            release.wait(5)

        def thread(**kwargs):
            worker = Thread(**kwargs)
            workers.append(worker)
            return worker

        with app.test_request_context('/preview'), patch('services.local_paper_embeddings._warm_configured_reference_model', side_effect=warm), \
                patch('services.local_paper_embeddings.Thread', side_effect=thread):
            try:
                self.assertTrue(start_reference_model_prewarm())
                self.assertTrue(entered.wait(2))
                self.assertTrue(workers[0].is_alive())
                self.assertFalse(start_reference_model_prewarm())
                self.assertEqual(worker_context, [(app, False)])
            finally:
                release.set()
                for worker in workers:
                    worker.join(5)
            self.assertFalse(start_reference_model_prewarm())
            self.assertEqual(len(workers), 1)

    def test_prewarm_failure_cools_down_and_does_not_repeat_after_success(self):
        app = Flask(__name__)
        app.config.update(TESTING=True, LOCAL_PAPER_SEMANTIC_PREWARM=True)
        now = [100.0]

        def run_inline(**kwargs):
            worker = Mock()
            worker.start.side_effect = lambda: kwargs['target'](*kwargs['args'])
            return worker

        with app.app_context(), patch('services.local_paper_embeddings.Thread', side_effect=run_inline), \
                patch('services.local_paper_embeddings.monotonic', side_effect=lambda: now[0]), \
                patch('services.local_paper_embeddings._warm_configured_reference_model', side_effect=[LocalIndexUnavailable('index_missing'), None]) as warm:
            self.assertTrue(start_reference_model_prewarm())
            self.assertFalse(start_reference_model_prewarm())
            now[0] += 61
            self.assertTrue(start_reference_model_prewarm())
            self.assertFalse(start_reference_model_prewarm())
            self.assertEqual(warm.call_count, 2)

    def test_prewarm_can_be_disabled_and_thread_start_failure_is_harmless(self):
        app = Flask(__name__)
        app.config.update(TESTING=True)
        with app.app_context(), patch('services.local_paper_embeddings.Thread') as thread:
            self.assertFalse(start_reference_model_prewarm())
            app.config.update(LOCAL_PAPER_SEMANTIC_PREWARM=True, LOCAL_PAPER_SEMANTIC_ENABLED=False)
            self.assertFalse(start_reference_model_prewarm())
            thread.assert_not_called()
            app.config.update(LOCAL_PAPER_SEMANTIC_ENABLED=True)
            thread.return_value.start.side_effect = RuntimeError('synthetic thread failure')
            self.assertFalse(start_reference_model_prewarm())
            self.assertFalse(start_reference_model_prewarm())
            thread.assert_called_once()

    def test_warmup_only_encodes_fixed_text_without_opening_a_reference_database(self):
        from services.local_paper_embeddings import _warm_configured_reference_model

        app = Flask(__name__)
        database = self.root / 'not-created.sqlite3'
        app.config.update(PAPER_REFERENCE_DB=database, LOCAL_PAPER_SEMANTIC_INDEX=self.path)
        save_index(self.path, self.documents, np.eye(512, dtype=np.float32)[:2], self.files)
        with app.app_context(), patch('services.local_paper_embeddings.configured_index_model', return_value=(self.root, (1,))), \
                patch('services.local_paper_embeddings.encode_local') as encode, patch('services.paper_reference_index.PaperReferenceIndex') as store:
            _warm_configured_reference_model()
            encode.assert_called_once_with(self.root, (1,), ['本地参考论文检索'])
            store.assert_not_called()
        self.assertFalse(database.exists())


if __name__ == '__main__':
    unittest.main()

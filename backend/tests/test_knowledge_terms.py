"""Corpus-resource import and authenticated paging, using artificial local fixtures."""

import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from services.knowledge_terms import TermKnowledge, file_hash, install_term_resources


def source_files(root):
    terms = {'人工智能': {'df': 10, 'idf': 1.2}, '人工_智能': {'df': 8, 'idf': 1.4},
             '人工_智能_应用': {'df': 2, 'idf': 2.8}, '神经网络': {'df': 7, 'idf': 1.5},
             '100%安全': {'df': 1, 'idf': 3.0}, '100倍': {'df': 1, 'idf': 3.0}}
    idf, stops = root / 'idf.json', root / 'stopwords.txt'
    idf.write_text(json.dumps(terms, ensure_ascii=False), encoding='utf-8')
    stops.write_text('的\nand\n我们\n的\n\n', encoding='utf-8')
    return idf, stops


class TermResourceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / 'temp')
        self.root = Path(self.temp.name)
        self.idf, self.stops = source_files(self.root)
        self.store = TermKnowledge(self.root / 'index')

    def tearDown(self):
        self.temp.cleanup()

    def install(self, replace=False):
        return install_term_resources(self.store.root, self.idf, self.stops, replace)

    def test_unconfigured_read_creates_nothing(self):
        self.assertEqual(self.store.resources(), [])
        with self.assertRaises(ValueError):
            self.store.preview('computer-science-idf')
        self.assertFalse(self.store.root.exists())

    def test_import_counts_preserves_values_and_sources_and_is_idempotent(self):
        hashes = [file_hash(self.idf), file_hash(self.stops)]
        result = self.install()
        self.assertTrue(result['changed'])
        self.assertEqual([row['entry_count'] for row in result['resources']], [6, 3])
        self.assertFalse(self.install()['changed'])
        self.assertEqual([file_hash(self.idf), file_hash(self.stops)], hashes)
        page = self.store.preview('computer-science-idf', query='人工智能')
        self.assertEqual(page['pagination']['total'], 3)
        self.assertEqual(page['rows'][1][0:3], ['人工_智能', '8', '1.4'])
        self.assertEqual({row[0] for row in page['rows'][1:]}, {'人工智能', '人工_智能', '人工_智能_应用'})
        for resource in self.store.resources():
            row, path = self.store.asset(resource['id'])
            self.assertEqual(file_hash(path), row['sha256'])
            self.assertFalse(row['detector_linked'])
            self.assertEqual(row['content_index'], 'local_table')

    def test_pagination_and_literal_prefix_queries(self):
        self.install()
        first = self.store.preview('computer-science-idf', limit=2)
        second = self.store.preview('computer-science-idf', offset=2, limit=2)
        self.assertEqual(first['pagination']['total'], 6)
        self.assertFalse({r[0] for r in first['rows'][1:]} & {r[0] for r in second['rows'][1:]})
        self.assertEqual(self.store.preview('computer-science-idf', '100%')['rows'][1][0], '100%安全')
        self.assertEqual(self.store.preview('computer-science-idf', '100%')['pagination']['total'], 1)
        self.assertEqual(self.store.preview('computer-science-idf', "%' OR 1=1 --")['pagination']['total'], 0)
        self.assertEqual(self.store.preview('corpus-stopwords', '我')['rows'], [['停用词（原文）'], ['我们']])

    def test_invalid_parameters_are_rejected(self):
        self.install()
        for values in ({'query': 'x' * 101}, {'query': '_'}, {'offset': -1}, {'limit': 0}, {'limit': 101}):
            with self.assertRaises(ValueError):
                self.store.preview('computer-science-idf', **values)
        with self.assertRaises(ValueError):
            self.store.preview('../../other')

    def test_legacy_personal_source_is_neutral_in_all_public_views(self):
        from contextlib import closing
        import sqlite3
        self.install()
        with closing(sqlite3.connect(str(self.store.database))) as database, database:
            for row in self.store.resources():
                row['source'] = '用户提供的同门研究资源'
                database.execute('UPDATE resources SET metadata=? WHERE id=?',
                    (json.dumps(row, ensure_ascii=False), row['id']))
        for row in self.store.resources():
            self.assertEqual(row['source'], '领域语料资源')
            self.assertEqual(self.store.preview(row['id'])['resource']['source'], '领域语料资源')
            self.assertEqual(self.store.asset(row['id'])[0]['source'], '领域语料资源')

    def test_invalid_import_does_not_replace_working_index(self):
        self.install()
        old = file_hash(self.store.database)
        self.idf.write_text('{"坏词项":{"df":true,"idf":NaN}}', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.install(replace=True)
        self.assertEqual(file_hash(self.store.database), old)
        self.assertEqual(self.store.preview('computer-science-idf')['pagination']['total'], 6)

    def test_replacement_is_explicit_backed_up_and_corruption_is_detected(self):
        self.install()
        self.stops.write_text('的\nand\n我们\n但是\n', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.install()
        self.assertTrue(self.install(replace=True)['changed'])
        self.assertEqual(len(list(self.store.root.glob('index-before-*.sqlite3'))), 1)
        row, path = self.store.asset('corpus-stopwords')
        path.write_bytes(b'changed local fixture')
        with self.assertRaises(ValueError):
            self.store.asset(row['id'])


class TermResourceRouteTests(unittest.TestCase):
    def setUp(self):
        from tests.test_knowledge_catalog import KnowledgeTests
        KnowledgeTests.setUp(self)
        self.idf, self.stops = source_files(self.root)
        install_term_resources(self.root / 'term_sources', self.idf, self.stops)

    def tearDown(self):
        from tests.test_knowledge_catalog import KnowledgeTests
        KnowledgeTests.tearDown(self)

    def test_real_resources_are_visible_but_not_school_search_or_detector_rules(self):
        self.client.get('/login/2')
        data = self.client.get('/api/knowledge/resources?category=terms').json['data']
        self.assertEqual(data['total'], 2)
        self.assertEqual(data['counts']['terms'], 2)
        self.assertEqual(data['indexed_resources'], 0)
        self.assertFalse(data['detector_linked'])
        self.assertEqual(self.client.get('/api/knowledge/search?q=人工智能').json['data']['status'], 'not_indexed')
        page = self.client.get('/api/knowledge/resources/computer-science-idf?q=人工智能&limit=2').json['data']
        self.assertEqual(page['pagination']['total'], 3)
        self.assertEqual(len(page['rows']), 3)

    def test_download_is_original_and_requires_login_and_builtins_cannot_be_removed(self):
        with self.client.get('/api/knowledge/resources/computer-science-idf/download') as response:
            self.assertEqual(response.status_code, 200)
            self.assertEqual(hashlib.sha256(response.data).hexdigest(), file_hash(self.idf))
        self.assertEqual(self.client.delete('/api/knowledge/resources/computer-science-idf').status_code, 404)
        anonymous = self.app.test_client()
        for path in ('/api/knowledge/resources/computer-science-idf', '/api/knowledge/resources/corpus-stopwords/download'):
            self.assertNotEqual(anonymous.get(path).status_code, 200)

    def test_invalid_pagination_returns_json_bad_request(self):
        for query in ('limit=0', 'limit=101', 'offset=-1', 'offset=bad', 'q=' + 'x' * 101):
            response = self.client.get('/api/knowledge/resources/computer-science-idf?' + query)
            self.assertEqual(response.status_code, 400)
            self.assertTrue(response.is_json)


if __name__ == '__main__':
    unittest.main()

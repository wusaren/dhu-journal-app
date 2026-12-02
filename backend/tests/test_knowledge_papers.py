"""Thesis archiving and authenticated browsing with artificial CAJ fixtures only."""

import json
from pathlib import Path
import tempfile
import unittest

from services.knowledge_papers import NOTICE_URL, PaperResources, install_paper_resources
from services.knowledge_terms import file_hash


def paper_files(root):
    entries = []
    for index in range(2):
        filename = 'thesis-' + str(index) + '.caj'
        (root / filename).write_bytes(b'KDH 2.00 Copyright(C) artificial fixture ' + bytes([index]))
        entries.append({'id': 'dhu-master-2025-test-' + str(index), 'filename': filename,
            'title': '人工测试论文' + str(index), 'author': '测试作者' + str(index), 'discipline': '电子信息'})
    return entries


class PaperResourceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / 'temp')
        self.root = Path(self.temp.name)
        self.entries = paper_files(self.root)
        self.store = PaperResources(self.root / 'papers')

    def tearDown(self):
        self.temp.cleanup()

    def install(self, replace=False):
        return install_paper_resources(self.store.root, self.root, self.entries, replace)

    def test_unconfigured_read_does_not_create_files(self):
        self.assertEqual(self.store.resources(), [])
        with self.assertRaises(ValueError):
            self.store.preview('missing')
        self.assertFalse(self.store.root.exists())

    def test_archive_is_idempotent_preserves_originals_and_does_not_claim_fulltext(self):
        hashes = [file_hash(self.root / entry['filename']) for entry in self.entries]
        self.assertTrue(self.install()['changed'])
        before = file_hash(self.store.manifest)
        self.assertFalse(self.install()['changed'])
        self.assertEqual(file_hash(self.store.manifest), before)
        self.assertEqual([file_hash(self.root / entry['filename']) for entry in self.entries], hashes)
        for row in self.store.resources():
            preview = self.store.preview(row['id'])
            self.assertEqual(preview['kind'], 'paper')
            self.assertEqual(preview['text'], '')
            self.assertEqual(row['content_index'], 'catalog_only')
            self.assertFalse(row['detector_linked'])
            self.assertEqual(row['paper']['selection_status'], '公示名单收录')
            self.assertEqual(row['paper']['selection_url'], NOTICE_URL)
            self.assertNotIn(str(self.root), json.dumps(row, ensure_ascii=False))
            _, asset = self.store.asset(row['id'])
            self.assertEqual(file_hash(asset), row['sha256'])

    def test_invalid_manifest_rejects_duplicates_missing_fields_and_path_escape(self):
        self.install()
        original = file_hash(self.store.manifest)
        for entries in ([], [self.entries[0], self.entries[0]], [{**self.entries[0], 'author': ''}],
                        [{**self.entries[0], 'filename': '../outside.caj'}],
                        [{**self.entries[0], 'filename': 'C:\\outside.caj'}],
                        [{**self.entries[0], 'id': '../../escape'}]):
            with self.assertRaises(ValueError):
                install_paper_resources(self.store.root, self.root, entries, replace=True)
            self.assertEqual(file_hash(self.store.manifest), original)

    def test_invalid_original_never_replaces_existing_manifest(self):
        self.install()
        original = file_hash(self.store.manifest)
        for content in (b'', b'not a CAJ original', b'%PDF-1.7 different format'):
            (self.root / self.entries[0]['filename']).write_bytes(content)
            with self.assertRaises(ValueError):
                self.install(replace=True)
            self.assertEqual(file_hash(self.store.manifest), original)

    def test_replacement_requires_explicit_flag_and_keeps_backup(self):
        self.install()
        original = self.store.manifest.read_bytes()
        self.entries[0]['title'] = '人工测试论文修订'
        with self.assertRaises(ValueError):
            self.install()
        self.assertTrue(self.install(replace=True)['changed'])
        backups = list(self.store.root.glob('resources-before-*.json'))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), original)

    def test_corrupt_or_missing_copy_is_not_served(self):
        self.install()
        row, path = self.store.asset(self.entries[0]['id'])
        path.write_bytes(b'changed archive fixture')
        with self.assertRaises(ValueError):
            self.store.asset(row['id'])
        with self.assertRaises(ValueError):
            self.install()


class PaperResourceRouteTests(unittest.TestCase):
    def setUp(self):
        from tests.test_knowledge_catalog import KnowledgeTests
        KnowledgeTests.setUp(self)
        self.entries = paper_files(self.root)
        install_paper_resources(self.root / 'paper_sources', self.root, self.entries)

    def tearDown(self):
        from tests.test_knowledge_catalog import KnowledgeTests
        KnowledgeTests.tearDown(self)

    def test_catalog_filter_author_search_and_pagination_use_real_metadata_only(self):
        self.client.get('/login/2')
        data = self.client.get('/api/knowledge/resources?category=templates&kind=excellent_paper&limit=1').json['data']
        self.assertEqual(data['total'], 2)
        self.assertEqual(len(data['items']), 1)
        self.assertEqual(data['indexed_resources'], 0)
        self.assertFalse(data['detector_linked'])
        self.assertFalse(data['can_manage'])
        second = self.client.get('/api/knowledge/resources?category=templates&kind=excellent_paper&offset=1&limit=1').json['data']
        self.assertNotEqual(data['items'][0]['id'], second['items'][0]['id'])
        found = self.client.get('/api/knowledge/resources?category=templates&q=测试作者1').json['data']
        self.assertEqual(found['total'], 1)
        self.assertEqual(found['items'][0]['paper']['author'], '测试作者1')

    def test_preview_and_original_download_are_authenticated_and_readonly(self):
        key = self.entries[0]['id']
        preview = self.client.get('/api/knowledge/resources/' + key).json['data']
        self.assertEqual(preview['kind'], 'paper')
        self.assertEqual(preview['resource']['file_type'], 'CAJ')
        with self.client.get('/api/knowledge/resources/' + key + '/download') as response:
            self.assertEqual(response.data, (self.root / self.entries[0]['filename']).read_bytes())
            self.assertEqual(response.headers['X-Content-Type-Options'], 'nosniff')
            self.assertEqual(response.headers['Cache-Control'], 'private, no-store')
        self.assertEqual(self.client.delete('/api/knowledge/resources/' + key).status_code, 404)
        anonymous = self.app.test_client()
        for url in ('/api/knowledge/resources', '/api/knowledge/resources/' + key,
                    '/api/knowledge/resources/' + key + '/download'):
            self.assertNotEqual(anonymous.get(url).status_code, 200)

    def test_year_and_format_filters_are_actual_metadata_not_upload_dates(self):
        from tests.test_knowledge_catalog import KnowledgeTests
        response = KnowledgeTests.upload(self, name='unclassified.pdf', content=b'%PDF-1.7 artificial metadata fixture',
            category='templates', kind='excellent_paper', title='Uploaded without selection year')
        self.assertEqual(response.status_code, 201)
        key = response.json['data']['id']
        base = '/api/knowledge/resources?category=templates&kind=excellent_paper'
        data = self.client.get(base).json['data']
        self.assertEqual(data['total'], 3)
        self.assertEqual(data['paper_filters'], {'years': [2025], 'file_types': ['CAJ', 'PDF']})
        self.assertEqual(self.client.get(base + '&year=2025').json['data']['total'], 2)
        self.assertEqual(self.client.get(base + '&year=2026').json['data']['total'], 0)
        pdfs = self.client.get(base + '&file_type=pdf').json['data']
        self.assertEqual([row['id'] for row in pdfs['items']], [key])
        self.assertEqual(pdfs['paper_filters']['years'], [2025], 'Facets do not shrink with a filter')
        self.assertEqual(self.client.get(base + '&year=2025&file_type=PDF').json['data']['total'], 0)

    def test_facets_and_results_never_disclose_another_accounts_private_upload(self):
        from tests.test_knowledge_catalog import KnowledgeTests
        KnowledgeTests.upload(self, name='private.md', content=b'Private artificial paper',
            category='templates', kind='excellent_paper', title='Private metadata')
        self.client.get('/login/2')
        data = self.client.get('/api/knowledge/resources?category=templates&kind=excellent_paper').json['data']
        self.assertEqual(data['total'], 2)
        self.assertEqual(data['paper_filters']['file_types'], ['CAJ'])
        self.assertFalse(any(row['title'] == 'Private metadata' for row in data['items']))

    def test_pagination_across_manifest_and_shared_upload_keeps_every_visible_paper(self):
        from tests.test_knowledge_catalog import KnowledgeTests
        for index in range(3):
            response = KnowledgeTests.upload(self, shared=True, name=f'paper-{index}.txt', content=b'Artificial shared paper',
                category='templates', kind='excellent_paper', title=f'Shared paper {index}')
            self.assertEqual(response.status_code, 201)
        self.client.get('/login/2')
        base = '/api/knowledge/resources?category=templates&kind=excellent_paper&limit=2'
        ids = []
        for offset, size in ((0, 2), (2, 2), (4, 1)):
            data = self.client.get(base + f'&offset={offset}').json['data']
            self.assertEqual(data['total'], 5); self.assertEqual(len(data['items']), size)
            ids.extend(row['id'] for row in data['items'])
        self.assertEqual(len(set(ids)), 5)
        self.assertEqual(self.client.get(base + '&offset=20').json['data']['items'], [])

    def test_paper_filter_validation_and_explicit_author_search(self):
        base = '/api/knowledge/resources?category=templates&kind=excellent_paper'
        for extra in ('&year=20', '&year=9999', '&year=２０２５', '&year=2025%20OR%201=1', '&file_type=EXE'):
            self.assertEqual(self.client.get(base + extra).status_code, 400, extra)
        for url in ('/api/knowledge/resources?year=2025', '/api/knowledge/resources?category=terms&file_type=TXT'):
            self.assertEqual(self.client.get(url).status_code, 400)
        manifest = self.root / 'paper_sources/resources.json'
        payload = json.loads(manifest.read_text(encoding='utf-8'))
        payload['resources'][0]['description'] = 'No author or discipline in this description'
        manifest.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
        for query in ('测试作者0', '电子信息'):
            data = self.client.get('/api/knowledge/resources', query_string={'category': 'templates', 'kind': 'excellent_paper', 'q': query}).json['data']
            self.assertGreaterEqual(data['total'], 1)

    def test_papers_are_not_silently_included_in_school_rule_search(self):
        self.assertEqual(self.client.get('/api/knowledge/search?q=人工测试论文').json['data']['status'], 'not_indexed')
        from agent.knowledge_search import install_documents
        from tests.test_knowledge_search import fixtures
        install_documents(self.root / 'school_sources', fixtures())
        data = self.client.get('/api/knowledge/resources?category=templates').json['data']
        self.assertEqual(data['indexed_resources'], 2)
        hits = self.client.get('/api/knowledge/search?q=摘要').json['data']['matches']
        self.assertTrue(all(hit['resource_id'] in {'school-template', 'school-requirements'} for hit in hits))


if __name__ == '__main__':
    unittest.main()

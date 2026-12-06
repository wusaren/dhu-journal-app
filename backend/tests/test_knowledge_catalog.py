"""Knowledge document catalog tests. No production DB, model, or detector calls."""

from io import BytesIO
from pathlib import Path
from hashlib import sha256
import tempfile
import unittest
from unittest.mock import patch

from flask import Flask, g
from flask_security import Security
from flask_security.utils import login_user
from blueprints.knowledge import knowledge_bp
from models import Role, User, db, user_datastore
from services.knowledge_catalog import KnowledgeCatalog, builtin_resource


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / 'temp')
        self.root = Path(self.temp.name)
        self.app = Flask(__name__)
        self.app.config.update(TESTING=True, SECRET_KEY='test', SECURITY_PASSWORD_SALT='test',
            SQLALCHEMY_DATABASE_URI='sqlite://', WTF_CSRF_ENABLED=False,
            AGENT_KNOWLEDGE_DIR=str(self.root / 'school_sources'),
            KNOWLEDGE_TERM_DIR=str(self.root / 'term_sources'),
            KNOWLEDGE_PAPER_DIR=str(self.root / 'paper_sources'),
            KNOWLEDGE_CATALOG_DB=str(self.root / 'catalog.sqlite3'), KNOWLEDGE_UPLOAD_FOLDER=str(self.root / 'files'))
        db.init_app(self.app); Security(self.app, user_datastore); self.app.register_blueprint(knowledge_bp)
        @self.app.before_request
        def reset():
            g.pop('_login_user', None)
        @self.app.get('/login/<int:user_id>')
        def login(user_id):
            login_user(db.session.get(User, user_id)); return 'ok'
        self.context = self.app.app_context(); self.context.push(); db.create_all()
        secretary, student = Role(name='secretary'), Role(name='student')
        for number in (1, 2, 3):
            db.session.add(User(id=number, username='knowledge' + str(number), password='not-used', active=True,
                               fs_uniquifier='knowledge' + str(number), roles=[student if number == 2 else secretary]))
        db.session.commit()
        self.client = self.app.test_client(); self.client.get('/login/1')

    def tearDown(self):
        db.session.remove(); db.drop_all(); self.context.pop(); self.temp.cleanup()

    def upload(self, shared=False, name='glossary.csv', content=b'term,definition\nexample,artificial test definition\n', **extra):
        values = {'category': 'terms', 'kind': 'glossary', 'title': '人工测试词表', 'source': '测试编写者',
                  'version': 'fixture-1', 'description': '仅用于本地测试', 'shared': str(shared).lower(), **extra}
        return self.client.post('/api/knowledge/resources', data={**values, 'file': (BytesIO(content), name)}, content_type='multipart/form-data')

    def test_builtin_sources_are_explicit_and_not_claimed_school_documents(self):
        response = self.client.get('/api/knowledge/resources')
        self.assertEqual(response.status_code, 200)
        data = response.json['data']
        self.assertFalse(data['detector_linked'])
        self.assertEqual(data['index_status'], 'not_built')
        self.assertEqual(data['counts'].get('terms', 0), 0)
        self.assertEqual(len(data['items']), 3)
        self.assertTrue(all(item['validation'] == '项目配置' for item in data['items']))
        original = builtin_resource('project-references')
        preview = self.client.get('/api/knowledge/resources/project-references').json['data']
        self.assertIn('尚未核验', preview['text'])
        downloaded = self.client.get('/api/knowledge/resources/project-references/download')
        self.assertEqual(downloaded.data, original['_content'])
        self.assertNotIn('_content', data['items'][0])

    def test_degree_notices_are_discoverable_but_have_no_download_or_fulltext(self):
        with patch('services.knowledge_papers.DEFAULT_ROOT', self.root / 'paper_sources'):
            endpoint = '/api/knowledge/resources'
            filters = {'category': 'templates', 'kind': 'excellent_paper', 'file_type': '题录'}
            catalog = self.client.get(endpoint, query_string={**filters, 'limit': 100}).json['data']
            self.assertEqual(catalog['total'], 97)
            self.assertEqual(len({row['id'] for row in catalog['items']}), 97)
            self.assertEqual(len({row['title'] for row in catalog['items']}), 97)
            schools = {row['paper']['school'] for row in catalog['items']}
            self.assertFalse(schools & {'河南师范大学', '河南理工大学', '长沙理工大学'})
            self.assertTrue({'上海交通大学', '哈尔滨工业大学（深圳）', '南京大学', '南开大学'} <= schools)
            for degree, count in (('本科', 47), ('硕士', 50)):
                with self.subTest(degree=degree):
                    result = self.client.get(endpoint, query_string={**filters, 'q': degree})
                    self.assertEqual(result.status_code, 200)
                    page = result.json['data']
                    self.assertEqual(page['total'], count)
                    self.assertEqual(page['indexed_reference_papers'], 0)
                    row = page['items'][0]
                    self.assertEqual(row['paper']['degree'], degree)
                    self.assertTrue(row['paper']['selection_url'].startswith('https://'))
                    self.assertEqual(row['content_index'], 'catalog_only')
                    url = endpoint + '/' + row['id']
                    self.assertEqual(self.client.get(url).json['data']['text'], '')
                    self.assertEqual(self.client.get(url + '/download').status_code, 404)
                    self.assertEqual(self.client.get(url + '/download?file_type=PDF').status_code, 404)

    def test_browse_orders_undergraduate_before_other_papers_before_paginating(self):
        with patch('services.knowledge_papers.DEFAULT_ROOT', self.root / 'paper_sources'):
            catalog = KnowledgeCatalog()
            base = dict(category='templates', kind='excellent_paper')
            undergrads = catalog.catalog(1, query='本科', **base)['total']
            self.assertGreater(undergrads, 1)
            boundary = catalog.catalog(1, offset=undergrads - 1, limit=2, **base)['items']
            self.assertEqual([p['paper']['degree'] for p in boundary], ['本科', '硕士'])
            self.assertEqual(catalog.catalog(1, category='templates', limit=1)['items'][0]['paper']['degree'], '本科')

    def test_catalog_semantics_only_fill_empty_paper_search_and_respect_selection(self):
        with patch('services.knowledge_papers.DEFAULT_ROOT', self.root / 'paper_sources'), \
                patch('services.local_paper_catalog_embeddings.catalog_semantic_matches', return_value=['zh-degree-hitsz-2025-02']) as match:
            endpoint = '/api/knowledge/resources'
            filters = {'category': 'templates', 'kind': 'excellent_paper', 'file_type': '题录', 'year': '2025'}
            exact = self.client.get(endpoint, query_string={**filters, 'q': '容器存储'}).json['data']
            self.assertEqual(exact['total'], 1)
            self.assertNotIn('catalog_match', exact['items'][0])
            match.assert_not_called()
            data = self.client.get(endpoint, query_string={**filters, 'q': '容器磁盘怎样删除重复数据'}).json['data']
            self.assertEqual(data['total'], 1)
            self.assertEqual(data['items'][0]['catalog_match'], 'semantic')
            self.assertEqual(data['items'][0]['content_index'], 'catalog_only')
            eligible = match.call_args.args[2]
            self.assertIn('zh-degree-hitsz-2025-02', eligible)
            self.assertNotIn('zh-degree-xjtu-2026-01', eligible)
            match.side_effect = ValueError('Pretend index unavailable')
            unavailable = self.client.get(endpoint, query_string={**filters, 'q': '容器磁盘怎样删除重复数据'})
            self.assertEqual(unavailable.status_code, 200)
            self.assertEqual(unavailable.json['data']['total'], 0)

    def test_private_upload_is_persistent_and_owner_scoped(self):
        response = self.upload()
        self.assertEqual(response.status_code, 201)
        key = response.json['data']['id']
        self.assertEqual(KnowledgeCatalog().catalog(1, 'terms')['total'], 1)
        preview = self.client.get('/api/knowledge/resources/' + key).json['data']
        self.assertEqual(preview['kind'], 'table')
        self.assertEqual(preview['rows'][1][0], 'example')
        self.client.get('/login/3')
        self.assertEqual(self.client.get('/api/knowledge/resources/' + key).status_code, 404)
        self.assertEqual(self.client.get('/api/knowledge/resources/' + key + '/download').status_code, 404)
        self.assertEqual(self.client.delete('/api/knowledge/resources/' + key).status_code, 404)

    def test_shared_documents_can_be_read_but_not_removed_by_other_accounts(self):
        key = self.upload(shared=True).json['data']['id']
        self.client.get('/login/2')
        catalog = self.client.get('/api/knowledge/resources?category=terms').json['data']
        self.assertFalse(catalog['can_manage'])
        self.assertFalse(catalog['items'][0]['can_remove'])
        self.assertEqual(self.client.get('/api/knowledge/resources/' + key + '/download').status_code, 200)
        self.assertEqual(self.client.delete('/api/knowledge/resources/' + key).status_code, 403)
        self.assertEqual(self.upload().status_code, 403)

    def test_remove_only_hides_import_without_destroying_file(self):
        key = self.upload().json['data']['id']
        store = KnowledgeCatalog()
        path = store.safe_path(store.get(1, key))
        self.assertEqual(self.client.delete('/api/knowledge/resources/' + key).status_code, 200)
        self.assertEqual(self.client.get('/api/knowledge/resources/' + key).status_code, 404)
        self.assertTrue(path.exists())
        self.assertEqual(self.client.delete('/api/knowledge/resources/project-templates').status_code, 404)

    def test_invalid_types_empty_files_and_invalid_office_are_rejected(self):
        for values in ({'category': 'other'}, {'kind': 'excellent_paper'}, {'source': ''},
                       {'name': 'bad.exe'}, {'content': b''}, {'name': 'bad.docx', 'content': b'not word'},
                       {'name': 'bad.pdf', 'content': b'not pdf'}):
            self.assertEqual(self.upload(**values).status_code, 400, values)
        self.assertEqual(KnowledgeCatalog().catalog(1, 'terms')['total'], 0)
        self.assertFalse(any((self.root / 'files').glob('*')))

    def test_path_escape_is_not_served(self):
        key = self.upload().json['data']['id']
        outside = self.root / 'not-a-resource.txt'; outside.write_text('do not expose', encoding='utf-8')
        with KnowledgeCatalog().connect() as database:
            database.execute('UPDATE knowledge_resources SET path=? WHERE id=?', (str(outside), key))
        self.assertEqual(self.client.get('/api/knowledge/resources/' + key + '/download').status_code, 404)

    def test_search_filters_and_pagination_match_visible_records(self):
        for number in range(4):
            self.assertEqual(self.upload(title='Sample ' + str(number)).status_code, 201)
        data = self.client.get('/api/knowledge/resources?category=terms&q=Sample&limit=2&offset=2').json['data']
        self.assertEqual(data['total'], 4)
        self.assertEqual(len(data['items']), 2)
        self.assertEqual(self.client.get('/api/knowledge/resources?category=terms&q=missing').json['data']['items'], [])
        self.assertEqual(self.client.get('/api/knowledge/resources?limit=10000').status_code, 400)

    def test_docx_and_xlsx_local_previews(self):
        from docx import Document
        from openpyxl import Workbook
        stream = BytesIO(); document = Document(); document.add_paragraph('Artificial example only.'); document.save(stream)
        key = self.upload(name='test.docx', content=stream.getvalue()).json['data']['id']
        self.assertIn('Artificial', self.client.get('/api/knowledge/resources/' + key).json['data']['text'])
        stream = BytesIO(); workbook = Workbook(); workbook.active.append(['term', 'meaning']); workbook.active.append(['a', 'example']); workbook.save(stream); workbook.close()
        key = self.upload(name='test.xlsx', content=stream.getvalue()).json['data']['id']
        self.assertEqual(self.client.get('/api/knowledge/resources/' + key).json['data']['rows'][1][1], 'example')

    def test_anonymous_cannot_access_catalog_or_builtins(self):
        anonymous = self.app.test_client()
        for url in ('/api/knowledge/resources', '/api/knowledge/resources/project-templates', '/api/knowledge/resources/project-templates/download'):
            self.assertNotEqual(anonymous.get(url).status_code, 200)

    def test_version_bound_preview_and_download_keep_original_bytes_and_private_headers(self):
        raw = b'Artificial writing resource, original version.'
        row = self.upload(name='reference.txt', content=raw).json['data']
        url = '/api/knowledge/resources/' + row['id']
        preview = self.client.get(url, query_string={'expected_sha256': row['sha256']})
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.json['data']['resource']['id'], row['id'])
        self.assertEqual(preview.headers['Cache-Control'], 'private, no-store')
        with self.client.get(url + '/download', query_string={'expected_sha256': row['sha256']}) as download:
            self.assertEqual(download.data, raw)
            self.assertEqual(sha256(download.data).hexdigest(), row['sha256'])
        for suffix in ('', '/download'):
            response = self.client.get(url + suffix, query_string={'expected_sha256': 'f' * 64})
            self.assertEqual(response.status_code, 409)
            self.assertNotIn('data', response.json)

    def test_changed_uploaded_bytes_cannot_be_previewed_or_downloaded_as_original_version(self):
        row = self.upload(name='changed.txt', content=b'Original artificial content').json['data']
        store = KnowledgeCatalog()
        store.safe_path(store.get(1, row['id'])).write_bytes(b'Changed private content must not be returned')
        for suffix in ('', '/download'):
            response = self.client.get('/api/knowledge/resources/' + row['id'] + suffix,
                                       query_string={'expected_sha256': row['sha256']})
            self.assertEqual(response.status_code, 409)
            self.assertNotIn('Changed private content', response.get_data(as_text=True))

    def test_same_title_is_not_a_resource_identifier_or_version_fallback(self):
        first = self.upload(name='first.txt', content=b'First artificial content', title='Same title').json['data']
        second = self.upload(name='second.txt', content=b'Second artificial content', title='Same title').json['data']
        self.assertNotEqual(first['id'], second['id'])
        response = self.client.get('/api/knowledge/resources/' + first['id'], query_string={'expected_sha256': first['sha256']})
        self.assertEqual(response.json['data']['text'], 'First artificial content')
        response = self.client.get('/api/knowledge/resources/' + second['id'], query_string={'expected_sha256': first['sha256']})
        self.assertEqual(response.status_code, 409)
        self.assertNotIn('Second artificial content', response.get_data(as_text=True))

    def test_version_bound_requests_still_require_visibility_and_non_removed_resource(self):
        row = self.upload(name='private.txt', content=b'Artificial private content').json['data']
        url = '/api/knowledge/resources/' + row['id']
        self.client.get('/login/3')
        for suffix in ('', '/download'):
            self.assertEqual(self.client.get(url + suffix, query_string={'expected_sha256': row['sha256']}).status_code, 404)
        self.client.get('/login/1'); self.client.delete(url)
        self.assertEqual(self.client.get(url, query_string={'expected_sha256': row['sha256']}).status_code, 404)

    def test_version_parameter_is_validated_without_changing_default_catalog_api(self):
        row = builtin_resource('project-references')
        for suffix in ('', '/download'):
            url = '/api/knowledge/resources/project-references' + suffix
            for value in ('', '../file', 'x' * 64, 'f' * 65):
                self.assertEqual(self.client.get(url, query_string={'expected_sha256': value}).status_code, 400)
            response = self.client.get(url, query_string={'expected_sha256': '0' * 64})
            self.assertEqual(response.status_code, 409)
            with self.client.get(url, query_string={'expected_sha256': row['sha256']}) as response:
                self.assertEqual(response.status_code, 200)
            self.assertEqual(self.client.get(url).status_code, 200)

    def test_clause_version_binding_rejects_mismatch_and_bad_parameter(self):
        from agent.knowledge_search import install_documents
        from tests.test_knowledge_search import fixtures
        install_documents(self.root / 'school_sources', fixtures())
        hit = self.client.get('/api/knowledge/search?q=中文摘要').json['data']['matches'][0]
        url = '/api/knowledge/citations/' + hit['citation_id']
        original = self.client.get(url, query_string={'expected_sha256': hit['sha256']})
        self.assertEqual(original.json['data']['citation_id'], hit['citation_id'])
        self.assertEqual(original.headers['Cache-Control'], 'private, no-store')
        self.assertEqual(self.client.get(url, query_string={'expected_sha256': 'f' * 64}).status_code, 409)
        self.assertEqual(self.client.get(url, query_string={'expected_sha256': ''}).status_code, 400)

    def test_indexed_school_sources_search_citation_and_download_require_login(self):
        from agent.knowledge_search import install_documents
        from tests.test_knowledge_search import fixtures
        install_documents(self.root / 'school_sources', fixtures())
        self.client.get('/login/2')
        data = self.client.get('/api/knowledge/resources').json['data']
        self.assertEqual(data['index_status'], 'local_fulltext')
        self.assertEqual(data['indexed_resources'], 2)
        self.assertFalse(data['detector_linked'])
        hit = self.client.get('/api/knowledge/search?q=中文摘要').json['data']['matches'][0]
        citation = '/api/knowledge/citations/' + hit['citation_id']
        self.assertEqual(self.client.get(citation).json['data']['excerpt'], hit['excerpt'])
        with self.client.get('/api/knowledge/resources/school-requirements/download') as download:
            self.assertEqual(download.data, fixtures()[0]['asset'])
        self.assertIn('300~600', self.client.get('/api/knowledge/resources/school-requirements').json['data']['text'])
        anonymous = self.app.test_client()
        for url in ('/api/knowledge/search?q=摘要', citation, '/api/knowledge/resources/school-requirements/download'):
            self.assertNotEqual(anonymous.get(url).status_code, 200)
        self.assertEqual(self.client.get('/api/knowledge/search?q=x&limit=bad').status_code, 400)
        self.assertEqual(self.client.get('/api/knowledge/citations/K000000000000').status_code, 404)

    def test_private_uploads_are_not_silently_indexed(self):
        self.upload(name='private.txt', content='秘密规范仅用于测试'.encode())
        self.assertEqual(self.client.get('/api/knowledge/search?q=秘密规范').json['data']['status'], 'not_indexed')

    def test_legacy_template_source_is_neutral_without_changing_citation_identity(self):
        import json
        from agent.knowledge_search import install_documents
        from tests.test_knowledge_search import fixtures
        documents = fixtures()
        for document in documents:
            if document['metadata']['id'] == 'school-template':
                document['metadata']['source'] = '用户提供的东华大学论文模板'
        install_documents(self.root / 'school_sources', documents)
        data = self.client.get('/api/knowledge/resources/school-template').json['data']
        self.assertEqual(data['resource']['source'], '东华大学研究生论文格式模板')
        hits = self.client.get('/api/knowledge/search?q=摘要').json['data']['matches']
        self.assertNotIn('用户提供', json.dumps(hits, ensure_ascii=False))
        for hit in hits:
            self.assertEqual(self.client.get('/api/knowledge/citations/' + hit['citation_id']).json['data']['citation_id'], hit['citation_id'])


if __name__ == '__main__':
    unittest.main()

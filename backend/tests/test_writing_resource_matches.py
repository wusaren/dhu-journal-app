"""Local retrieval on artificial indexed sources/private metadata; no models or production DB."""

from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from flask import Flask, g
from flask_security import Security
from flask_security.utils import login_user
from werkzeug.datastructures import FileStorage

from agent.knowledge_search import install_documents
from blueprints.knowledge import knowledge_bp
from blueprints.writing_requirements import writing_requirements_bp
from models import Role, User, db, user_datastore
from services.knowledge_catalog import KnowledgeCatalog
from services.knowledge_papers import install_paper_resources
from services.writing_requirements import WritingRequirements, empty_fields
from services.writing_resource_matches import _clause_query, _clause_queries, tokens


def school_sources():
    documents = []
    for key, kind, text in (('school-template', 'school_template', '博士学位论文字数为8至10万字。'),
                            ('school-requirements', 'writing_standard', '博士论文字数一般不少于6万字。')):
        raw = text.encode('utf-8')
        documents.append({'metadata': dict(id=key, title='人工研究生资料-' + key, source='人工校级资料',
            category='templates' if kind == 'school_template' else 'standards', kind=kind,
            kind_name='学校论文模板' if kind == 'school_template' else '论文写作规范',
            description='人工资料目录', version='人工测试版', scope='研究生资料', filename=key + '.txt', size=len(raw),
            sha256=sha256(raw).hexdigest(), created_at='2026-11-15T00:00:00Z'),
            'asset': raw, 'blocks': [dict(section='博士篇幅', text=text, content_kind='requirement')]})
    return documents


class WritingResourceMatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / 'temp')
        self.root = Path(self.temp.name)
        self.app = Flask(__name__)
        self.app.config.update(TESTING=True, SECRET_KEY='offline-match', SECURITY_PASSWORD_SALT='offline-match',
            SQLALCHEMY_DATABASE_URI='sqlite://', WTF_CSRF_ENABLED=False,
            AGENT_KNOWLEDGE_DIR=str(self.root / 'sources'), KNOWLEDGE_TERM_DIR=str(self.root / 'terms'),
            KNOWLEDGE_PAPER_DIR=str(self.root / 'papers'), KNOWLEDGE_CATALOG_DB=str(self.root / 'catalog.sqlite3'),
            KNOWLEDGE_UPLOAD_FOLDER=str(self.root / 'uploads'), WRITING_DRAFT_DB=str(self.root / 'drafts.sqlite3'))
        db.init_app(self.app); Security(self.app, user_datastore)
        self.app.register_blueprint(knowledge_bp); self.app.register_blueprint(writing_requirements_bp)
        @self.app.before_request
        def fresh_identity():
            g.pop('_login_user', None)
        @self.app.get('/offline-login/<int:ident>')
        def login(ident):
            login_user(db.session.get(User, ident)); return 'ok'
        self.context = self.app.app_context(); self.context.push(); db.create_all()
        student, secretary = Role(name='student'), Role(name='secretary')
        for ident in (1, 2, 3):
            db.session.add(User(id=ident, username=f'artificial-{ident}', password='not-used', active=True,
                fs_uniquifier=f'owner-{ident}', roles=[secretary if ident == 2 else student]))
        db.session.commit()
        self.client = self.app.test_client(); self.client.get('/offline-login/1')
        self.other = self.app.test_client(); self.other.get('/offline-login/3')
        install_documents(self.root / 'sources', school_sources())
        entries = []
        for index, (title, discipline) in enumerate((('多模态视觉分割方法', '计算机技术'), ('纺织材料强度分析', '材料科学'), ('UIE information extraction', '计算机技术'))):
            name = f'artificial-{index}.caj'; (self.root / name).write_bytes(b'KDH 2.00 artificial catalog fixture ' + str(index).encode())
            entries.append(dict(id=f'dhu-master-2025-match-{index}', filename=name, title=title, discipline=discipline, author='人工作者'))
        install_paper_resources(self.root / 'papers', self.root, entries)
        self.url = '/api/writing-requirements/matches'

    def tearDown(self):
        db.session.remove(); db.drop_all(); db.engine.dispose(); self.context.pop(); self.temp.cleanup()

    def match(self, client=None, pages=None, page_size=4, **fields):
        return (client or self.client).post(self.url, json={'fields': {**empty_fields(), **fields}, 'pages': pages or {}, 'page_size': page_size})

    def upload(self, owner, title, shared=False):
        return KnowledgeCatalog().upload(owner, dict(category='standards', kind='writing_standard', title=title,
            source='人工资料', shared=str(shared).lower()), FileStorage(BytesIO(b'Artificial source body'), filename='note.txt'))

    def test_auth_request_validation_and_private_cache_headers(self):
        self.assertEqual(self.app.test_client().post(self.url, json={}, headers={'Accept': 'application/json'}).status_code, 401)
        for body in ([], {}, {'fields': empty_fields(), 'owner': 3}, {'fields': {**empty_fields(), 'owner': 3}}, {'fields': {**empty_fields(), 'title': 'x' * 201}},
                     {'fields': {**empty_fields(), 'stage': 'bad'}}, {'fields': empty_fields(), 'pages': {'papers': True}},
                     {'fields': empty_fields(), 'page_size': 21}, {'fields': empty_fields(), 'pages': {'unknown': 1}}):
            self.assertEqual(self.client.post(self.url, json=body).status_code, 400, body)
        response = self.match(title='视觉分割')
        self.assertEqual(response.headers['Cache-Control'], 'private, no-store')
        self.assertFalse(response.json['data']['model_used']); self.assertFalse(response.json['data']['embedding_used'])

    def test_empty_or_generic_fields_do_not_recommend_the_whole_catalog(self):
        for fields in ({}, {'title': '论文'}, {'requirements': '论文 研究 写作'}):
            data = self.match(**fields).json['data']
            self.assertEqual(data['status'], 'needs_details')
            self.assertEqual(data['groups']['papers']['total'], 0); self.assertEqual(data['groups']['standards']['total'], 0)

    def test_semantic_matching_is_opt_in_and_validated_before_any_model_call(self):
        with patch('services.paper_embedding_service.embed_query') as embed:
            self.match(title='视觉分割')
            body = {'fields': {**empty_fields(), 'title': '视觉分割'}}
            response = self.client.post(self.url, json={**body, 'semantic_consent': False})
            self.assertEqual(response.status_code, 200)
            self.assertFalse(response.json['data']['embedding_used'])
            for value in ('true', 1, None, {}, []):
                self.assertEqual(self.client.post(self.url, json={**body, 'semantic_consent': value}).status_code, 400)
            self.assertEqual(self.client.post(self.url, json={**body, 'semantic_consent': True, 'owner': 3}).status_code, 400)
            self.assertEqual(self.client.post(self.url, json={'fields': {}, 'semantic_consent': True}).status_code, 400)
            self.assertEqual(self.app.test_client().post(self.url, json={**body, 'semantic_consent': True}, headers={'Accept': 'application/json'}).status_code, 401)
            embed.assert_not_called()

    def test_semantic_matching_failure_does_not_silently_run_a_local_match(self):
        body = {'fields': {**empty_fields(), 'title': '视觉分割'}, 'semantic_consent': True}
        with patch('services.paper_embedding_service.embed_query', side_effect=RuntimeError('artificial failure')) as embed:
            response = self.client.post(self.url, json=body)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json['code'], 'embedding_unavailable')
        self.assertNotIn('data', response.json)
        embed.assert_called_once_with(1, 'owner-1', body['fields'])
        with patch('services.paper_embedding_service.embed_query', side_effect=ValueError('索引尚未建立')):
            response = self.client.post(self.url, json=body)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json['message'], '索引尚未建立')

    def test_matches_have_actual_input_and_metadata_reasons(self):
        data = self.match(direction='视觉分割', discipline='计算机技术').json['data']
        papers = data['groups']['papers']['items']
        self.assertEqual(papers[0]['resource']['title'], '多模态视觉分割方法')
        self.assertNotIn('纺织材料强度分析', [item['resource']['title'] for item in papers])
        self.assertTrue(any(reason['input_field'] == 'direction' and reason['source_field'] == 'title' for reason in papers[0]['reasons']))
        self.assertEqual(papers[0]['excerpts'], [])
        self.assertNotIn(str(self.root), json.dumps(data, ensure_ascii=False))

    def test_indexed_body_matches_quote_both_sources_without_assigning_precedence(self):
        data = self.match(requirements='博士字数').json['data']
        items = data['groups']['standards']['items']
        self.assertEqual({item['resource']['id'] for item in items}, {'school-template', 'school-requirements'})
        excerpts = [excerpt for item in items for excerpt in item['excerpts']]
        self.assertEqual({excerpt['version_status'] for excerpt in excerpts}, {'unconfirmed'})
        self.assertTrue(all(excerpt['citation_id'].startswith('K') for excerpt in excerpts))
        self.assertTrue(all('写作需求' in excerpt['input_labels'] for excerpt in excerpts))
        text = ' '.join(excerpt['excerpt'] for excerpt in excerpts)
        self.assertIn('8至10万', text); self.assertIn('不少于6万', text)
        self.assertFalse(data['detector_linked'])

    def test_private_sources_are_not_leaked_and_shared_sources_remain_visible(self):
        private = self.upload(3, '视觉分割私人规范')
        shared = self.upload(2, '视觉分割共享规范', True)
        data = self.match(direction='视觉分割').json['data']
        self.assertNotIn(private['id'], json.dumps(data)); self.assertIn(shared['id'], json.dumps(data))
        self.assertEqual(data['available_sources'], 6)
        other = self.match(client=self.other, direction='视觉分割').json['data']
        self.assertIn(private['id'], json.dumps(other))
        self.assertEqual(other['available_sources'], 7)

    def test_matching_unsaved_fields_does_not_modify_the_account_draft(self):
        store = WritingRequirements()
        store.update('owner-1', 0, fields={**empty_fields(), 'title': '已保存主题'})
        before = (self.root / 'drafts.sqlite3').read_bytes()
        data = self.match(title='未保存的视觉分割主题').json['data']
        self.assertFalse(data['requirements_saved'])
        self.assertEqual(store.get('owner-1')['fields']['title'], '已保存主题')
        self.assertEqual(before, (self.root / 'drafts.sqlite3').read_bytes())

    def test_caj_and_unindexed_upload_bodies_are_never_opened(self):
        self.upload(1, '视觉分割目录资料')
        with patch('services.knowledge_papers.PaperResources.asset', side_effect=AssertionError('CAJ must not be read')) as asset, patch.object(KnowledgeCatalog, 'preview', side_effect=AssertionError('No implicit parsing')) as preview:
            data = self.match(direction='视觉分割').json['data']
            self.assertEqual(data['status'], 'matched'); asset.assert_not_called(); preview.assert_not_called()

    def test_pagination_does_not_silently_limit_candidates_to_first_hundred(self):
        catalog = KnowledgeCatalog()
        rows = []
        for index in range(125):
            title = '视觉分割目录' + str(index) + ('尾部专有主题' if index == 124 else '')
            rows.append((f'artificial-{index}', '2', 'templates', 'excellent_paper', title, '人工资料', '', '', 'paper.txt',
                str(self.root / 'not-opened.txt'), 1, '0' * 64, 1, '2026-11-15T00:00:00Z'))
        with catalog.connect() as connection:
            connection.executemany('INSERT INTO knowledge_resources VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,0)', rows)
        first = self.match(direction='视觉分割').json['data']['groups']['papers']
        second = self.match(direction='视觉分割', pages={'papers': 2}).json['data']['groups']['papers']
        self.assertGreaterEqual(first['total'], 125); self.assertEqual(len(first['items']), 4)
        self.assertFalse({item['resource']['id'] for item in first['items']} & {item['resource']['id'] for item in second['items']})
        last = self.match(direction='尾部专有主题').json['data']['groups']['papers']
        self.assertIn('artificial-124', [item['resource']['id'] for item in last['items']])
        page = self.match(direction='视觉分割', pages={'papers': 10000}).json['data']['groups']['papers']
        self.assertLess(page['page'], 10000); self.assertTrue(page['items'])

    def test_case_and_fullwidth_english_are_normalized(self):
        items = self.match(direction='ＵＩＥ').json['data']['groups']['papers']['items']
        self.assertEqual(items[0]['resource']['title'], 'UIE information extraction')

    def test_irrelevant_query_does_not_return_project_detector_configurations(self):
        data = self.match(title='食堂营业时刻').json['data']
        self.assertEqual(data['status'], 'no_match')
        self.assertEqual(data['available_sources'], 5)
        self.assertNotIn('project-structure', json.dumps(data))

    def test_long_clause_queries_are_bounded_and_explicit_about_keyword_limit(self):
        value = ' '.join('term' + chr(97 + i // 26) + chr(97 + i % 26) for i in range(100))
        query, limited = _clause_query({'requirements': (value, set(tokens(value)))})
        self.assertLessEqual(len(query), 190); self.assertTrue(limited)
        data = self.match(requirements=value + ' 视觉分割').json['data']
        self.assertTrue(data['clause_query_limited'])
        self.assertIn('多模态视觉分割方法', [item['resource']['title'] for item in data['groups']['papers']['items']])

    def test_specified_topic_is_not_filled_with_same_discipline_only_papers(self):
        for fields in ({'direction': '视觉分割'}, {'title': '视觉分割'}):
            data = self.match(discipline='计算机技术', **fields).json['data']
            self.assertEqual(data['paper_match_mode'], 'topic')
            self.assertEqual(data['groups']['papers']['total'], 1)
            self.assertEqual(data['groups']['papers']['items'][0]['match_basis'], 'topic')
        data = self.match(direction='古代诗词意象', discipline='计算机技术').json['data']
        self.assertEqual(data['groups']['papers']['total'], 0)

    def test_discipline_only_is_explicit_not_personalized_topic_recommendation(self):
        data = self.match(discipline='计算机技术').json['data']
        self.assertEqual(data['paper_match_mode'], 'discipline')
        self.assertEqual(data['groups']['papers']['total'], 2)
        self.assertTrue(all(item['match_basis'] == 'discipline' for item in data['groups']['papers']['items']))

    def test_no_paper_topic_match_does_not_hide_relevant_school_clauses(self):
        data = self.match(direction='古代诗词意象', discipline='计算机技术', requirements='博士字数').json['data']
        self.assertEqual(data['status'], 'matched')
        self.assertEqual(data['groups']['papers']['total'], 0)
        self.assertEqual(data['groups']['standards']['total'], 2)
        self.assertTrue(all(item['match_basis'] == 'clause' for item in data['groups']['standards']['items']))

    def test_generic_model_overlap_does_not_replace_a_specific_topic(self):
        base = KnowledgeCatalog().papers.resources()[0]
        resources = [{**base, 'id': 'pretrained', 'title': '预训练模型高效微调', 'description': '',
                      'paper': {'discipline': '计算机技术'}},
                     {**base, 'id': 'large', 'title': '多模态大模型导航', 'description': '',
                      'paper': {'discipline': '控制科学与工程'}}]
        with patch.object(KnowledgeCatalog, 'writing_resources', return_value=resources):
            data = self.match(direction='大模型', discipline='计算机技术').json['data']
        self.assertEqual([item['resource']['id'] for item in data['groups']['papers']['items']], ['large'])
        self.assertEqual(self.match(direction='模型').json['data']['status'], 'needs_details')

    def test_topic_strength_ranks_before_discipline_bonus(self):
        base = KnowledgeCatalog().papers.resources()[0]
        resources = [{**base, 'id': 'partial', 'title': '多模态视觉方法', 'description': '',
                      'paper': {'discipline': '计算机技术'}},
                     {**base, 'id': 'specific', 'title': '多模态视觉分割', 'description': '',
                      'paper': {'discipline': '电子信息'}}]
        with patch.object(KnowledgeCatalog, 'writing_resources', return_value=resources):
            items = self.match(direction='多模态视觉分割', discipline='计算机技术').json['data']['groups']['papers']['items']
        self.assertEqual([item['resource']['id'] for item in items], ['specific', 'partial'])
        self.assertTrue(all('_focus' not in item and '_score' not in item for item in items))

    def test_source_and_scope_are_not_research_topic_evidence(self):
        base = KnowledgeCatalog().papers.resources()[0]
        resource = {**base, 'title': '纺织强度试验', 'description': '', 'source': '视觉分割', 'scope': '视觉分割'}
        with patch.object(KnowledgeCatalog, 'writing_resources', return_value=[resource]):
            data = self.match(direction='视觉分割').json['data']
        self.assertEqual(data['groups']['papers']['total'], 0)

    def test_catalog_description_is_valid_topic_evidence_without_fulltext(self):
        base = KnowledgeCatalog().papers.resources()[0]
        resource = {**base, 'title': '人工目录论文', 'description': '研究方向：视觉分割', 'source': '人工资料'}
        with patch.object(KnowledgeCatalog, 'writing_resources', return_value=[resource]):
            items = self.match(direction='视觉分割').json['data']['groups']['papers']['items']
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['match_basis'], 'topic')
        self.assertTrue(any(reason['source_field'] == 'description' for reason in items[0]['reasons']))

    def test_independent_clause_queries_preserve_requirements_first_and_deduplicate(self):
        fields = {'title': ('视觉分割', set(tokens('视觉分割'))),
                  'direction': ('视觉分割', set(tokens('视觉分割'))),
                  'discipline': ('电子信息', set(tokens('电子信息'))),
                  'requirements': ('博士字数', set(tokens('博士字数')))}
        queries, limited = _clause_queries(fields)
        self.assertEqual([name for name, _ in queries], ['requirements', 'title'])
        self.assertFalse(limited)
        data = self.match(title='博士字数', requirements='博士字数').json['data']
        for item in data['groups']['standards']['items']:
            self.assertEqual(len(item['excerpts']), len({row['citation_id'] for row in item['excerpts']}))
            self.assertTrue(all('研究主题' in row['input_labels'] and '写作需求' in row['input_labels'] for row in item['excerpts']))

    def test_discipline_is_not_used_to_search_unrelated_school_clause_bodies(self):
        with patch('agent.knowledge_search.PaperKnowledge.search', side_effect=AssertionError('No clause query for discipline alone')) as search:
            data = self.match(discipline='电子信息').json['data']
        search.assert_not_called()
        self.assertEqual(data['groups']['standards']['total'], 0)


if __name__ == '__main__':
    unittest.main()

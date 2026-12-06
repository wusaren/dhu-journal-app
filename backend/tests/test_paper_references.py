"""Artificial source parsing, visibility, evidence, consent and stale-index regression."""

from copy import deepcopy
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
from agent.writing_advice_contract import validate_advice_input
from blueprints.knowledge import knowledge_bp
from blueprints.paper_references import paper_references_bp
from blueprints.writing_requirements import writing_requirements_bp
from models import Role, User, db, user_datastore
from services.knowledge_catalog import KnowledgeCatalog
from services.knowledge_papers import file_hash, install_paper_resources
from services.paper_reference_index import PaperReferenceIndex, ReferenceConflict, normalized_vector, reviewable_passage
from services.paper_reference_parser import parse_reference
from services.paper_writing_guide import original_sections, reading_contents
from services.paper_embedding_service import preview_index, build_index, query_vectors
from services.writing_advice import prepare_payload
from services.writing_automatic_references import automatic_conditions
from services.writing_evidence_history import WritingEvidenceHistory
from services.writing_requirements import empty_fields, validate_fields
from services.writing_resource_matches import match_writing_resources
from tests.test_writing_advice import fake_model


def artificial_paper(outcome):
    from docx import Document
    explanations = {'application': '重点完成图书预约系统的需求分析、数据库设计、系统实现和用户场景测试。',
        'algorithm': '重点提出图书预约排序算法，比较排序基线，并开展消融实验和时间复杂度分析。',
        'hybrid': '提出图书预约排序算法，并在预约系统中实现，用算法比较和用户场景测试共同验证。'}
    document = Document()
    document.add_heading('人工验证论文：图书预约研究', 0)
    for heading, text in [('摘要', explanations[outcome]), ('第一章 研究背景', '面向图书预约研究，分析预约冲突与资源利用问题。'),
                          ('第二章 研究方法', explanations[outcome]), ('第三章 验证与总结', '本文件全部为人工编写的验收材料，不是真实优秀论文；不包含真实实验结论。')]:
        document.add_heading(heading, 1); document.add_paragraph(text)
    stream = BytesIO(); document.save(stream); return stream.getvalue()


def stub_embedding(texts):
    return {'success': True, 'executed_by': 'jiuwen_embedding', 'model': 'artificial-embedding', 'dimension': 3,
            'vectors': [[1., .2, .1] for _ in texts]}


class PaperReferenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / 'temp')
        self.root = Path(self.temp.name)
        self.app = Flask(__name__)
        self.app.config.update(TESTING=True, SECRET_KEY='artificial-reference-tests', SECURITY_PASSWORD_SALT='offline',
            SQLALCHEMY_DATABASE_URI='sqlite://', WTF_CSRF_ENABLED=False,
            KNOWLEDGE_CATALOG_DB=str(self.root / 'catalog.sqlite3'), KNOWLEDGE_UPLOAD_FOLDER=str(self.root / 'uploads'),
            KNOWLEDGE_TERM_DIR=str(self.root / 'terms'), KNOWLEDGE_PAPER_DIR=str(self.root / 'papers'),
            AGENT_KNOWLEDGE_DIR=str(self.root / 'school'), WRITING_ADVICE_HISTORY_DB=str(self.root / 'advice.sqlite3'),
            WRITING_EVIDENCE_HISTORY_DB=str(self.root / 'evidence.sqlite3'),
            WRITING_DRAFT_DB=str(self.root / 'drafts.sqlite3'))
        db.init_app(self.app); Security(self.app, user_datastore)
        for blueprint in (knowledge_bp, paper_references_bp, writing_requirements_bp):
            self.app.register_blueprint(blueprint)
        @self.app.before_request
        def identity():
            g.pop('_login_user', None)
        @self.app.get('/offline-login/<int:ident>')
        def login(ident):
            login_user(db.session.get(User, ident)); return 'ok'
        self.context = self.app.app_context(); self.context.push(); db.create_all()
        student, secretary = Role(name='student'), Role(name='secretary')
        for ident in (1, 2, 3):
            db.session.add(User(id=ident, username='artificial-' + str(ident), password='not-used', active=True,
                fs_uniquifier='owner-' + str(ident), roles=[student if ident == 1 else secretary]))
        db.session.commit()
        self.student, self.manager, self.other = [self.app.test_client() for _ in range(3)]
        for ident, client in enumerate((self.student, self.manager, self.other), 1):
            client.get('/offline-login/' + str(ident))
        self.index = PaperReferenceIndex()
        self.resource = self.upload()
        self.fields = {**empty_fields(), 'title': '图书预约研究', 'outcome_type': 'application'}

    def tearDown(self):
        db.session.remove(); db.drop_all(); db.engine.dispose(); self.context.pop(); self.temp.cleanup()

    def upload(self, outcome='application', shared=True, title=None):
        return KnowledgeCatalog().upload(2, dict(category='templates', kind='excellent_paper',
            title=title or '人工验证论文-' + outcome, source='人工验收资料，非正式优秀论文', shared='true' if shared else 'false'),
            FileStorage(BytesIO(artificial_paper(outcome)), filename='artificial.docx'))

    def parsed(self, resource=None, outcome='application'):
        resource = resource or self.resource
        detail = self.index.parse(2, resource['id'], resource['sha256'])
        profile = {**detail['profile'], 'discipline': '计算机技术', 'research_question': '图书预约研究',
            'methods': '根据人工原文标注', 'outcome_type': outcome, 'evidence_ids': [next(c['citation_id'] for c in detail['chunks'] if c['section'].startswith('摘要'))]}
        return self.index.update(2, resource['id'], {'sha256': detail['sha256'], 'revision': detail['revision'], 'profile': profile})

    def test_upload_is_not_automatic_parse(self):
        self.assertEqual(self.index.get(1, self.resource['id'])['status'], 'not_indexed')
        self.assertTrue(self.index.database.is_relative_to(self.root))

    def notice_pdf_fixture(self, *, author='人工作者', school_on_fourth=None):
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.cidfonts import UnicodeCIDFont
        from reportlab.pdfgen.canvas import Canvas
        key = 'zh-degree-artificial-2025-01'
        title = '人工图书预约流程研究'
        resource = {'id': key, 'category': 'templates', 'kind': 'excellent_paper', 'kind_name': '本科毕业设计（论文）',
                    'title': title, 'source': '人工验收学校 · 本科', 'description': '', 'version': '2025',
                    'file_type': '题录', 'sha256': 'e' * 64, 'size': 0, 'filename': '', 'created_at': '2025-06-01T00:00:00Z',
                    'shared': True, 'builtin': True, 'can_remove': False, 'content_index': 'catalog_only',
                    'paper': {'degree': '本科', 'school': '人工验收学校', 'discipline': '计算机技术', 'author': '人工作者',
                              'selection_url': 'https://example.invalid/notice', 'file_format': '仅题录'}}
        pdfmetrics.registerFont(UnicodeCIDFont('STSong-Light'))
        path = self.root / 'artificial-notice.pdf'
        canvas = Canvas(str(path))
        canvas.setFont('STSong-Light', 12)
        canvas.drawString(20, 710, title)
        canvas.drawString(20, 690, author)
        for _ in range(3):
            canvas.showPage()
        if school_on_fourth:
            canvas.setFont('STSong-Light', 12)
            canvas.drawString(20, 745, school_on_fourth)
        for heading, text in (
                ('1.1 研究背景', '本章首先说明人工图书预约流程的背景，然后解释预约需求与管理范围，所有文字均为自动化测试使用。'),
                ('2.1 系统实现', '本章首先介绍人工图书预约流程和模块划分，随后说明预约登记服务如何向管理模块传递请求并输出确认结果。'),
                ('3.1 实验与测试', '本章首先说明人工图书预约流程的测试条件和实验场景，然后说明如何用人工记录核对运行结果和预约状态。')):
            canvas.setFont('STSong-Light', 12)
            canvas.drawString(20, 720, heading)
            canvas.drawString(20, 680, text)
            canvas.showPage()
        canvas.save()
        return resource, path

    def test_notice_attachment_preserves_identity_and_honors_explicit_excerpt_restriction(self):
        from services.writing_evidence_review import find_evidence
        row, pdf = self.notice_pdf_fixture()
        key = row['id']
        wrong, wrong_pdf = self.notice_pdf_fixture(author='另一作者')
        with patch('services.knowledge_papers.PaperResources.resources', return_value=[wrong]):
            with self.assertRaisesRegex(ValueError, '题名与作者'):
                self.index.attach_notice_pdf(key, wrong_pdf, authorization_ref='ARTIFICIAL-TEST-LOCAL')
        row, pdf = self.notice_pdf_fixture()
        with patch('services.knowledge_papers.PaperResources.resources', return_value=[row]):
            with self.assertRaisesRegex(ValueError, '核验编号'):
                self.index.attach_notice_pdf(key, pdf, authorization_ref=' ')
            self.assertTrue(self.index.attach_notice_pdf(key, pdf, authorization_ref='ARTIFICIAL-TEST-LOCAL', model_excerpts=False))
            self.assertFalse(self.index.attach_notice_pdf(key, pdf, authorization_ref='ARTIFICIAL-TEST-LOCAL', model_excerpts=False))
            with self.assertRaises(ReferenceConflict):
                self.index.attach_notice_pdf(key, pdf, authorization_ref='ARTIFICIAL-TEST-LOCAL', model_excerpts=True)
            preview = self.student.get('/api/knowledge/resources/' + key).json['data']['resource']
            self.assertEqual(preview['id'], key)
            self.assertEqual(preview['paper']['selection_url'], row['paper']['selection_url'])
            self.assertEqual(preview['file_type'], 'PDF')
            self.assertFalse(preview['reference_pdf']['model_excerpts'])
            self.assertFalse(preview['reference_pdf']['downloadable'])
            self.assertNotIn('ARTIFICIAL-TEST-LOCAL', json.dumps(preview))
            self.assertEqual(self.student.get('/api/knowledge/resources/' + key + '/download?file_type=PDF').status_code, 403)
            self.assertEqual(self.student.get('/api/knowledge/resources/' + key + '/download').status_code, 404)
            detail = self.index.get(1, key)
            excerpt = next(item for item in detail['chunks'] if '第5页' in item['section'])
            self.assertEqual(self.student.get('/api/knowledge/citations/' + excerpt['citation_id']).status_code, 200)
            fields = {**empty_fields(), 'title': '图书预约流程', 'requirements': '系统实现和实验测试怎么分章？'}
            local = find_evidence(1, 'owner-1', fields, automatic_conditions(fields))
            self.assertTrue(any(item['resource_id'] == key for item in local['candidates']))
            response = self.student.post('/api/writing-requirements/advice/preview',
                                         json={'fields': fields, 'retrieval_mode': 'research'})
            self.assertEqual(response.status_code, 200)
            self.assertIn(key, [p['resource_id'] for p in response.json['data']['automatic_references']['papers']])
            self.assertNotIn(key, [s['resource_id'] for s in response.json['data']['sources']])

    def test_cohort_intake_idempotent_with_excerpts_without_download(self):
        row, pdf = self.notice_pdf_fixture()
        with self.assertRaisesRegex(ValueError, '封面题名'):
            self.index.add_cohort_pdf(pdf, '这不是原件题目', '2022', '系统开发')
        with self.index.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM reference_cohort_metadata').fetchone()[0], 0)
        key, changed = self.index.add_cohort_pdf(pdf, row['title'], '2022', '系统开发')
        self.assertTrue(changed)
        self.assertEqual(self.index.add_cohort_pdf(pdf, row['title'], '2022', '系统开发'), (key, False))
        detail = self.student.get('/api/knowledge/resources/' + key)
        self.assertEqual(detail.status_code, 200, detail.json)
        pdf_meta = detail.json['data']['resource']['reference_pdf']
        self.assertFalse(pdf_meta['downloadable'])
        self.assertTrue(pdf_meta['model_excerpts'])
        self.assertTrue(self.index.get(1, key)['chunks'])
        self.assertEqual(self.student.get('/api/knowledge/resources/' + key + '/download?file_type=PDF').status_code, 403)

    def test_cohort_fulltext_requires_record_then_allows_signed_in_access(self):
        row, pdf = self.notice_pdf_fixture()
        with self.assertRaisesRegex(ValueError, '确认记录'):
            self.index.add_cohort_pdf(pdf, row['title'], '2022', '系统开发', downloadable=True)
        key, added = self.index.add_cohort_pdf(pdf, row['title'], '2022', '系统开发',
                                               downloadable=True, authorization_ref='ARTIFICIAL-ORIGINAL-ACCESS')
        self.assertTrue(added)
        for mode in ('inline', 'attachment'):
            url = '/api/knowledge/resources/' + key + '/download?file_type=PDF&display=' + mode
            with self.student.get(url) as r:
                self.assertEqual(r.status_code, 200)
                self.assertEqual(r.data, pdf.read_bytes())
            self.assertEqual(self.app.test_client().get(url, headers={'Accept':'application/json'}).status_code, 401)

    def test_visually_reviewed_title_is_bound_to_pdf_and_first_page(self):
        row, pdf = self.notice_pdf_fixture(school_on_fourth='仅在第四页出现的文字')
        title = '人工核对后的双语题名'
        review = dict(title=title, sha256=file_hash(pdf), cover_text=row['title'])
        def install(entry):
            return self.index.add_cohort_pdf(pdf, title, '2021', '系统开发', cover_review=entry)
        for overrides in ({'sha256': '0'*64}, {'title': '别的文件'}, {'cover_text': '仅在第四页出现的文字'}):
            with self.assertRaises(ValueError):
                install({**review, **overrides})
        key, changed = install(review)
        self.assertTrue(changed)
        self.assertEqual(self.index.curated_paper(key)['title'], title)
        self.assertEqual(install(review), (key, False))

    def test_local_catalog_policy_hides_only_targeted_notices_until_pdf_attached(self):
        bachelor, pdf = self.notice_pdf_fixture()
        master = deepcopy(bachelor)
        master.update(id='zh-degree-artificial-2025-02', title='人工硕士论文')
        master['paper']['degree'] = '硕士'
        root = self.index.archive.root
        root.mkdir(parents=True, exist_ok=True)
        (root / 'catalog_visibility.json').write_text(
            json.dumps({'require_fulltext_for_degrees': ['本科']}), encoding='utf-8')
        with patch('services.knowledge_papers.PaperResources.resources', return_value=[bachelor, master]):
            endpoint = '/api/knowledge/resources'
            bachelor_url = endpoint + '/' + bachelor['id']
            params = {'category': 'templates', 'kind': 'excellent_paper'}
            self.assertEqual(self.student.get(bachelor_url).status_code, 404)
            self.assertEqual(self.student.get(endpoint + '/' + master['id']).status_code, 200)
            catalog = self.student.get(endpoint, query_string=params).json['data']['items']
            self.assertNotIn(bachelor['id'], {item['id'] for item in catalog})
            self.assertEqual({item['id'] for item in self.index.curated_papers()}, {master['id']})
            self.assertNotIn(bachelor['id'], {item['id'] for item in KnowledgeCatalog().writing_resources(1)})
            self.assertTrue(self.index.attach_notice_pdf(bachelor['id'], pdf, authorization_ref='ARTIFICIAL-POLICY'))
            result = self.student.get(bachelor_url)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json['data']['resource']['file_type'], 'PDF')
            self.assertEqual({item['id'] for item in self.index.curated_papers()}, {bachelor['id'], master['id']})

    def test_curated_anonymous_pdf_checks_school_without_enabling_downloads(self):
        row, pdf = self.notice_pdf_fixture(author='稿件已匿名', school_on_fourth='人工验收学校')
        row['paper'].update(provenance='public_local_thesis', anonymized=True, author='作者已匿名')
        wrong = deepcopy(row)
        wrong['paper']['school'] = '另一所学校'
        with patch('services.knowledge_papers.PaperResources.resources', return_value=[wrong]):
            with self.assertRaisesRegex(ValueError, '题名与学校'):
                self.index.attach_notice_pdf(row['id'], pdf, authorization_ref='ARTIFICIAL-ANONYMOUS')
        with patch('services.knowledge_papers.PaperResources.resources', return_value=[row]):
            self.assertTrue(self.index.attach_notice_pdf(row['id'], pdf, authorization_ref='ARTIFICIAL-ANONYMOUS'))
            preview = self.student.get('/api/knowledge/resources/' + row['id']).json['data']['resource']
            self.assertEqual(preview['paper']['author'], '作者已匿名')
            self.assertFalse(preview['reference_pdf']['downloadable'])
            self.assertTrue(preview['reference_pdf']['model_excerpts'])
            self.assertEqual(self.student.get('/api/knowledge/resources/' + row['id'] +
                             '/download?file_type=PDF&display=inline').status_code, 403)

    def test_larger_limit_only_for_curated_local_only_pdf(self):
        row, _ = self.notice_pdf_fixture()
        pdf = self.root / 'oversized.pdf'
        with pdf.open('wb') as stream:
            stream.write(b'%PDF-')
            stream.truncate(20 * 1024 * 1024 + 1)
        with patch('services.knowledge_papers.PaperResources.resources', return_value=[row]), \
                patch('services.paper_reference_index.parse_reference', side_effect=ValueError('parser reached')):
            with self.assertRaisesRegex(ValueError, '20MB'):
                self.index.attach_notice_pdf(row['id'], pdf, authorization_ref='ARTIFICIAL-LOCAL')
            row['paper']['provenance'] = 'public_local_thesis'
            with self.assertRaisesRegex(ValueError, '20MB'):
                self.index.attach_notice_pdf(row['id'], pdf, authorization_ref='ARTIFICIAL-LOCAL', downloadable=True)
            with self.assertRaisesRegex(ValueError, 'parser reached'):
                self.index.attach_notice_pdf(row['id'], pdf, authorization_ref='ARTIFICIAL-LOCAL')

    def test_notice_attachment_with_recorded_permissions_can_ground_advice(self):
        row, pdf = self.notice_pdf_fixture()
        key = row['id']
        with patch('services.knowledge_papers.PaperResources.resources', return_value=[row]):
            self.assertTrue(self.index.attach_notice_pdf(key, pdf, authorization_ref='ARTIFICIAL-TEST-SHARED',
                                                        downloadable=True, model_excerpts=True))
            with self.student.get('/api/knowledge/resources/' + key + '/download?file_type=PDF') as download:
                self.assertEqual(download.status_code, 200)
                self.assertEqual(download.data, pdf.read_bytes())
                self.assertTrue(download.headers['Content-Disposition'].startswith('attachment;'))
            url = '/api/knowledge/resources/' + key + '/download?file_type=PDF&display=inline'
            with self.student.get(url) as shown:
                self.assertEqual(shown.status_code, 200)
                self.assertEqual(shown.mimetype, 'application/pdf')
                self.assertTrue(shown.headers['Content-Disposition'].startswith('inline;'))
                self.assertEqual(shown.data, pdf.read_bytes())
            self.assertEqual(self.student.get(url + '&expected_sha256=' + '0'*64).status_code, 409)
            fields = {**empty_fields(), 'title': '图书预约流程', 'requirements': '系统实现和实验测试怎么分章？'}
            preview = self.student.post('/api/writing-requirements/advice/preview',
                                        json={'fields': fields, 'retrieval_mode': 'research'})
            self.assertEqual(preview.status_code, 200)
            paper_sources = preview.json['data']['sources']
            self.assertTrue(any(source['resource_id'] == key and source['scope'].startswith('论文正文片段；')
                                for source in paper_sources))

    def test_notice_import_cli_backs_up_and_requests_both_local_index_rebuilds(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from types import SimpleNamespace
        from scripts.link_reference_pdfs import main
        row, pdf = self.notice_pdf_fixture()
        arguments = ['link_reference_pdfs.py', '--apply', '--notice-id', row['id'],
                     '--authorization-ref', 'ARTIFICIAL-TEST-CLI', '--excerpts-only', '--rebuild-embeddings',
                     '--paper-dir', str(self.index.archive.root), '--database', str(self.index.database), str(pdf)]
        with patch('sys.argv', arguments), redirect_stdout(StringIO()) as stdout, \
                patch('services.knowledge_papers.PaperResources.resources', return_value=[row]), \
                patch('scripts.link_reference_pdfs.subprocess.run', return_value=SimpleNamespace(returncode=0)) as rebuild:
            self.assertEqual(main(), 0)
            backup, attached = map(json.loads, stdout.getvalue().splitlines())
            self.assertTrue(Path(backup['backup']).is_relative_to(self.root))
            self.assertTrue(Path(backup['backup']).is_file())
            self.assertEqual(attached['id'], row['id'])
            self.assertTrue(attached['changed'])
            self.assertEqual(rebuild.call_count, 2)
            self.assertNotIn('--body', rebuild.call_args_list[0].args[0])
            self.assertIn('--body', rebuild.call_args_list[1].args[0])

    def test_open_proceedings_keep_attribution_and_searchable_structure(self):
        from reportlab.pdfgen.canvas import Canvas
        source_id = '2025.acl-long.99999'
        entry = dict(id='open-cs-' + source_id, title='Artificial Retrieval-Augmented Generation',
                     author='Artificial Author', authors=['Artificial Author', 'Second Author'],
                     filename=source_id + '.pdf', discipline='Artificial Computer Science',
                     publication_type='conference', year=2025, venue='ACL 2025',
                     source_url=f'https://aclanthology.org/{source_id}/', pdf_url=f'https://aclanthology.org/{source_id}.pdf',
                     license='CC BY 4.0', license_url='https://creativecommons.org/licenses/by/4.0/',
                     license_policy_url='https://aclanthology.org/faq/copyright/')
        pdf = self.root / entry['filename']
        canvas = Canvas(str(pdf))
        for y, text in [(780, entry['title']), (750, entry['author']), (710, 'Abstract'),
                        (685, 'Artificial retrieval examples show chapter organization.'),
                        (645, '1 Introduction'), (610, 'This artificial document is for offline testing.'),
                        (550, '2 Method'), (520, 'Retrieval-augmented generation is the topic.'),
                        (440, '3 Evaluation'), (410, 'Artificial paragraphs demonstrate structure.')]:
            canvas.drawString(30, y, text)
        canvas.save()
        with self.assertRaisesRegex(ValueError, '许可'):
            self.index.add_open_pdf({**entry, 'license': 'Unknown'}, pdf)
        self.assertTrue(self.index.add_open_pdf(entry, pdf))
        self.assertFalse(self.index.add_open_pdf(entry, pdf))
        self.assertEqual(self.student.get('/api/knowledge/resources/' + entry['id']).status_code, 404)
        self.assertEqual(self.student.get('/api/knowledge/resources/' + entry['id'] + '/download?file_type=PDF').status_code, 404)
        self.app.config['INCLUDE_ENGLISH_REFERENCE_PAPERS'] = True
        page = self.student.get('/api/knowledge/resources/' + entry['id']).json['data']['resource']
        self.assertEqual(page['reference_pdf']['page_count'], 1)
        self.assertEqual(page['paper']['authors'], entry['authors'])
        self.assertEqual(page['paper']['source_url'], entry['source_url'])
        self.assertNotIn('selection_status', page['paper'])
        with self.student.get('/api/knowledge/resources/' + entry['id'] + '/download') as download:
            self.assertEqual(download.status_code, 200)
        fields = {**empty_fields(), 'title': '检索增强生成', 'completed_work': '已完成检索模块'}
        preview = self.student.post('/api/writing-requirements/advice/preview', json={'fields': fields, 'retrieval_mode': 'research'})
        self.assertEqual(preview.status_code, 200, preview.json)
        source = preview.json['data']['sources'][0]
        self.assertEqual(source['resource_id'], entry['id'])
        self.assertIn('第1页', source['section'])
        self.assertNotIn('章节标题索引', source['section'])
        self.assertIn('is the topic', source['excerpt'])

    def test_bilingual_topics_do_not_treat_generic_partial_matches_as_evidence(self):
        fields = {**empty_fields(), 'title': '代码生成'}
        self.assertEqual(automatic_conditions(fields)[0]['terms'], ['代码生成', 'code generation'])

    def test_docx_headings_and_evidence_are_retraceable(self):
        detail = self.parsed()
        self.assertGreater(detail['characters'], 150)
        self.assertTrue(any(c['section'].startswith('章节标题索引') for c in detail['chunks']))
        evidence = self.index.excerpt(1, detail['chunks'][0]['citation_id'])
        self.assertEqual(evidence['content_kind'], 'paper_reference')
        self.assertIn('人工标注', evidence['scope'])
        self.assertEqual(self.student.get('/api/knowledge/citations/' + evidence['citation_id']).status_code, 200)

    def test_shared_readers_cannot_modify(self):
        endpoint = '/api/paper-references/' + self.resource['id']
        self.assertEqual(self.student.post(endpoint, json={'sha256': self.resource['sha256']}).status_code, 403)
        self.assertEqual(self.other.post(endpoint, json={'sha256': self.resource['sha256']}).status_code, 403)

    def test_private_and_removed_chunks_not_exposed(self):
        resource = self.upload(shared=False); detail = self.parsed(resource)
        key = detail['chunks'][0]['citation_id']
        with self.assertRaises(ValueError): self.index.excerpt(1, key)
        KnowledgeCatalog().remove(2, resource['id'])
        with self.assertRaises(ValueError): self.index.excerpt(2, key)

    def test_parse_requires_exact_hash_and_is_idempotent(self):
        with self.assertRaises(ValueError): self.index.parse(2, self.resource['id'], None)
        with self.assertRaises(ReferenceConflict): self.index.parse(2, self.resource['id'], '0' * 64)
        first = self.parsed()
        self.assertEqual(self.index.parse(2, self.resource['id'], self.resource['sha256']), first)

    def test_no_caj_doc_or_blank_pdf_guessing(self):
        for suffix in ('caj', 'doc'):
            path = self.root / ('artificial.' + suffix); path.write_bytes(b'not supported')
            with self.assertRaises(ValueError): parse_reference(path)
        from reportlab.pdfgen.canvas import Canvas
        path = self.root / 'blank.pdf'; canvas = Canvas(str(path)); canvas.showPage(); canvas.save()
        with self.assertRaises(ValueError): parse_reference(path)

    def test_text_and_pdf_parsers(self):
        path = self.root / 'reference.md'; path.write_text('# 第一章 人工结构\n' + '图书预约系统的设计与验证。' * 10, encoding='utf-8')
        self.assertGreater(parse_reference(path)['characters'], 60)
        from reportlab.pdfgen.canvas import Canvas
        path = self.root / 'reference.pdf'; canvas = Canvas(str(path)); canvas.drawString(20, 700, 'Artificial reference paper. Library reservation design and evaluation. ' * 2); canvas.save()
        self.assertTrue(parse_reference(path)['chunks'][0]['location'].startswith('第1页'))

    def test_only_a_valid_authenticated_positive_evidence_draft_requests_prewarm(self):
        url = '/api/writing-requirements/evidence/preview'
        with patch('blueprints.writing_requirements.start_reference_model_prewarm', return_value=False) as warm:
            self.assertEqual(self.app.test_client().post(url, json={'fields': self.fields}).status_code, 401)
            self.assertEqual(self.student.post(url, json={'fields': 'wrong'}).status_code, 400)
            exclusions = self.student.post(url, json={'fields': {**empty_fields(), 'requirements': '不要使用仿真'}})
            self.assertEqual(exclusions.status_code, 200)
            self.assertEqual(exclusions.json['data']['conditions'][0]['mode'], 'excluded')
            warm.assert_not_called()
            positive = self.student.post(url, json={'fields': self.fields})
            self.assertEqual(positive.status_code, 200, positive.json)
            self.assertTrue(positive.json['data']['preview_token'])
            warm.assert_called_once_with()

    def archive_pdf_fixture(self, author='Artificial Author', body=False, outline=False, extra_evaluation=False):
        from reportlab.pdfgen.canvas import Canvas
        key = 'dhu-master-2025-fake-attachment'
        caj = self.root / 'archive.caj'
        caj.write_bytes(b'KDH 2.00 artificial CAJ fixture')
        title = 'Artificial Library-Reservation Reference'
        install_paper_resources(self.index.archive.root, self.root, [{'id': key, 'filename': caj.name,
            'title': title, 'author': 'Artificial Author', 'discipline': 'Library Science'}])
        path = self.root / 'attachment.pdf'
        canvas = Canvas(str(path))
        canvas.drawString(20, 700, 'Artificial Library\u2014Reservation Reference')
        canvas.drawString(20, 680, author)
        canvas.drawString(20, 660, '1.1 Catalogue validation')
        canvas.drawString(20, 640, 'A synthetic description of lantern cataloguing and reservation validation.')
        if body:
            for _ in range(3):
                canvas.showPage()
            canvas.drawString(20, 700, '4.1 Experimental validation')
            canvas.drawString(20, 680, 'The lantern cataloguing process uses shelf grouping to organise the artificial collection.')
            canvas.drawString(20, 660, 'We report reservation validation in repeated artificial trials.')
            if outline:
                canvas.drawString(20, 640, 'We compare two baselines in the same artificial reservation case.')
        if outline:
            canvas.showPage()
            for line, text in enumerate(('2.1 Research methods', 'Artificial method used to review the chapter outline.',
                                         '3.1 System design', 'Artificial system outline; no real research conclusions.',
                                         '1.2 Research background'), 1):
                canvas.drawString(20, 720 - 20 * line, text)
        if extra_evaluation:
            canvas.showPage()
            canvas.drawString(20, 700, '4.2 Evaluation metrics')
            canvas.drawString(20, 680, 'The accuracy metric is correct responses divided by all submitted responses.')
            canvas.drawString(20, 660, '4.3 Test setup')
            canvas.drawString(20, 640, 'The experiment runs on the same laptop and printer for every repeat.')
            canvas.drawString(20, 620, '4.4 PSNR evaluation')
            canvas.drawString(20, 600, 'PSNR measures the difference between an estimate and its reference image.')
        canvas.save()
        return key, path, caj

    def test_automatic_advice_uses_only_confirmed_paper_excerpts_and_persists_links(self):
        key, path, _ = self.archive_pdf_fixture(body=True)
        self.index.attach_archive_pdf(key, path)
        root = '/api/writing-requirements/advice'
        fields = {**empty_fields(), 'title': 'Lantern cataloguing', 'direction': 'Shelf grouping'}
        with patch('services.paper_embedding_service.embed_query', side_effect=AssertionError('No cloud retrieval')), \
                patch('services.writing_advice.call_writing_core', side_effect=fake_model) as model:
            response = self.student.post(root + '/preview', json={'fields': fields, 'retrieval_mode': 'research'})
            self.assertEqual(response.status_code, 200, response.json)
            preview = response.json['data']
            refs = preview['automatic_references']
            self.assertEqual(refs['status'], 'direct')
            self.assertEqual([item['resource_id'] for item in refs['papers']], [key])
            self.assertTrue(refs['papers'][0]['checks'][0]['citation_id'])
            self.assertTrue(preview['require_paper_evidence'])
            source = preview['sources'][0]
            self.assertEqual((source['resource_id'], source['content_kind']), (key, 'paper_reference'))
            self.assertLessEqual(len(source['excerpt']), 280)
            self.assertIn('第4页', source['section'])
            self.assertIn('lantern cataloguing process', source['excerpt'])
            self.assertNotIn('4.1 Experimental validation', source['excerpt'])
            self.assertIn(source['excerpt'], self.index.excerpt(1, source['citation_id'])['excerpt'])
            model.assert_not_called()
            request = {'fields': fields, 'preview_token': preview['preview_token'], 'consent': True}
            self.assertEqual(self.manager.post(root + '/generate', json=request).status_code, 409)
            self.assertEqual(self.student.post(root + '/generate', json={**request, 'consent': False}).status_code, 400)
            reply = self.student.post(root + '/generate', json=request)
            self.assertEqual(reply.status_code, 200, reply.json)
            generated = reply.json['data']
            model.assert_called_once_with({'fields': validate_fields(fields), 'sources': preview['sources'],
                                           'reference_structures': preview['reference_structures'],
                                           'outline_depth': 3, 'require_paper_evidence': True})
            self.assertEqual(generated['automatic_references'], refs)
            self.assertEqual(generated['advice']['evidence'][0]['citation_id'], source['citation_id'])
            self.assertEqual(generated['advice']['suggestions'][0]['evidence_ids'], ['E1'])
            self.assertEqual(self.student.post(root + '/generate', json=request).json['data'], generated)
            model.assert_called_once()
        saved = self.student.post(root + '/history', json={'save_token': generated['save_token']})
        self.assertEqual(saved.status_code, 200, saved.json)
        self.assertEqual(saved.json['data']['result']['automatic_references'], refs)
        restored = saved.json['data']['result']['advice']
        self.assertEqual(restored['schema_version'], 3)
        self.assertEqual(restored['outline'][0]['evidence_ids'], ['E1'])
        self.assertEqual(restored['outline'][0]['children'][0]['children'][0]['title'], '已有材料与放置位置')

    def test_automatic_advice_rejects_an_unlinked_excerpt_and_a_generic_method_match(self):
        from services.writing_automatic_references import automatic_conditions, select_automatic_references
        key, path, _ = self.archive_pdf_fixture(body=True)
        self.index.attach_archive_pdf(key, path)
        root = '/api/writing-requirements/advice'
        fields = {**empty_fields(), 'title': 'Lantern cataloguing', 'direction': 'Shelf grouping'}
        preview = self.student.post(root + '/preview', json={'fields': fields, 'retrieval_mode': 'research'}).json['data']
        unlinked = fake_model({**preview, 'outline_depth': 3})
        unlinked['advice']['outline'][0]['evidence_ids'] = []
        with patch('services.writing_advice.call_writing_core', return_value=unlinked):
            reply = self.student.post(root + '/generate', json={
                'fields': fields, 'preview_token': preview['preview_token'], 'consent': True})
        self.assertEqual((reply.status_code, reply.json['code']), (502, 'advice_evidence_links'))
        topic = {**fields, 'title': '基于时序预测的运维指标异常检测', 'direction': '时间序列预测与运维异常检测'}
        rows = automatic_conditions(topic)
        robot = {'status': 'borrow', 'advice_token': 'synthetic-not-to-be-sent', 'checks': [
            {'condition': row['text'], 'mode': row['mode'], 'status': 'not_verified' if row['kind'] == 'object' else 'supported'}
            for row in rows]}
        with patch('services.writing_automatic_references.find_evidence', return_value={'candidates': [robot]}):
            self.assertEqual(select_automatic_references(1, 'owner-1', topic), ('no_match', []))

    def test_content_only_topic_reaches_preview_generation_and_history(self):
        key, path, _ = self.archive_pdf_fixture(body=True)
        self.index.attach_archive_pdf(key, path)
        root = '/api/writing-requirements/advice'
        fields = {**empty_fields(), 'completed_work': '计划研究 Lantern cataloguing。'}
        with patch('services.writing_advice.call_writing_core', side_effect=fake_model) as model:
            reply = self.student.post(root + '/preview', json={'fields': fields, 'retrieval_mode': 'research'})
            self.assertEqual(reply.status_code, 200, reply.json)
            preview = reply.json['data']
            self.assertEqual(preview['fields'], fields)
            self.assertIn(key, [paper['resource_id'] for paper in preview['automatic_references']['papers']])
            self.assertTrue(any(row['resource_id'] == key for row in preview['sources']))
            request = {'fields': fields, 'preview_token': preview['preview_token'], 'consent': True}
            edited = self.student.post(root + '/generate', json={**request, 'fields': {**fields, 'completed_work': '计划研究 Lantern cataloguing 的改进。'}})
            self.assertEqual(edited.status_code, 409, edited.json)
            model.assert_not_called()
            reply = self.student.post(root + '/generate', json=request)
            self.assertEqual(reply.status_code, 200, reply.json)
            model.assert_called_once()
            saved = self.student.post(root + '/history', json={'save_token': reply.json['data']['save_token']})
            self.assertEqual(saved.status_code, 200, saved.json)
            self.assertEqual(saved.json['data']['fields'], fields)
            listed = self.student.get(root + '/history', query_string={'q': 'Lantern'}).json['data']['items']
            self.assertEqual(listed[0]['title'], fields['completed_work'])

    def test_content_topics_exclude_generic_progress_and_respect_explicit_title(self):
        fields = {**empty_fields(), 'title': '题目待定', 'direction': '暂未确定'}
        for text in ('已完成数据采集，计划开展对比实验。', '不研究图像分割。', '正在整理资料。'):
            self.assertEqual(automatic_conditions({**fields, 'completed_work': text}), [])
        rows = automatic_conditions({**fields, 'completed_work': '计划研究运维指标异常检测。暂不做图像分割。'})
        self.assertEqual([(r['text'], r['source']) for r in rows], [('运维指标异常检测', 'completed_work')])
        titled = {**fields, 'title': '知识图谱'}
        self.assertEqual(automatic_conditions(titled), automatic_conditions({**titled, 'completed_work': '计划研究图像分割。'}))

    def test_automatic_advice_does_not_confuse_missing_topic_with_no_paper(self):
        root = '/api/writing-requirements/advice'
        with patch('services.writing_advice.call_writing_core', side_effect=fake_model) as model:
            vague = self.student.post(root + '/preview', json={'fields': {**empty_fields(), 'title': '帮我写一篇计算机论文'}, 'retrieval_mode': 'research'})
            self.assertEqual((vague.status_code, vague.json['code']), (422, 'topic_detail'))
            fields = {**empty_fields(), 'title': '盐雾环境中的硅酸盐玻璃磨耗'}
            response = self.student.post(root + '/preview', json={'fields': fields, 'retrieval_mode': 'research'})
            self.assertEqual(response.status_code, 200, response.json)
            preview = response.json['data']
            self.assertEqual(preview['automatic_references'], {'status': 'no_match', 'papers': []})
            model.assert_not_called()
            reply = self.student.post(root + '/generate', json={
                'fields': fields, 'preview_token': preview['preview_token'], 'consent': True})
            self.assertEqual(reply.status_code, 200, reply.json)
            self.assertEqual(reply.json['data']['automatic_references'], preview['automatic_references'])
            model.assert_called_once()

    def test_confirmed_writing_conditions_drive_local_checks_and_bind_account_and_version(self):
        key, path, _ = self.archive_pdf_fixture(body=True)
        self.index.attach_archive_pdf(key, path)
        root = '/api/writing-requirements/evidence'
        fields = {**empty_fields(), 'title': 'Lantern cataloguing', 'direction': 'Shelf grouping'}
        self.assertEqual(self.app.test_client().post(root + '/preview', json={'fields': fields}).status_code, 401)
        preview = self.student.post(root + '/preview', json={'fields': fields}).json['data']
        self.assertEqual(preview['conditions'][0]['terms'], [fields['title']])
        req = {'fields': fields, 'preview_token': preview['preview_token'], 'confirmed': True,
               'conditions': [{'text': text, 'terms': [text], 'kind': kind, 'mode': 'required'} for text, kind in (
                   ('Lantern cataloguing', 'object'), ('Shelf grouping', 'method'), ('Reservation validation', 'validation'))]}
        self.assertEqual(self.manager.post(root + '/check', json=req).status_code, 409)
        self.assertEqual(self.student.post(root + '/check', json={**req, 'fields': {**fields, 'title': 'Changed input'}}).status_code, 409)
        self.assertEqual(self.student.post(root + '/check', json={**req, 'confirmed': False}).status_code, 400)
        with patch('services.paper_embedding_service.embed_query', side_effect=AssertionError('No external query')) as model:
            response = self.student.post(root + '/check', json=req)
            model.assert_not_called()
        self.assertEqual(response.status_code, 200, response.json)
        result = response.json['data']
        self.assertEqual(result['status'], 'direct')
        self.assertFalse(result['model_used'])
        self.assertEqual(result['retrieval_mode'], 'local_lexical')
        self.assertEqual(result['fallback_reason'], 'index_missing')
        paper = result['candidates'][0]
        self.assertEqual(paper['resource_id'], key)
        self.assertEqual(paper['reason'], 'linked_required')
        for item in paper['checks']:
            self.assertEqual(item['status'], 'supported')
            self.assertIn('第4页', item['section'])
            citation = self.student.get('/api/knowledge/citations/' + item['citation_id'], query_string={'expected_sha256': paper['sha256']})
            self.assertEqual(citation.json['data']['resource_id'], key)
            self.assertIn(item['matched_term'].casefold(), citation.json['data']['excerpt'].casefold())
        conditions = deepcopy(req['conditions'])
        conditions[1]['mode'] = 'excluded'
        denied = self.student.post(root + '/check', json={**req, 'conditions': conditions}).json['data']
        self.assertEqual(denied['status'], 'no_match')
        self.assertEqual(denied['candidates'][0]['reason'], 'excluded_term')
        self.assertNotIn('advice_token', denied['candidates'][0])
        self.assertEqual(denied['candidates'][0]['checks'][1]['status'], 'excluded_match')
        conditions[1].update(mode='required', terms=['pressure tolerances'])
        partial = self.student.post(root + '/check', json={**req, 'conditions': conditions}).json['data']
        self.assertEqual(partial['status'], 'borrow')
        self.assertEqual(partial['candidates'][0]['reason'], 'required_unverified')
        self.assertNotIn('matched_term', partial['candidates'][0]['checks'][1])
        self.assertEqual(partial['candidates'][0]['checks'][1]['status'], 'not_verified')
        self.assertEqual(self.index.get(1, key)['revision'], 1)
        self.assertEqual(self.student.get('/api/writing-requirements/draft').json['data']['revision'], 0)

    def test_writing_guide_keeps_catalog_only_outcomes_and_version_bound_headings_separate(self):
        key, pdf, _ = self.archive_pdf_fixture(body=True)
        catalog_hash = self.index.curated_paper(key)['sha256']
        url = '/api/paper-references/' + key + '/writing-guide'

        def guide(digest, requested, client=None):
            return (client or self.student).get(url, query_string={'expected_sha256': digest, 'outcome_type': requested},
                                                headers={'Accept': 'application/json'})

        self.assertEqual(guide(catalog_hash, 'algorithm', client=self.app.test_client()).status_code, 401)
        self.assertEqual(guide('x', 'algorithm').status_code, 422)
        catalog = guide(catalog_hash, 'algorithm').json['data']
        self.assertEqual((catalog['status'], catalog['outcome'], catalog['sections']), ('catalog_only', None, []))
        self.index.attach_archive_pdf(key, pdf)
        detail = self.index.get(2, key)
        digest = detail['sha256']
        self.assertEqual(guide(catalog_hash, 'algorithm').status_code, 409)
        before = guide(digest, 'algorithm')
        self.assertIn('no-store', before.headers['Cache-Control'])
        self.assertEqual(before.json['data']['outcome']['match'], 'unknown')
        self.assertEqual(before.json['data']['outcome']['sources'], [])
        marker = next(row for row in before.json['data']['sections'] if row['title'] == '4.1 Experimental validation')
        self.assertEqual((marker['location'], marker['kind']), ('第4页第1行', 'evaluation'))
        original = self.student.get('/api/knowledge/citations/' + marker['citation_id'], query_string={'expected_sha256': digest})
        self.assertTrue(original.json['data']['excerpt'].startswith(marker['title']))
        self.assertNotIn('lantern cataloguing process', json.dumps(before.json['data']))
        reviewed = self.manager.put('/api/paper-references/' + key + '/outcome-review', json={'sha256': digest, 'revision': 1,
            'outcome_type': 'application', 'evidence_ids': [marker['citation_id']]})
        self.assertEqual(reviewed.status_code, 200, reviewed.json)
        for asked, expected in [('application', 'same'), ('algorithm', 'different'), ('hybrid', 'partial'), ('unspecified', 'unknown')]:
            reply = guide(digest, asked)
            self.assertEqual(reply.status_code, 200, reply.json)
            actual = reply.json['data']['outcome']
            self.assertEqual((actual['paper'], actual['requested'], actual['match']), ('application', asked, expected))
            self.assertEqual(actual['sources'][0]['citation_id'], marker['citation_id'])
        revoked = self.manager.put('/api/paper-references/' + key + '/outcome-review', json={'sha256': digest, 'revision': 2,
            'outcome_type': 'unspecified', 'evidence_ids': []})
        self.assertEqual(revoked.status_code, 200, revoked.json)
        self.assertEqual(guide(digest, 'algorithm').json['data']['outcome']['paper'], 'unspecified')
        path = self.index.pdf_asset(key)[1]
        path.write_bytes(path.read_bytes() + b'changed')
        self.assertEqual(guide(digest, 'algorithm').status_code, 409)

    def test_outcome_queue_reports_only_current_archives_and_does_not_publish(self):
        key, pdf, _ = self.archive_pdf_fixture(body=True)
        queue = '/api/paper-references/outcome-queue'
        endpoint = '/api/paper-references/' + key
        self.assertEqual(self.app.test_client().get(queue, headers={'Accept': 'application/json'}).status_code, 401)
        self.assertEqual(self.student.get(queue).status_code, 403)
        before = self.manager.get(queue)
        self.assertIn('no-store', before.headers['Cache-Control'])
        [row] = before.json['data']
        self.assertEqual((row['id'], row['status'], row['reference_pdf']), (key, 'catalog_only', None))
        self.assertEqual(row['outcome_type'], 'unspecified')
        self.index.attach_archive_pdf(key, pdf)
        detail = self.index.get(2, key)
        self.assertNotEqual(detail['sha256'], row['sha256'])
        digest = detail['sha256']
        [row] = self.manager.get(queue).json['data']
        self.assertEqual((row['status'], row['reference_pdf']['sha256']), ('unreviewed', digest))
        self.assertEqual(set(row), {'id', 'title', 'author', 'sha256', 'reference_pdf', 'status', 'has_suggestion', 'outcome_type', 'reviewed_at'})
        self.assertEqual(self.manager.get(endpoint, query_string={'expected_sha256': '0' * 64}).status_code, 409)
        current = self.manager.get(endpoint, query_string={'expected_sha256': digest})
        self.assertEqual(current.json['data']['revision'], 1)
        self.assertEqual(current.json['data']['profile']['outcome_type'], 'unspecified')
        evidence = next(chunk for chunk in detail['chunks'] if chunk['section'].startswith('4.1 Experimental'))
        change = {'sha256': digest, 'revision': 1, 'outcome_type': 'algorithm', 'evidence_ids': [evidence['citation_id']]}
        self.assertEqual(self.student.put(endpoint + '/outcome-review', json=change).status_code, 403)
        self.assertEqual(self.manager.put(endpoint + '/outcome-review', json=change).status_code, 200)
        [row] = self.manager.get(queue).json['data']
        self.assertEqual((row['status'], row['outcome_type']), ('confirmed', 'algorithm'))
        self.assertIsNotNone(row['reviewed_at'])
        self.assertEqual(self.manager.put(endpoint + '/outcome-review', json=change).status_code, 409)
        clear = {**change, 'revision': 2, 'outcome_type': 'unspecified', 'evidence_ids': []}
        self.assertEqual(self.manager.put(endpoint + '/outcome-review', json=clear).status_code, 200)
        [row] = self.manager.get(queue).json['data']
        self.assertEqual((row['status'], row['outcome_type']), ('cleared', 'unspecified'))

    def test_writing_guide_uses_the_real_heading_instead_of_wrapped_toc_or_chapter_preview(self):
        title = '第四章 预约方案研究方法'
        summary = '第四章首先介绍预约方案的研究方法'
        def chunk(heading, location, suffix, text):
            return {'section': heading + ' · ' + location, 'text': heading + '\n' + text, 'citation_id': 'K' + suffix * 12}
        chunks = [chunk(title, '第9页第2行', 'a', '4.1 研究动机 ........ 14\n4.2 方法设计 ........ 16'),
                  chunk(summary, '第12页第3行', 'b', '本章接下来给出我们的研究过程。'),
                  chunk(title, '第28页第4行', 'c', '本节给出实际使用的数据和实现步骤。')]
        detail = {'headings': [{'title': row['text'].splitlines()[0], 'location': row['section'].split(' · ')[1]} for row in chunks],
                  'chunks': chunks}
        self.assertEqual(original_sections(detail, 'algorithm'), [{'kind': 'method', 'title': title,
                           'location': '第28页第4行', 'citation_id': 'K' + 'c' * 12}])

    def test_reading_contents_keeps_numeric_order_and_only_links_matching_body(self):
        headings = ['第二章 方法', '1.10 小结', '1.2 研究问题', '1.2.1 数据', '1.2 研究问题', '1. 绪论']
        indexed = {('1.2 研究问题', '第12页第4行'): ('body', 0), ('1.2 数据', '第3页第1行'): ('wrong', 0)}
        chapters = reading_contents([{'heading': h} for h in headings], indexed)
        self.assertEqual([c['title'] for c in chapters], ['绪论', '方法'])
        rows = chapters[0]['sections']
        self.assertEqual([r['number'] for r in rows], ['1.2', '1.2.1', '1.10'])
        self.assertEqual((rows[0]['citation_id'], rows[0]['page']), ('body', 12))
        self.assertNotIn('citation_id', rows[1])
        self.assertEqual(reading_contents([], indexed)[0]['title'], '')

    def test_writing_guide_prefers_concrete_titles_and_returns_later_sections(self):
        specs = [
            ('第四章针对实验系统阐述了部署过程', '该句只是绪论里的章节预告。', None),
            ('4.1 实验设置', '', 'evaluation'),
            ('4.2 实验环境', '本节列出处理器、运行环境和工具版本，没有评价指标。', 'evaluation'),
            ('5.2.2 实验系统整体设计', '设计分为申请处理和结果传回，分别交代模块的任务。', 'implementation'),
            ('5.2.6 实验系统整体全貌和功能实现流程', '先提交表格，经过系统校验，再返回一份清单。', 'implementation'),
            ('3.4.7 评估指标', '本研究用正确条目数除以全部条目数定义一致率。', 'evaluation'),
            ('6.2.3 峰值信噪比分析', '本章定义信噪比用于衡量两种结果的相似程度。', 'evaluation'),
            ('6.3 实验系统性能评估', '实际性能由统一数据集中的返回速度与吞吐量衡量。', 'evaluation'),
            ('3.1 训练算法与方法', '通过三阶段处理，把输入数据转换为最终结果。', 'method'),
            ('1.1 研究背景及意义', '本问题来自多个部门保存不同角色的申请表。', 'background'),
        ]
        headings, chunks = [], []
        for page, (title, body, _) in enumerate(specs, 1):
            location = f'第{page}页第1行'
            headings.append({'title': title, 'location': location})
            chunks.append({'section': title + ' · ' + location, 'text': title + '\n' + body, 'citation_id': f'K{page:012x}'})
        rows = original_sections({'headings': headings, 'chunks': chunks}, 'application')
        self.assertEqual({row['title']: row['kind'] for row in rows}, {title: kind for title, _, kind in specs if kind})
        evaluation = [row['title'] for row in rows if row['kind'] == 'evaluation']
        self.assertEqual(evaluation[:2], [specs[5][0], specs[6][0]])
        self.assertEqual(evaluation[-1], specs[1][0])

    def test_writing_outline_accepts_guide_section_beyond_the_first_two_and_keeps_the_limit(self):
        key, pdf, _ = self.archive_pdf_fixture(body=True, outline=True, extra_evaluation=True)
        self.index.attach_archive_pdf(key, pdf)
        digest = self.index.get(1, key)['sha256']
        root = '/api/paper-references/' + key
        rows = self.student.get(root + '/writing-guide', query_string={'expected_sha256': digest}).json['data']['sections']
        evaluated = [row for row in rows if row['kind'] == 'evaluation']
        self.assertGreater(len(evaluated), 2)
        source = evaluated[2]
        req = {'expected_sha256': digest, 'subject': 'Artificial outline expanded chapter', 'outcome_type': 'algorithm',
               'citation_ids': [source['citation_id']]}
        result = self.student.post(root + '/writing-outline', json=req)
        self.assertEqual(result.status_code, 200, result.json)
        self.assertEqual(result.json['data']['sources'], [source])
        self.assertEqual(self.student.post(root + '/writing-outline', json={**req, 'expected_sha256': '0' * 64}).status_code, 409)
        self.assertEqual(self.student.post(root + '/writing-outline', json={**req, 'citation_ids': [row['citation_id'] for row in rows[:5]]}).status_code, 422)

    def test_chapter_recommendation_reaches_preview_without_running_a_model_or_saving_a_draft(self):
        key, pdf, _ = self.archive_pdf_fixture(body=True, outline=True, extra_evaluation=True)
        self.index.attach_archive_pdf(key, pdf)
        digest = self.index.get(1, key)['sha256']
        root = '/api/paper-references/' + key
        url = root + '/writing-guide'
        data = {'expected_sha256': digest, 'outcome_type': 'algorithm', 'subject': 'Explain the accuracy formula', 'focus': ''}
        self.assertEqual(self.app.test_client().post(url, json=data).status_code, 401)
        self.assertEqual(self.student.post(url, json={**data, 'focus': None}).status_code, 422)
        self.assertEqual(self.student.post(url, json={**data, 'focus': 'x' * 201}).status_code, 422)
        self.assertEqual(self.student.post(url, json={**data, 'expected_sha256': '0' * 64}).status_code, 409)
        with patch('services.paper_outline_refinement.call_local_outline_model') as model:
            reply = self.student.post(url, json=data)
            self.assertEqual(reply.status_code, 200, reply.json)
            self.assertEqual(reply.headers['Cache-Control'], 'private, no-store')
            result = reply.json['data']
            sections = {row['citation_id']: row['title'] for row in result['sections']}
            recommended = result['recommendation']['items']
            self.assertEqual([(sections[row['citation_id']], row['basis']) for row in recommended],
                             [('4.2 Evaluation metrics', 'metric_calculation')])
            ids = [row['citation_id'] for row in recommended]
            selection = {key: data[key] for key in ('expected_sha256', 'outcome_type', 'subject')}
            selection['citation_ids'] = ids
            outline = self.student.post(root + '/writing-outline', json=selection)
            self.assertEqual(outline.status_code, 200, outline.json)
            self.assertEqual([row['citation_id'] for row in outline.json['data']['sources']], ids)
            preview = self.student.post(root + '/writing-outline/refinement/preview', json=selection)
            self.assertEqual(preview.status_code, 200, preview.json)
            self.assertEqual(preview.json['data']['metric_evidence']['status'], 'calculation')
            for focus in ('Write the PSNR formula', '蜀地铜器锻铸工艺'):
                unrelated = self.student.post(url, json={**data, 'focus': focus}).json['data']
                self.assertEqual(unrelated['recommendation'], {'subject': data['subject'], 'focus': focus, 'items': []})
            meaning = self.student.post(url, json={**data, 'focus': 'Explain what PSNR measures'}).json['data']['recommendation']['items']
            self.assertEqual([(sections[row['citation_id']], row['basis']) for row in meaning],
                             [('4.4 PSNR evaluation', 'metric_definition')])
            model.assert_not_called()
        self.assertEqual(self.student.get('/api/paper-references/outline-draft?summary=1').json['data']['revision'], 0)

    def test_local_outline_rechecks_selected_chapters_and_does_not_save_or_export_paper_text(self):
        key, pdf, _ = self.archive_pdf_fixture(body=True, outline=True)
        archive_sha = self.index.curated_paper(key)['sha256']
        root = '/api/paper-references/' + key
        url = root + '/writing-outline'
        subject = 'Proposed collection management topic'
        body = {'expected_sha256': archive_sha, 'subject': subject, 'outcome_type': 'algorithm', 'citation_ids': ['K' + '0' * 12]}
        self.assertEqual(self.app.test_client().post(url, json=body).status_code, 401)
        self.assertEqual(self.student.post(url, json=body).status_code, 422)
        self.index.attach_archive_pdf(key, pdf)
        detail = self.index.get(1, key)
        body['expected_sha256'] = detail['sha256']
        guide = self.student.get(root + '/writing-guide', query_string={'expected_sha256': detail['sha256']}).json['data']
        sections = {row['title']: row for row in guide['sections']}
        ids = [sections[title]['citation_id'] for title in ('2.1 Research methods', '3.1 System design', '4.1 Experimental validation')]
        body['citation_ids'] = ids
        raw_outline = next(row['citation_id'] for row in detail['chunks'] if row['section'].startswith('章节标题索引'))
        foreign_citation = self.parsed()['chunks'][0]['citation_id']
        for altered, status in [({'citation_ids': []}, 422), ({'citation_ids': ids * 2}, 422), ({'citation_ids': [ids[0]] * 2}, 422),
                                ({'citation_ids': [raw_outline]}, 409), ({'citation_ids': [foreign_citation]}, 409),
                                ({'subject': ' '}, 422), ({'expected_sha256': archive_sha}, 409),
                                ({'outcome_type': 'guessed'}, 422), ({'paper_text': 'not an input'}, 422)]:
            self.assertEqual(self.student.post(url, json={**body, **altered}).status_code, status)
        result = self.student.post(url, json=body)
        self.assertEqual(result.status_code, 200, result.json)
        self.assertIn('no-store', result.headers['Cache-Control'])
        row = result.json['data']
        self.assertEqual((row['subject'], row['method'], row['paper']['sha256']), (subject, 'local_template', detail['sha256']))
        self.assertEqual([c['kind'] for c in row['chapters']], ['background', 'method', 'evaluation', 'closing'])
        self.assertEqual([s['citation_id'] for s in row['sources']], ids)
        self.assertEqual(row['unassigned_ids'], [ids[1]])
        self.assertEqual(row['chapters'][1]['citation_ids'], [ids[0]])
        self.assertEqual(row['chapters'][2]['citation_ids'], [ids[2]])
        self.assertFalse(row['chapters'][0]['citation_ids'])
        self.assertTrue(all(c['materials'] for c in row['chapters']))
        self.assertNotIn('Artificial method used to review', json.dumps(row))
        self.assertNotIn(sections['1.1 Catalogue validation']['citation_id'], json.dumps(row))
        for requested, kinds in [('application', ['implementation']), ('hybrid', ['method', 'implementation']), ('unspecified', ['design'])]:
            choice = self.student.post(url, json={**body, 'outcome_type': requested, 'citation_ids': [ids[-1]]}).json['data']
            self.assertEqual([c['kind'] for c in choice['chapters'][1:-2]], kinds)
        self.assertFalse((self.root / 'drafts.sqlite3').exists())
        self.assertFalse((self.root / 'advice.sqlite3').exists())
        self.assertFalse((self.root / 'evidence.sqlite3').exists())
        self.assertEqual(self.index.get(1, key)['revision'], detail['revision'])
        asset = self.index.pdf_asset(key)[1]
        asset.write_bytes(asset.read_bytes() + b'changed')
        self.assertEqual(self.student.post(url, json=body).status_code, 409)

    def test_metric_preview_separates_calculation_definition_and_missing_evidence(self):
        key, pdf, _ = self.archive_pdf_fixture(body=True, outline=True, extra_evaluation=True)
        self.index.attach_archive_pdf(key, pdf)
        digest = self.index.get(1, key)['sha256']
        root = '/api/paper-references/' + key
        guide = self.student.get(root + '/writing-guide', query_string={'expected_sha256': digest}).json['data']
        ids = {row['title']: row['citation_id'] for row in guide['sections']}
        cases = [
            ('Explain the accuracy formula', ['4.2 Evaluation metrics', '4.3 Test setup'],
             'calculation', ['4.2 Evaluation metrics'], 'ready'),
            ('Write the PSNR formula', ['4.4 PSNR evaluation', '4.2 Evaluation metrics'],
             'definition_only', ['4.4 PSNR evaluation'], 'no_evidence'),
            ('Write the PSNR formula', ['4.4 PSNR evaluation', '4.1 Experimental validation'],
             'definition_only', ['4.4 PSNR evaluation'], 'ready'),
            ('Explain the PSNR formula', ['4.3 Test setup'], 'not_found', [], 'no_evidence'),
        ]
        self.app.config.update(LOCAL_OUTLINE_MODEL_URL='http://127.0.0.1:11434/v1', LOCAL_OUTLINE_MODEL='synthetic')
        with patch('services.paper_outline_refinement.call_local_outline_model') as model:
            for subject, selected, state, references, preview_status in cases:
                with self.subTest(state=state):
                    body = {'subject': subject, 'outcome_type': 'algorithm', 'expected_sha256': digest,
                            'citation_ids': [ids[title] for title in selected]}
                    reply = self.student.post(root + '/writing-outline/refinement/preview', json=body)
                    self.assertEqual(reply.status_code, 200, reply.json)
                    data = reply.json['data']
                    self.assertEqual(data['status'], preview_status)
                    self.assertEqual('preview_token' in data, preview_status == 'ready')
                    self.assertEqual(data['metric_evidence'], {'status': state, 'calculation_requested': True,
                                     'citation_ids': [ids[title] for title in references]})
            model.assert_not_called()

    def test_refinement_preview_and_confirmation_only_use_selected_pdf_text(self):
        key, pdf, _ = self.archive_pdf_fixture(body=True, outline=True)
        self.index.attach_archive_pdf(key, pdf)
        digest = self.index.get(1, key)['sha256']
        base = '/api/paper-references/' + key
        root = base + '/writing-outline/refinement'
        guide = self.student.get(base + '/writing-guide', query_string={'expected_sha256': digest}).json['data']
        sections = {row['title']: row['citation_id'] for row in guide['sections']}
        evaluation = sections['4.1 Experimental validation']
        background = sections['1.2 Research background']
        implementation = sections['3.1 System design']
        selection = {'expected_sha256': digest, 'subject': 'Artificial reservation thesis', 'outcome_type': 'algorithm',
                     'citation_ids': [evaluation, background, implementation]}
        quote = 'We compare two baselines in the same artificial reservation case.'
        def respond(_, payload):
            key = payload['actions']['evaluation']['compare_baselines']['evidence_ids'][0]
            return {'refinements': [{'chapter': 'evaluation', 'action': 'compare_baselines', 'evidence_id': key}]}

        with patch('services.paper_outline_refinement.call_local_outline_model', side_effect=respond) as model:
            self.app.config.update(LOCAL_OUTLINE_MODEL_URL='', LOCAL_OUTLINE_MODEL='')
            self.assertEqual(self.app.test_client().post(root + '/preview', json=selection).status_code, 401)
            stopped = self.student.post(root + '/preview', json=selection)
            self.assertIn('no-store', stopped.headers['Cache-Control'])
            self.assertEqual(stopped.json['data']['status'], 'unconfigured')
            self.assertNotIn('preview_token', stopped.json['data'])
            self.app.config.update(LOCAL_OUTLINE_MODEL_URL='http://127.0.0.1:11434/v1', LOCAL_OUTLINE_MODEL='synthetic')
            unready = self.student.post(root + '/preview', json={**selection, 'citation_ids': [background, implementation]}).json['data']
            self.assertEqual(unready['status'], 'no_body')
            self.assertNotIn('preview_token', unready)
            without_cues = self.student.post(root + '/preview', json={**selection,
                'citation_ids': [sections['2.1 Research methods']]}).json['data']
            self.assertEqual(without_cues['sources'][0]['state'], 'usable')
            self.assertEqual(without_cues['status'], 'no_evidence')
            self.assertNotIn('preview_token', without_cues)
            prepared = self.student.post(root + '/preview', json=selection).json['data']
            self.assertEqual([row['state'] for row in prepared['sources']], ['usable', 'heading_only', 'structure_only'])
            self.assertEqual([row['excerpt'] for row in prepared['sources'][1:]], ['', ''])
            self.assertIn(quote, prepared['sources'][0]['excerpt'])
            self.assertNotIn('4.1 Experimental validation', prepared['sources'][0]['excerpt'])
            self.assertNotIn('Artificial method used to review', json.dumps(prepared))
            request = {'selection': selection, 'preview_token': prepared['preview_token'], 'confirmed': True}
            self.assertEqual(self.student.post(root + '/generate', json={**request, 'confirmed': False}).status_code, 400)
            self.assertEqual(self.other.post(root + '/generate', json=request).status_code, 409)
            self.assertEqual(self.student.post(root + '/generate', json={**request, 'selection': {**selection, 'subject': 'Changed subject'}}).status_code, 409)
            self.assertEqual(self.student.post(root + '/generate', json={**request, 'selection': {**selection, 'citation_ids': [evaluation]}}).status_code, 409)
            self.app.config['LOCAL_OUTLINE_MODEL'] = 'other-local-model'
            self.assertEqual(self.student.post(root + '/generate', json=request).status_code, 409)
            self.app.config['LOCAL_OUTLINE_MODEL'] = 'synthetic'
            model.assert_not_called()
            success = self.student.post(root + '/generate', json=request)
            self.assertEqual(success.status_code, 200, success.json)
            data = success.json['data']
            self.assertIn(quote, data['refinements'][0]['quote'])
            self.assertIn(data['refinements'][0]['quote'], prepared['sources'][0]['excerpt'])
            self.assertEqual(data['refinements'][0]['citation_id'], evaluation)
            self.assertEqual(data['unresolved_chapters'], ['background', 'method', 'closing'])
            destination, payload = model.call_args.args
            self.assertEqual(destination, ('127.0.0.1', 11434, '/v1/chat/completions', 'synthetic'))
            self.assertTrue(all(row['citation_id'] == evaluation and row['excerpt'] in prepared['sources'][0]['excerpt']
                                for row in payload['sources']))
            self.assertEqual(set(payload), {'subject', 'outcome_type', 'sources', 'actions'})
            self.assertEqual(self.student.post(root + '/generate', json=request).json['data'], data)
            model.assert_called_once()

            new = self.student.post(root + '/preview', json=selection).json['data']
            request['preview_token'] = new['preview_token']
            model.side_effect = None
            model.return_value = {'refinements': [{'chapter': 'evaluation', 'action': 'compare_baselines', 'evidence_id': 'S999'}]}
            failed = self.student.post(root + '/generate', json=request)
            self.assertEqual(failed.status_code, 502)
            self.assertNotIn('data', failed.json)
            self.assertEqual(self.student.post(root + '/generate', json=request).status_code, 409)
            self.assertEqual(model.call_count, 2)
            later = self.student.post(root + '/preview', json=selection).json['data']
            request['preview_token'] = later['preview_token']
            asset = self.index.pdf_asset(key)[1]
            asset.write_bytes(asset.read_bytes() + b'changed')
            self.assertEqual(self.student.post(root + '/generate', json=request).status_code, 409)
            self.assertEqual(model.call_count, 2)
        self.assertFalse((self.root / 'drafts.sqlite3').exists())
        self.assertFalse((self.root / 'advice.sqlite3').exists())

    def test_outline_draft_restores_only_current_account_and_paper_version(self):
        key, pdf, _ = self.archive_pdf_fixture(body=True, outline=True)
        self.index.attach_archive_pdf(key, pdf)
        digest = self.index.get(1, key)['sha256']
        paper_url = '/api/paper-references/' + key
        url = '/api/paper-references/outline-draft'
        history_url = '/api/writing-requirements/draft'
        guide = self.student.get(paper_url + '/writing-guide', query_string={'expected_sha256': digest}).json['data']
        sections = {row['kind']: row['citation_id'] for row in guide['sections']}
        selection = {'expected_sha256': digest, 'subject': 'Synthetic draft', 'outcome_type': 'algorithm',
                     'citation_ids': [sections['evaluation'], sections['method']]}
        template = self.student.post(paper_url + '/writing-outline', json=selection).json['data']
        quote = 'We compare two baselines in the same artificial reservation case.'
        approved = {'chapter': 'evaluation', 'text': '先说明对照方法与共同验证条件，再比较自己的结果。', 'citation_id': sections['evaluation']}
        body = {'revision': 0, 'resource_id': key, 'selection': selection, 'adopted': [approved]}
        anon = self.app.test_client()
        self.assertEqual(anon.get(url, headers={'Accept': 'application/json'}).status_code, 401)
        self.assertEqual(anon.put(url, json=body).status_code, 401)
        self.assertEqual(self.student.get(url + '?summary=1').json['data'], {'revision': 0, 'saved_at': None})
        self.assertEqual(self.student.get(url + '?summary=1&summary=1').status_code, 422)
        initial_requirements = self.student.get(history_url).json['data']
        with patch('services.paper_outline_refinement.call_local_outline_model') as model:
            for forged in [[{**approved, 'quote': quote}], [{**approved, 'text': 'Unverified suggestion'}],
                           [{**approved, 'citation_id': sections['method']}], [approved, approved]]:
                self.assertEqual(self.student.put(url, json={**body, 'adopted': forged}).status_code, 422)
            result = self.student.put(url, json=body)
            self.assertEqual(result.status_code, 200, result.json)
            self.assertIn('no-store', result.headers['Cache-Control'])
            self.assertEqual(self.student.put(url, json=body).status_code, 409)
            self.assertEqual(self.student.delete(url, json={'revision': 0}).status_code, 409)
            self.assertIsNone(self.other.get(url).json['data']['draft'])
            restored = self.student.get(url).json['data']
            self.assertFalse(restored['unavailable'])
            self.assertEqual(restored['draft'], {'schema_version': 1, 'outline': template, 'adopted': [approved]})
            self.assertNotIn(quote, json.dumps(restored))
            self.assertNotIn('quote', json.dumps(restored))
            with patch('services.paper_outline_refinement.matches_writing_action', return_value=False):
                rechecked = self.student.get(url).json['data']
                self.assertEqual(rechecked['excluded_suggestions'], 1)
                self.assertFalse(rechecked['unavailable'])
                self.assertEqual(rechecked['revision'], restored['revision'])
                self.assertEqual(rechecked['draft']['outline'], restored['draft']['outline'])
                self.assertEqual(rechecked['draft']['adopted'], [])
                self.assertEqual(self.student.put(url, json={**body, 'revision': 1}).status_code, 422)
            self.assertEqual(self.student.get(url).json['data'], restored)
            self.assertEqual(self.student.get(url + '?summary=1').json['data'], result.json['data'])
            revised = self.student.put(url, json={**body, 'revision': 1, 'adopted': []})
            self.assertEqual(revised.status_code, 200, revised.json)
            self.assertEqual(self.student.get(url).json['data']['draft']['adopted'], [])
            asset = self.index.pdf_asset(key)[1]
            asset.write_bytes(asset.read_bytes() + b'another version')
            stale = self.student.get(url).json['data']
            self.assertTrue(stale['unavailable'])
            self.assertIsNone(stale['draft'])
            self.assertIsNotNone(stale['saved_at'])
            self.assertEqual(self.student.put(url, json={**body, 'revision': 2}).status_code, 409)
            self.assertEqual(self.student.delete(url, json={'revision': 2}).json['data'], {'revision': 3, 'saved_at': None})
            self.assertEqual(self.student.get(url).json['data'], {'revision': 3, 'saved_at': None, 'draft': None, 'unavailable': False})
            self.assertEqual(self.student.get(history_url).json['data'], initial_requirements)
            model.assert_not_called()

    def test_evidence_history_saves_a_fixed_snapshot_on_request_and_isolates_accounts(self):
        key, path, _ = self.archive_pdf_fixture(body=True)
        self.index.attach_archive_pdf(key, path)
        root = '/api/writing-requirements/evidence'
        history_url = root + '/history'
        fields = {**empty_fields(), 'title': 'Lantern cataloguing', 'requirements': 'Not part of the confirmed conditions'}
        conditions = [{'text': 'Lantern collection', 'terms': ['lantern cataloguing'], 'kind': 'object', 'mode': 'required'},
                      {'text': 'Organize into shelf groups', 'terms': ['shelf grouping'], 'kind': 'method', 'mode': 'required'}]
        token = self.student.post(root + '/preview', json={'fields': fields}).json['data']['preview_token']
        response = self.student.post(root + '/check', json={'fields': fields, 'conditions': conditions,
            'preview_token': token, 'confirmed': True})
        self.assertEqual(response.status_code, 200, response.json)
        checked = response.json['data']
        self.assertEqual(checked['status'], 'direct')
        self.assertFalse((self.root / 'evidence.sqlite3').exists(), 'Verification must not autosave')
        self.assertTrue(checked['candidates'][0]['advice_token'])
        receipt = {'save_token': checked['save_token']}
        self.assertEqual(self.app.test_client().post(history_url, json=receipt).status_code, 401)
        self.assertEqual(self.manager.post(history_url, json=receipt).status_code, 409)
        self.assertEqual(self.student.post(history_url, json={'save_token': receipt['save_token'] + 'x'}).status_code, 409)
        self.assertEqual(self.student.post(history_url, json={'snapshot': checked}).status_code, 400)
        self.assertEqual(self.student.get(history_url).json['data']['total'], 0)

        saved = self.student.post(history_url, json=receipt)
        self.assertEqual(saved.status_code, 200, saved.json)
        self.assertTrue(saved.json['created'])
        detail = saved.json['data']
        self.assertEqual((detail['checked_at'], detail['conditions']), (checked['checked_at'], conditions))
        self.assertEqual(detail['result']['candidates'][0]['sha256'], checked['candidates'][0]['sha256'])
        self.assertEqual(detail['result']['candidates'][0]['checks'], checked['candidates'][0]['checks'])
        stored = json.dumps(detail)
        for unwanted in ('advice_token', 'preview_token', 'save_token', fields['requirements'], 'in repeated artificial trials'):
            self.assertNotIn(unwanted, stored)
        url = history_url + '/' + detail['id']
        self.assertEqual(self.manager.get(history_url).json['data']['total'], 0)
        self.assertEqual(self.manager.get(url).status_code, 404)
        self.assertEqual(self.manager.delete(url).status_code, 404)
        self.assertIn('no-store', self.student.get(url).headers['Cache-Control'])
        self.assertEqual(self.student.get(history_url, query_string={'q': 'LANTERN', 'page': 3}).json['data']['total'], 1)
        self.assertEqual(self.student.get(history_url, query_string={'q': 'nonexistent'}).json['data']['total'], 0)
        replay = self.student.post(history_url, json=receipt)
        self.assertFalse(replay.json['created'])
        self.assertEqual(replay.json['data'], detail)

        # A historical record survives archive changes but the old citation cannot resolve to a modified PDF.
        asset = self.index.pdf_asset(key)[1]
        asset.write_bytes(asset.read_bytes() + b'changed')
        self.assertEqual(self.student.get(url).json['data'], detail)
        paper = detail['result']['candidates'][0]
        citation = self.student.get('/api/knowledge/citations/' + paper['checks'][0]['citation_id'],
                                    query_string={'expected_sha256': paper['sha256']})
        self.assertNotEqual(citation.status_code, 200)
        self.assertTrue(self.student.delete(url).json['data']['deleted'])
        self.assertEqual(self.student.get(url).status_code, 404)
        self.assertEqual(self.student.post(history_url, json=receipt).status_code, 410)
        self.assertEqual(self.student.get(history_url).json['data']['total'], 0)
        with WritingEvidenceHistory().connect() as db:
            tombstone = db.execute('SELECT subject,saved_at,snapshot_json,deleted_at FROM writing_evidence_history').fetchone()
        self.assertEqual(tuple(tombstone)[:3], ('', '', None))
        self.assertIsNotNone(tombstone['deleted_at'])
        self.assertEqual(self.student.get('/api/writing-requirements/draft').json['data']['revision'], 0)

    def test_empty_evidence_result_can_be_saved_and_paginated(self):
        root = '/api/writing-requirements/evidence'
        fields = {**empty_fields(), 'title': 'Unrelated artifact taxonomy'}
        conditions = [{'text': 'Unrelated artifact taxonomy', 'terms': ['Artifact taxonomy'], 'kind': 'object', 'mode': 'required'}]
        token = self.student.post(root + '/preview', json={'fields': fields}).json['data']['preview_token']
        for _ in range(2):
            verified = self.student.post(root + '/check', json={'fields': fields, 'conditions': conditions,
                'preview_token': token, 'confirmed': True}).json['data']
            self.assertEqual(verified['candidates'], [])
            saved = self.student.post(root + '/history', json={'save_token': verified['save_token']})
            self.assertEqual(saved.json['data']['result']['status'], 'no_match')
        first = self.student.get(root + '/history?page_size=1').json['data']
        second = self.student.get(root + '/history?page=2&page_size=1').json['data']
        self.assertEqual(first['total'], 2)
        self.assertEqual(second['page'], 2)
        self.assertNotEqual(first['items'][0]['id'], second['items'][0]['id'])

    def test_reuse_saved_conditions_requires_owner_and_confirmation_and_creates_a_separate_result(self):
        key, path, _ = self.archive_pdf_fixture(body=True)
        self.index.attach_archive_pdf(key, path)
        root = '/api/writing-requirements/evidence'
        old = {**empty_fields(), 'title': 'Lantern cataloguing'}
        current = {**old, 'title': 'Revised lantern cataloguing project', 'requirements': 'New unsaved writing request'}
        conditions = [{'text': 'Catalogue the collection', 'terms': ['lantern cataloguing'], 'kind': 'object', 'mode': 'required'},
                      {'text': 'Shelving approach', 'terms': ['shelf grouping'], 'kind': 'method', 'mode': 'required'}]
        token = self.student.post(root + '/preview', json={'fields': old}).json['data']['preview_token']
        req = {'fields': old, 'preview_token': token, 'conditions': conditions, 'confirmed': True}
        first = self.student.post(root + '/check', json=req).json['data']
        self.assertEqual(first['status'], 'direct')
        history = root + '/history'
        saved = self.student.post(history, json={'save_token': first['save_token']}).json['data']
        detail = history + '/' + saved['id']
        reuse = detail + '/reuse'
        with patch('blueprints.writing_requirements.start_reference_model_prewarm') as warm, \
             patch('services.writing_evidence_review.propose_conditions', side_effect=AssertionError('No new proposal')), \
             patch('blueprints.writing_requirements.verify_evidence_conditions', side_effect=AssertionError('Must confirm before checking')):
            self.assertEqual(self.app.test_client().post(reuse, json={'fields': current}).status_code, 401)
            self.assertEqual(self.other.post(reuse, json={'fields': current}).status_code, 404)
            self.assertEqual(self.student.post(reuse, json={'fields': {**empty_fields(), 'title': ' '}}).status_code, 400)
            self.assertEqual(self.student.post(reuse, json={'fields': current, 'conditions': []}).status_code, 400)
            warm.assert_not_called()
            reply = self.student.post(reuse, json={'fields': current})
            self.assertEqual(reply.status_code, 200, reply.json)
            warm.assert_called_once_with()
        preview = reply.json['data']
        self.assertEqual(set(preview), {'conditions', 'limited', 'method', 'reused_from', 'preview_token'})
        self.assertEqual(preview['method'], 'saved_conditions')
        self.assertEqual(preview['conditions'], conditions)
        self.assertEqual(preview['reused_from'], {name: saved[name] for name in ('id', 'subject', 'checked_at')})
        edited = deepcopy(conditions)
        edited[1]['mode'] = 'excluded'
        req.update(fields=current, preview_token=preview['preview_token'], conditions=edited)
        self.assertEqual(self.student.post(root + '/check', json={**req, 'confirmed': False}).status_code, 400)
        self.assertEqual(self.student.post(root + '/check', json={**req, 'fields': old}).status_code, 409)
        self.assertEqual(self.other.post(root + '/check', json=req).status_code, 409)
        with patch('services.paper_embedding_service.embed_query', side_effect=AssertionError('No external model')) as model:
            second = self.student.post(root + '/check', json=req).json['data']
            model.assert_not_called()
        self.assertEqual(second['status'], 'no_match')
        self.assertEqual(second['candidates'][0]['reason'], 'excluded_term')
        self.assertEqual(self.student.get(history).json['data']['total'], 1)
        updated = self.student.post(history, json={'save_token': second['save_token']}).json['data']
        self.assertNotEqual(updated['id'], saved['id'])
        self.assertEqual(updated['subject'], current['title'])
        self.assertEqual(updated['conditions'], edited)
        self.assertEqual(self.student.get(detail).json['data'], saved)
        self.assertEqual(self.student.get('/api/writing-requirements/draft').json['data']['revision'], 0)
        self.assertEqual(self.student.delete(detail).status_code, 200)
        self.assertEqual(self.student.post(reuse, json={'fields': current}).status_code, 404)

    def test_reviewed_advice_keeps_paper_evidence_local_and_preserves_borrow_status(self):
        key, path, _ = self.archive_pdf_fixture(body=True)
        self.index.attach_archive_pdf(key, path)
        fields = {**empty_fields(), 'title': 'Lantern cataloguing'}
        root = '/api/writing-requirements'
        sign = self.student.post(root + '/evidence/preview', json={'fields': fields}).json['data']['preview_token']
        conditions = [
            {'text': 'Organize a lantern collection', 'terms': ['lantern cataloguing'], 'kind': 'object', 'mode': 'required'},
            {'text': 'Outdoor trials', 'terms': ['outdoor trials'], 'kind': 'validation', 'mode': 'required'},
            {'text': 'Avoid panoramic footage', 'terms': ['panoramic footage'], 'kind': 'method', 'mode': 'excluded'},
        ]
        checked = self.student.post(root + '/evidence/check', json={'fields': fields, 'conditions': conditions,
            'preview_token': sign, 'confirmed': True}).json['data']['candidates'][0]
        self.assertEqual((checked['status'], checked['reason']), ('borrow', 'required_unverified'))
        body = {'fields': fields, 'evidence_token': checked['advice_token'], 'retrieval_mode': 'local'}
        preview_url, generate_url = root + '/advice/preview', root + '/advice/generate'
        with patch('services.writing_advice.call_writing_core', side_effect=fake_model) as model, \
                patch('services.paper_embedding_service.embed_query', side_effect=AssertionError('No external matching')) as embed:
            self.assertEqual(self.manager.post(preview_url, json=body).status_code, 409)
            self.assertEqual(self.student.post(preview_url, json={**body, 'fields': {**fields, 'requirements': 'Changed'}}).status_code, 409)
            self.assertEqual(self.student.post(preview_url, json={**body, 'evidence_token': body['evidence_token'] + 'x'}).status_code, 409)
            self.assertEqual(self.student.post(preview_url, json={**body, 'retrieval_mode': 'auto'}).status_code, 400)
            response = self.student.post(preview_url, json=body)
            self.assertEqual(response.status_code, 200, response.json)
            preview = response.json['data']
            self.assertEqual(preview['reviewed_reference']['checks'], checked['checks'])
            model.assert_not_called()
            generation = {'fields': fields, 'evidence_token': checked['advice_token'], 'preview_token': preview['preview_token']}
            self.assertEqual(self.student.post(generate_url, json={**generation, 'consent': False}).status_code, 400)
            self.assertEqual(self.student.post(generate_url, json={**generation, 'evidence_token': 'switched', 'consent': True}).status_code, 409)
            response = self.student.post(generate_url, json={**generation, 'consent': True})
            self.assertEqual(response.status_code, 200, response.json)
            result = response.json['data']
            model.assert_called_once()
            embed.assert_not_called()
            self.assertEqual(model.call_args.args[0], {'fields': fields, 'sources': [], 'confirmed_conditions': [
                {'text': row['text'], 'mode': row['mode']} for row in conditions]})
            self.assertEqual(result['advice']['evidence'], [])
            self.assertEqual(result['reviewed_reference'], preview['reviewed_reference'])
        receipt = {'save_token': result['save_token']}
        history_url = root + '/advice/history'
        self.assertEqual(self.manager.post(history_url, json=receipt).status_code, 409)
        saved = self.student.post(history_url, json=receipt)
        self.assertEqual(saved.status_code, 200, saved.json)
        history = self.student.get(history_url + '/' + saved.json['data']['id']).json['data']
        self.assertEqual(history['result']['reviewed_reference'], preview['reviewed_reference'])
        self.assertEqual(self.student.get(root + '/draft').json['data']['revision'], 0)
        asset = self.index.pdf_asset(key)[1]
        asset.write_bytes(asset.read_bytes() + b'changed')
        with patch('services.writing_advice.call_writing_core') as model:
            expired = self.student.post(generate_url, json={**generation, 'consent': True})
            self.assertEqual((expired.status_code, expired.json['code']), (409, 'review_changed'))
            model.assert_not_called()

    def test_semantic_candidate_does_not_bypass_confirmed_evidence_conditions(self):
        key, path, _ = self.archive_pdf_fixture(body=True)
        self.index.attach_archive_pdf(key, path)
        detail = self.index.get(1, key)
        fields = {**empty_fields(), 'title': 'Synthetic topical request with no exact anchors'}
        root = '/api/writing-requirements/evidence'
        preview = self.student.post(root + '/preview', json={'fields': fields}).json['data']
        conditions = [{ 'text': 'Distinct hypothetical object', 'kind': 'object', 'mode': 'required', 'terms': ['unknown object']},
                      { 'text': 'Independent exclusion', 'kind': 'other', 'mode': 'excluded', 'terms': ['never include in recall']}]
        payload = {'fields': fields, 'preview_token': preview['preview_token'], 'conditions': conditions, 'confirmed': True}
        with patch('services.writing_evidence_review.local_semantic_scores', return_value={key: (.80, detail['sha256'])}) as local:
            response = self.student.post(root + '/check', json=payload)
        local.assert_called_once()
        self.assertEqual(local.call_args.args[1], 'Distinct hypothetical object')
        self.assertEqual(response.status_code, 200, response.json)
        data = response.json['data']
        self.assertEqual(data['retrieval_mode'], 'local_hybrid')
        self.assertFalse(data['external_model_used'])
        self.assertEqual(data['status'], 'no_match')
        self.assertEqual(data['candidates'][0]['recall_source'], 'semantic')
        self.assertEqual(data['candidates'][0]['checks'][0]['status'], 'not_verified')

    def test_term_suggestions_bind_preview_and_do_not_run_confirmation(self):
        root = '/api/writing-requirements/evidence'
        fields = {**empty_fields(), 'title': 'Artificial term suggestion request'}
        preview = self.student.post(root + '/preview', json={'fields': fields}).json['data']
        condition = {'text': 'Artificial condition', 'kind': 'object', 'mode': 'required', 'terms': []}
        payload = {'fields': fields, 'preview_token': preview['preview_token'], 'condition': condition}
        self.assertEqual(self.app.test_client().post(root + '/terms', json=payload).status_code, 401)
        self.assertEqual(self.manager.post(root + '/terms', json=payload).status_code, 409)
        self.assertEqual(self.student.post(root + '/terms', json={**payload, 'fields': {**fields, 'title': 'Changed'}}).status_code, 409)
        with patch('services.writing_evidence_review.suggest_terms', return_value=[]) as suggest:
            self.assertEqual(self.student.post(root + '/terms', json={**payload, 'condition': {**condition, 'mode': 'excluded'}}).status_code, 400)
            suggest.assert_not_called()
            data = self.student.post(root + '/terms', json=payload).json['data']
            self.assertEqual(data['status'], 'none')
            self.assertFalse(data['external_model_used'])
            self.assertEqual(suggest.call_args.args[-1]['terms'], [])
        self.assertEqual(self.student.get('/api/writing-requirements/draft').json['data']['revision'], 0)

    def test_archived_outcome_review_publishes_and_retracts_only_with_evidence_and_current_revision(self):
        key, path, _ = self.archive_pdf_fixture()
        self.index.attach_archive_pdf(key, path)
        base = '/api/paper-references/' + key
        url = base + '/outcome-review'
        initial = self.index.get(1, key)
        citation = next(chunk['citation_id'] for chunk in initial['chunks'] if 'lantern cataloguing' in chunk['text'])
        outline = next(chunk['citation_id'] for chunk in initial['chunks'] if chunk['section'].startswith('章节标题索引'))
        other = self.parsed()['chunks'][0]['citation_id']
        proposal = {'resource_id': key, 'sha256': initial['sha256'], 'outcome_type': 'application',
                    'evidence_ids': [citation], 'rationale': 'Provisional classification from the synthetic PDF.'}
        suggestions = self.root / 'suggestions.json'
        suggestions.write_text(json.dumps([{**proposal, 'sha256': '0' * 64}]), encoding='utf-8')
        self.app.config['PAPER_OUTCOME_SUGGESTIONS'] = suggestions
        queue = '/api/paper-references/outcome-queue'
        self.assertNotIn('outcome_suggestion', self.manager.get(base).json['data'])
        self.assertFalse(self.manager.get(queue).json['data'][0]['has_suggestion'])
        suggestions.write_text(json.dumps([{**proposal, 'evidence_ids': [outline]}]), encoding='utf-8')
        self.assertNotIn('outcome_suggestion', self.manager.get(base).json['data'])
        self.assertFalse(self.manager.get(queue).json['data'][0]['has_suggestion'])
        suggestions.write_text(json.dumps([None, {**proposal, 'outcome_type': []}, {**proposal, 'evidence_ids': [{}]}, proposal]), encoding='utf-8')
        preview = self.manager.get(base).json['data']
        self.assertEqual(preview['outcome_suggestion']['evidence_ids'], [citation])
        self.assertEqual(preview['profile']['outcome_type'], 'unspecified')
        row = self.manager.get(queue).json['data'][0]
        self.assertTrue(row['has_suggestion'])
        self.assertEqual(row['status'], 'unreviewed')
        self.assertEqual(row['outcome_type'], 'unspecified')
        self.assertNotIn('outcome_suggestion', self.student.get(base).json['data'])
        update = {key: proposal[key] for key in ('sha256', 'outcome_type', 'evidence_ids')}
        update['revision'] = initial['revision']
        self.assertEqual(self.student.put(url, json=update).status_code, 403)
        self.assertEqual(self.app.test_client().put(url, json=update).status_code, 401)
        for invalid, expected in (({'evidence_ids': []}, 422), ({'evidence_ids': [outline]}, 422),
                                  ({'evidence_ids': [other]}, 422), ({'sha256': '0' * 64}, 409),
                                  ({'outcome_type': 'unspecified'}, 422), ({'reviewer_scope': 'forged'}, 422)):
            self.assertEqual(self.manager.put(url, json={**update, **invalid}).status_code, expected)
        reply = self.manager.put(url, json=update)
        self.assertEqual(reply.status_code, 200, reply.json)
        confirmed = self.student.get(base).json['data']
        self.assertEqual(confirmed['outcome_review']['status'], 'confirmed')
        self.assertEqual(confirmed['profile']['outcome_type'], 'application')
        self.assertEqual(confirmed['profile']['evidence_ids'], [citation])
        self.assertNotIn('owner-2', json.dumps(confirmed))
        self.assertNotIn('outcome_suggestion', self.manager.get(base).json['data'])
        self.assertFalse(self.manager.get(queue).json['data'][0]['has_suggestion'])
        self.assertEqual(self.manager.put(url, json=update).status_code, 409)
        fields = {**empty_fields(), 'title': 'lantern cataloguing', 'outcome_type': 'application'}
        self.assertEqual(self.index.search(1, fields)[0]['outcome_match'], 'compatible')
        change = self.other.put(url, json={**update, 'revision': confirmed['revision'], 'outcome_type': 'algorithm'})
        self.assertEqual(change.status_code, 200, change.json)
        self.assertEqual(self.index.search(1, fields)[0]['outcome_match'], 'different')
        cleared = self.manager.put(url, json={**update, 'revision': change.json['data']['revision'],
                                               'outcome_type': 'unspecified', 'evidence_ids': []})
        self.assertEqual(cleared.status_code, 200, cleared.json)
        cleared_detail = cleared.json['data']
        self.assertEqual(cleared_detail['outcome_suggestion']['evidence_ids'], [citation])
        self.assertEqual(self.manager.get(base).json['data']['outcome_suggestion'], cleared_detail['outcome_suggestion'])
        self.assertTrue(self.manager.get(queue).json['data'][0]['has_suggestion'])
        reader = self.student.get(base).json['data']
        self.assertEqual(reader['outcome_review']['status'], 'cleared')
        self.assertNotIn('outcome_suggestion', reader)
        self.assertEqual(self.index.search(1, fields)[0]['outcome_match'], 'unspecified')
        self.assertEqual(self.manager.post(base + '/embedding/preview', json={}).status_code, 403)
        confirmed_again = self.manager.put(url, json={**update, 'revision': cleared_detail['revision']})
        self.assertEqual(confirmed_again.status_code, 200, confirmed_again.json)
        self.assertEqual(self.index.search(1, fields)[0]['outcome_match'], 'compatible')
        with self.index.connect() as db:
            events = db.execute('SELECT revision,reviewer_scope,outcome_type FROM reference_outcome_reviews ORDER BY revision').fetchall()
            self.assertEqual([tuple(row) for row in events], [(2, 'owner-2', 'application'), (3, 'owner-3', 'algorithm'),
                                                               (4, 'owner-2', 'unspecified'), (5, 'owner-2', 'application')])

    def test_directory_and_references_cannot_support_outcome_suggestions(self):
        for name in ('目 录', '图目录', '章节标题索引', '参考文献', 'TABLE OF CONTENTS', 'References'):
            with self.subTest(name=name):
                self.assertFalse(reviewable_passage(name + ' · 第3页第1行'))
        self.assertTrue(reviewable_passage('1.3 研究内容与贡献 · 第18页第3行'))

    def test_outcome_review_cannot_edit_an_uploaded_reference(self):
        detail = self.parsed()
        request = {'sha256': detail['sha256'], 'revision': detail['revision'],
                   'outcome_type': 'hybrid', 'evidence_ids': detail['profile']['evidence_ids']}
        self.assertEqual(self.manager.put('/api/paper-references/' + self.resource['id'] + '/outcome-review', json=request).status_code, 422)
        self.assertEqual(self.index.get(1, self.resource['id'])['profile']['outcome_type'], 'application')

    def test_pdf_attachment_keeps_one_catalog_entry_and_is_local_only(self):
        key, path, caj = self.archive_pdf_fixture()
        self.assertTrue(self.index.attach_archive_pdf(key, path))
        self.assertFalse(self.index.attach_archive_pdf(key, path))
        base = '/api/knowledge/resources'
        reader = self.student
        result = reader.get(base, query_string={'category': 'templates', 'kind': 'excellent_paper',
            'year': '2025', 'file_type': 'PDF'}).json['data']
        self.assertEqual([row['id'] for row in result['items']], [key])
        self.assertEqual(result['total'], 1)
        row = reader.get(base + '/' + key).json['data']['resource']
        pdf = row['reference_pdf']
        self.assertEqual((row['file_type'], row['sha256'], pdf['page_count']), ('CAJ', sha256(caj.read_bytes()).hexdigest(), 1))
        with reader.get(base + '/' + key + '/download', query_string={'expected_sha256': row['sha256']}) as response:
            self.assertEqual(response.data, caj.read_bytes())
        params = {'file_type': 'PDF', 'expected_sha256': pdf['sha256']}
        with reader.get(base + '/' + key + '/download', query_string=params) as response:
            self.assertEqual(response.data, path.read_bytes())
            self.assertEqual(response.mimetype, 'application/pdf')
        with reader.get(base + '/' + key + '/download', query_string={'file_type': 'PDF', 'expected_sha256': row['sha256']}) as response:
            self.assertEqual(response.status_code, 409)
        self.assertNotEqual(self.app.test_client().get(base + '/' + key + '/download', query_string=params).status_code, 200)
        detail = reader.get('/api/paper-references/' + key).json['data']
        self.assertEqual(detail['vector_status'], 'not_indexed')
        excerpt = self.index.excerpt(1, detail['chunks'][0]['citation_id'])
        self.assertEqual((excerpt['sha256'], excerpt['file_type']), (pdf['sha256'], 'PDF'))
        self.assertIn('第1页', excerpt['section'])
        fields = {**empty_fields(), 'title': 'lantern cataloguing'}
        self.assertEqual(self.index.search(1, fields)[0]['resource']['id'], key)
        self.assertFalse(any(row['resource_id'] == key for row in prepare_payload(1, fields)['sources']))
        self.assertEqual(self.manager.post('/api/paper-references/' + key + '/embedding/preview', json={}).status_code, 403)
        with self.assertRaises(PermissionError):
            self.index.embedding_inputs(2, key)
        self.index.pdf_asset(key)[1].write_bytes(b'changed')
        with self.assertRaises(ReferenceConflict):
            self.index.excerpt(1, excerpt['citation_id'])
        self.assertFalse(self.index.search(1, fields))

    def test_pdf_attachment_rejects_cover_mismatch_without_publishing(self):
        key, path, _ = self.archive_pdf_fixture(author='Different Cover Writer')
        with self.assertRaisesRegex(ValueError, '未能同时核对题名与作者'):
            self.index.attach_archive_pdf(key, path)
        self.assertFalse(self.index.states(self.index.archive.resources()))
        self.assertFalse((self.index.archive.root / 'pdf').exists())

    def test_reviewed_pdf_only_entry_supports_long_local_index_without_caj(self):
        from reportlab.pdfgen.canvas import Canvas
        key = 'dhu-master-2025-pdf-only-test'
        path = self.root / 'paper.pdf'
        entry = {'id': key, 'filename': path.name, 'title': 'Artificial Long PDF',
                 'author': 'Example Author', 'discipline': 'Library Science'}
        canvas = Canvas(str(path))
        canvas.drawString(20, 750, entry['title'])
        canvas.drawString(20, 730, entry['author'])
        for chapter in range(135):
            if chapter % 5 == 0 and chapter:
                canvas.showPage()
            y = 690 - (chapter % 5) * 80
            canvas.drawString(20, y, f'1.{chapter + 1} Invented subsection')
            canvas.drawString(20, y - 20, 'Lantern shelving guidelines in an artificial reservation example.')
        canvas.save()
        with self.assertRaisesRegex(ValueError, '128段'):
            parse_reference(path)
        self.assertTrue(self.index.add_catalog_pdf(entry, path))
        self.assertFalse(self.index.add_catalog_pdf(entry, path))
        with self.assertRaises(ReferenceConflict):
            self.index.add_catalog_pdf({**entry, 'id': key + '-duplicate'}, path)
        self.assertFalse(self.index.archive.resources())
        base = '/api/knowledge/resources'
        params = {'category': 'templates', 'kind': 'excellent_paper', 'year': '2025'}
        pdfs = self.student.get(base, query_string={**params, 'file_type': 'PDF'}).json['data']
        self.assertEqual([row['id'] for row in pdfs['items']], [key])
        self.assertEqual(self.student.get(base, query_string={**params, 'file_type': 'CAJ'}).json['data']['total'], 0)
        row = self.student.get(base + '/' + key).json['data']['resource']
        self.assertEqual((row['file_type'], row['paper']['file_format'], row['reference_pdf']['page_count']), ('PDF', 'PDF', 27))
        with self.student.get(base + '/' + key + '/download', query_string={'expected_sha256': row['sha256']}) as response:
            self.assertEqual(response.data, path.read_bytes())
        detail = self.index.get(1, key)
        self.assertGreater(len(detail['chunks']), 128)
        self.assertEqual(detail['vector_status'], 'not_indexed')
        self.assertEqual(self.index.excerpt(1, detail['chunks'][0]['citation_id'])['sha256'], row['sha256'])
        fields = {**empty_fields(), 'title': 'lantern shelving'}
        self.assertEqual(self.index.search(1, fields)[0]['resource']['id'], key)
        self.assertFalse(any(row['resource_id'] == key for row in prepare_payload(1, fields)['sources']))
        with self.assertRaises(PermissionError):
            self.index.embedding_inputs(2, key)

    def test_profile_requires_own_evidence_and_revision(self):
        detail = self.parsed(); payload = dict(sha256=detail['sha256'], revision=1, profile=detail['profile'])
        with self.assertRaises(ReferenceConflict): self.index.update(2, self.resource['id'], payload)
        payload['revision'] = detail['revision']; payload['profile'] = {**detail['profile'], 'evidence_ids': []}
        with self.assertRaises(ValueError): self.index.update(2, self.resource['id'], payload)
        payload['profile']['evidence_ids'] = ['K' + '0' * 12]
        with self.assertRaises(ValueError): self.index.update(2, self.resource['id'], payload)

    def test_changed_original_blocks_text_and_vectors(self):
        detail = self.parsed(); row = KnowledgeCatalog().get(2, self.resource['id'])
        KnowledgeCatalog().safe_path(row).write_bytes(b'changed')
        with self.assertRaises(ReferenceConflict): self.index.get(1, self.resource['id'])
        with self.assertRaises(ReferenceConflict): self.index.excerpt(1, detail['chunks'][0]['citation_id'])
        self.assertFalse(self.index.search(1, self.fields))

    def test_content_match_works_without_filename_topic(self):
        self.parsed()
        result = match_writing_resources(1, self.fields, {'papers': 1, 'standards': 1}, 4)
        match = result['groups']['papers']['items'][0]
        self.assertEqual(match['match_basis'], 'fulltext'); self.assertEqual(match['outcome_match'], 'compatible')
        self.assertFalse(result['embedding_used']); self.assertTrue(match['excerpts'])
        self.assertFalse(self.index.search(1, {**self.fields, 'title': '纺织染料氧化反应'}))

    def test_disjoint_word_fragments_do_not_admit_a_paper(self):
        text = '流程中的设定见下文。我们比较了参数和界面。人物图片用于介绍图书预约流程。' * 4
        row = KnowledgeCatalog().upload(2, dict(category='templates', kind='excellent_paper', title='人工验证资料',
            source='Synthetic source', shared='true'), FileStorage(BytesIO(text.encode('utf-8')), filename='test.txt'))
        self.index.parse(2, row['id'], row['sha256'])
        pages = {'papers': 1, 'standards': 1}
        unrelated = {**empty_fields(), 'title': '古代小说中的人物比较', 'outcome_type': 'application'}
        self.assertFalse(match_writing_resources(1, unrelated, pages, 4)['groups']['papers']['items'])
        relevant = {**empty_fields(), 'title': '图书预约'}
        hits = match_writing_resources(1, relevant, pages, 4)['groups']['papers']['items']
        self.assertEqual([hit['resource']['id'] for hit in hits], [row['id']])
        self.assertIn('图书预约', hits[0]['excerpts'][0]['excerpt'])

    def test_same_topic_outcomes_are_preferences_not_fixed_templates(self):
        for outcome in ('application', 'algorithm', 'hybrid'):
            self.parsed(self.upload(outcome), outcome)
        for outcome in ('application', 'algorithm', 'hybrid'):
            matched = match_writing_resources(1, {**self.fields, 'outcome_type': outcome}, {'papers': 1, 'standards': 1}, 4)
            first = matched['groups']['papers']['items'][0]
            self.assertEqual(first['outcome_match'], 'compatible')
            self.assertEqual(first['resource']['paper_profile']['outcome_type'], outcome)

    def test_unknown_outcome_receives_diverse_relevant_sources(self):
        for outcome in ('application', 'algorithm', 'hybrid'):
            self.parsed(self.upload(outcome), outcome)
        result = prepare_payload(1, {**self.fields, 'outcome_type': 'unspecified'})
        self.assertEqual(len(result['sources']), 3)
        self.assertEqual(len({row['resource_id'] for row in result['sources']}), 3)
        self.assertTrue(all(row['content_kind'] == 'paper_reference' for row in result['sources']))
        self.assertEqual(result['fields']['outcome_type'], 'unspecified')

    def test_explicit_outcome_keeps_detailed_two_excerpt_context(self):
        self.parsed()
        result = prepare_payload(1, self.fields)
        self.assertEqual(len(result['sources']), 2)
        self.assertTrue(any(row['section'].startswith('章节标题索引') for row in result['sources']))

    def test_diverse_unknown_context_keeps_a_school_clause_slot(self):
        from agent.knowledge_search import install_documents
        from tests.test_writing_resource_matches import school_sources
        for outcome in ('application', 'algorithm', 'hybrid'):
            self.parsed(self.upload(outcome), outcome)
        document = school_sources()[0]
        text = '人工论文结构规范：说明研究问题、研究过程和验证安排。'
        raw = text.encode('utf-8')
        document['metadata'].update(sha256=sha256(raw).hexdigest(), size=len(raw))
        document.update(asset=raw, blocks=[dict(section='论文结构', text=text, content_kind='requirement')])
        install_documents(self.root / 'school', [document])
        result = prepare_payload(1, {**self.fields, 'outcome_type': 'unspecified'})
        self.assertEqual(len(result['sources']), 4)
        self.assertEqual(sum(row['content_kind'] == 'paper_reference' for row in result['sources']), 3)
        self.assertTrue(any(row['content_kind'] == 'requirement' for row in result['sources']))
        validate_advice_input(result)

    def test_single_research_style_does_not_invent_alternatives(self):
        self.parsed()
        fields = {key: value for key, value in self.fields.items() if key != 'outcome_type'}
        result = prepare_payload(1, fields)
        self.assertEqual(len({row['resource_id'] for row in result['sources']}), 1)
        self.assertNotIn('outcome_type', result['fields'])

    def test_payload_contains_real_excerpts_and_optional_outcome(self):
        self.parsed()
        payload = prepare_payload(1, self.fields); validate_advice_input(payload)
        self.assertEqual(payload['fields']['outcome_type'], 'application')
        self.assertTrue(payload['sources']); self.assertTrue(all(s['content_kind'] == 'paper_reference' for s in payload['sources']))
        self.assertNotIn('outcome_type', validate_fields(empty_fields()))
        with self.assertRaises(ValueError): validate_fields({**self.fields, 'outcome_type': 'invented'})

    def test_embedding_requires_consent_and_single_submission(self):
        self.parsed(); preview = preview_index(2, 'owner-2', self.resource['id'])
        with patch('services.paper_embedding_service.call_embedding_core', side_effect=stub_embedding) as model:
            with self.assertRaises(ValueError): build_index(2, 'owner-2', self.resource['id'], {'preview_token': preview['preview_token'], 'consent': False})
            result = build_index(2, 'owner-2', self.resource['id'], {'preview_token': preview['preview_token'], 'consent': True})
            with self.assertRaises(ReferenceConflict): build_index(2, 'owner-2', self.resource['id'], {'preview_token': preview['preview_token'], 'consent': True})
            model.assert_called_once(); self.assertEqual(result['vector_status'], 'ready')

    def test_embedding_confirmation_binds_owner_and_revision(self):
        detail = self.parsed(); preview = preview_index(2, 'owner-2', self.resource['id'])
        with patch('services.paper_embedding_service.call_embedding_core') as model:
            with self.assertRaises(ReferenceConflict): build_index(2, 'other-scope', self.resource['id'], {'preview_token': preview['preview_token'], 'consent': True})
            self.index.update(2, self.resource['id'], dict(sha256=detail['sha256'], revision=detail['revision'], profile=detail['profile']))
            with self.assertRaises(ReferenceConflict): build_index(2, 'owner-2', self.resource['id'], {'preview_token': preview['preview_token'], 'consent': True})
            model.assert_not_called()

    def test_updating_profile_invalidates_vectors(self):
        detail = self.parsed(); _, segments, _ = self.index.embedding_inputs(2, self.resource['id'])
        self.index.save_vectors(2, self.resource['id'], detail['revision'], 'artificial', stub_embedding(segments)['vectors'], segments)
        self.assertEqual(self.index.get(1, self.resource['id'])['vector_status'], 'ready')
        result = self.index.update(2, self.resource['id'], dict(sha256=detail['sha256'], revision=detail['revision'], profile=detail['profile']))
        self.assertEqual(result['vector_status'], 'not_indexed')
        with self.assertRaises(ReferenceConflict): self.index.save_vectors(2, self.resource['id'], detail['revision'], 'artificial', stub_embedding(segments)['vectors'], segments)

    def test_query_embedding_is_explicit_and_reused_at_generation(self):
        detail = self.parsed(); _, segments, _ = self.index.embedding_inputs(2, self.resource['id'])
        self.index.save_vectors(2, self.resource['id'], detail['revision'], 'artificial-embedding', stub_embedding(segments)['vectors'], segments)
        root = '/api/writing-requirements/advice'
        with patch('services.paper_embedding_service.call_embedding_core', side_effect=stub_embedding) as model:
            self.student.post(root + '/preview', json={'fields': self.fields}); model.assert_not_called()
            preview = self.student.post(root + '/preview', json={'fields': self.fields, 'semantic_consent': True})
            self.assertEqual(preview.status_code, 200); self.assertTrue(preview.json['data']['embedding_used'])
            with patch('services.writing_advice.call_writing_core', side_effect=fake_model):
                generated = self.student.post(root + '/generate', json={'fields': self.fields, 'consent': True, 'preview_token': preview.json['data']['preview_token']})
            self.assertEqual(generated.status_code, 200, generated.json); model.assert_called_once()
            saved = self.student.post(root + '/history', json={'save_token': generated.json['data']['save_token']})
            self.assertEqual(saved.status_code, 200); self.assertEqual(saved.json['data']['fields']['outcome_type'], 'application')

    def test_auto_matching_asks_before_sending_and_honors_explicit_local_choice(self):
        detail = self.parsed(); _, segments, _ = self.index.embedding_inputs(2, self.resource['id'])
        self.index.save_vectors(2, self.resource['id'], detail['revision'], 'artificial-embedding', stub_embedding(segments)['vectors'], segments)
        root = '/api/writing-requirements/advice'
        body = {'fields': self.fields, 'retrieval_mode': 'auto'}
        with patch('services.paper_embedding_service.call_embedding_core', side_effect=stub_embedding) as embed:
            challenge = self.student.post(root + '/preview', json=body)
            self.assertEqual(challenge.status_code, 409)
            self.assertEqual(challenge.json['code'], 'semantic_consent_required')
            self.assertNotIn('data', challenge.json); embed.assert_not_called()
            local = self.student.post(root + '/preview', json={**body, 'retrieval_mode': 'local'})
            self.assertEqual(local.status_code, 200)
            self.assertFalse(local.json['data']['embedding_used'])
            self.assertEqual(local.json['data']['retrieval_mode'], 'local')
            embed.assert_not_called()
            preview = self.student.post(root + '/preview', json={**body, 'semantic_consent': True})
            self.assertEqual(preview.status_code, 200, preview.json)
            self.assertEqual(preview.json['data']['retrieval_mode'], 'hybrid')
            self.assertTrue(preview.json['data']['sources'])
            with patch('services.writing_advice.call_writing_core', side_effect=fake_model):
                generated = self.student.post(root + '/generate', json={'fields': self.fields, 'consent': True, 'preview_token': preview.json['data']['preview_token']})
            self.assertEqual(generated.status_code, 200, generated.json)
            # Repeated preview can reuse a private query vector, not trigger another paid request.
            self.assertEqual(self.student.post(root + '/preview', json={**body, 'semantic_consent': True}).status_code, 200)
            embed.assert_called_once()

    def test_auto_matching_failure_and_incompatible_index_do_not_silently_fallback(self):
        detail = self.parsed(); _, segments, _ = self.index.embedding_inputs(2, self.resource['id'])
        self.index.save_vectors(2, self.resource['id'], detail['revision'], 'artificial-embedding', stub_embedding(segments)['vectors'], segments)
        url = '/api/writing-requirements/advice/preview'
        body = {'fields': self.fields, 'retrieval_mode': 'auto', 'semantic_consent': True}
        with patch('services.paper_embedding_service.call_embedding_core', side_effect=RuntimeError('artificial service down')) as embed:
            result = self.student.post(url, json=body)
        self.assertEqual(result.status_code, 503)
        self.assertEqual(result.json['code'], 'embedding_unavailable')
        self.assertNotIn('data', result.json); embed.assert_called_once()
        self.index.save_vectors(2, self.resource['id'], detail['revision'], 'incompatible-model', stub_embedding(segments)['vectors'], segments)
        with patch('services.paper_embedding_service.call_embedding_core', side_effect=stub_embedding) as embed:
            result = self.student.post(url, json=body)
        self.assertEqual(result.status_code, 409)
        self.assertEqual(result.json['code'], 'embedding_index_unavailable')
        self.assertNotIn('data', result.json); embed.assert_called_once()

    def test_auto_matching_ignores_private_and_invalidated_indexes_without_sending(self):
        private = self.upload(shared=False)
        detail = self.parsed(private); _, segments, _ = self.index.embedding_inputs(2, private['id'])
        self.index.save_vectors(2, private['id'], detail['revision'], 'artificial-embedding', stub_embedding(segments)['vectors'], segments)
        url = '/api/writing-requirements/advice/preview'
        body = {'fields': self.fields, 'retrieval_mode': 'auto', 'semantic_consent': True}
        with patch('services.paper_embedding_service.call_embedding_core') as embed:
            preview = self.student.post(url, json=body)
            self.assertEqual(preview.status_code, 200)
            self.assertEqual(preview.json['data']['retrieval_reason'], 'no_semantic_index')
            self.assertNotIn(private['id'], str(preview.json))
            embed.assert_not_called()
        self.assertEqual(self.manager.post(url, json={'fields': self.fields, 'retrieval_mode': 'auto'}).status_code, 409)
        self.index.update(2, private['id'], dict(sha256=detail['sha256'], revision=detail['revision'], profile=detail['profile']))
        with patch('services.paper_embedding_service.call_embedding_core') as embed:
            preview = self.manager.post(url, json=body)
            self.assertEqual(preview.status_code, 200)
            self.assertEqual(preview.json['data']['retrieval_mode'], 'local')
            embed.assert_not_called()

    def test_vectors_reject_nan_wrong_dimension_and_zero(self):
        for values in ([0., 0.], [float('nan'), 1.], [True, 1.], [1.]):
            with self.assertRaises(ValueError): normalized_vector(values)
        with self.assertRaises(ValueError): normalized_vector([1., 0.], 3)

    def test_smart_matches_pagination_and_advice_share_only_scoped_unchanged_queries(self):
        detail = self.parsed(); _, segments, _ = self.index.embedding_inputs(2, self.resource['id'])
        self.index.save_vectors(2, self.resource['id'], detail['revision'], 'artificial-embedding', stub_embedding(segments)['vectors'], segments)
        body = {'fields': self.fields, 'semantic_consent': True}
        endpoint = '/api/writing-requirements/matches'
        with patch('services.paper_embedding_service.call_embedding_core', side_effect=stub_embedding) as model:
            for pages in ({'papers': 1}, {'papers': 2}):
                response = self.student.post(endpoint, json={**body, 'pages': pages})
                self.assertEqual(response.status_code, 200, response.json)
                self.assertTrue(response.json['data']['embedding_used'])
                self.assertTrue(response.json['data']['groups']['papers']['items'])
            preview = self.student.post('/api/writing-requirements/advice/preview', json=body)
            self.assertEqual(preview.status_code, 200, preview.json)
            self.assertTrue(preview.json['data']['embedding_used'])
            model.assert_called_once()
            self.assertEqual(self.other.post(endpoint, json=body).status_code, 200)
            self.assertEqual(model.call_count, 2)
            changed = {**self.fields, 'requirements': '补充算法比较'}
            self.assertEqual(self.student.post(endpoint, json={**body, 'fields': changed}).status_code, 200)
            self.assertEqual(model.call_count, 3)
            # A cached query is not consent to make a new external request in local mode.
            result = self.student.post(endpoint, json={'fields': self.fields}).json['data']
            self.assertFalse(result['embedding_used'])
            self.assertEqual(model.call_count, 3)

    def test_cached_query_expires_and_requires_a_still_visible_compatible_index(self):
        detail = self.parsed(); _, segments, _ = self.index.embedding_inputs(2, self.resource['id'])
        self.index.save_vectors(2, self.resource['id'], detail['revision'], 'artificial-embedding', stub_embedding(segments)['vectors'], segments)
        body = {'fields': self.fields, 'semantic_consent': True}
        endpoint = '/api/writing-requirements/matches'
        with patch('services.paper_embedding_service.call_embedding_core', side_effect=stub_embedding) as model:
            self.assertEqual(self.student.post(endpoint, json=body).status_code, 200)
            cache = query_vectors()
            for row in cache.rows.values(): row['time'] -= 601
            self.assertEqual(self.student.post(endpoint, json=body).status_code, 200)
            self.assertEqual(model.call_count, 2)
            self.index.update(2, self.resource['id'], dict(sha256=detail['sha256'], revision=detail['revision'], profile=detail['profile']))
            self.assertEqual(self.student.post(endpoint, json=body).status_code, 400)
            self.assertEqual(model.call_count, 2)

    def test_cached_query_is_not_reused_when_visible_index_model_changes(self):
        detail = self.parsed(); _, segments, _ = self.index.embedding_inputs(2, self.resource['id'])
        self.index.save_vectors(2, self.resource['id'], detail['revision'], 'artificial-embedding', stub_embedding(segments)['vectors'], segments)
        body = {'fields': self.fields, 'semantic_consent': True}
        endpoint = '/api/writing-requirements/matches'
        with patch('services.paper_embedding_service.call_embedding_core', side_effect=stub_embedding) as model:
            self.assertEqual(self.student.post(endpoint, json=body).status_code, 200)
            self.index.save_vectors(2, self.resource['id'], detail['revision'], 'different-model', stub_embedding(segments)['vectors'], segments)
            self.assertEqual(self.student.post(endpoint, json=body).status_code, 400)
            self.assertEqual(model.call_count, 2)

    def test_profile_change_blocks_confirmed_advice(self):
        detail = self.parsed(); root = '/api/writing-requirements/advice'
        preview = self.student.post(root + '/preview', json={'fields': self.fields}).json['data']
        self.index.update(2, self.resource['id'], dict(sha256=detail['sha256'], revision=detail['revision'], profile=detail['profile']))
        with patch('services.writing_advice.call_writing_core') as model:
            self.assertEqual(self.student.post(root + '/generate', json={'fields': self.fields, 'consent': True, 'preview_token': preview['preview_token']}).status_code, 409)
            model.assert_not_called()

    def test_query_refuses_incompatible_model_index(self):
        detail = self.parsed(); _, segments, _ = self.index.embedding_inputs(2, self.resource['id'])
        self.index.save_vectors(2, self.resource['id'], detail['revision'], 'previous-model', stub_embedding(segments)['vectors'], segments)
        with patch('services.paper_embedding_service.call_embedding_core', side_effect=stub_embedding):
            result = self.student.post('/api/writing-requirements/advice/preview', json={'fields': self.fields, 'semantic_consent': True})
        self.assertEqual(result.status_code, 400)
        self.assertIn('模型或维度', result.json['message'])


if __name__ == '__main__':
    unittest.main()

"""Consent, citation and replay tests with isolated sources and a fake model boundary."""

from copy import deepcopy
from hashlib import sha256
import json
from io import BytesIO
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from uuid import uuid4

from flask import Flask, g
from flask_security import Security
from flask_security.utils import login_user
from itsdangerous import URLSafeTimedSerializer

from agent.knowledge_search import install_documents
from agent.writing_advice_contract import (
    OutlineClosureError, complete_generated_outline, is_body_source, parse_advice,
    parse_generated_advice, validate_advice_input, valid_outline_completion,
)
from blueprints.writing_requirements import writing_requirements_bp
from models import Role, User, db, user_datastore
from services.writing_advice import AdviceProblem, AdviceRuns, call_writing_core, prepare_payload
from services.writing_requirements import empty_fields, WritingRequirements
from services.writing_advice_history import WritingAdviceHistory, issue_save_receipt
from tests.test_writing_resource_matches import school_sources


def legacy_fake_model(payload):
    ids = [payload['sources'][0]['citation_id']] if payload['sources'] else []
    return {'success': True, 'executed_by': 'jiuwen_writing_advice', 'advice': {
        'summary': '人工模型替身：围绕研究问题组织论文。',
        'outline': [{'title': title, 'points': ['说明研究问题及章节要点。'], 'citation_ids': []}
                    for title in ('绪论', '研究设计', '验证与总结')],
        'suggestions': [{'text': '撰写摘要前核对本次提供的篇幅条款。' if ids else '明确论文主题和证据范围。', 'citation_ids': ids}],
        'questions': ['计划采用哪些验证材料？']}}


def fake_model(payload):
    result = legacy_fake_model(payload)
    advice = result['advice']; advice.update(schema_version=2, evidence=[])
    if payload.get('outline_depth') == 3:
        advice['schema_version'] = 3
        advice['outline'][-1]['title'] = '总结与展望'
        for row in advice['outline']:
            row['children'] = [{'title': '章节组织', 'children': [{'title': '已有材料与放置位置'}]}]
        advice['outline'][-1]['children'] = [{'title': '研究总结', 'children': []}]
    for row in advice['outline'] + advice['suggestions']:
        row.update(citation_ids=[], evidence_ids=[])
    if payload['sources']:
        source = payload['sources'][0]
        advice['evidence'] = [{'id': 'E1', 'citation_id': source['citation_id'], 'quote': source['excerpt'].strip()[:120]}]
        if payload.get('outline_depth') == 3 and is_body_source(source):
            advice['outline'][0]['evidence_ids'] = ['E1']
        advice['suggestions'][0].update(text='可将所列原文作为写作准备的参考线索，具体方案仍需结合研究条件确认。', evidence_ids=['E1'])
    return result


class OutlineCompletionTests(unittest.TestCase):
    def setUp(self):
        self.payload = {'fields': {**empty_fields(), 'title': '运维指标预测'}, 'sources': [], 'outline_depth': 3}
        self.advice = fake_model(self.payload)['advice']

    def test_recognizes_full_thesis_closure_without_demanding_an_exact_title(self):
        for title in ('结论', '全文总结', '研究结论与展望', 'Conclusions and Future Work'):
            with self.subTest(title=title):
                self.advice['outline'][-1]['title'] = title
                self.assertEqual(complete_generated_outline(self.advice), (self.advice, None))

    def test_adds_a_two_level_closure_without_changing_experiment_chapter_or_claiming_sources(self):
        self.advice['outline'][-1]['children'] = deepcopy(self.advice['outline'][0]['children'])
        for title in ('实验分析与结果讨论', '实验结论', '本章小结'):
            with self.subTest(title=title):
                self.advice['outline'][-1]['title'] = title
                original = deepcopy(self.advice)
                finished, action = complete_generated_outline(self.advice)
                self.assertEqual(action, 'closing_added')
                self.assertEqual(self.advice, original)
                self.assertEqual(finished['outline'][:-1], original['outline'])
                closing = finished['outline'][-1]
                self.assertEqual(closing['title'], '总结与展望')
                self.assertEqual(closing['citation_ids'], [])
                self.assertEqual(closing['evidence_ids'], [])
                self.assertTrue(closing['children'])
                self.assertTrue(all(not s['children'] for s in closing['children']))
                self.assertEqual(parse_generated_advice(finished, self.payload), finished)
                self.assertEqual(parse_generated_advice(original, self.payload), original)

    def test_moves_a_misplaced_closure_without_rewriting_it(self):
        chapters = self.advice['outline']
        self.advice['outline'] = [chapters[0], chapters[-1], chapters[1]]
        finished, action = complete_generated_outline(self.advice)
        self.assertEqual(action, 'closing_moved')
        self.assertEqual(finished, {**self.advice, 'outline': chapters})

    def test_depth_depends_on_role_not_chapter_number(self):
        from agent.writing_advice_core import _directory_draft
        for count in (4, 5, 7):
            chapters = [[f'实验分析{n}', '说明实验安排。', [['实验设置', '比较方法']]] for n in range(1, count)]
            chapters.append(['全文总结', '回顾工作与局限。', [['主要结论'], ['研究展望']]])
            raw = dict(chapters=chapters, references=[], suggestions=[], questions=[])
            with self.subTest(count=count):
                result = parse_generated_advice(_directory_draft(raw, self.payload), self.payload)
                self.assertEqual(result['outline'][-1]['children'][1], {'title':'研究展望','children':[]})
                chapters[-1][2] = []
                with self.assertRaises(ValueError):
                    _directory_draft(raw, self.payload)
                chapters[-1][2] = [['研究总结']]
                chapters[-2] = ['实验结论', '分析实验结果。', [['实验指标']]]
                with self.assertRaises(ValueError):
                    _directory_draft(raw, self.payload)

    def test_old_closure_stays_readable_new_closure_stops_at_sections(self):
        historical = self.advice['outline'][-1]
        historical['children'][0]['children'] = [{'title':'旧版三级标题'}]
        self.assertEqual(parse_advice(self.advice, self.payload)['outline'][-1], historical)
        self.assertEqual(parse_generated_advice(self.advice, self.payload)['outline'][-1]['children'][0]['children'], [])
        from agent.writing_advice_contract import _closure_scaffold
        for legacy in (True, False):
            self.advice['outline'][-1] = _closure_scaffold(legacy=legacy)
            self.assertTrue(valid_outline_completion('closing_added', self.advice))

    def test_requests_repair_instead_of_dropping_a_body_chapter(self):
        self.advice['outline'] = [{**self.advice['outline'][0], 'title': f'研究内容{n}'} for n in range(8)]
        with self.assertRaises(OutlineClosureError):
            complete_generated_outline(self.advice)


class WritingAdviceTests(unittest.TestCase):
    def test_three_level_outline_rejects_no_children_extra_depth_and_inline_numbering(self):
        payload = {'fields': {**empty_fields(), 'title': '运维指标预测'}, 'sources': [], 'outline_depth': 3}
        correct = fake_model(payload)['advice']
        self.assertEqual(parse_generated_advice(correct, payload), correct)
        for invalid_leaf in ({'title': '1.1.1 自行编号'}, {'title': '多出一层', 'children': []}, None):
            invalid = deepcopy(correct)
            invalid['outline'][0]['children'][0]['children'] = [invalid_leaf] if invalid_leaf else []
            with self.subTest(leaf=invalid_leaf), self.assertRaises(ValueError):
                parse_generated_advice(invalid, payload)
        with self.assertRaises(ValueError):
            parse_generated_advice(fake_model({**payload, 'outline_depth': None})['advice'], payload)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / 'temp')
        self.root = Path(self.temp.name)
        self.app = Flask(__name__)
        self.app.config.update(TESTING=True, SECRET_KEY='writing-advice-offline', SECURITY_PASSWORD_SALT='offline',
            SQLALCHEMY_DATABASE_URI='sqlite://', WTF_CSRF_ENABLED=False,
            AGENT_KNOWLEDGE_DIR=str(self.root / 'sources'), KNOWLEDGE_TERM_DIR=str(self.root / 'terms'),
            KNOWLEDGE_PAPER_DIR=str(self.root / 'papers'), KNOWLEDGE_CATALOG_DB=str(self.root / 'catalog.sqlite3'),
            WRITING_DRAFT_DB=str(self.root / 'draft.sqlite3'), WRITING_ADVICE_HISTORY_DB=str(self.root / 'history.sqlite3'))
        db.init_app(self.app); Security(self.app, user_datastore)
        self.app.register_blueprint(writing_requirements_bp)
        @self.app.before_request
        def identity():
            g.pop('_login_user', None)
        @self.app.get('/offline-login/<int:ident>')
        def login(ident):
            login_user(db.session.get(User, ident)); return 'ok'
        self.context = self.app.app_context(); self.context.push(); db.create_all()
        role = Role(name='student')
        for ident in (1, 2):
            db.session.add(User(id=ident, username=f'artificial-{ident}', password='not-used', active=True,
                fs_uniquifier=f'owner-{ident}', roles=[role]))
        db.session.commit()
        self.client, self.other = self.app.test_client(), self.app.test_client()
        self.client.get('/offline-login/1'); self.other.get('/offline-login/2')
        install_documents(self.root / 'sources', school_sources())
        self.fields = {**empty_fields(), 'title': '人工视觉分割研究', 'requirements': '博士字数'}
        self.url = '/api/writing-requirements/advice'

    def tearDown(self):
        db.session.remove(); db.drop_all(); db.engine.dispose(); self.context.pop(); self.temp.cleanup()

    def preview(self, fields=None):
        response = self.client.post(self.url + '/preview', json={'fields': fields or self.fields})
        self.assertEqual(response.status_code, 200)
        return response.json['data']

    def generate(self, preview, client=None, fields=None, consent=True):
        return (client or self.client).post(self.url + '/generate', json={
            'fields': fields or self.fields, 'preview_token': preview['preview_token'], 'consent': consent})

    def test_preview_is_authenticated_readonly_and_has_no_model_call(self):
        self.assertEqual(self.app.test_client().post(self.url + '/preview', json={}, headers={'Accept': 'application/json'}).status_code, 401)
        with patch('services.writing_advice.call_writing_core', side_effect=AssertionError('Preview must be local')) as model:
            preview = self.preview()
        model.assert_not_called()
        self.assertEqual(len(preview['sources']), 2)
        self.assertFalse(preview['model_used']); self.assertFalse(preview['attachment_included'])
        self.assertFalse((self.root / 'draft.sqlite3').exists())
        self.assertNotIn('fields', URLSafeTimedSerializer(self.app.secret_key, salt='writing-guidance-consent-v1').loads(preview['preview_token']))

    def test_unexpected_failure_identifies_stage_without_logging_student_input(self):
        for phase, target in [('preview', 'preview_advice'), ('generate', 'generate_advice')]:
            body = {'fields': self.fields}
            if phase == 'generate':
                body.update(preview_token='test', consent=True)
            with patch('blueprints.writing_requirements.' + target, side_effect=KeyError('private student text')), self.assertLogs(self.app.logger, 'ERROR') as logs:
                response = self.client.post(self.url + '/' + phase, json=body)
            self.assertEqual(response.status_code, 500)
            self.assertEqual(response.json['code'], 'advice_' + phase + '_failed')
            self.assertEqual('尚未开始生成' in response.json['message'], phase == 'preview')
            self.assertIn('KeyError', logs.output[0])
            self.assertNotIn('private student text', logs.output[0] + response.json['message'])

    def test_request_validation_missing_topic_and_consent(self):
        for body in ({}, {'fields': self.fields, 'sources': []}, {'fields': {**self.fields, 'owner': 2}}):
            self.assertEqual(self.client.post(self.url + '/preview', json=body).status_code, 400)
        self.assertEqual(self.client.post(self.url + '/preview', json={'fields': empty_fields()}).status_code, 422)
        preview = self.preview()
        with patch('services.writing_advice.call_writing_core') as model:
            for consent in (False, 'true', 1):
                self.assertEqual(self.generate(preview, consent=consent).status_code, 400)
        model.assert_not_called()

    def test_optional_note_can_be_blank_and_system_closure_is_saved_in_history(self):
        fields = {**self.fields, 'requirements': ''}
        preview = self.client.post(self.url + '/preview', json={'fields': fields, 'retrieval_mode': 'research'})
        self.assertEqual(preview.status_code, 200, preview.json)

        def model_without_closure(payload):
            self.assertEqual(payload['fields']['requirements'], '')
            modeled = fake_model(payload)
            modeled['advice']['outline'][-1]['title'] = '实验分析与结果讨论'
            modeled['advice']['outline'][-1]['children'] = deepcopy(modeled['advice']['outline'][0]['children'])
            return modeled

        with patch('services.writing_advice.call_writing_core', side_effect=model_without_closure) as model:
            response = self.generate(preview.json['data'], fields=fields)
        model.assert_called_once()
        self.assertEqual(response.status_code, 200, response.json)
        result = response.json['data']
        self.assertEqual(result['outline_completion'], 'closing_added')
        self.assertEqual([row['title'] for row in result['advice']['outline'][-2:]],
                         ['实验分析与结果讨论', '总结与展望'])
        saved = self.save_history(result)
        self.assertEqual(saved.status_code, 200, saved.json)
        self.assertEqual(saved.json['data']['result']['outline_completion'], 'closing_added')

    def test_research_excludes_school_and_adds_local_scale_only_after_generation(self):
        for outcome, labels in [('hybrid',['hybrid']), ('unspecified',['algorithm','application','hybrid'])]:
            fields = {**self.fields, 'outcome_type': outcome}
            with patch('services.writing_advice.match_writing_resources', side_effect=AssertionError('school lookup')), \
                    patch('services.writing_advice.call_writing_core', side_effect=fake_model) as model:
                response = self.client.post(self.url + '/preview', json={'fields':fields, 'retrieval_mode':'research'})
                self.assertEqual(response.status_code, 200, response.json)
                preview = response.json['data']
                self.assertEqual(preview['sources'], [])
                result = self.generate(preview, fields=fields).json['data']
                payload = model.call_args.args[0]
                self.assertNotIn('cohort_scale', payload)
                self.assertEqual(payload['sources'], [])
                scale = result['cohort_scale']
                self.assertEqual([g['outcome'] for g in scale['groups']], labels)
                for group in scale['groups']:
                    e = group['example']
                    self.assertEqual(e['total'], e['zh'] + e['en'])
                self.assertEqual(self.save_history(result).json['data']['result']['cohort_scale'], scale)

    def test_work_placement_is_checked_on_receipt_and_preserved_in_history(self):
        fields = {**self.fields, 'completed_work': '仅调用现成模型，未训练新模型。'}
        def preview():
            return self.client.post(self.url + '/preview', json={'fields': fields, 'retrieval_mode': 'research'}).json['data']
        def model(payload, title):
            response = fake_model(payload)
            response['advice']['outline'][1]['children'][0]['children'][0]['title'] = title
            return response
        with patch('services.writing_advice.call_writing_core', side_effect=lambda p: model(p, '模型训练')):
            bad = self.generate(preview(), fields=fields)
            self.assertEqual(bad.status_code, 502)
            self.assertIn('advice_work_mismatch', str(bad.json))
        with patch('services.writing_advice.call_writing_core', side_effect=lambda p: model(p, '模型推理接口')):
            good = self.generate(preview(), fields=fields)
        self.assertEqual(good.status_code, 200, good.json)
        result = good.json['data']
        self.assertEqual(result['work_placements']['mapped'], [{'work':'模型调用','path':[2,1,1]}])
        saved = self.save_history(result)
        self.assertEqual(saved.status_code, 200, saved.json)
        self.assertEqual(saved.json['data']['result']['work_placements'], result['work_placements'])

    def test_auto_retrieval_without_vectors_is_local_and_keeps_generation_consent(self):
        body = {'fields': self.fields, 'retrieval_mode': 'auto'}
        with patch('services.paper_embedding_service.call_embedding_core') as embed:
            response = self.client.post(self.url + '/preview', json=body)
            self.assertEqual(response.status_code, 200, response.json)
            preview = response.json['data']
            self.assertFalse(preview['embedding_used'])
            self.assertEqual(preview['retrieval_mode'], 'local')
            self.assertEqual(preview['retrieval_reason'], 'no_semantic_index')
            self.assertEqual(len(preview['sources']), 2)
            with patch('services.writing_advice.call_writing_core', side_effect=fake_model) as model:
                self.assertEqual(self.generate(preview, consent=False).status_code, 400)
                model.assert_not_called()
                self.assertEqual(self.generate(preview).status_code, 200)
                model.assert_called_once()
            embed.assert_not_called()

    def test_auto_options_validate_before_index_lookup_or_external_call(self):
        with patch('services.paper_embedding_service.has_query_index') as available, patch('services.paper_embedding_service.call_embedding_core') as embed:
            for mode in (None, True, 'hybrid', [], {}, 1):
                response = self.client.post(self.url + '/preview', json={'fields': self.fields, 'retrieval_mode': mode})
                self.assertEqual(response.status_code, 400)
            self.assertEqual(self.client.post(self.url + '/preview', json={'fields': self.fields, 'retrieval_mode': 'local', 'semantic_consent': True}).status_code, 400)
            self.assertEqual(self.client.post(self.url + '/preview', json={'fields': self.fields, 'retrieval_mode': 'auto', 'semantic_consent': 'true'}).status_code, 400)
            self.assertEqual(self.client.post(self.url + '/preview', json={'fields': empty_fields(), 'retrieval_mode': 'auto'}).status_code, 422)
            self.assertEqual(self.app.test_client().post(self.url + '/preview', json={'fields': self.fields, 'retrieval_mode': 'auto'}, headers={'Accept': 'application/json'}).status_code, 401)
            available.assert_not_called(); embed.assert_not_called()

    def test_success_replay_uses_same_generation_and_does_not_save_draft(self):
        store = WritingRequirements(); store.update('owner-1', 0, fields=self.fields)
        before = (self.root / 'draft.sqlite3').read_bytes()
        preview = self.preview()
        with patch('services.writing_advice.call_writing_core', side_effect=fake_model) as model:
            first, second = self.generate(preview), self.generate(preview)
        self.assertEqual(first.status_code, 200); self.assertEqual(first.json, second.json); model.assert_called_once()
        self.assertEqual(first.headers['Cache-Control'], 'private, no-store')
        self.assertTrue(first.json['data']['model_used']); self.assertFalse(first.json['data']['detector_linked'])
        self.assertEqual(before, (self.root / 'draft.sqlite3').read_bytes())

    def test_owner_fields_and_token_tampering_block_model(self):
        preview = self.preview()
        with patch('services.writing_advice.call_writing_core') as model:
            self.assertEqual(self.generate(preview, client=self.other).status_code, 409)
            self.assertEqual(self.generate(preview, fields={**self.fields, 'title': '另一主题'}).status_code, 409)
            self.assertEqual(self.generate({'preview_token': preview['preview_token'] + 'x'}).status_code, 409)
        model.assert_not_called()

    def test_expired_preview_and_changed_source_block_model(self):
        preview = self.preview()
        signer = URLSafeTimedSerializer(self.app.secret_key, salt='writing-guidance-consent-v1')
        token_data = signer.loads(preview['preview_token'])
        with patch('itsdangerous.timed.TimestampSigner.get_timestamp', return_value=1):
            old = {'preview_token': signer.dumps(token_data)}
        documents = school_sources(); documents[0]['metadata']['version'] = '另一个人工版本'
        install_documents(self.root / 'sources', documents, replace=True)
        with patch('services.writing_advice.call_writing_core') as model:
            self.assertEqual(self.generate(preview).status_code, 409)
            self.assertEqual(self.generate(old).status_code, 409)
        model.assert_not_called()

    def test_unavailable_model_never_returns_canned_advice_or_auto_retries(self):
        preview = self.preview()
        with patch('services.writing_advice.call_writing_core', side_effect=AdviceProblem(503, 'core_unavailable', '人工服务不可用')) as model:
            first, second = self.generate(preview), self.generate(preview)
        self.assertEqual(first.status_code, 503); self.assertEqual(second.status_code, 409)
        self.assertNotIn('data', first.json); model.assert_called_once()

    def test_unknown_citation_is_rejected_not_silently_removed(self):
        def invalid(payload):
            result = fake_model(payload)
            result['advice']['suggestions'][0]['citation_ids'] = ['K000000000000']
            return result
        with patch('services.writing_advice.call_writing_core', side_effect=invalid):
            response = self.generate(self.preview())
        self.assertEqual(response.status_code, 502); self.assertNotIn('data', response.json)

    def test_no_index_generates_explicitly_uncited_general_advice(self):
        self.app.config['AGENT_KNOWLEDGE_DIR'] = str(self.root / 'empty-sources')
        preview = self.preview(); self.assertEqual(preview['sources'], [])
        with patch('services.writing_advice.call_writing_core', side_effect=fake_model):
            response = self.generate(preview)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json['data']['sources'], [])

    def test_legacy_core_response_is_not_silently_accepted_as_new_generation(self):
        with patch('services.writing_advice.call_writing_core', side_effect=legacy_fake_model) as model:
            response = self.generate(self.preview())
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json['code'], 'advice_schema_mismatch')
        self.assertNotIn('data', response.json); model.assert_called_once()

    def test_reworded_quote_is_rejected_before_history_and_not_retried(self):
        def invalid(payload):
            result = fake_model(payload)
            result['advice']['evidence'][0]['quote'] += '这句不是原文。'
            return result
        preview = self.preview()
        with patch('services.writing_advice.call_writing_core', side_effect=invalid) as model:
            response = self.generate(preview)
            repeat = self.generate(preview)
        self.assertEqual(response.status_code, 502); self.assertNotIn('data', response.json)
        self.assertEqual(repeat.status_code, 409); model.assert_called_once()
        self.assertFalse((self.root / 'history.sqlite3').exists())

    def test_legacy_signed_snapshot_still_saves_and_reads_without_new_fields(self):
        payload = prepare_payload(1, self.fields)
        result = {**legacy_fake_model(payload), 'sources': payload['sources'], 'model_used': True,
            'generated_at': '2026-11-16T00:00:00+00:00', 'detector_linked': False, 'requirements_saved': False, 'attachment_included': False}
        result.pop('success')
        version = uuid4().hex
        token = issue_save_receipt('owner-1', version, self.fields, result)
        store = WritingAdviceHistory()
        self.assertEqual(store.discussion_result('owner-1',version,token)['generation_id'],version)
        self.assertIsNone(store.get('owner-1',version))
        self.assertIsNone(store.discussion_result('owner-2',version,token))
        self.assertIsNone(store.discussion_result('owner-1',uuid4().hex,token))
        saved = self.client.post(self.url + '/history', json={'save_token': token})
        self.assertEqual(saved.status_code, 200)
        restored = self.client.get(self.url + '/history/' + saved.json['data']['id'])
        self.assertEqual(restored.json['data']['result']['advice'], result['advice'])
        self.assertNotIn('schema_version', restored.json['data']['result']['advice'])
        self.assertEqual(store.discussion_result('owner-1',version)['advice'],result['advice'])
        self.assertTrue(store.remove('owner-1',version))
        self.assertIsNone(store.discussion_result('owner-1',version,token))

    def test_contract_limits_and_source_precedence(self):
        payload = prepare_payload(1, self.fields)
        good = fake_model(payload)['advice']; parse_advice(json.dumps(good), payload)
        for change in ('unknown', 'long', 'inline', 'precedence'):
            bad = deepcopy(good)
            if change == 'unknown': bad['extra'] = 'bad'
            elif change == 'long': bad['outline'][0]['points'][0] = 'x' * 241
            elif change == 'inline': bad['summary'] = '查看 K000000000000'
            else: bad['summary'] = '建议以学校模板为准。'
            with self.assertRaises(ValueError, msg=change): parse_advice(bad, payload)
        bad_input = deepcopy(payload); bad_input['sources'][0]['excerpt'] = 'x' * 1601
        with self.assertRaises(ValueError): validate_advice_input(bad_input)

    def test_cache_rejects_parallel_requests_and_retains_failed_tokens(self):
        cache = AdviceRuns()
        self.assertIsNone(cache.begin('a', '1'))
        for nonce, code in (('a', 409), ('b', 429)):
            with self.assertRaises(AdviceProblem) as error: cache.begin(nonce, '1')
            self.assertEqual(error.exception.status, code)
        cache.finish('a')
        with self.assertRaises(AdviceProblem): cache.begin('a', '1')
        self.assertIsNone(cache.begin('b', '1')); cache.finish('b', {'ok': True})
        self.assertEqual(cache.begin('b', '1'), {'ok': True})

    def test_core_request_cannot_send_internal_token_to_external_host(self):
        with patch.dict('os.environ', {'AGENT_CORE_URL': 'https://example.com'}), patch('services.writing_advice.urlrequest.urlopen') as network:
            with self.assertRaises(AdviceProblem): call_writing_core({'fields': self.fields, 'sources': []})
        network.assert_not_called()

    def test_core_evidence_error_returns_a_specific_safe_message(self):
        body = BytesIO(b'{"code":"advice_evidence_links","message":"private model output"}')
        error = HTTPError('http://127.0.0.1:5055/writing-advice', 422, 'invalid', None, body)
        with patch.dict('os.environ', {'AGENT_CORE_URL': 'http://127.0.0.1:5055'}), \
                patch('services.writing_advice.urlrequest.urlopen', side_effect=error) as network:
            with self.assertRaises(AdviceProblem) as caught:
                call_writing_core({'fields': self.fields, 'sources': []})
        self.assertEqual(caught.exception.code, 'advice_evidence_links')
        self.assertEqual(caught.exception.status, 502)
        self.assertNotIn('private model output', caught.exception.message)
        self.assertNotIn('预览', caught.exception.message)
        self.assertIn('重新生成', caught.exception.message)
        network.assert_called_once()

    def test_generate_distinguishes_model_timeout_and_keeps_the_original_token_from_replaying(self):
        from agent.writing_advice_contract import WRITING_CORE_SECONDS

        preview = self.preview()
        url = 'http://127.0.0.1:5055/writing-advice'
        body = BytesIO(b'{"code":"model_timeout","message":"private upstream details"}')
        with patch.dict('os.environ', {'AGENT_CORE_URL': 'http://127.0.0.1:5055'}), \
                patch('services.writing_advice.urlrequest.urlopen', side_effect=HTTPError(url, 504, 'timeout', None, body)) as network:
            response = self.generate(preview)
            self.assertEqual(response.status_code, 504)
            self.assertEqual(response.json['code'], 'model_timeout')
            self.assertIn('超时', response.json['message'])
            self.assertNotIn('private upstream details', response.json['message'])
            self.assertEqual(self.generate(preview).status_code, 409)
            network.assert_called_once()
            self.assertEqual(network.call_args.kwargs['timeout'], WRITING_CORE_SECONDS)

    def test_source_context_is_bounded_and_marks_truncation(self):
        documents = []
        for index in range(4):
            source = school_sources()[0]
            text = f'论文结构。资料{index}。' + '资料' * 1200
            raw = text.encode('utf-8')
            source['metadata'].update(id=f'artificial-long-{index}', title=f'人工结构资料{index}',
                sha256=sha256(raw).hexdigest(), size=len(raw))
            source.update(asset=raw, blocks=[{'section': '论文结构', 'text': text, 'content_kind': 'requirement'}])
            documents.append(source)
        install_documents(self.root / 'sources', documents, replace=True)
        payload = prepare_payload(1, self.fields)
        self.assertEqual(len(payload['sources']), 4)
        self.assertEqual(sum(len(row['excerpt']) for row in payload['sources']), 6000)
        self.assertTrue(all(row['excerpt_truncated'] for row in payload['sources']))
        self.assertTrue(all(len(row['excerpt']) <= 1600 for row in payload['sources']))

    def test_full_replay_cache_does_not_evict_still_valid_confirmations(self):
        cache = AdviceRuns()
        for index in range(64):
            nonce = str(index); cache.begin(nonce, nonce); cache.finish(nonce, {'number': index})
        with self.assertRaises(AdviceProblem) as error: cache.begin('new', 'new')
        self.assertEqual(error.exception.status, 429)
        self.assertEqual(cache.begin('0', '0'), {'number': 0})

    def generated(self, fields=None):
        with patch('services.writing_advice.call_writing_core', side_effect=fake_model):
            response = self.generate(self.preview(fields), fields=fields)
        self.assertEqual(response.status_code, 200)
        return response.json['data']

    def save_history(self, result, client=None):
        return (client or self.client).post(self.url + '/history', json={'save_token': result['save_token']})

    def test_history_is_explicit_and_does_not_modify_the_private_draft(self):
        result = self.generated()
        self.assertFalse((self.root / 'history.sqlite3').exists())
        store = WritingRequirements(); store.update('owner-1', 0, fields={**self.fields, 'title': '当前已修改需求'})
        before = (self.root / 'draft.sqlite3').read_bytes()
        saved = self.save_history(result)
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json['data']['fields'], self.fields)
        self.assertEqual(saved.json['data']['result']['advice'], result['advice'])
        self.assertNotIn('save_token', saved.json['data']['result'])
        self.assertEqual(before, (self.root / 'draft.sqlite3').read_bytes())

    def test_history_owner_isolation_for_list_read_save_and_delete(self):
        result = self.generated(); saved = self.save_history(result).json['data']
        root = self.url + '/history'
        self.assertEqual(self.app.test_client().get(root, headers={'Accept': 'application/json'}).status_code, 401)
        self.assertEqual(self.other.get(root).json['data']['total'], 0)
        self.assertEqual(self.other.get(root + '/' + saved['id']).status_code, 404)
        self.assertEqual(self.other.delete(root + '/' + saved['id']).status_code, 404)
        self.assertEqual(self.save_history(result, self.other).status_code, 409)
        self.assertEqual(self.client.get(root + '/' + saved['id']).status_code, 200)
        self.assertEqual(self.client.get(root).headers['Cache-Control'], 'private, no-store')

    def test_history_remains_readable_without_model_cache_or_current_knowledge(self):
        result = self.generated()
        self.app.extensions.pop('writing_advice_runs')
        self.app.config['AGENT_KNOWLEDGE_DIR'] = str(self.root / 'now-empty-sources')
        with patch('services.writing_advice.prepare_payload', side_effect=AssertionError('History must use its snapshot')), patch('services.writing_advice.call_writing_core', side_effect=AssertionError('No model for history')):
            saved = self.save_history(result).json['data']
            restored = WritingAdviceHistory().get('owner-1', saved['id'])
        self.assertEqual(restored['fields'], self.fields)
        self.assertEqual(restored['result']['sources'], result['sources'])
        self.assertEqual(restored['result']['advice'], result['advice'])

    def test_new_generation_with_same_topic_does_not_overwrite_old_history(self):
        first = self.generated(); first_saved = self.save_history(first).json['data']
        fields = {**self.fields, 'requirements': '修改后的新需求'}
        second = self.generated(fields); second_saved = self.save_history(second).json['data']
        self.assertNotEqual(first_saved['id'], second_saved['id'])
        root = self.url + '/history'
        self.assertEqual(self.client.get(root).json['data']['total'], 2)
        self.assertEqual(self.client.get(root + '/' + first_saved['id']).json['data']['fields']['requirements'], '博士字数')
        self.assertEqual(self.client.get(root + '/' + second_saved['id']).json['data']['fields'], fields)

    def test_duplicate_and_parallel_history_saves_create_one_record(self):
        result = self.generated(); WritingAdviceHistory()
        def save(_):
            with self.app.app_context():
                return WritingAdviceHistory().save('owner-1', result['save_token'])
        with ThreadPoolExecutor(max_workers=4) as pool:
            responses = list(pool.map(save, range(4)))
        self.assertEqual(sum(created for _, created in responses), 1)
        self.assertEqual(len({row['id'] for row, _ in responses}), 1)
        self.assertFalse(self.save_history(result).json['created'])
        self.assertEqual(WritingAdviceHistory().catalog('owner-1', {})['total'], 1)

    def test_history_rejects_modified_client_content_and_expired_receipts(self):
        result = self.generated(); root = self.url + '/history'
        self.assertEqual(self.client.post(root, json={'save_token': result['save_token'], 'advice': result['advice']}).status_code, 400)
        self.assertEqual(self.client.post(root, json={'save_token': result['save_token'] + 'invalid'}).status_code, 409)
        signer = URLSafeTimedSerializer(self.app.secret_key, salt='writing-advice-save-v1')
        value = signer.loads(result['save_token'])
        with patch('itsdangerous.timed.TimestampSigner.get_timestamp', return_value=1):
            expired = signer.dumps(value)
        self.assertEqual(self.client.post(root, json={'save_token': expired}).status_code, 409)
        value['snapshot']['result']['advice']['suggestions'][0]['citation_ids'] = ['K000000000000']
        self.assertEqual(self.client.post(root, json={'save_token': signer.dumps(value)}).status_code, 409)
        self.assertEqual(WritingAdviceHistory().catalog('owner-1', {})['total'], 0)

    def test_delete_removes_snapshot_and_delayed_save_cannot_restore_it(self):
        result = self.generated(); saved = self.save_history(result).json['data']; path = self.url + '/history/' + saved['id']
        self.assertEqual(self.client.delete(path).status_code, 200)
        self.assertEqual(self.client.delete(path).status_code, 200)
        self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(self.save_history(result).status_code, 410)
        self.assertEqual(self.client.get(self.url + '/history').json['data']['total'], 0)
        with WritingAdviceHistory().connect() as connection:
            row = connection.execute('SELECT * FROM writing_advice_history WHERE id=?', (saved['id'],)).fetchone()
        self.assertIsNone(row['snapshot_json']); self.assertEqual(row['title'], ''); self.assertEqual(row['direction'], '')

    def test_legacy_stage_is_not_sent_to_the_model_or_returned_in_new_advice(self):
        legacy = {**self.fields, 'stage': 'revision', 'requirements': '已有初稿，想修改实验章节。'}
        preview = self.preview(legacy)
        self.assertNotIn('stage', preview['fields'])
        with patch('services.writing_advice.call_writing_core', side_effect=fake_model) as model:
            response = self.generate(preview, fields=legacy)
        self.assertEqual(response.status_code, 200, response.json)
        sent = model.call_args.args[0]['fields']
        self.assertNotIn('stage', sent)
        self.assertEqual(sent['requirements'], legacy['requirements'])
        self.assertNotIn('stage', response.json['data']['fields'])

    def test_history_pagination_filtering_and_invalid_parameters(self):
        result = self.generated(); signer = URLSafeTimedSerializer(self.app.secret_key, salt='writing-advice-save-v1')
        snapshot = signer.loads(result['save_token'])['snapshot']; store = WritingAdviceHistory()
        for index in range(13):
            fields = {**self.fields, 'title': f'历史主题{index}', 'stage': 'draft' if index % 2 else 'proposal'}
            token = signer.dumps({'owner': 'owner-1', 'id': uuid4().hex, 'snapshot': {**snapshot, 'fields': fields}})
            saved, _ = store.save('owner-1', token)
            self.assertNotIn('stage', saved['fields'])
            self.assertNotIn('stage', saved['result']['fields'])
            self.assertEqual(store.save('owner-1', token), (saved, False))
        root = self.url + '/history'
        first = self.client.get(root + '?page_size=5').json['data']
        second = self.client.get(root + '?page_size=5&page=2').json['data']
        self.assertEqual(first['total'], 13); self.assertEqual(len(first['items']), 5)
        self.assertNotIn('stage', first['items'][0])
        self.assertFalse({row['id'] for row in first['items']} & {row['id'] for row in second['items']})
        self.assertEqual(self.client.get(root + '?page_size=5&page=10000').json['data']['page'], 3)
        self.assertEqual(self.client.get(root + '?stage=draft').json['data']['total'], 6)
        self.assertEqual(self.client.get(root + '?q=历史主题12').json['data']['total'], 1)
        for query in ('page=0', 'page=10001', 'page_size=51', 'stage=bad', 'owner=owner-2'):
            self.assertEqual(self.client.get(root + '?' + query).status_code, 400)


if __name__ == '__main__':
    unittest.main()

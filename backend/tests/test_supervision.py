"""Revocable read-only supervision over isolated users, task journals and fake checks."""

from io import BytesIO
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from flask import Flask, g
from flask_security import Security
from flask_security.utils import login_user
from werkzeug.datastructures import FileStorage

from blueprints.agent import agent_bp
from blueprints.paper_checks import paper_checks_bp
from blueprints.supervision import supervision_bp
from models import Role, User, db, user_datastore
from services.supervision_links import SupervisionLinks
from services.word_file_service import save_word_file


class SupervisionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / 'temp')
        self.root = Path(self.temp.name)
        env = patch.dict(os.environ, {'AGENT_TASK_DB': str(self.root / 'tasks.sqlite3')})
        env.start(); self.addCleanup(env.stop)
        self.app = Flask(__name__)
        self.app.config.update(TESTING=True, SECRET_KEY='offline-supervision', SECURITY_PASSWORD_SALT='offline-supervision',
            SQLALCHEMY_DATABASE_URI='sqlite://', WTF_CSRF_ENABLED=False,
            SUPERVISION_DB=str(self.root / 'supervision.sqlite3'), FORMAT_CHECK_TEMP_FOLDER=str(self.root / 'uploads'),
            FORMAT_CHECK_REPORTS_FOLDER=str(self.root / 'reports'), FORMAT_CHECK_ANNOTATE_FOLDER=str(self.root / 'annotations'))
        for name in ('reports', 'annotations'):
            (self.root / name).mkdir()
        db.init_app(self.app); Security(self.app, user_datastore)
        for bp in (supervision_bp, paper_checks_bp, agent_bp):
            self.app.register_blueprint(bp)

        @self.app.before_request
        def fresh_identity():
            g.pop('_login_user', None)

        @self.app.get('/offline-login/<int:owner>')
        def login(owner):
            login_user(db.session.get(User, owner)); return 'ok'

        self.context = self.app.app_context(); self.context.push()
        db.create_all()
        student, admin = Role(name='student'), Role(name='admin')
        for identifier in range(1, 7):
            db.session.add(User(id=identifier, username=f'account-{identifier}', password='offline-not-a-live-password',
                fs_uniquifier=f'offline-supervision-{identifier}', active=identifier != 5,
                roles=[admin if identifier == 6 else student]))
        db.session.commit()
        self.student, self.advisor, self.other = [self.login(identifier) for identifier in (1, 2, 4)]
        self.file = save_word_file(FileStorage(BytesIO(b'artificial document'), filename='supervision.docx'), title='Artificial thesis')
        self.calls = 0
        detector = patch('blueprints.paper_checks.run_format_check', side_effect=self.detect)
        detector.start(); self.addCleanup(detector.stop)

    def tearDown(self):
        db.session.remove(); db.drop_all(); db.engine.dispose(); self.context.pop(); self.temp.cleanup()

    def login(self, identifier):
        client = self.app.test_client(); client.get(f'/offline-login/{identifier}'); return client

    def detect(self, record, profile, modules):
        self.calls += 1
        name = f'artificial-{self.calls}'
        (self.root / 'reports' / (name + '.txt')).write_text(name, encoding='utf-8')
        (self.root / 'annotations' / (name + '.docx')).write_bytes(name.encode())
        return {'success': True, 'data': {'format_profile': profile,
            'summary': {'total_checks': len(modules), 'passed_checks': 0, 'failed_checks': len(modules)},
            'results': {module: {'checks': {'format': {'ok': False, 'messages': [name]}}} for module in modules},
            'report_filename': name + '.txt', 'annotated_filename': name + '.docx',
            'temp_file_path': 'private-original-path', 'unshared_internal_data': 'do-not-disclose'}}

    def submit(self, client=None, **updates):
        return (client or self.student).post('/api/paper-checks/runs', json={
            'request_id': uuid4().hex, 'file_id': self.file.id, 'kind': 'format',
            'format_profile': 'master_thesis', 'modules': ['Formula'], **updates}).json['data']['record']

    def link(self, client=None, owner=1, target='account-2', revision=0, **updates):
        return (client or self.student).put('/api/supervision/advisor', json={
            'account_id': owner, 'advisor_username': target, 'revision': revision, 'consent': True, **updates})

    def base(self, row, student=1):
        return f"/api/supervision/students/{student}/runs/{row['id']}"

    def unlink(self, revision=1):
        return self.student.delete('/api/supervision/advisor', json={'account_id': 1, 'revision': revision})

    def test_anonymous_requires_login_and_no_global_student_directory(self):
        self.assertEqual(self.app.test_client().get('/api/supervision/students', headers={'Accept': 'application/json'}).status_code, 401)
        self.assertEqual(self.advisor.get('/api/supervision/students').json['data']['items'], [])
        self.assertEqual(self.advisor.get('/api/supervision/students/1/runs').status_code, 404)

    def test_preflight_is_public_but_does_not_bypass_real_request_authentication(self):
        anonymous = self.app.test_client()
        response = anonymous.options('/api/supervision/advisor', headers={
            'Origin': 'http://localhost:5173', 'Access-Control-Request-Method': 'PUT',
            'Access-Control-Request-Headers': 'content-type'})
        self.assertEqual(response.status_code, 200)
        self.assertIn('PUT', response.headers['Allow'])
        self.assertEqual(anonymous.get('/api/supervision/advisor', headers={'Accept': 'application/json'}).status_code, 401)

    def test_consent_identity_and_target_are_validated(self):
        for changes in ({'consent': False}, {'consent': 'true'}, {'account_id': 3}, {'account_id': True},
                        {'advisor_username': 'account-1'}, {'advisor_username': 'account-5'},
                        {'advisor_username': 'account-6'}, {'advisor_username': 'missing'},
                        {'advisor_username': 'account-2\x00'}, {'unexpected': True}):
            self.assertIn(self.link(**changes).status_code, (400, 409))
        self.assertIsNone(self.student.get('/api/supervision/advisor').json['data']['advisor'])

    def test_binding_only_changes_explicit_relation_and_returns_no_private_identity(self):
        data = self.link().json['data']
        self.assertEqual(data['revision'], 1)
        self.assertEqual(data['advisor']['username'], 'account-2')
        self.assertEqual(set(data['advisor']), {'id', 'username', 'available'})
        listing = self.advisor.get('/api/supervision/students').json['data']
        self.assertEqual(listing['items'], [{'id': 1, 'username': 'account-1'}])
        self.assertEqual(self.other.get('/api/supervision/students').json['data']['total'], 0)
        self.assertEqual(self.advisor.get('/api/supervision/advisor').json['data']['advisor'], None)

    def test_grant_includes_old_and_new_rounds_but_no_other_students(self):
        first = self.submit()
        foreign = self.submit(self.login(3))
        self.link()
        second = self.submit()
        listing = self.advisor.get('/api/supervision/students/1/runs').json['data']
        self.assertEqual({r['id'] for r in listing['items']}, {first['id'], second['id']})
        self.assertEqual(self.advisor.get(self.base(foreign)).status_code, 404)
        self.assertEqual(self.other.get(self.base(first)).status_code, 404)
        self.assertEqual(self.advisor.get('/api/paper-checks/runs/' + first['id']).status_code, 404)
        self.assertEqual(self.calls, 3)

    def test_exact_round_result_report_and_annotation_stay_on_original_round(self):
        first, second = self.submit(), self.submit(modules=['Title', 'Table'])
        self.link()
        result = self.advisor.get(self.base(first)).json['data']
        self.assertEqual(result['record']['modules'], ['Formula'])
        self.assertEqual(result['result']['data']['summary']['total_checks'], 1)
        for key, expected in (('reportUrl', b'artificial-1'), ('annotatedUrl', b'artificial-1')):
            reply = self.advisor.get(result['record'][key])
            self.assertEqual(reply.status_code, 200)
            self.assertEqual(reply.data, expected)
            self.assertIn('no-store', reply.headers['Cache-Control'])
            reply.close()
        self.assertEqual(self.calls, 2)
        self.assertNotEqual(first['id'], second['id'])

    def test_unlink_revokes_list_result_and_saved_download_urls_without_deletion(self):
        row = self.submit(); self.link()
        record = self.advisor.get(self.base(row)).json['data']['record']
        self.assertEqual(self.unlink().status_code, 200)
        for path in ('/api/supervision/students/1/runs', self.base(row), record['reportUrl'], record['annotatedUrl']):
            self.assertEqual(self.advisor.get(path).status_code, 404)
        self.assertEqual(self.advisor.get('/api/supervision/students').json['data']['total'], 0)
        self.assertEqual(self.student.get('/api/paper-checks/runs/' + row['id']).status_code, 200)
        self.assertEqual(self.calls, 1)

    def test_replacing_advisor_revokes_old_grant(self):
        row = self.submit(); self.link()
        self.assertEqual(self.link(target='account-4', revision=1).status_code, 200)
        self.assertEqual(self.advisor.get(self.base(row)).status_code, 404)
        self.assertEqual(self.other.get(self.base(row)).status_code, 200)

    def test_stale_update_or_unlink_cannot_restore_or_remove_newer_grant(self):
        self.link(); self.unlink()
        self.assertEqual(self.link(revision=0).status_code, 409)
        self.assertEqual(self.unlink(revision=1).status_code, 409)
        self.assertIsNone(self.student.get('/api/supervision/advisor').json['data']['advisor'])
        self.assertEqual(self.link(revision=2).status_code, 200)
        self.assertEqual(self.unlink(revision=2).status_code, 409)

    def test_state_survives_new_store_and_client(self):
        self.link()
        self.assertEqual(SupervisionLinks().get('offline-supervision-1')['revision'], 1)
        self.assertEqual(self.login(1).get('/api/supervision/advisor').json['data']['advisor']['username'], 'account-2')

    def test_disabled_or_reidentified_accounts_do_not_inherit_access(self):
        row = self.submit(); self.link()
        student = db.session.get(User, 1)
        student.active = False; db.session.commit()
        self.assertEqual(self.advisor.get(self.base(row)).status_code, 404)
        student.active = True; student.fs_uniquifier = 'new-account-identity'; db.session.commit()
        self.assertEqual(self.advisor.get(self.base(row)).status_code, 404)
        self.assertEqual(self.advisor.get('/api/supervision/students').json['data']['total'], 0)

    def test_filters_pagination_and_foreign_selectors(self):
        self.link()
        self.assertEqual(self.advisor.get('/api/supervision/students?q=account-1&page_size=1').json['data']['total'], 1)
        for query in ('page=0', 'page_size=101', 'owner_id=1'):
            self.assertEqual(self.advisor.get('/api/supervision/students?' + query).status_code, 400)
        self.submit(); self.submit(modules=['Title'])
        first = self.advisor.get('/api/supervision/students/1/runs?page_size=1').json['data']
        self.assertEqual(first['total'], 2); self.assertEqual(len(first['items']), 1)
        for query in ('format_profile=english_journal', 'owner_id=3', 'writing_advice_id=' + 'a' * 32, 'page_size=101'):
            self.assertEqual(self.advisor.get('/api/supervision/students/1/runs?' + query).status_code, 400)

    def test_read_only_endpoints_never_start_or_modify_a_check(self):
        row = self.submit(); self.link()
        for path in ('/api/supervision/students/1/runs', self.base(row)):
            self.assertEqual(self.advisor.post(path, json={}).status_code, 405)
            self.assertEqual(self.advisor.delete(path).status_code, 405)
        self.assertEqual(self.calls, 1)

    def test_private_result_fields_and_writing_origin_are_not_shared(self):
        from agent.task_store import AgentTaskStore
        row = self.submit(); self.link()
        with AgentTaskStore()._connect() as connection:
            connection.execute("UPDATE agent_requests SET file_json=json_set(file_json,'$.writing_origin',json(?)) WHERE owner_id='1'",
                               ('{"fields":{"requirements":"private writing draft"}}',))
        result = self.advisor.get(self.base(row)).json['data']
        self.assertNotIn('writingOrigin', result['record'])
        self.assertNotIn('temp_file_path', result['result']['data'])
        self.assertNotIn('unshared_internal_data', result['result']['data'])
        self.assertNotIn('private writing draft', str(result))

    def test_missing_or_unsafe_original_artifact_does_not_fall_back(self):
        row = self.submit(); self.link()
        (self.root / 'reports/artificial-1.txt').unlink()
        self.assertEqual(self.advisor.get(self.base(row) + '/artifacts/report').status_code, 404)
        for reference in ('not-a-round', 'a' * 32 + '-999-format', 'a' * 32 + '-99999999999999999999-format'):
            self.assertEqual(self.advisor.get('/api/supervision/students/1/runs/' + reference).status_code, 404)

    def test_invalid_revisions_do_not_create_a_grant(self):
        for revision in (True, -1, '0', 2147483647):
            self.assertEqual(self.link(revision=revision).status_code, 400)
        self.assertIsNone(self.student.get('/api/supervision/advisor').json['data']['advisor'])

    def test_storage_failure_is_explicit_and_never_grants_access(self):
        row = self.submit(); self.link()
        with patch.dict(self.app.config, {'SUPERVISION_DB': str(self.root)}):
            self.assertEqual(self.advisor.get(self.base(row)).status_code, 503)
            self.assertEqual(self.student.get('/api/supervision/advisor').status_code, 503)

    def test_business_database_failure_is_structured_and_does_not_fall_back(self):
        from sqlalchemy.exc import SQLAlchemyError
        row = self.submit(); self.link()
        with patch('blueprints.supervision.permitted_student', side_effect=SQLAlchemyError('offline artificial outage')):
            response = self.advisor.get(self.base(row))
        self.assertEqual(response.status_code, 503)
        self.assertFalse(response.json['success'])

    def test_reidentified_advisor_does_not_inherit_old_student_grants(self):
        row = self.submit(); self.link()
        advisor = db.session.get(User, 2)
        advisor.fs_uniquifier = 'new-advisor-identity'; db.session.commit()
        self.assertEqual(self.login(2).get(self.base(row)).status_code, 404)
        self.assertIs(self.student.get('/api/supervision/advisor').json['data']['advisor']['available'], False)

    def test_artifact_paths_and_oversized_references_are_rejected(self):
        from agent.task_store import AgentTaskStore
        row = self.submit(); self.link()
        (self.root / 'outside.txt').write_text('private outside report root', encoding='utf-8')
        with AgentTaskStore()._connect() as connection:
            connection.execute("UPDATE agent_tool_runs SET result_json=json_set(result_json,'$.data.report_filename',?)",
                               ('../outside.txt',))
        self.assertEqual(self.advisor.get(self.base(row) + '/artifacts/report').status_code, 404)
        self.assertEqual(self.advisor.get('/api/supervision/students/1/runs/' + 'a' * 200).status_code, 404)


if __name__ == '__main__':
    unittest.main()

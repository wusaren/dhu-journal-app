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
        student, admin, supervisor, secretary = (Role(name=name) for name in ('student', 'admin', 'supervisor', 'secretary'))
        for identifier in range(1, 9):
            db.session.add(User(id=identifier, username=f'account-{identifier}', password='offline-not-a-live-password',
                fs_uniquifier=f'offline-supervision-{identifier}', active=identifier != 5,
                roles=[{6: admin, 7: supervisor, 8: secretary}.get(identifier, student)]))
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

    def lookup(self, client, username):
        return client.post('/api/supervision/student-lookup', json={'username': username})

    def unlink(self, revision=1):
        return self.student.delete('/api/supervision/advisor', json={'account_id': 1, 'revision': revision})

    def test_anonymous_requires_login_and_no_global_student_directory(self):
        self.assertEqual(self.app.test_client().get('/api/supervision/students', headers={'Accept': 'application/json'}).status_code, 401)
        self.assertEqual(self.advisor.get('/api/supervision/students').json['data']['items'], [])
        self.assertEqual(self.advisor.get('/api/supervision/students/1/runs').status_code, 404)

    def test_supervisor_exact_lookup_without_a_link_scopes_history_and_artifacts(self):
        teacher = self.login(7)
        row = self.submit(); foreign = self.submit(self.login(3))
        url = self.base(row)
        self.assertEqual(teacher.get(url).status_code, 404)
        for name in ('account', 'account-%', 'ACCOUNT-1', 'account-5', 'account-6', 'account-7', 'account-8'):
            self.assertEqual(self.lookup(teacher, name).status_code, 404)
        self.assertEqual(self.lookup(teacher, ' ').status_code, 400)
        self.assertEqual(self.student.get('/api/supervision/advisor').json['data']['revision'], 0)
        reply = self.lookup(teacher, ' account-1 ')
        self.assertIn('no-store', reply.headers['Cache-Control'])
        self.assertEqual(reply.json['data']['summary']['latestFormatRun']['id'], row['id'])
        saved = teacher.get(url).json['data']
        self.assertEqual(saved['record']['id'], row['id'])
        self.assertNotIn('temp_file_path', saved['result']['data'])
        with teacher.get(saved['record']['reportUrl']) as artifact:
            self.assertEqual(artifact.data, b'artificial-1')
        self.assertEqual(teacher.get(self.base(foreign, student=3)).status_code, 404)
        self.assertEqual(self.login(7).get(url).status_code, 404, 'Other sessions must query again')
        self.assertEqual(self.lookup(teacher, 'account-3').status_code, 200)
        self.assertEqual(teacher.get(url).status_code, 404)
        self.assertEqual(teacher.get(saved['record']['reportUrl']).status_code, 404)
        self.assertEqual(teacher.get(self.base(foreign, student=3)).status_code, 200)
        self.assertEqual(self.lookup(teacher, 'nonexistent').status_code, 404)
        self.assertEqual(teacher.get(self.base(foreign, student=3)).status_code, 404)
        self.assertEqual(teacher.get('/api/supervision/students').json['data']['total'], 0)
        self.assertEqual(self.calls, 2)

    def test_lookup_role_is_checked_on_lookup_and_again_on_result_access(self):
        row = self.submit()
        teacher = self.login(7)
        anonymous = self.app.test_client()
        self.assertEqual(anonymous.post('/api/supervision/student-lookup', json={'username': 'account-1'},
            headers={'Accept': 'application/json'}).status_code, 401)
        for client in (self.student, self.advisor, self.login(8)):
            self.assertEqual(self.lookup(client, 'account-1').status_code, 403)
            self.assertEqual(client.get(self.base(row)).status_code, 404)
        self.assertEqual(self.lookup(teacher, 'account-1').status_code, 200)
        db.session.get(User, 7).roles = [Role.query.filter_by(name='student').one()]
        db.session.commit()
        self.assertEqual(teacher.get(self.base(row)).status_code, 404)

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
        self.assertEqual([(row['id'], row['username']) for row in listing['items']], [(1, 'account-1')])
        self.assertEqual(listing['items'][0]['summary'], {'runCount': 0, 'formatRunCount': 0,
            'termRunCount': 0, 'latestRun': None, 'latestFormatRun': None})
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
        overview = self.advisor.get('/api/supervision/students').json['data']['items'][0]['summary']
        self.assertNotIn('private writing draft', str(overview))
        self.assertNotIn('temp_file_path', str(overview))
        self.assertNotIn('reportUrl', str(overview))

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

    def test_overview_counts_only_authorized_student_and_preserves_format_round(self):
        self.submit()
        latest_format = self.submit(modules=['Title', 'Table'])
        self.submit(self.login(3))
        with patch('blueprints.paper_checks.run_term_check', return_value={'success': True, 'data': {'total_terms': 3}}):
            latest_term = self.submit(kind='terms', modules=[])
        self.link()
        summary = self.advisor.get('/api/supervision/students').json['data']['items'][0]['summary']
        self.assertEqual((summary['runCount'], summary['formatRunCount'], summary['termRunCount']), (3, 2, 1))
        self.assertEqual(summary['latestRun']['id'], latest_term['id'])
        self.assertEqual(summary['latestFormatRun']['id'], latest_format['id'])
        self.assertEqual(summary['latestFormatRun']['failed'], 2)
        self.assertEqual(self.other.get('/api/supervision/students').json['data']['items'], [])

    def test_overview_keeps_latest_failed_round_instead_of_old_success(self):
        self.submit()
        with patch('blueprints.paper_checks.run_format_check', return_value={'success': False, 'message': 'Artificial failure'}):
            failed = self.submit()
        self.link()
        summary = self.advisor.get('/api/supervision/students').json['data']['items'][0]['summary']
        self.assertEqual(summary['runCount'], 2)
        self.assertEqual(summary['latestFormatRun']['id'], failed['id'])
        self.assertEqual(summary['latestFormatRun']['status'], 'failed')
        self.assertIsNone(summary['latestFormatRun']['failed'])

    def test_overview_does_not_count_english_journal_checks(self):
        from agent.format_profiles import FileFormatProfiles
        master = self.submit()
        FileFormatProfiles().set(self.file.id, 'english_journal')
        english = self.submit(format_profile='english_journal', modules=['Title'])
        self.link()
        summary = self.advisor.get('/api/supervision/students').json['data']['items'][0]['summary']
        self.assertEqual(summary['runCount'], 1)
        self.assertEqual(summary['latestRun']['id'], master['id'])
        self.assertNotEqual(summary['latestFormatRun']['id'], english['id'])

    def test_overview_hides_student_whose_role_no_longer_allows_sharing(self):
        self.submit(); self.link()
        db.session.get(User, 1).roles = [Role.query.filter_by(name='admin').one()]
        db.session.commit()
        self.assertEqual(self.advisor.get('/api/supervision/students').json['data']['total'], 0)
        self.assertEqual(self.advisor.get('/api/supervision/students/1/runs').status_code, 404)

    def test_overview_reads_bounded_snapshots_not_full_history_for_each_student(self):
        from services.paper_check_history import PaperCheckHistory
        for _ in range(12):
            self.submit()
        history = PaperCheckHistory()
        with patch.object(history, '_record', wraps=history._record) as record:
            overviews = history.overview([1, 2, 3])
        self.assertEqual(overviews['1']['runCount'], 12)
        self.assertEqual(overviews['2']['runCount'], 0)
        self.assertEqual(overviews['3']['latestRun'], None)
        self.assertEqual(record.call_count, 1)
        self.assertEqual(history.overview([]), {})
        for owners in ([True], [0], list(range(1, 102))):
            with self.assertRaises(ValueError):
                history.overview(owners)


if __name__ == '__main__':
    unittest.main()

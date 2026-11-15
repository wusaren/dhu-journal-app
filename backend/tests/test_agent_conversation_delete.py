"""Owner-scoped chat deletion never removes business artifacts or task history."""

import json
import unittest

from flask import session
from agent.conversations import ConversationStore
from agent.task_store import AgentTaskStore
from models import BatchJob, PaperCheckResult


class ConversationDeleteTests(unittest.TestCase):
    def setUp(self):
        from tests.test_agent_batch import BatchRoutesTests
        BatchRoutesTests.setUp(self)

    def tearDown(self):
        from tests.test_agent_batch import BatchRoutesTests
        BatchRoutesTests.tearDown(self)

    def create(self):
        return self.client.post('/api/agent/conversations', json={}).json['data']['active_id']

    def delete(self, key, active=None):
        return self.client.delete('/api/agent/conversations/' + key,
            headers={'X-Agent-Conversation': active or key})

    def seed(self, key):
        store = ConversationStore()
        with self.app.test_request_context():
            store.begin(1, 'secretary', key, 'delete-fixture', '人工对话', [])
            session['agent_active_file'] = {'file_id': 1, 'title': '人工论文'}
            store.finish(1, 'secretary', key, 'delete-fixture', {'answer': '人工回复', 'success': True})

    def test_delete_current_removes_messages_and_restores_another_conversation(self):
        first = self.create()
        self.seed(first)
        second = self.create()
        self.seed(second)
        self.client.post('/api/agent/conversations/' + first + '/activate')
        result = self.delete(first).json
        self.assertTrue(result['success'])
        self.assertEqual(result['data']['active_id'], second)
        self.assertEqual(len(result['data']['messages']), 2)
        with ConversationStore()._connect() as database:
            self.assertEqual(database.execute('SELECT COUNT(*) FROM agent_messages WHERE conversation=?', (first,)).fetchone()[0], 0)
        with self.assertRaises(ValueError):
            ConversationStore().get(1, 'secretary', first)
        self.assertEqual(self.client.post('/api/agent/conversations/' + first + '/activate').status_code, 409)

    def test_delete_last_creates_a_clean_empty_conversation_and_refresh_keeps_it(self):
        key = self.create()
        self.seed(key)
        self.client.post('/api/agent/conversations/' + key + '/activate')
        result = self.delete(key).json['data']
        self.assertNotEqual(result['active_id'], key)
        self.assertEqual(result['messages'], [])
        self.assertEqual(len(result['conversations']), 1)
        with self.client.session_transaction() as state:
            self.assertNotIn('agent_active_file', state)
            self.assertEqual(state['agent_conversation_id'], result['active_id'])
        refreshed = self.client.get('/api/agent/conversations', query_string={'active_id': result['active_id']}).json['data']
        self.assertEqual(refreshed['active_id'], result['active_id'])
        self.assertEqual(refreshed['messages'], [])

    def test_delete_inactive_respects_explicit_active_tab(self):
        first = self.create()
        self.seed(first)
        second = self.create()
        result = self.delete(second, active=first).json['data']
        self.assertEqual(result['active_id'], first)
        self.assertEqual(len(result['messages']), 2)
        self.assertEqual([row['id'] for row in result['conversations']], [first])

    def test_busy_conversation_is_not_deleted(self):
        key = self.create()
        store = ConversationStore()
        store.begin(1, 'secretary', key, 'still-running', '等待回复', [])
        response = self.delete(key)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(store.get(1, 'secretary', key)['busy'], 'still-running')
        self.assertEqual(len(store.messages(1, 'secretary', key)), 1)

    def test_other_accounts_roles_and_anonymous_cannot_delete(self):
        key = self.create()
        self.client.get('/test-login/2')
        self.assertEqual(self.delete(key).status_code, 409)
        with self.assertRaises(ValueError):
            ConversationStore().delete(1, 'student', key)
        self.assertNotEqual(self.app.test_client().delete('/api/agent/conversations/' + key).status_code, 200)
        self.assertEqual(ConversationStore().get(1, 'secretary', key)['id'], key)

    def test_business_reports_and_task_journal_are_retained(self):
        key = self.create()
        self.seed(key)
        store = AgentTaskStore()
        task, _ = store.claim_request(1, 'retained-task', 'fixture-fingerprint')
        store.finish_request(task, 1, {'status': 'completed', 'answer': '检测已完成'})
        response = self.delete(key)
        self.assertEqual(response.status_code, 200)
        self.assertIsNotNone(store.get_task(task, 1))
        self.assertTrue(self.report.is_file())
        self.assertIsNotNone(BatchJob.query.get(1))
        self.assertIsNotNone(PaperCheckResult.query.get(1))
        self.assertEqual(json.loads(ConversationStore().get(1, 'secretary', response.json['data']['active_id'])['state']), {})

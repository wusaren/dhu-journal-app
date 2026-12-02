"""Explicit preference persistence and account/role isolation."""

import unittest

from agent.preferences import AgentPreferenceStore
from models import Role, User, db
from tests.test_agent_files import AgentFilesFixture


URL = "/api/agent/preferences"


class AnswerPreferenceTests(AgentFilesFixture, unittest.TestCase):
    def test_default_save_read_on_relogin_and_remove(self):
        self.assertIsNone(self.client.get(URL).json["data"]["result_style"])
        response = self.client.put(URL, json={"result_style": "priority_three"})
        self.assertEqual(response.json["data"]["result_style"], "priority_three")
        self.client = self.app.test_client()
        self.client.get("/test-login/1")
        self.assertEqual(self.client.get(URL).json["data"]["result_style"], "priority_three")
        self.assertIsNone(self.client.delete(URL).json["data"]["result_style"])
        self.assertIsNone(AgentPreferenceStore().get_result_style(1, "student"))
        self.assertEqual(self.client.delete(URL).status_code, 200)

    def test_accounts_and_roles_cannot_see_or_clear_one_anothers_preferences(self):
        self.client.put(URL, json={"result_style": "priority_three"})
        self.client.get("/test-login/2")
        self.assertIsNone(self.client.get(URL).json["data"]["result_style"])
        self.client.delete(URL)
        self.assertEqual(AgentPreferenceStore().get_result_style(1, "student"), "priority_three")
        user = db.session.get(User, 1)
        user.roles = [Role(name="secretary")]
        db.session.commit()
        self.client.get("/test-login/1")
        self.assertIsNone(self.client.get(URL).json["data"]["result_style"])
        self.client.delete(URL)
        self.assertEqual(AgentPreferenceStore().get_result_style(1, "student"), "priority_three")

    def test_invalid_values_and_identity_overrides_are_rejected(self):
        for data in ({"result_style": "Store my paper"}, {"result_style": ["priority_three"]},
                     {"result_style": "priority_three", "owner_id": 2},
                     {"result_style": "priority_three", "role": "secretary"}):
            with self.subTest(data=data):
                self.assertEqual(self.client.put(URL, json=data).status_code, 400)
        self.assertIsNone(self.client.get(URL).json["data"]["result_style"])
        anonymous = self.app.test_client()
        self.assertNotEqual(anonymous.put(URL, json={"result_style": "priority_three"}).status_code, 200)
        self.assertIsNone(AgentPreferenceStore().get_result_style(1, "student"))

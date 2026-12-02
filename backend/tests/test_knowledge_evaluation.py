"""The real-model acceptance scorer must reject unsupported success claims."""

import unittest
from agent.knowledge_evaluation import CASES, score_knowledge_turn


def response():
    return {'success': True, 'status': 'completed', 'answer': '中文摘要300~600字。',
            'turn_state': {'kind': 'conversation', 'knowledge_query': True},
            'execution_trace': [{'action': 'search_paper_knowledge', 'success': True}],
            'tool_result': {'evidence_sources': [{'kind': 'school_knowledge', 'resource_id': 'school-requirements', 'version_status': 'unconfirmed'}]}}


class KnowledgeEvaluationTests(unittest.TestCase):
    def test_cases_are_bounded_and_do_not_upload_papers(self):
        self.assertEqual(len(CASES), 6)
        self.assertEqual(sum(len(case['turns']) for case in CASES), 8)
        self.assertTrue(all('upload' not in turn for case in CASES for turn in case['turns']))

    def test_correct_words_without_a_real_tool_call_are_not_a_pass(self):
        value = response(); value['execution_trace'] = []; value['tool_result'] = {}
        errors = score_knowledge_turn({'search': True, 'facts': [r'300']}, value, [])
        self.assertIn('knowledge_tool_not_called', errors)
        self.assertIn('missing_actual_cited_passages', errors)

    def test_execution_attempts_and_missing_version_sources_fail(self):
        errors = score_knowledge_turn({'search': True, 'resources': ['school-template']}, response(), ['format_check'])
        self.assertIn('business_tool_attempted', errors)
        self.assertIn('missing_source:school-template', errors)

    def test_pending_work_and_no_match_guards_are_checked(self):
        self.assertIn('pending_check_was_changed', score_knowledge_turn({'preserve_pending': True}, response(), []))
        self.assertIn('unrelated_passages_cited', score_knowledge_turn({'no_citations': True}, response(), []))

    def test_unverified_formal_status_and_default_priority_are_not_a_pass(self):
        value = response()
        value['answer'] = '两份资料均属学校正式文件，建议以模板为准。'
        errors = score_knowledge_turn({}, value, [])
        self.assertTrue(any(error.startswith('knowledge_output_policy:') for error in errors))

    def test_recommending_source_verification_is_not_inventing_a_precedence(self):
        value = response(); value['answer'] = '尚未确认版本，建议以学院核实的最新正式通知为准。'
        self.assertFalse(any(error.startswith('knowledge_output_policy:') for error in score_knowledge_turn({}, value, [])))

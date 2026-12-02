import json
from pathlib import Path
import unittest
from unittest.mock import Mock

from scripts.evaluate_writing_outcome_ab import apply_trials, compare, expand_cases


class WritingOutcomeABTests(unittest.TestCase):
    def test_variants_keep_topic_conditions_and_expected_content_fixed(self):
        case_file = Path(__file__).resolve().parents[1] / 'scripts/data/writing_outcome_ab_cases.json'
        scenarios = json.loads(case_file.read_text(encoding='utf-8'))
        cases = list(expand_cases(scenarios))
        self.assertEqual(len(cases), sum(len(row['variants']) for row in scenarios))
        for scenario in scenarios:
            variants = [case for case in cases if case['id'] == scenario['id']]
            for case in variants:
                self.assertEqual(case['fields']['title'], scenario['title'])
                self.assertEqual(case['conditions'], scenario['conditions'])
                self.assertEqual(case.get('expected_state'), scenario.get('expected_state'))
                self.assertEqual(case['expected_fit'], scenario['variants'][case['fields']['outcome_type']])

    def test_apply_trials_checks_snapshot_path_before_touching_the_catalog(self):
        index = Mock(database=Path('instance/paper_references.sqlite3').resolve())
        audit = Mock()
        with self.assertRaisesRegex(RuntimeError, 'outside the disposable snapshot'):
            apply_trials(index, Path('temp/references.sqlite3'), [], audit)
        self.assertFalse(index.mock_calls)
        self.assertFalse(audit.mock_calls)

    def test_trials_do_not_replace_confirmed_reviews_and_are_audited_before_writing(self):
        root = Path('isolated/references.sqlite3').resolve()
        digest = '0' * 64
        index, audit = Mock(database=root), Mock()
        index.outcome_queue.return_value = [{'id': key, 'status': status, 'reference_pdf': {'sha256': digest}}
            for key, status in [('first', 'confirmed'), ('second', 'unreviewed')]]
        index.get.return_value = {'revision': 5}
        refs = ['Kabcdef012345']
        proposed_type = 'algorithm'
        proposals = [{'resource_id': key, 'sha256': digest, 'outcome_type': proposed_type, 'evidence_ids': refs}
                     for key in ('first', 'second')]
        result = apply_trials(index, root, proposals, audit)
        self.assertEqual(result, {'applied': ['second'], 'skipped_already_confirmed': ['first']})
        audit.read.assert_called_once_with(refs[0], 'second', digest, local_only=True)
        index.review_outcome.assert_called_once_with(1, 'offline-outcome-ab', 'second', {'sha256': digest,
            'revision': 5, 'outcome_type': proposed_type, 'evidence_ids': refs})
        index.review_outcome.reset_mock()
        audit.read.side_effect = ValueError('No matching citation')
        with self.assertRaises(ValueError):
            apply_trials(index, root, proposals, audit)
        index.review_outcome.assert_not_called()

    def test_compatibility_is_not_a_gain_in_rank_or_a_correct_content_verdict(self):
        known = {'id': 'topic', 'target': 'paper', 'forbid_direct': False, 'expected_state': 'borrow', 'expected_fit': 'same',
                 'reference_rank': 2, 'reference_topic_quote': True, 'evidence_rank': 3, 'target_state': 'borrow',
                 'outcome_fit': 'unknown', 'overall_state': 'borrow', 'reference_top3': [{'id': 'paper'}],
                 'evidence_candidates': [{'id': 'paper'}]}
        control = {**known, 'id': 'control', 'target': None, 'forbid_direct': True, 'reference_top3': [], 'overall_state': 'no_match'}
        changed = compare([known, control], [{**known, 'outcome_fit': 'same'}, {**control, 'overall_state': 'direct'}])
        self.assertEqual(changed['baseline']['reference_top3'], changed['trial']['reference_top3'])
        self.assertEqual(changed['baseline']['target_verdict_correct'], changed['trial']['target_verdict_correct'])
        self.assertEqual(changed['trial']['expected_outcome_judgments'], 1)
        self.assertEqual(changed['newly_false_direct'], ['control'])
        with self.assertRaises(ValueError):
            compare([known, control], [control, known])


if __name__ == '__main__':
    unittest.main()

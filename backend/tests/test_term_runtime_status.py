"""Capability reporting tests without model weights or database connections."""

import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.term_runtime_status import build_runtime_status
from agent.observations import summarize_terms


class TermRuntimeTests(unittest.TestCase):
    def test_degraded_mode(self):
        result = build_runtime_status(False, False, 'edit_distance')
        self.assertTrue(result['degraded'])
        self.assertFalse(result['scibert_extraction_completed'])
        self.assertEqual(len(result['warnings']), 3)

    def test_full_capabilities_do_not_claim_accuracy(self):
        result = build_runtime_status(True, True, 'semantic_and_lexical')
        self.assertFalse(result['degraded'])
        self.assertEqual(result['warnings'], [])
        self.assertNotIn('accuracy', result)

    def test_prediction_failure_even_with_loaded_weights(self):
        result = build_runtime_status(True, True, 'edit_distance', True)
        self.assertFalse(result['scibert_extraction_completed'])
        self.assertTrue(result['degraded'])

    def test_insufficient_candidates(self):
        result = build_runtime_status(True, True, 'not_run')
        self.assertEqual(result['similarity_method'], 'not_run')
        self.assertEqual(len(result['warnings']), 1)

    def test_summary_retains_runtime(self):
        runtime = build_runtime_status(False, False, 'edit_distance')
        self.assertEqual(summarize_terms({'runtime': runtime})['runtime'], runtime)

    def test_old_results_are_unknown(self):
        self.assertEqual(summarize_terms({})['runtime']['status'], 'unknown')

    def test_chinese_does_not_report_an_unchecked_new_term_count(self):
        result = summarize_terms({'new_terms': [], 'runtime': {'new_term_detection_supported': False}})
        self.assertIsNone(result['new_term_count'])

    def test_sample_and_severity_unchanged(self):
        result = summarize_terms({'similar_pairs': [{'severity': 'low'}] * 12})
        self.assertEqual(result['severity_counts'], {'low': 12})
        self.assertEqual(result['similar_pair_count'], 12)
        self.assertEqual(len(result['similar_pairs']), 8)


if __name__ == '__main__':
    unittest.main()

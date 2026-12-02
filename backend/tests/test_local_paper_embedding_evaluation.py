"""Deterministic, model-free tests for the offline embedding comparison."""

import unittest

from scripts.evaluate_local_paper_embeddings import attach_fulltext_evidence, block_network, calibrate, combine, fulltext_windows, rank_of


def candidate(key, score, lexical=False):
    return {'id': key, 'cosine_score': score, 'lexical': lexical, 'citation_ids': []}


class LocalPaperEmbeddingEvaluationTests(unittest.TestCase):
    def test_hybrid_can_recover_a_semantic_only_candidate_without_admitting_a_weak_keyword_match(self):
        items = [candidate('weak-lexical', .62, True), candidate('semantic-only', .83), candidate('both', .80, True)]
        self.assertEqual([row['id'] for row in combine(items, .70, .82)], ['semantic-only', 'both'])

    def test_threshold_calibration_rejects_controls_and_keeps_relevant_results(self):
        rows = [
            {'case': {'expected': 'lexical-relevant'}, 'semantic': [candidate('lexical-relevant', .74, True)]},
            {'case': {'expected': 'semantic-relevant'}, 'semantic': [candidate('semantic-relevant', .80)]},
            {'case': {}, 'semantic': [candidate('false-lexical', .70, True), candidate('false-semantic', .75)]},
        ]
        rule = calibrate(rows)
        self.assertEqual(rule['calibration_control_hits'], 0)
        self.assertEqual(rule['calibration_top3'], 2)
        ranks = [rank_of(combine(row['semantic'], rule['lexical_min'], rule['semantic_min']), row['case'].get('expected'))
                 for row in rows]
        self.assertEqual(ranks, [1, 1, None])

    def test_runtime_network_event_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, 'Networking is disabled'):
            block_network('socket.connect', ())

    def test_calibration_ties_do_not_disable_semantic_only_fallback(self):
        rows = [
            {'case': {'expected': 'known'}, 'semantic': [candidate('known', .80, True)]},
            {'case': {}, 'semantic': [candidate('outside', .60)]},
        ]
        rule = calibrate(rows)
        self.assertEqual(rule['semantic_min'], .61)

    def test_passage_pool_uses_page_located_body_and_covers_the_last_window(self):
        text = 'beginning ' + 'body ' * 120 + 'ending'
        chunks = [{'citation_id': name, 'section': section, 'text': text} for name, section in (
            ('cover', '正文 · 第1页第1行'), ('outline', '章节标题索引 · 原文标题位置'),
            ('references', '参考文献 · 第65页第1行'), ('abstract', '摘 要 · 第4页第1行'),
            ('body', '3.2 Experiment · 第18页第4行 至 第19页第10行'))]
        windows = list(fulltext_windows(chunks))
        self.assertGreater(len(windows), 1)
        self.assertEqual({key for key, _ in windows}, {'body'})
        self.assertTrue(windows[0][1].startswith('beginning'))
        self.assertTrue(windows[-1][1].endswith('ending'))

    def test_fulltext_changes_evidence_without_changing_document_admission_or_order(self):
        import numpy as np

        class FakeIndex:
            def get(self, owner, paper):
                self.seen.append(paper)
                return {'chunks': [{'section': '3.1 Experiment · 第10页第2行', 'citation_id': paper + '-body',
                                    'text': 'Artificial research method and evaluation evidence. ' * 2}]}

        class FakeEncoder:
            def encode(self, texts, **kwargs):
                return np.tile([1., 0.], (len(texts), 1))

        index = FakeIndex()
        index.seen = []
        rows = [{'query_vector': np.array([1., 0.]), 'semantic': [
            {**candidate('first', .81), 'citation_ids': ['first-abstract']}, candidate('second', .78), candidate('below', .50)]}]
        rule = {'lexical_min': .60, 'semantic_min': .70}
        before = [item['id'] for item in combine(rows[0]['semantic'], .60, .70)]
        attach_fulltext_evidence(index, rows, FakeEncoder(), rule)
        results = rows[0]['fulltext']
        self.assertEqual([item['id'] for item in results], before)
        self.assertEqual([item['citation_ids'] for item in results], [['first-body'], ['second-body']])
        self.assertEqual(rows[0]['semantic'][0]['citation_ids'], ['first-abstract'])
        self.assertNotIn('below', index.seen)


if __name__ == '__main__':
    unittest.main()

"""Local term seeds and proof checks without real documents or model inference."""

import unittest

from services.writing_term_suggestions import action_focuses, individual_label_query, pick_ranked_terms, rank_vocabulary_sources, term_seeds, term_sources


class WritingTermSuggestionTests(unittest.TestCase):
    def test_action_focuses_are_literal_user_fragments_not_hardcoded_synonyms(self):
        self.assertEqual(action_focuses('把箱子推到墙边'), ['推到', '推到墙边'])
        self.assertEqual(action_focuses('投到指定区域'), ['投到'])
        self.assertEqual(action_focuses('标准图像分类评测'), [])

    def test_individual_labels_require_a_distributive_action(self):
        expected = '对每个对象分别标注和识别个体'
        for wording in ('给每片叶子编号', '逐个给木板贴标签', '给各个枝叶分别标记，便于核对', '逐片标出相邻叶子'):
            with self.subTest(wording=wording):
                self.assertEqual(individual_label_query(wording), expected)

    def test_counts_class_labels_and_reading_existing_labels_are_not_individual_marking(self):
        controls = ('只统计每片叶子的数量', '按类别给每片叶子编号', '给每个类别编号', '读取每个零件的编号',
                    '不需要给每片叶子编号', '不是要给每片叶子编号', '为每片叶子标注所属类别', '检查数量；再记录编号')
        for wording in controls:
            with self.subTest(wording=wording):
                self.assertIsNone(individual_label_query(wording))

    def test_topic_match_cannot_override_an_unrelated_condition(self):
        self.assertEqual(rank_vocabulary_sources({'near_title': .59}, {'near_title': .70}, {'near_title': .25}), [])

    def test_source_margin_keeps_close_secondary_papers_but_not_weak_ones(self):
        combined = {'first': .58, 'second': .55, 'weak': .43}
        topic = {'first': .62, 'second': .56, 'weak': .46}
        condition = {'first': .43, 'second': .41, 'weak': .40}
        self.assertEqual(rank_vocabulary_sources(combined, topic, condition), ['first', 'second'])

    def test_low_joint_similarity_does_not_force_a_vocabulary_source(self):
        self.assertEqual(rank_vocabulary_sources({'weak': .35}, {'weak': .36}, {'weak': .38}), [])

    def test_second_source_terms_must_be_competitive_not_just_fill_the_list(self):
        first, weak, good = [{'term': word, 'title': '人工资料', 'resource_id': key}
                             for word, key in [('力控制', 'first'), ('结构优化', 'second'), ('插接验证', 'second')]]
        picked = pick_ranked_terms([first, weak, good], [.54, .46, .52], 'first')
        self.assertEqual(picked, [first, good])
        self.assertEqual(pick_ranked_terms([first, good], [.30, .52], 'first'), [good])

    def test_protected_acronyms_do_not_get_replaced_by_broad_terms(self):
        detail = {'headings': [{'title': '3.1 胸部CT图像检测'}], 'chunks': [
            {'text': '关键词：胸部CT；图像检测；方法；卷积网络；ABSTRACT；OBJECT'}]}
        seeds = term_seeds('胸部CT图像检测', detail, {'图像检测': True, '卷积网络': True}, 'object', ['CT'])
        self.assertIn('胸部CT', seeds)
        self.assertNotIn('图像检测', seeds)
        self.assertNotIn('方法', seeds)
        self.assertNotIn('OBJECT', seeds)

    def test_only_authored_verbatim_text_can_attest_a_term(self):
        detail = {'chunks': [
            {'citation_id': 'cover', 'section': '正文 · 第1页第1行', 'text': '机械臂与目标检测。' * 10},
            {'citation_id': 'old', 'section': '研究现状 · 第10页第1行', 'text': '机械臂与目标检测。' * 10},
            {'citation_id': 'body', 'section': '3.1 测试 · 第16页第2行',
             'text': '本研究使用机械臂进行实验。机械臂执行了对照操作。未使用目标检测。对照组用于观察任务误差。' * 2},
        ]}
        result = [(term, citation) for term, citation, _ in term_sources(detail, ['机械臂', '目标检测', '标题中的词'])]
        self.assertEqual(result, [('机械臂', 'body')])

    def test_continuous_chinese_fragments_are_not_offered_as_terms(self):
        detail = {'chunks': [{'citation_id': 'body', 'section': '3.1 方法 · 第16页第1行',
                              'text': '机器人执行了该项任务。采用机器人完成操作。' * 4}]}
        result = [term for term, _, _ in term_sources(detail, ['机器人', '器人'])]
        self.assertEqual(result, ['机器人'])

    def test_existing_terms_and_generic_phrases_are_not_repeated(self):
        detail = {'headings': [{'title': '3.1 真实环境抓取实验'}], 'chunks': [
            {'text': '关键词：机械臂；实验；抓取位姿'}]}
        seeds = term_seeds('机械臂抓取', detail, {'抓取': True}, 'validation', ['机械臂'])
        self.assertIn('真实环境抓取实验', seeds)
        self.assertNotIn('机械臂', seeds)
        self.assertNotIn('实验', seeds)

    def test_page_numbers_and_sentence_fragments_are_not_offered(self):
        detail = {'headings': [{'title': '3.1 抓取位姿估计 16'}], 'chunks': []}
        seeds = term_seeds('机械臂抓取', detail,
                           {'进一步': False, '展现出': False, '力闭合准则和': False, '投掷': True,
                            '主要介绍本': False, '国内外研究现状': True, '结论与展望': True}, 'method')
        self.assertCountEqual(seeds, ['机械臂抓取', '投掷'])


if __name__ == '__main__':
    unittest.main()

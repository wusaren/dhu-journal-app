import unittest
from types import SimpleNamespace as Row
from agent.batch_result_reader import render
from agent.task_context import workspace_snapshot


class BatchReading(unittest.TestCase):
    batch = Row(id=9, pass_threshold=85, status='completed')

    def paper(self, rate, status='completed', review='pending'):
        return Row(original_filename='测试.docx', student_id='001', pass_rate=rate, check_status=status, review_status=review)

    def test_threshold_and_non_comparable(self):
        rows = [self.paper(85), self.paper(None, review='not_applicable'), self.paper(0, 'failed'), self.paper(None)]
        ans = render(self.batch, rows, '', lambda _: self.fail('no detail read needed'))
        for part in ['0 篇未达标，1 篇达标', '格式阈值不适用 1 篇', '执行失败 1 篇', '无有效格式结果 1 篇']:
            self.assertIn(part, ans)

    def test_missing_and_module_errors_are_not_failures(self):
        ans = render(self.batch, [self.paper(70, 'partial')], '', lambda _: {'Table': {'error': True, 'checks': {'不可引用': {'ok': False}}}})
        self.assertIn('其他检测未全部完成', ans)
        self.assertIn('没有可核对的未通过项明细', ans)
        self.assertNotIn('不可引用', ans)

    def test_explicitly_skipped_rule_is_not_missing_detail(self):
        ans = render(self.batch, [self.paper(70)], '', lambda _: {'Figure': {'checks': {
            '图题位置': {'skipped': True}, '编号': {'ok': False, 'messages': ['编号不连续']}}}})
        self.assertIn('图片 › 编号：编号不连续', ans)
        self.assertNotIn('不完整', ans)
        self.assertNotIn('图题位置', ans)

    def test_locator_is_not_a_snapshot_of_browser_scores(self):
        raw = dict(area='批量检测', phase='解读批次结果', batch_result_id=3, results={'fabricated': True})
        self.assertEqual(workspace_snapshot(raw)['batch_result_id'], 3)
        self.assertNotIn('results', workspace_snapshot(raw))
        for invalid in (True, '3', 0, -1):
            self.assertNotIn('batch_result_id', workspace_snapshot(dict(raw, batch_result_id=invalid)))

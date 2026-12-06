import unittest
from unittest.mock import Mock

from agent.batch_workspace import clean_queue, explain, OVERVIEW
from agent.task_context import workspace_snapshot
from services.batch_check_service import BatchCheckService


class BatchWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.raw = dict(total=2, filenames=['1_甲_标题.docx', '2_乙_测试.docx'], formats=['目录', '图片'],
                        terms=True, threshold=75, submitted_id=None)
        self.view = dict(area='批量检测', phase='准备批次', start_available=True, batch_queue=self.raw)

    def test_question_matches_live_selection_not_tools(self):
        select = Mock()
        answer = explain(workspace_snapshot(self.view), OVERVIEW, select)
        select.assert_not_called()
        for piece in ('2 篇', '标题.docx', '测试.docx', '格式：目录、图片；术语：检测', '75%', '尚未提交'):
            self.assertIn(piece, answer)
        for focus in ('papers', 'scope', 'start', 'other'):
            select.return_value = {'focus': focus}
            text = explain(self.view, '自由提问', select)
            select.assert_called_with({'question':'自由提问'})
            if focus == 'start':
                self.assertIn('聊天消息不会提交批次', text)
        self.raw.update(formats=[], submitted_id=71)
        answer = explain(workspace_snapshot(self.view), OVERVIEW, select)
        self.assertIn('已提交批次 #71', answer)
        self.assertNotIn('阈值', answer)

    def test_queue_is_bounded_and_paths_not_accepted(self):
        for change in (dict(total=3), dict(filenames=['/private/test.docx', 'a.docx']), dict(terms=1),
                       dict(formats=['结构']), dict(threshold=101), dict(submitted_id=0)):
            self.assertIsNone(clean_queue({**self.raw, **change}))
        self.assertNotIn('batch_queue', workspace_snapshot({**self.view,'phase':'批次历史'}))
        many = {**self.raw, 'filenames':[f'{i}.docx' for i in range(60)], 'total':73}
        self.assertIn('只列前 60 篇', explain({**self.view, 'batch_queue':many}, OVERVIEW, Mock()))

    def test_directory_drift_rejected_before_creating_job(self):
        svc = object.__new__(BatchCheckService)
        svc.scan_directory = Mock(return_value={'success':True, 'files':[{'filename':'added.docx'}]})
        svc.create_batch_output_dir = Mock()
        result = svc.start_batch_check('unused', expected_filenames=['original.docx'])
        self.assertFalse(result['success'])
        self.assertIn('重新扫描', result['message'])
        svc.create_batch_output_dir.assert_not_called()

"""Grounded prose selection tests with artificial PDF-index rows."""

from unittest import TestCase

from services.writing_body_evidence import rank_body_excerpts


def block(key, section, page, text):
    return {'citation_id': key, 'section': f'{section} · 第{page}页第2行', 'text': text}


class WritingBodyEvidenceTests(TestCase):
    def test_uses_two_requested_roles_and_preserves_literal_quotes(self):
        rows = [
            block('toc', '目录', 5, '图书预约系统设计与性能测试…………12'),
            block('abstract', '摘要', 6, '本章展示图书预约系统设计与性能测试，具体展示不能用摘要替换。'),
            block('impl', '3.1 系统设计', 27, '3.1 系统设计\n本章首先介绍图书预约平台总体架构，然后分为预约服务与管理服务两个模块，最后说明模块之间的数据流。'),
            block('eval', '4.1 性能测试', 39, '4.1 性能测试\n本章首先说明图书预约验证所用的测试场景，随后按并发限制与错误恢复分别记录测试结果。'),
            block('method', '2.1 模型训练', 20, '本章首先介绍模型训练流程，然后说明图书预约模型的数据划分和特征处理。'),
        ]
        paper = {'resource_id': 'dhu-master-2025-artificial', 'checks': [{'citation_id': 'impl', 'status': 'supported', 'mode': 'required'}]}
        fields = {'title': '图书预约', 'completed_work': '已实现预约服务，已完成并发测试',
                  'requirements': '系统实现和性能测试怎样分章？'}
        selected = rank_body_excerpts(paper, rows, fields, {'toc': .99, 'abstract': .99, 'method': .99})
        self.assertEqual([key for key, _ in selected], ['impl', 'eval'])
        for key, quote in selected:
            row = next(row for row in rows if row['citation_id'] == key)
            self.assertIn(quote, row['text'])
            self.assertNotIn(row['section'].split(' · ')[0], quote)

    def test_embedding_score_alone_does_not_turn_unrelated_text_into_evidence(self):
        rows = [block('a', '3.2 算法方法', 20, '用于苹果品种识别的模型分别接收不同视角的图像，随后通过编码网络生成对应输出。')]
        paper = {'resource_id': 'dhu-master-2025-artificial', 'checks': []}
        self.assertEqual(rank_body_excerpts(paper, rows, {'title': '时序告警', 'requirements': '系统与测试如何写'}, {'a': .97}), [])

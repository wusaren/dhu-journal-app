import json
import unittest
from unittest.mock import MagicMock, patch

from flask import Flask

from services.local_outline_model import call_local_outline_model, outline_model_destination
from services.outline_evidence_rules import is_prose_window, metric_evidence_strength, research_gap_strength
from services.paper_outline_refinement import outline_model_payload, validate_refinements
from services.writing_advice import AdviceProblem


class LocalOutlineModelTests(unittest.TestCase):
    def test_research_gap_requires_a_specific_argument_and_does_not_marry_unrelated_sentences(self):
        subject = '怎样写存储受限的图书预约查询'
        good = '对于存储空间有限的预约终端来说，加载完整馆藏索引相当困难。'
        related = research_gap_strength(subject, good)
        self.assertGreater(related, 0)
        self.assertGreater(related, research_gap_strength(subject, '传统监测方法难以区分两类异常信号。'))
        for quote in ('现有方法有不足，后续还需进一步研究。', '传统方法的使用时间较短。值班人员无法进入办公楼。',
                      '没有证据说明现有查询方法无法访问预约列表。', '目前无法确认现有方法是否遗漏夜间记录。',
                      '本研究提出了新的缓存策略，能够记录多个入口的数据。'):
            with self.subTest(quote=quote):
                self.assertEqual(research_gap_strength(subject, quote), 0)

    def test_research_gap_keeps_distinct_constraints_and_drops_the_truncated_prefix(self):
        subject = '怎样写存档阶段和恢复阶段的不同资源约束'
        competing = '任务系统受限于可用内存。'
        direct = '存档阶段受制于存储容量，恢复阶段受限于传输带宽。'
        self.assertGreater(research_gap_strength(subject, direct), research_gap_strength(subject, competing))
        self.assertEqual(research_gap_strength(subject, '未来将确认恢复阶段是否受限于带宽。'), 0)
        self.assertEqual(research_gap_strength(subject, '恢复阶段是否受限于带宽，还需进一步研究。'), 0)
        two_demands = '传统检索模型难以同时区分相似记录并加载长文；同时还需要满足终端检索的延迟限制。'
        payload = outline_model_payload(subject, 'algorithm', [
            {'citation_id': 'K' + '1' * 12, 'kind': 'background', 'excerpt': two_demands},
        ])
        eligible = payload['actions']['background']['identify_gap']['evidence_ids']
        self.assertEqual([s['excerpt'] for s in payload['sources'] if s['evidence_id'] in eligible], [two_demands])

    def test_research_gap_recognizes_actual_cost_and_a_named_constraint(self):
        subject = '怎样说明纸质查验为什么无法识别交接问题'
        for text in ('当前的抽查方法依赖人工核验，这种做法耗费了大量人力和时间。',
                     '查验结果受到有限的抽查频率和缺失的交接记录的限制，无法识别持续遗漏。'):
            self.assertGreater(research_gap_strength(subject, text), 0)
        for text in ('当前的抽查方法占用少量人力。', '当前的抽查方法并不耗费大量人力。',
                     '随着项目推进，本研究的方法还会进一步节约时间。', '查验不受有限抽查频率的限制。'):
            self.assertEqual(research_gap_strength(subject, text), 0)

    def test_only_literal_loopback_and_explicit_model_are_accepted(self):
        with Flask(__name__).app_context() as context:
            config = context.app.config
            config['LOCAL_OUTLINE_MODEL'] = 'synthetic/offline-v1'
            for target in ('', 'https://127.0.0.1:1234/v1', 'http://localhost:1234/v1',
                           'http://192.0.2.1:1234/v1', 'http://127.0.0.1.example.invalid:1234/v1',
                           'http://local@127.0.0.1:1234/v1', 'http://127.0.0.1:1234/v2', 'http://127.0.0.1:1234/v1?q=1',
                           'http://127.0.0.1:1234/v1#x', 'http://127.0.0.1:123456/v1', 'http://127.0.0.1/v1'):
                config['LOCAL_OUTLINE_MODEL_URL'] = target
                with self.subTest(target=target):
                    self.assertIsNone(outline_model_destination())
            config['LOCAL_OUTLINE_MODEL_URL'] = 'http://[::1]:11434/v1/'
            self.assertEqual(outline_model_destination(), ('::1', 11434, '/v1/chat/completions', 'synthetic/offline-v1'))
            config['LOCAL_OUTLINE_MODEL'] = ''
            self.assertIsNone(outline_model_destination())

    def test_transport_never_follows_redirects_and_bounds_response(self):
        destination = ('127.0.0.1', 11434, '/v1/chat/completions', 'synthetic')
        body = outline_model_payload('Artificial subject', 'algorithm', [{'citation_id': 'K' + '0' * 12,
             'kind': 'evaluation', 'excerpt': 'We compared established baselines under a shared test protocol.'}])
        with patch('services.local_outline_model.HTTPConnection') as connection:
            response = MagicMock(status=302)
            connection.return_value.getresponse.return_value.__enter__.return_value = response
            with self.assertRaises(AdviceProblem) as caught:
                call_local_outline_model(destination, body)
            self.assertEqual(caught.exception.status, 503)
            connection.assert_called_once_with('127.0.0.1', 11434, timeout=65)
            request = connection.return_value.request
            request.assert_called_once()
            response.read.assert_not_called()
            self.assertEqual(request.call_args.args[1], '/v1/chat/completions')
            message = json.loads(request.call_args.args[2])
            received = json.loads(message['messages'][1]['content'])
            self.assertEqual(received['subject'], body['subject'])
            self.assertEqual(received['sources'], [{'evidence_id': row['evidence_id'], 'excerpt': row['excerpt']} for row in body['sources']])
            self.assertNotIn('citation_id', message['messages'][1]['content'])
            self.assertNotIn('source_ids', message['messages'][1]['content'])
            self.assertFalse(message['stream'])
            response.status = 200
            response.read.return_value = b' ' * (32 * 1024 + 1)
            with self.assertRaises(AdviceProblem) as caught:
                call_local_outline_model(destination, body)
            self.assertEqual(caught.exception.status, 502)

    def test_model_selects_a_prebound_pair_without_resubmitting_the_quote(self):
        destination = ('127.0.0.1', 11434, '/v1/chat/completions', 'synthetic')
        quote = 'We compare established baselines\non a shared test protocol.'
        payload = outline_model_payload('Artificial subject', 'algorithm', [{'citation_id': 'K' + '1' * 12,
            'kind': 'evaluation', 'excerpt': quote}])
        with patch('services.local_outline_model.HTTPConnection') as connection:
            response = MagicMock(status=200)
            connection.return_value.getresponse.return_value.__enter__.return_value = response
            def send(value):
                response.read.return_value = json.dumps({'choices': [{'message': {'content': json.dumps(value)}}]}).encode()
                return call_local_outline_model(destination, payload)
            answer = send({'choices': ['C01']})
            self.assertEqual(validate_refinements(answer, payload)[0]['quote'], quote)
            self.assertEqual(send({'choices': ['C01', 'C01']}), answer)
            for bad in ({'choices': ['S01']}, {'choices': ['C99']}, {'choices': [1]}, {'choices': ['C01'], 'quote': quote}):
                with self.subTest(bad=bad), self.assertRaises(AdviceProblem):
                    send(bad)

    def test_model_cannot_invent_a_quote_action_or_reassign_citations(self):
        key = 'K' + '0' * 12
        quote = 'We compare several baselines on the same test.'
        payload = outline_model_payload('Artificial subject', 'algorithm', [{'citation_id': key, 'kind': 'evaluation', 'excerpt': quote}])
        row = {'chapter': 'evaluation', 'action': 'compare_baselines', 'evidence_id': payload['sources'][0]['evidence_id']}
        self.assertEqual(validate_refinements({'refinements': []}, payload), [])
        approved = validate_refinements({'refinements': [row]}, payload)[0]
        self.assertEqual((approved['quote'], approved['citation_id']), (quote, key))
        self.assertNotIn('action', approved)
        for altered in ({'evidence_id': 'S999'}, {'quote': 'Different baseline wins.'}, {'action': 'write_results'},
                        {'chapter': 'method', 'action': 'trace_inputs'}, {'action': 'define_metrics'}, {'summary': 'No.'}):
            with self.subTest(altered=altered), self.assertRaises(ValueError):
                validate_refinements({'refinements': [{**row, **altered}]}, payload)
        with self.assertRaises(ValueError):
            validate_refinements({'refinements': [row, row]}, payload)

    def test_candidate_filter_reads_the_surrounding_clause_of_a_cropped_quote(self):
        key, other = 'K' + '1' * 12, 'K' + '2' * 12
        cropped = '任何基线比较方案来支持该初步观察'
        sources = [{'citation_id': key, 'kind': 'evaluation', 'excerpt': '本节没有设置\n' + cropped + '，这里只记录一次现象。'},
                   {'citation_id': other, 'kind': 'evaluation', 'excerpt': '以不发提醒的时段作为基线，再在同一批记录上对比。'}]
        payload = outline_model_payload('人工测试', 'application', sources)
        self.assertEqual(payload['actions']['evaluation']['compare_baselines']['source_ids'], [other])
        self.assertTrue(all(row['citation_id'] == other for row in payload['sources']))
        with self.assertRaises(ValueError):
            validate_refinements({'refinements': [{'chapter': 'evaluation', 'action': 'compare_baselines',
                                                  'evidence_id': 'S02'}]}, payload)

    def test_corrupted_pdf_windows_are_excluded_without_rewriting_good_prose(self):
        self.assertFalse(is_prose_window('图3-1 技术框架\nInput image RGB\n候选标签 Output'))
        self.assertFalse(is_prose_window('编码 (cid:42) 输入维度并输出新结果。'))
        self.assertFalse(is_prose_window('Task1 25 10 34\nTask2 21 14 40\n任务对比说明'))
        self.assertFalse(is_prose_window('Estimated output \ufffd and input symbols.'))
        good = '模型接收按分钟生成的观测作为输入，去除重复记录后\n输出各段的统计结果。'
        self.assertTrue(is_prose_window('F1 指标定义为 2 × P × R ÷ (P + R)，并与样本量一同报告。'))
        damaged = '原始输入图像 MH\uf0ea\n输出候选标签 VLMap\uf0ce。'
        sources = [{'citation_id': 'K' + '3' * 12, 'kind': 'method', 'excerpt': damaged + '\n' + good}]
        payload = outline_model_payload('人工检测结构申请', 'algorithm', sources)
        self.assertEqual([row['excerpt'] for row in payload['sources']], [good])

    def test_optional_formal_benchmark_does_not_answer_a_physical_validation_request(self):
        key = 'K' + '4' * 12
        tables = [{'citation_id': key, 'kind': 'evaluation', 'excerpt': '本研究选择多个基准测试函数，用于估计收敛效率。'}]
        self.assertEqual(outline_model_payload('人工研究', 'algorithm', tables)['actions'], {})
        real = {**tables[0], 'excerpt': tables[0]['excerpt'] + '将现有的两种优化算法作为对照组，软件环境与求解预算保持一致。'}
        self.assertIn('compare_baselines', outline_model_payload('算法方法改进', 'algorithm', [real])['actions']['evaluation'])
        self.assertEqual(outline_model_payload('复合部件的力学性能测试', 'application', [real])['actions'], {})
        both = outline_model_payload('复合部件力学试验与算法对比', 'application', [real])
        self.assertIn('compare_baselines', both['actions']['evaluation'])
        prototype = {**real, 'excerpt': real['excerpt'] + '力学试验采用传统材料对照组，比较两组试件的加载过程。'}
        physical = outline_model_payload('复合部件的力学性能测试', 'application', [prototype])
        self.assertTrue(physical['actions']['evaluation']['compare_baselines']['evidence_ids'])
        self.assertTrue(all('力学试验' in row['excerpt'] for row in physical['sources']))

    def test_workflow_needs_a_sequence_and_is_not_inferred_from_a_feature_list(self):
        source = {'citation_id': 'K' + '5' * 12, 'kind': 'implementation',
                  'excerpt': '系统包含用户登录、数据处理、图形展示三个功能模块，后台通过接口访问数据库。'}
        actions = outline_model_payload('人工平台', 'application', [source])['actions']['implementation']
        self.assertIn('connect_modules', actions)
        self.assertNotIn('follow_workflow', actions)
        example = {**source, 'excerpt': '典型流程从提交预约表单开始，经过服务端校验，最后向申请者返回处理结果。'}
        actions = outline_model_payload('人工平台', 'application', [example])['actions']['implementation']
        self.assertIn('follow_workflow', actions)

    def test_metric_evidence_distinguishes_a_list_a_definition_and_a_computation(self):
        self.assertEqual(metric_evidence_strength('图像指标', '评价指标包括峰值信噪比、准确率和召回率。'), 0)
        self.assertEqual(metric_evidence_strength('图像指标', '实验结果报告 PSNR = 31.2 dB。'), 0)
        meaning = 'PSNR 是一种衡量图像与参考图像之间误差水平的标准。'
        self.assertEqual(metric_evidence_strength('怎样解释峰值信噪比', meaning), 1)
        self.assertEqual(metric_evidence_strength('写出峰值信噪比的计算式', meaning + '计算过程见下式。'), 0)
        self.assertEqual(metric_evidence_strength('写出峰值信噪比的计算式', 'PSNR = 10 * log(peak * peak / MSE)。'), 2)
        formula = '评价指标包括 PSNR。准确率等于正确样本数除以样本总数。'
        self.assertEqual(metric_evidence_strength('写出峰值信噪比的计算式', formula), 0)
        self.assertEqual(metric_evidence_strength('写出峰值信噪比的计算式', formula.replace('。准确率', '，准确率')), 0)
        source = {'citation_id': 'K' + '6' * 12, 'kind': 'evaluation', 'excerpt': meaning + '\nPSNR\uf0b4 MSE = log(peak / MSE)。'}
        self.assertEqual(outline_model_payload('写出峰值信噪比的计算式', 'algorithm', [source])['actions'], {})

    def test_metric_evidence_keeps_verbal_arithmetic_attached_to_its_metric(self):
        mse = 'MSE 衡量每日观测值与设备预测值之间平方差的平均值。'
        self.assertEqual(metric_evidence_strength('怎样写均方误差的计算方法', mse), 2)
        self.assertEqual(metric_evidence_strength('怎样写峰值信噪比的计算方法', mse), 0)
        for text in ('MSE 用于评估整体拟合效果。', 'MSE 不等于绝对差的平均值。', 'MSE 并不衡量绝对误差的平均值。'):
            self.assertEqual(metric_evidence_strength('均方误差衡量什么', text), 0)

    def test_review_recalls_related_prose_but_keeps_it_out_of_rule_backed_actions(self):
        metric = {'citation_id': 'K' + '7' * 12, 'kind': 'evaluation',
                  'excerpt': 'MSE 可以反映人工读数和设备读数的偏离程度。'}
        payload = outline_model_payload('均方误差衡量什么', 'algorithm', [metric])
        self.assertNotIn('define_metrics', payload['actions'].get('evaluation', {}))
        rule = payload['review']['evaluation']['define_metrics']
        row = {'chapter': 'evaluation', 'action': 'define_metrics', 'evidence_id': rule['evidence_ids'][0]}
        for anchors in (None, ['人工读数', '设备读数的偏离程度'], ['MSE', 'MSE 可以反映'], ['MSE', '虚构的指标含义']):
            with self.subTest(anchors=anchors), self.assertRaises(ValueError):
                validate_refinements({'refinements': [{**row, 'anchors': anchors}] if anchors else [row]}, payload)
        result = validate_refinements({'refinements': [{**row, 'anchors': ['MSE', '人工读数和设备读数的偏离程度']}]}, payload)
        self.assertEqual(result[0]['review_kind'], 'metric_meaning')
        self.assertEqual(result[0]['quote'], metric['excerpt'])
        self.assertIn('不作为计算依据', result[0]['text'])
        self.assertNotIn('review', outline_model_payload('均方误差公式', 'algorithm', [metric]))
        self.assertNotIn('review', outline_model_payload('均方误差衡量什么', 'algorithm', [
            {**metric, 'excerpt': '实验报告均方误差为 0.23，并同时报告准确率和召回率。'},
        ]))
        self.assertNotIn('review', outline_model_payload('均方误差衡量什么', 'algorithm', [
            {**metric, 'excerpt': '图4-2 均方误差衡量人工和设备读数的偏离。'},
        ]))
        vague = {**metric, 'excerpt': 'MSE 用于评估模型整体效果，并选择进入下轮的模型。'}
        pending = outline_model_payload('均方误差衡量什么', 'algorithm', [vague])
        option = pending['review']['evaluation']['define_metrics']['evidence_ids'][0]
        self.assertEqual(validate_refinements({'refinements': [
            {**row, 'evidence_id': option, 'anchors': ['MSE', '用于评估模型整体效果']},
        ]}, pending), [])

    def test_local_review_requires_the_review_wire_format_and_literal_support(self):
        source = {'citation_id': 'K' + '8' * 12, 'kind': 'background',
                  'excerpt': '缓存刷新受固定窗口的制约，延后到达的通知只能留至下一次。'}
        payload = outline_model_payload('缓存刷新为何受固定窗口限制', 'algorithm', [source])
        self.assertIn('identify_gap', payload['review']['background'])
        destination = ('127.0.0.1', 11434, '/v1/chat/completions', 'synthetic')
        with patch('services.local_outline_model.HTTPConnection') as connection:
            response = MagicMock(status=200)
            connection.return_value.getresponse.return_value.__enter__.return_value = response
            def send(value):
                response.read.return_value = json.dumps({'choices': [{'message': {'content': json.dumps(value)}}]}).encode()
                return call_local_outline_model(destination, payload)
            for reply in ({'choices': ['R01']}, {'choices': ['R99:1:2']}, {'choices': ['R01:1:1']}):
                with self.assertRaises(AdviceProblem):
                    send(reply)
            self.assertEqual(send({'choices': []}), {'refinements': []})
            valid = send({'choices': ['R01:1:3']})
            self.assertEqual(validate_refinements(valid, payload)[0]['review_kind'], 'research_gap')

    def test_workflow_keeps_contiguous_cross_sentence_context_but_not_damaged_gaps(self):
        first = ('在本次预约实验中，申请表单按编号顺序排列，复核编号与申请记录的对应关系。'
                 '发送端对这批经人工复核的记录逐条安排顺序，为便于复现还记录了日期和编号，最后把预约数据传送到设备。')
        second = '接收端读取刚到达的预约数据并进行校验，校验结束后写回可供核对的结果清单，申请者据此查看对应记录。'
        source = {'citation_id': 'K' + '7' * 12, 'kind': 'implementation', 'excerpt': first + '\n' + second}
        payload = outline_model_payload('跨设备的预约数据流程', 'application', [source])
        options = payload['actions']['implementation']['follow_workflow']['evidence_ids']
        quotes = [row['excerpt'] for row in payload['sources'] if row['evidence_id'] in options]
        self.assertTrue(any('发送端' in quote and '接收端' in quote and '\n' in quote for quote in quotes))
        self.assertTrue(all(quote in source['excerpt'] and len(quote) <= 280 for quote in quotes))
        for gap in ('图4-2 系统功能示意图', '发送节点 -> \uf0b4 接收节点'):
            blocked = outline_model_payload('跨设备的预约数据流程', 'application', [{**source, 'excerpt': first + '\n' + gap + '\n' + second}])
            self.assertNotIn('follow_workflow', blocked['actions'].get('implementation', {}))

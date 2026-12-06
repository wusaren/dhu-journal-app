from unittest import TestCase
from unittest.mock import patch

from candidate_extractors import adapt_chinese
from numeric_pipeline import compare_texts


class NumericTableTests(TestCase):
    def run_doc(self, grids, *, abstract='轻载响应时延为 120 毫秒。', prose='轻载响应时延为 0.12 秒。',
                out_of_scope=False, tail='3 结论\n完成。'):
        text = f'摘要\n{abstract}\n关键词：负载\n1 研究方法\n采样。\n2 结果与讨论\n{prose}\n{tail}'
        anchor = text.index('1 研究方法' if out_of_scope else '2 结果与讨论')
        entries = [dict(table=i, anchor=anchor, grid=grid) for i, grid in enumerate(grids, 1)]
        with patch('numeric_pipeline.extract_candidates', side_effect=lambda texts, _: [adapt_chinese(s, {}) for s in texts]):
            return compare_texts(dict(language='zh', paperText=text, wordTables=dict(entries=entries, overflow=False)))

    def test_prose_and_table_have_distinct_evidence_and_difference(self):
        result = self.run_doc([[['组别', '响应时延（秒）'], ['轻载', '0.15']]])
        self.assertEqual(result['comparison']['summary']['exact_match'], 1)
        row, = result['table_comparison']['findings']
        self.assertEqual((row['table'], row['row'], row['column'], row['cell'], row['diff'], row['diff_unit']),
                         (1, 2, 2, '0.15', 30, 'ms'))

    def test_explicit_result_heading_with_only_a_table_is_accepted(self):
        result = self.run_doc([[['分组', '响应时延'], ['轻载', '0.12 秒']]], prose='')
        self.assertEqual(result['table_comparison']['summary']['exact_match'], 1)
        self.assertEqual(result['comparison']['summary']['matched'], 0)

    def test_methods_table_excluded(self):
        result = self.run_doc([[['组别', '响应时延（秒）'], ['轻载', '9']]], out_of_scope=True)
        self.assertEqual(result['table_comparison']['summary']['tables'], 0)
        self.assertEqual(result['comparison']['summary']['exact_match'], 1)

    def test_duplicate_rows_claims_or_tables_are_reviewed_not_guessed(self):
        grid = [['组别', '响应时延（秒）'], ['轻载', '0.12']]
        for grids, abstract in [([grid, grid], '轻载响应时延为 120 毫秒。'),
                                ([grid + [grid[1]]], '轻载响应时延为 120 毫秒。'),
                                ([grid], '轻载响应时延为 120 毫秒。轻载响应时延为 130 毫秒。')]:
            report = self.run_doc(grids, abstract=abstract)['table_comparison']
            self.assertFalse(report['findings'])
            self.assertTrue(report['notices'])

    def test_generic_conflicting_complex_or_different_metric_not_numeric_failures(self):
        for header, value in [('记录值', '0.12 秒'), ('响应时延（秒）', '120 ms'), ('响应时延', '0.12'),
                              ('响应时延', '0.12±0.01 秒'), ('响应时延（Hz）', '0.12'), ('吞吐量（QPS）', '120')]:
            with self.subTest(header=header,value=value):
                result = self.run_doc([[['组别', header], ['轻载', value]]])['table_comparison']
                self.assertEqual(result['summary']['matched'], 0)
                self.assertTrue(result['notices'])

    def test_same_unit_metrics_and_models_do_not_cross_even_if_columns_are_reordered(self):
        for headers, rows, col in [
            (['准确率（%）', '召回率（%）'], [['90','90'], ['94','94']], 3),
            (['召回率（%）', '准确率（%）'], [['90','90'], ['94','94']], 2)]:
            grid = [['模型', *headers], ['模型甲', *rows[0]], ['模型乙', *rows[1]]]
            abstract = '模型甲的准确率、召回率分别为 90% 和 90%。模型乙的召回率为 92%。模型乙的准确率为 94%。'
            out = self.run_doc([grid], abstract=abstract)['table_comparison']
            self.assertEqual(out['summary']['matched'], 4)
            self.assertEqual(out['summary']['exact_match'], 3)
            wrong, = [x for x in out['findings'] if x['status'] == 'numeric_mismatch']
            self.assertEqual((wrong['group'],wrong['header'],wrong['row'],wrong['column'],wrong['diff'],wrong['diff_unit']),
                             ('模型乙','召回率（%）',3,col,2,'个百分点'))

    def test_numbers_in_model_name_do_not_become_metric_values(self):
        grid = [['模型','准确率（%）','平均时延（ms）'], ['ResNet-50','95','20']]
        out = self.run_doc([grid], abstract='ResNet-50的准确率为95%。ResNet-50的平均时延为0.02秒。')['table_comparison']
        self.assertEqual((out['summary']['exact_match'],out['summary']['unlinked_cells']), (2,0))

    def test_extra_condition_axis_never_ignored(self):
        grid = [['模型','数据集','准确率（%）'], ['模型甲','测试集乙','99']]
        out = self.run_doc([grid], abstract='模型甲的准确率为98%。')['table_comparison']
        self.assertFalse(out['findings'])
        self.assertIn('数据集', out['notices'][0])

    def test_linked_change_with_reordered_configuration_columns_and_ratio_scale(self):
        grid = [['预处理','损失率','准确率','模型','测试设备'],
                ['去噪','0.7900','0.9000','改进Net','CPU'],['无','0.9000','0.7500','Net','CPU']]
        claim = '实验结果表明，改进后的模型的准确率达到90%，较原始模型提升20个百分点。'
        report = self.run_doc([grid],abstract=claim)['table_comparison']
        row, = report['findings']
        b = row['baseline_comparison']
        self.assertEqual((row['status'],row['row'],row['column'],b['row'],b['column'],b['derived'],row['diff']),
                         ('numeric_mismatch',2,3,3,3,15,-5))
        self.assertEqual((row['abstract_evidence'],b['claim_offset']), (claim,claim.index('20')))
        self.assertIn('乘 100',b['scale_note'])
        self.assertEqual([(v['role'],v['value']) for v in row['configuration']], [('model','去噪'),('experiment','CPU')])
        self.assertEqual(b['configuration'][0]['value'],'无')
        relative = self.run_doc([grid],abstract=claim.replace('提升20个百分点','相对提升20%'))['table_comparison']
        self.assertEqual(relative['findings'][0]['status'],'exact_match')

    def test_linked_change_abstains_on_ambiguous_axes_scale_scope_or_basis(self):
        grid = [['预处理','模型','准确率','批大小'],['无','甲','0.6500','16'],['有','优化甲','0.7800','16']]
        text = '最终模型的准确率达到78%，较基线模型提高20个百分点。'
        for grids, claim in [
            ([grid+[grid[-1]]], text), ([grid,grid],text),
            ([grid, [r+[v] for r,v in zip(grid,['工况','甲','乙'])]],text),
            ([[grid[0],grid[1],['有','乙','0.7800','16']]],text),
            ([[grid[0],grid[1],['有','优化甲','0.7800','32']]],text),
            ([[grid[0],grid[1],['有','优化甲','0.7800','']]],text),
            ([[grid[0],grid[1],['有','优化甲','0.7800%','16']]],text),
            ([[r+[v] for r,v in zip(grid,['数据集','验证集','验证集'])]],text),
            ([grid],text.replace('78%','72%')), ([grid],text.replace('20个百分点','20%')),
            ([grid],text.replace('准确率','召回率')), ([grid],'在弱光下测试，'+text),
            ([[grid[0],grid[1],['有','优化甲','0.7800±0.01','16']]],text),
            ([[grid[0],grid[1],['有','优化甲','0','16']]],text.replace('78%','0%')),
            ([[grid[0],['无','甲','0.6','16'],['有','优化甲','0.8','16']]],text.replace('78%','80%').replace('20个','22个'))
        ]:
            with self.subTest(grids=grids,claim=claim):
                report = self.run_doc(grids,abstract=claim)['table_comparison']
                self.assertFalse(report['findings'])
                self.assertTrue(report['notices'])

    def test_configured_named_models_keep_units_and_conclusion_offsets(self):
        h = ['预处理','模型','召回率（%）']
        grid = [h,['无','原始模型','70.0'],['有','最终模型','84.0']]
        text = '最终模型的召回率达到84%，相较于原始模型相对提高了20%。'
        # Explicit percent units need no inferred scale; do not re-score the level used as anchor.
        out = self.run_doc([grid],abstract='原始模型的召回率为70%。',tail='3 结论\n'+text)['table_comparison']
        level, gain = out['findings']
        self.assertEqual((level['status'],gain['status']),('exact_match','exact_match'))
        self.assertEqual(gain['claim_source']['evidence'],text)
        self.assertNotIn('scale_note',gain['baseline_comparison'])

    def test_dataset_selects_row_even_if_other_cell_has_exact_abstract_value(self):
        grid = [['召回率（%）','数据集','模型'], ['90','A','模型甲'], ['85','B','模型甲']]
        for claim in ('在数据集B上，模型甲的召回率为90%。', '模型甲在B数据集上的召回率为90%。'):
            out = self.run_doc([grid], abstract=claim)['table_comparison']
            row, = out['findings']
            self.assertEqual((row['dataset'],row['dataset_column'],row['row'],row['column'],row['diff']),
                             ('B',2,3,1,-5))
            self.assertFalse(out['notices'])

    def test_unspecified_scope_lists_both_rows_and_does_not_block_an_explicit_claim(self):
        grid = [['方法','准确率（%）','测试集'], ['方法甲','91','A'], ['方法甲','95','B']]
        out = self.run_doc([grid], abstract='方法甲的准确率为95%。在A上，方法甲的准确率为91%。')['table_comparison']
        self.assertEqual([(r['row'],r['status']) for r in out['findings']], [(2,'exact_match')])
        msg, = out['notices']
        for text in ('未说明数据集','A（第1个表第2行第2列）','B（第1个表第3行第2列）'):
            self.assertIn(text, msg)

    def test_unlisted_split_duplicate_dataset_rows_and_additional_axes_are_not_guessed(self):
        grid = [['数据集','模型','准确率（%）'],['A训练集','甲','90'],['A测试集','甲','92']]
        out = self.run_doc([grid], abstract='在A验证集上，甲的准确率为92%。')['table_comparison']
        self.assertFalse(out['findings'])
        self.assertTrue(any('不使用其他数据集' in n for n in out['notices']))
        grids = [grid + [grid[-1]], [r + [s] for r,s in zip(grid, ['工况','一','二'])]]
        for g in grids:
            out = self.run_doc([g], abstract='在A测试集上，甲的准确率为92%。')['table_comparison']
            self.assertFalse(out['findings'])
            self.assertTrue(out['notices'])

    def test_dataset_for_parallel_metrics_and_legacy_unqualified_table(self):
        grid = [['准确率（%）','模型','召回率（%）','数据集'],['94','甲','92','A'],['96','甲','93','B']]
        out = self.run_doc([grid], abstract='在A上，甲的准确率、召回率分别为94%和90%。')['table_comparison']
        self.assertEqual([(r['dataset'],r['column'],r['diff']) for r in out['findings']], [('A',1,0),('A',3,2)])
        old = [['模型','召回率（%）'], ['甲','92']]
        out = self.run_doc([old,grid], abstract='甲的召回率为92%。')['table_comparison']
        self.assertFalse(out['findings'])

    def test_relative_and_points_do_not_match_by_number_or_level(self):
        grid = [['数据集','模型','准确率（%）','准确率相对提升率（%）','准确率提升（百分点）'],
                ['A','模型甲','84','5','4']]
        text = ('在A上，模型甲的准确率为84%。在A上，模型甲的准确率相对提升了5%。'
                '在A上，模型甲的准确率提高了5个百分点。')
        out = self.run_doc([grid], abstract=text)['table_comparison']
        self.assertFalse(out['notices'])
        self.assertEqual([(r['column'],r.get('change_basis'),r['diff']) for r in out['findings']],
                         [(3,None,0),(4,'relative',0),(5,'points',-1)])
        for h, claim in [('准确率相对提升（%）','准确率提升了5个百分点'), ('准确率提升（百分点）','准确率相对提升了5%'),
                         ('准确率（%）','准确率提升了5%'), ('准确率绝对提升（%）','准确率绝对提升了5%')]:
            out = self.run_doc([[['模型',h],['甲','5']]],abstract=f'甲的{claim}。')['table_comparison']
            self.assertFalse(out['findings'])
            self.assertTrue(out['notices'])

    def test_duplicate_metric_names_and_missing_values_leave_other_metrics_intact(self):
        grid = [['模型','准确率（%）','准确率（%）','召回率（%）','时延（ms）'], ['模型甲','95','95','', '12']]
        text = '模型甲的准确率为95%。模型甲的召回率为95%。模型甲的时延为12毫秒。'
        out = self.run_doc([grid], abstract=text)['table_comparison']
        only, = out['findings']
        self.assertEqual(only['column'], 5)
        for col in [2,3,4]:
            self.assertTrue(any(f'第{col}列' in notice for notice in out['notices']))

    def test_parallel_prose_requires_unique_metrics_complete_units_and_exact_cardinality(self):
        grid = [['模型','准确率（%）','召回率（%）'], ['模型甲','93','94']]
        for clause in ['准确率、召回率分别为93、94%', '准确率、召回率分别为93%',
                       '准确率、召回率分别为93%、94%和95%', '准确率、准确率分别为93%和94%']:
            with self.subTest(clause=clause):
                out = self.run_doc([grid], abstract='模型甲的'+clause+'。')['table_comparison']
                self.assertFalse(out['findings'])
                self.assertTrue(out['notices'])

    def test_worker_rejects_ragged_or_oversized_matrices(self):
        for grid in [[['模型','召回率','准确率'],['甲','90%']], [['名称']*9,['值']*9]]:
            with self.assertRaisesRegex(ValueError,'行列'):
                self.run_doc([grid])

    def test_baseline_two_rows_support_points_and_relative_without_gain_column(self):
        grid = [['准确率（%）','数据集','模型'], ['84','B','甲'], ['60','A','乙'],
                ['80','B','乙'], ['63','A','甲']]
        text = ('在B上，与乙相比，甲的准确率相对提高了5%。在B上，甲的准确率比乙提高了5个百分点。'
                '甲在A上的准确率相比乙的准确率相对提升了5%。在B上，甲的准确率为84%。')
        result = self.run_doc([grid], abstract=text)['table_comparison']
        self.assertEqual(result['notices'], [])
        self.assertEqual((result['summary']['matched'], result['summary']['unlinked_cells']), (4,0))
        rows = [r for r in result['findings'] if 'baseline_comparison' in r]
        self.assertEqual([(r['row'],r['baseline_comparison']['row'],r['column'],r['diff']) for r in rows],
                         [(2,4,1,0),(2,4,1,-1),(5,3,1,0)])
        self.assertEqual(rows[0]['baseline_comparison']['formula'], '(84 − 80) ÷ 80 × 100% = 5%')
        self.assertEqual(rows[1]['baseline_comparison']['derived'],4)

    def test_baseline_decrease_direction_mixed_duration_and_reversed_rows(self):
        grid = [['方法','推理时间'],['乙','0.1 秒'],['甲','80 毫秒']]
        text = '甲相比乙的推理时间相对降低了20%。乙相比甲的推理时间相对降低了20%。'
        result = self.run_doc([grid], abstract=text)['table_comparison']
        a,b = result['findings']
        self.assertEqual((a['status'], a['baseline_comparison']['calculation_unit']), ('exact_match','ms'))
        self.assertEqual((b['status'], b['baseline_comparison']['derived'], b['diff']), ('numeric_mismatch',-25,-45))

    def test_baseline_never_guesses_comparator_scope_or_basis(self):
        h = ['数据集','模型','准确率（%）']
        g = [h,['A','甲','84'],['A','乙','80']]
        good = '在A上，甲的准确率比乙相对提高了5%。'
        for grids, text, why in [
            ([g],good.replace('在A上，',''),'未说明数据集'),
            ([g],good.replace('乙','未具名的基线'),'两行'),
            ([g],good.replace('相对提高','提高'),'口径'),
            ([g],good.replace('乙','甲'),'相同'),
            ([g,g],good,'多个候选'),
            ([g+[g[-1]]],good,'多个候选'),
            ([[h,g[1]],[h,g[2]]],good,'同一结果表'),
            ([[h,g[1],['B','乙','80']]],good,'同一实验条件'),
            ([[h,g[1],['A','乙','0']]],good,'基线为零'),
            ([[h,g[1],['A','乙','80±1']]],good,'单个数值'),
            ([[r+['准确率（%）' if i==0 else r[2]] for i,r in enumerate(g)]],good,'多个候选'),
            ([[r+[x] for r,x in zip(g,['工况','一','二'])]],good,'实验条件'),
            ([[['模型','耗时'],['甲','90ms'],['乙','80s']]],'甲的耗时比乙提高了5个百分点。','要求两个原始指标均为百分比'),
            ([[['模型','准确率相对提升（%）'],['甲','5'],['乙','5']]],good,'两行')]:
            with self.subTest(text=text, why=why):
                out = self.run_doc(grids, abstract=text)['table_comparison']
                self.assertFalse(out['findings'])
                self.assertTrue(any(why in n for n in out['notices']), out['notices'])

    def test_zero_baseline_valid_for_points_and_rounded_relative_gain(self):
        h = ['模型','准确率（%）']
        for rows, claim, status in [
            ([['甲','4.1'],['乙','0']], '甲的准确率比乙提高了4.1个百分点。', 'exact_match'),
            ([['甲','81'],['乙','77']], '甲的准确率比乙相对提高了5.19%。', 'rounded_match')]:
            out = self.run_doc([[h,*rows]], abstract=claim)['table_comparison']
            self.assertEqual([r['status'] for r in out['findings']], [status])

    def test_reporting_precision_preserves_trailing_zeroes_and_keeps_raw_difference(self):
        grid = [['模型','准确率（%）'], ['乙','77'], ['甲','81']]
        for literal, places, rounded, status in [
            ('5',0,'5','rounded_match'), ('5.2',1,'5.2','rounded_match'),
            ('５．１９',2,'5.19','rounded_match'), ('5.190',3,'5.195','near_mismatch'),
            ('5.20',2,'5.19','near_mismatch'), ('5.25',2,'5.19','numeric_mismatch')]:
            with self.subTest(literal=literal):
                text = f'甲的准确率比乙相对提高了{literal}%。'
                out = self.run_doc([grid], abstract=text)['table_comparison']
                row, = out['findings']
                self.assertEqual(out['summary'][status], 1)
                self.assertEqual(out['summary']['exact_match'], 0)
                self.assertEqual(row['baseline_comparison']['reporting_precision'],
                                 dict(places=places,mode='half_up',rounded_value=rounded))
                self.assertNotEqual(row['diff'], 0)

    def test_tie_policy_and_digits_beyond_float_precision(self):
        for target, claim, expected in [
            ('85.125', '5.13', 'rounded_match'), ('85.125', '5.12', 'review'),
            ('85.12499999999999999999','5.12','rounded_match'),
            ('85.12500000000000000001','5.12','near_mismatch'),
            ('80.10000000000000000001','0.1','rounded_match')]:
            with self.subTest(target=target,claim=claim):
                grid = [['模型','准确率（%）'], ['乙','80'], ['甲',target]]
                out = self.run_doc([grid], abstract=f'甲的准确率比乙提高了{claim}个百分点。')['table_comparison']
                if expected == 'review':
                    self.assertFalse(out['findings'])
                    self.assertIn('舍入中点',out['notices'][0])
                else:
                    self.assertEqual(out['findings'][0]['status'], expected)

    def test_rounding_does_not_validate_reversed_direction_zero_or_scientific_precision(self):
        for target, literal, status in [('80.001','0','numeric_mismatch'), ('79.999','0','near_mismatch'),
                                        ('76','5e0','exact_match')]:
            grid = [['模型','准确率（%）'], ['乙','80'], ['甲',target]]
            out = self.run_doc([grid], abstract=f'甲的准确率比乙相对降低了{literal}%。')['table_comparison']
            row, = out['findings']
            self.assertEqual(row['status'], status)
            if target == '76':
                self.assertNotIn('reporting_precision',row['baseline_comparison'])
        out = self.run_doc([[['模型','准确率（%）'], ['乙','77'], ['甲','81']]],
                           abstract='甲的准确率比乙相对提高了5e0%。')['table_comparison']
        self.assertEqual(out['findings'][0]['status'],'numeric_mismatch')
        self.assertNotIn('reporting_precision',out['findings'][0]['baseline_comparison'])

    def test_conclusion_and_abstract_are_independent_claims_against_one_table(self):
        abstract = '甲的准确率比乙提高了4个百分点。'
        conclusion = abstract.replace('4','5')
        grid = [['模型','准确率（%）'],['甲','84'],['乙','80']]
        tail = '3 总结与展望\n3.1 主要结论\n' + conclusion + '\n3.2 未来工作\n' + conclusion.replace('5','8')
        result = self.run_doc([grid], abstract=abstract, prose='', tail=tail)
        table = result['table_comparison']
        self.assertEqual(table['summary']['tables'], 1)
        self.assertEqual(table['summary']['unlinked_cells'], 0)
        self.assertEqual(table['notices'], [])
        self.assertEqual(table['conclusion_scope'], dict(headings=['主要结论'], status='checked', recognized=1, matched=1))
        a,b = table['findings']
        self.assertEqual((a['status'], a['abstract_value'], b['status'], b['diff']), ('exact_match','4个百分点','numeric_mismatch',-1))
        source = b['claim_source']
        self.assertEqual((source['heading'],source['evidence'],source['value']), ('主要结论',conclusion,'5个百分点'))
        self.assertNotIn('abstract_value', b)
        text = f'摘要\n{abstract}\n关键词：负载\n1 研究方法\n采样。\n2 结果与讨论\n\n{tail}'
        self.assertEqual(text[source['start']:source['end']], source['value'])
        self.assertNotIn('conclusion_passages', result['sections'])

    def test_conclusion_does_not_absorb_appendix_or_future_chapter(self):
        claim = '甲的准确率比乙提高了4个百分点。'
        grid = [['模型','准确率（%）'],['甲','84'],['乙','80']]
        for boundary in ('参考文献','附录 A 实验补充','致谢','未来展望','4 推广路线'):
            with self.subTest(boundary=boundary):
                table = self.run_doc([grid], abstract=claim, tail='结论\n方法有效。\n'+boundary+'\n'+claim)['table_comparison']
                self.assertEqual(table['summary']['matched'], 1)
                self.assertEqual(table['conclusion_scope']['recognized'], 0)
        for tail in ('参考文献\n附录 A\n结论\n'+claim, '2.1 结论\n'+claim, '3 本章小结\n'+claim):
            table = self.run_doc([grid], abstract=claim, tail=tail)['table_comparison']
            self.assertEqual(table['conclusion_scope']['status'],'not_found')
            self.assertEqual(table['summary']['matched'], 1)

    def test_optional_conclusion_does_not_invalidate_abstract_on_ambiguity_or_limits(self):
        grid = [['模型','准确率（%）'],['甲','84'],['乙','80']]
        claim = '甲的准确率比乙提高了4个百分点。'
        for tail in ('3 结论\n'+claim+'\n4 总结\n'+claim, '结论\n'+'长'*6001, '结论\n'+'值为5%。'*101):
            out = self.run_doc([grid], abstract=claim, tail=tail)['table_comparison']
            self.assertEqual(out['summary']['exact_match'], 1)
            self.assertEqual(out['conclusion_scope']['status'],'partial')
            self.assertTrue(out['notices'])

    def test_ambiguous_conclusion_names_its_source_not_the_abstract(self):
        grid = [['数据集','模型','准确率（%）'],['A','甲','84'],['A','乙','80']]
        claim = '甲的准确率比乙相对提高了5%。'
        table = self.run_doc([grid], abstract='在A上，'+claim, tail='3 总结\n'+claim)['table_comparison']
        self.assertEqual(table['summary']['matched'],1)
        self.assertEqual(table['conclusion_scope']['matched'],0)
        self.assertTrue(any(n.startswith('总结') and '未说明数据集' in n for n in table['notices']))

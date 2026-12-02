"""Word field and saved-directory fixtures; no business documents or model calls."""

import unittest

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from services.paper_structure_check import inspect_structure


def add_toc(document, rows, code=r'TOC \o "1-2" \h \z'):
    field = document.add_paragraph()
    for field_type, instruction in (('begin', code), ('separate', None)):
        run = field.add_run()
        marker = OxmlElement('w:fldChar')
        marker.set(qn('w:fldCharType'), field_type)
        run._r.append(marker)
        if instruction is not None:
            # Split the instruction the way Word can split field codes across runs.
            for text in (instruction[:2], instruction[2:]):
                part = OxmlElement('w:instrText')
                part.text = text
                field.add_run()._r.append(part)
    for level, title in rows:
        name = f'TOC{level}'
        if name not in document.styles:
            document.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
        document.add_paragraph(title + '\t9', style=name)
    marker = OxmlElement('w:fldChar')
    marker.set(qn('w:fldCharType'), 'end')
    document.add_paragraph().add_run()._r.append(marker)


def word_element(parent, key, value=None, **attrs):
    node = OxmlElement('w:' + key)
    if value is not None:
        attrs['val'] = value
    for name, item in attrs.items():
        node.set(qn('w:' + name), str(item))
    parent.append(node)
    return node


def chapter_numbering(doc, formats):
    root = doc.part.numbering_part.element
    abstract = word_element(root, 'abstractNum', abstractNumId=90)
    for index, (fmt, template, style) in enumerate(formats):
        level = word_element(abstract, 'lvl', ilvl=index)
        word_element(level, 'start', 1)
        word_element(level, 'numFmt', fmt)
        if style:
            word_element(level, 'pStyle', style)
        word_element(level, 'lvlText', template)
    instance = word_element(root, 'num', numId=90)
    word_element(instance, 'abstractNumId', 90)
    return abstract


def number_paragraph(element, list_id, level=0):
    props = element.get_or_add_pPr()
    numbering = word_element(props, 'numPr')
    word_element(numbering, 'ilvl', level)
    word_element(numbering, 'numId', list_id)


class StructureTests(unittest.TestCase):
    def test_matching_directory_can_have_a_likely_heading_body_mismatch(self):
        doc = Document()
        titles = ('绪论', '系统设计与实现', '实验与评价', '总结与展望')
        add_toc(doc, [(1, title) for title in titles], r'TOC \o "1-1"')
        doc.add_heading(titles[0], 1)
        doc.add_paragraph('本研究梳理图书预约流程，分析预约申请和当班审核之间的衔接。')
        doc.add_heading(titles[1], 1)
        doc.add_heading('架构与存储', 2)
        doc.add_paragraph('系统架构将预约查询与审核业务分开，前端页面展示预约状态，后端服务负责处理并记录预约请求，供值班人员复核。')
        doc.add_paragraph('接口调用后会返回审核结果，数据库表保存状态变更；部署环境与日志管理独立配置，便于核对完整数据流。')
        doc.add_heading(titles[2], 1)
        doc.add_paragraph('系统架构定义审批侧与提交侧，后端服务先把任务写入数据库表，然后把处理状态发送给前端页面供工作人员查看。')
        doc.add_paragraph('接口调用和数据流在界面中分别管理，部署环境单独配置文件存储与任务队列，以便独立替换实现模块和存储组件。')
        doc.add_heading(titles[3], 1)
        doc.add_paragraph('本章待补充。')
        result = inspect_structure(doc)
        self.assertEqual(result['state'], 'consistent')
        self.assertEqual(result['reasonableness']['state'], 'no_obvious_issue')
        alignment = result['content_alignment']
        self.assertEqual(alignment['state'], 'review')
        by_title = {row['title']: row for row in alignment['chapters']}
        self.assertEqual(by_title['系统设计与实现']['state'], 'supported')
        flagged = by_title['实验与评价']
        self.assertEqual(flagged['state'], 'review')
        self.assertEqual(flagged['expected_roles'], ['实验与评价'])
        self.assertEqual(by_title['总结与展望']['state'], 'insufficient')
        self.assertEqual({row['role'] for row in flagged['evidence']}, {'系统实现'})
        for row in flagged['evidence']:
            self.assertGreater(row['paragraph'], flagged['paragraph'])
            self.assertLess(row['paragraph'], by_title['总结与展望']['paragraph'])
            self.assertIn(row['excerpt'], doc.paragraphs[row['paragraph'] - 1].text)

    def test_manual_boundary_and_captions_do_not_supply_chapter_evidence(self):
        doc = Document()
        doc.add_heading('第一章 实验与评价', 1)
        doc.add_heading('评价指标与实验设置', 2)
        doc.add_paragraph('实验环境记录运行日期，测试场景说明设备配置，评价指标作为对照项，用于展示与预期的差异。', style='Caption')
        doc.add_table(rows=1, cols=1).cell(0, 0).text = '实测结果对照记录，较基线降低后列出实验环境和评价指标与对比条件。'
        doc.add_paragraph('第二章 系统实现')
        doc.add_paragraph('系统架构设置审批与提交工作，数据库表用于保存数据，前端页面也显示实时任务状态。')
        doc.add_paragraph('接口调用和数据流在界面中分别管理，部署环境单独配置文件存储与任务队列。')
        row = inspect_structure(doc)['content_alignment']['chapters'][0]
        self.assertEqual(row['state'], 'insufficient')
        self.assertEqual(row['sampled_paragraphs'], 0)
        self.assertTrue(row['sample_limited'])
        self.assertFalse(row['evidence'])

    def test_negated_mentions_are_not_positive_evidence_for_heading(self):
        doc = Document()
        doc.add_heading('实验评估', 1)
        doc.add_paragraph('这份草稿尚未设置实验条件，研究团队将另行讨论细节，所有现有内容用于说明预计进度和待分配的工作。')
        doc.add_paragraph('报告没有给出评价指标。本文只记录草稿撰写进度和尚待确认的合作事项，当前暂不提交对外评阅。')
        row = inspect_structure(doc)['content_alignment']['chapters'][0]
        self.assertEqual(row['state'], 'insufficient')
        self.assertFalse(row['evidence'])

    def test_long_sample_cannot_be_called_mismatched_on_partial_text(self):
        doc = Document()
        doc.add_heading('实验测试', 1)
        for i in range(45):
            doc.add_paragraph(f'第{i}个审批服务在系统架构中使用接口调用；数据库表负责处理请求体并保存当前任务，部署环境单独管理。')
        row = inspect_structure(doc)['content_alignment']['chapters'][0]
        self.assertTrue(row['sample_limited'])
        self.assertEqual((row['eligible_paragraphs'], row['sampled_paragraphs']), (45, 36))
        self.assertEqual(row['state'], 'insufficient')

    def test_third_level_window_checks_middle_prose_in_a_chapter_without_role_in_title(self):
        doc = Document()
        doc.add_heading('第三章 跨域鲁棒文本识别', 1)
        for i in range(30):
            doc.add_paragraph(f'此处是第 {i} 段背景描述，交代本文所讨论的场景与数据来源，并列举实际应用的情况。')
        doc.add_heading('3.1 跨域识别', 2)
        doc.add_heading('3.1.1 模型结构', 3)
        doc.add_paragraph('输入序列经过特征提取后被映射为统一表征，输出类别和不确定性估计，方便后续检查预测结果。'
                          '不同长度的序列按同一规则遮蔽填充值，并在每一批处理结束后保存实际有效样本的顺序。')
        doc.add_paragraph('参数更新以损失函数为基础，优化器使同类样本的特征向量更相似，同时保持类间距离。')
        doc.add_heading('3.2 运用示例', 2)
        for i in range(18):
            doc.add_paragraph(f'这一段讨论第 {i} 个行业的文本特点和使用情境，并对现有部署条件与人员分工进行说明。')
        alignment = inspect_structure(doc)['content_alignment']
        self.assertEqual(alignment['coverage'], {'chapter_title': 0, 'subheadings': 1, 'unclassified': 0})
        [row] = alignment['chapters']
        self.assertEqual(row['state'], 'supported')
        self.assertEqual(row['role_source'], 'subheadings')
        self.assertEqual(row['supported_roles'], ['方法与设计'])
        self.assertEqual(row['sampled_paragraphs'], 38)
        self.assertEqual({hit['section_title'] for hit in row['evidence']}, {'3.1.1 模型结构'})
        self.assertEqual({hit['section_paragraph'] for hit in row['evidence']}, {33})
        [role] = row['role_checks']
        self.assertEqual((role['reason'], role['sampled_paragraphs']), ('supported', 2))
        self.assertEqual(role['evidence'], row['evidence'])
        for hit in row['evidence']:
            self.assertIn(hit['excerpt'], doc.paragraphs[hit['paragraph'] - 1].text)

    def test_role_inferred_from_subheading_needs_prose_inside_its_scope(self):
        doc = Document()
        doc.add_heading('第二章 跨域文本识别', 1)
        doc.add_heading('2.1 实验设置', 2)
        doc.add_paragraph('本节目前只交代研究对象，具体工作内容尚待补充，以下其他段落也不应算作本小节的检测依据。')
        doc.add_heading('2.2 现象说明', 2)
        doc.add_paragraph('实验环境记录公开数据的日期，评价指标和对照组用于比较不同方案在突发情况下的表现。')
        doc.add_paragraph('实验结果表明新方案较基线降低了误差，训练集和测试集按项目划分并行核查。')
        [row] = inspect_structure(doc)['content_alignment']['chapters']
        self.assertEqual(row['expected_roles'], ['实验与评价'])
        self.assertEqual(row['state'], 'insufficient')
        self.assertEqual(row['supported_roles'], [])
        self.assertFalse(row['evidence'])
        [role] = row['role_checks']
        self.assertEqual((role['reason'], role['sampled_paragraphs']), ('limited_sample', 1))
        self.assertEqual(role['sections'], [{'title': '2.1 实验设置', 'paragraph': 2}])
        self.assertFalse(role['evidence'])

    def test_auxiliary_parts_are_excluded_from_alignment_coverage(self):
        doc = Document()
        for title in ('摘 要', '第一章 尚未归类的主体', '参 考 文 献', '附录 A'):
            doc.add_heading(title, 1)
        doc.add_heading('A.1 实验与评价', 2)
        doc.add_paragraph('评价指标和对照组只属于附录。')
        coverage = inspect_structure(doc)['content_alignment']
        self.assertEqual(coverage['state'], 'unavailable')
        self.assertEqual(coverage['coverage'], {'chapter_title': 0, 'subheadings': 0, 'unclassified': 1})
        self.assertEqual(coverage['unclassified_chapters'], [{'title': '第一章 尚未归类的主体', 'paragraph': 2}])

    def test_test_sample_management_maps_to_system_instead_of_experiment(self):
        doc = Document()
        doc.add_heading('第四章 跨域文本识别平台', 1)
        doc.add_heading('4.1 测试样本管理', 2)
        doc.add_paragraph('功能架构把预约规则与测试样本数据管理分开，前端页面负责展示样本的归档状态以及故障恢复提示。')
        doc.add_paragraph('旧记录继续存储到本地数据库，数据可视化页面按业务来源筛查样本，用户可以核对新增条目。')
        doc.add_paragraph('接口调用时会验证样本的来源，再把审核结果返回给值班人员，便于复核数据录入的时间和范围。')
        [row] = inspect_structure(doc)['content_alignment']['chapters']
        self.assertEqual(row['expected_roles'], ['系统实现'])
        self.assertEqual(row['supported_roles'], ['系统实现'])
        self.assertEqual(row['state'], 'supported')

    def test_overlapping_windows_and_repeated_text_do_not_create_two_independent_paragraphs(self):
        doc = Document()
        doc.add_heading('第五章 文本识别方案', 1)
        doc.add_heading('5.1 实验结果', 2)
        doc.add_heading('5.1.1 评估指标', 3)
        main = '评价指标用于核对实际输出，对照组的设置保持一致，实验结果表明不同设置下均能完成任务。'
        doc.add_paragraph(main)
        doc.add_paragraph(main)
        doc.add_paragraph('这里附上其他说明，以便读者在复查记录时了解给定任务编号及其对应的说明。')
        [row] = inspect_structure(doc)['content_alignment']['chapters']
        self.assertEqual(row['section_window_count'], 2)
        self.assertEqual(row['sampled_paragraphs'], 3)
        self.assertEqual(row['state'], 'insufficient')
        self.assertFalse(row['supported_roles'])

    def test_partial_chapter_keeps_supported_and_empty_roles_separate(self):
        doc = Document()
        doc.add_heading('第三章 文本识别研究', 1)
        doc.add_heading('3.1 模型结构', 2)
        doc.add_heading('3.2 实验环境与结果', 2)
        doc.add_paragraph('实验的硬件环境包括本地服务器和存储服务，每轮实验都会保存单独的日志。'
                          '对照组使用相同数据来源，预处理阶段和检测阶段分别记录开始时间。')
        doc.add_paragraph('本研究选取错误率和响应时间作为评价指标，分别汇报不同方法在相同业务场景下的表现，'
                          '测试结果表明各组都完成了相同的请求，重复运行后的整体趋势保持一致。')
        alignment = inspect_structure(doc)['content_alignment']
        self.assertEqual(alignment['partial_count'], 1)
        [row] = alignment['chapters']
        self.assertEqual(row['state'], 'insufficient')
        checks = {item['role']: item for item in row['role_checks']}
        self.assertEqual(checks['方法与设计']['reason'], 'no_sample')
        self.assertFalse(checks['方法与设计']['evidence'])
        self.assertEqual(checks['实验与评价']['reason'], 'supported')
        self.assertEqual([item['paragraph'] for item in checks['实验与评价']['evidence']], [4, 5])

    def test_role_check_distinguishes_no_cues_from_one_type_of_cue(self):
        for lead, expected in (('记录信息', 'no_cues'), ('实验环境', 'weak_cues')):
            with self.subTest(lead=lead):
                doc = Document()
                doc.add_heading('第二章 项目记录', 1)
                doc.add_heading('2.1 实验设置', 2)
                for name in ('上午班组', '下午班组'):
                    doc.add_paragraph(f'{name}的{lead}由当班人员签字保存，随后向项目负责人提交记录。'
                                      '这一段还介绍了资料登记时间、归档次序、设备登记表的具体位置以及交接清单如何签收。')
                [chapter] = inspect_structure(doc)['content_alignment']['chapters']
                [role] = chapter['role_checks']
                self.assertEqual((role['reason'], role['sampled_paragraphs']), (expected, 2))
                self.assertEqual(len(role['evidence']), 2 if expected == 'weak_cues' else 0)

    def test_reasonable_outline_does_not_require_a_toc_or_separate_method_and_evaluation_chapters(self):
        document = Document()
        for chapter in ('绪论', '图书管理系统设计与实现', '系统测试与性能评估', '总结与展望'):
            document.add_heading(chapter, 1)
        result = inspect_structure(document)
        self.assertEqual(result['state'], 'needs_review')
        self.assertEqual(result['reasonableness']['state'], 'no_obvious_issue')

    def test_structure_findings_locate_the_title_even_if_toc_matches(self):
        document = Document()
        titles = ('绪论', '总结与展望', '系统实现与测试')
        add_toc(document, [(1, title) for title in titles], r'TOC \o "1-1"')
        for title in titles:
            document.add_heading(title, 1)
        document.add_heading('接口数据流', 3)
        result = inspect_structure(document)
        self.assertEqual(result['state'], 'consistent')
        structure = result['reasonableness']
        self.assertEqual(structure['state'], 'review')
        findings = {row['code']: row for row in structure['findings']}
        self.assertEqual(findings['conclusion_order']['title'], '总结与展望')
        self.assertEqual(findings['level_jump']['title'], '接口数据流')

    def test_body_numbering_checks_parent_and_duplicates_independent_of_toc(self):
        doc = Document()
        rows = [(1, '第一章 绪论'), (2, '1.1 研究背景'), (2, '1.1 论文组织'),
                (1, '第二章 方法'), (2, '1.2 方法流程'), (2, '2.1 模型构建'),
                (3, '2.1.1 模型输入'), (1, '第三章 结论')]
        add_toc(doc, rows)
        for level, title in rows:
            doc.add_heading(title, level)
        result = inspect_structure(doc)
        self.assertEqual(result['state'], 'consistent')
        findings = {item['code']: item for item in result['reasonableness']['findings']}
        self.assertEqual(set(findings), {'duplicate_heading_number', 'number_parent_mismatch'})
        self.assertEqual(findings['duplicate_heading_number']['related_title'], '1.1 研究背景')
        self.assertEqual(findings['number_parent_mismatch']['related_title'], '第二章 方法')
        self.assertEqual(findings['number_parent_mismatch']['title'], '1.2 方法流程')

    def test_chapter_coverage_counts_subsection_text_tables_and_formula_but_not_caption(self):
        doc = Document()
        doc.add_heading('第一章 绪论', 1)
        doc.add_heading('1.1 研究背景', 2)
        doc.add_paragraph('这是小节中的研究背景，也算入所属章节。')
        doc.add_heading('第二章 方法', 1)
        doc.add_table(rows=1, cols=1).cell(0, 0).text = '方法流程'
        doc.add_heading('第三章 系统实现', 1)
        doc.add_paragraph()._p.append(OxmlElement('m:oMath'))
        doc.add_heading('第四章 实验', 1)
        doc.add_heading('4.1 实验环境', 2)
        doc.add_paragraph('表 4-1 实验环境', style='Caption')
        doc.add_heading('第五章 总结', 1)
        doc.add_paragraph('总结研究工作并指出局限。')
        doc.add_heading('附录 A', 1)
        result = inspect_structure(doc)['reasonableness']
        empty = [row for row in result['findings'] if row['code'] == 'empty_chapter']
        self.assertEqual([row['title'] for row in empty], ['第四章 实验'])
        node = list(doc.element.body.iter(qn('w:p')))[empty[0]['paragraph'] - 1]
        self.assertEqual(''.join(t.text for t in node.iter(qn('w:t'))), empty[0]['title'])

    def test_unstyled_chapter_boundary_does_not_make_an_empty_chapter_assertion(self):
        doc = Document()
        doc.add_heading('第一章 绪论', 1)
        doc.add_paragraph('第二章 原本的手工标题')
        doc.add_paragraph('手工标题后的段落不应算入第一章。')
        doc.add_heading('第三章 方法', 1)
        doc.add_paragraph('这是标有大纲级别的章节下的正文。')
        self.assertFalse(any(row['code'] == 'empty_chapter' for row in inspect_structure(doc)['reasonableness']['findings']))

    def test_toc_match_to_unstyled_chapter_is_review_and_its_children_are_not_assigned_to_previous_chapter(self):
        doc = Document()
        titles = [(1, '第一章 绪论'), (1, '第二章 模型设计'), (2, '2.1 模型输入'), (1, '第三章 总结')]
        add_toc(doc, titles)
        doc.add_heading(titles[0][1], 1)
        doc.add_paragraph('本研究分析预约与审核之间的数据交互。')
        doc.add_paragraph(titles[1][1])
        doc.add_heading(titles[2][1], 2)
        doc.add_paragraph('模型将预约记录组织成统一的输入。')
        doc.add_heading(titles[3][1], 1)
        doc.add_paragraph('总结本文主要工作。')
        result = inspect_structure(doc)
        self.assertEqual(result['state'], 'needs_review')
        self.assertEqual(result['summary']['matched_count'], 3)
        self.assertEqual(result['summary']['mismatch_count'], 0)
        [issue] = result['issues']
        self.assertEqual((issue['code'], issue['body']), ('body_heading_unstyled', titles[1][1]))
        reason = result['reasonableness']
        self.assertEqual(reason['state'], 'review')
        self.assertEqual(reason['manual_headings'], [{'title': titles[1][1], 'paragraph': issue['paragraph']}])
        self.assertEqual([row['code'] for row in reason['findings']], ['manual_chapter_headings'])

    def test_plain_directory_and_prose_mentions_are_not_body_headings(self):
        doc = Document()
        doc.add_paragraph('目 录')
        doc.add_paragraph('第一章 绪论........1')
        doc.add_paragraph('第二章 系统实现\t15')
        doc.add_paragraph('第三章 总结')
        p = doc.add_paragraph('第一章 绪论')
        p.paragraph_format.page_break_before = True
        doc.add_paragraph('第二章主要介绍模型设计与模块划分')
        doc.add_paragraph('第三章 展示了模型的输出以及实验对照结果。')
        doc.add_paragraph('第二章的目标是说明研究方法')
        doc.add_paragraph('第二章 系统实现')
        reason = inspect_structure(doc)['reasonableness']
        self.assertEqual(reason['state'], 'unreadable')
        self.assertEqual(reason['manual_headings'], [{'title': '第一章 绪论', 'paragraph': 5},
                                                     {'title': '第二章 系统实现', 'paragraph': 9}])

    def test_styleless_english_chapter_is_review_but_sentence_like_reference_is_not(self):
        doc = Document()
        doc.add_paragraph('Chapter 1 Introduction')
        doc.add_paragraph('Chapter 2 describes the experiments')
        doc.add_paragraph('Chapter 2 System Implementation')
        result = inspect_structure(doc)['reasonableness']
        self.assertEqual([row['title'] for row in result['manual_headings']],
                         ['Chapter 1 Introduction', 'Chapter 2 System Implementation'])

    def test_automatic_toc_with_only_unstyled_body_reserves_unknown_titles_for_review(self):
        doc = Document()
        add_toc(doc, [(1, '第一章 绪论'), (2, '1.1 背景'), (1, '第二章 总结')])
        doc.add_paragraph('第一章 绪论')
        doc.add_paragraph('第二章 总结')
        result = inspect_structure(doc)
        self.assertEqual(result['state'], 'needs_review')
        self.assertEqual(result['summary']['review_count'], 3)
        self.assertFalse(result['summary']['matched_count'])
        self.assertEqual([item['code'] for item in result['issues']],
                         ['body_heading_unstyled', 'unconfirmed_body_heading', 'body_heading_unstyled'])

    def test_unstyled_row_inside_automatic_toc_is_not_a_body_heading(self):
        doc = Document()
        add_toc(doc, [(1, '第一章 绪论')])
        saved_row = doc.paragraphs[1]
        saved_row.style = 'Normal'
        saved_row.text = '第一章 绪论'
        doc.add_paragraph('第二章 系统实现')
        result = inspect_structure(doc)
        self.assertEqual([row['title'] for row in result['reasonableness']['manual_headings']], ['第二章 系统实现'])
        self.assertEqual(result['summary']['toc_count'], 0)

    def test_depth_and_numbered_chapter_parsing(self):
        document = Document()
        add_toc(document, [(1, '第一章 绪论'), (2, '1.1 论文背景')])
        document.add_heading('第1章 绪论', 1)
        document.add_heading('1.1 论文背景', 2)
        document.add_heading('1.1.1 不要求进入目录', 3)
        result = inspect_structure(document)
        self.assertEqual(result['state'], 'consistent')
        self.assertEqual(result['summary']['matched_count'], 2)

    def test_title_order_level_and_missing_entries_are_located(self):
        document = Document()
        add_toc(document, [(1, '第二章 方法'), (1, '第一章 旧题目'), (1, '第三章 已删除')])
        document.add_heading('第一章 新题目', 1)
        document.add_heading('第二章 方法', 2)
        document.add_heading('第四章 目录漏掉', 1)
        result = inspect_structure(document)
        self.assertEqual(result['state'], 'mismatch')
        by_code = {issue['code']: issue for issue in result['issues']}
        self.assertEqual(set(by_code), {'title_mismatch', 'level_mismatch', 'order_mismatch', 'not_in_body', 'not_in_toc'})
        mismatch = by_code['title_mismatch']
        self.assertEqual((mismatch['toc'], mismatch['body']), ('第一章 旧题目', '第一章 新题目'))
        self.assertIsInstance(mismatch['paragraph'], int)

    def test_handwritten_or_empty_toc_is_not_a_pass(self):
        document = Document()
        document.add_paragraph('目录')
        document.add_paragraph('第一章 绪论........1')
        document.add_heading('第一章 绪论', 1)
        self.assertEqual(inspect_structure(document)['state'], 'needs_review')
        other = Document()
        add_toc(other, [])
        other.add_heading('第一章 绪论', 1)
        self.assertIn('更新整个目录', inspect_structure(other)['warnings'][0])

    def test_custom_toc_range_is_not_guessed(self):
        document = Document()
        add_toc(document, [(1, '第一章 绪论')], r'TOC \o "1-2" \b part')
        document.add_heading('第一章 绪论', 1)
        document.add_heading('第二章 不一定在目录范围', 1)
        result = inspect_structure(document)
        self.assertEqual(result['state'], 'needs_review')
        self.assertEqual(result['issues'], [])

    def test_numbering_without_explicit_body_number_is_not_confirmed(self):
        document = Document()
        add_toc(document, [(1, '1 绪论')])
        document.add_heading('绪论', 1)
        result = inspect_structure(document)
        self.assertEqual(result['state'], 'needs_review')
        self.assertIn('自动生成', result['warnings'][0])

    def test_chinese_auto_numbering_counts_blank_list_paragraphs_and_distinguishes_instances(self):
        doc = Document()
        chapter_numbering(doc, [('ideographDigital', '第%1章', 'Heading1')])
        root = doc.part.numbering_part.element
        override_list = word_element(root, 'num', numId=91)
        word_element(override_list, 'abstractNumId', 90)
        override = word_element(override_list, 'lvlOverride', ilvl=0)
        word_element(override, 'startOverride', 1)
        number_paragraph(doc.styles['Heading 1'].element, 90, level=7)
        titles = ('第一章 绪论', '第二章 方法', '总结')
        add_toc(doc, [(1, title) for title in titles])
        doc.add_heading('', 1)
        intro = doc.add_heading('绪论', 1)
        number_paragraph(intro._p, 91)
        doc.add_heading('方法', 1)
        outro = doc.add_heading('总结', 1)
        number_paragraph(outro._p, 0)
        result = inspect_structure(doc)
        self.assertEqual(result['state'], 'consistent')
        self.assertEqual(result['numbering'], {'automatic_checked': 2, 'unverified': 0})
        self.assertEqual([item['title'] for item in result['reasonableness']['chapters']], list(titles))

    def test_multilevel_automatic_numbering_restarts_and_locates_wrong_saved_toc_number(self):
        doc = Document()
        chapter_numbering(doc, [('decimal', '%1.', None), ('decimal', '%1.%2', None)])
        rows = [(1, '1 绪论', '绪论'), (2, '1.1 背景', '背景'), (1, '2 方法', '方法'),
                (2, '2.2 模型输入', '模型输入'), (1, '3 总结', '总结')]
        add_toc(doc, [(level, saved) for level, saved, _ in rows])
        for level, _, title in rows:
            number_paragraph(doc.add_heading(title, level)._p, 90, level - 1)
        result = inspect_structure(doc)
        self.assertEqual(result['state'], 'mismatch')
        self.assertEqual(result['numbering'], {'automatic_checked': 5, 'unverified': 0})
        [issue] = result['issues']
        self.assertEqual((issue['code'], issue['toc'], issue['body']), ('number_mismatch', '2.2 模型输入', '2.1 模型输入'))

    def test_custom_list_format_and_dual_number_are_left_unverified(self):
        for fmt, text in [('upperRoman', '绪论'), ('decimal', '1 绪论')]:
            with self.subTest(fmt=fmt):
                doc = Document()
                chapter_numbering(doc, [(fmt, '%1', None)])
                add_toc(doc, [(1, '1 绪论')])
                number_paragraph(doc.add_heading(text, 1)._p, 90)
                result = inspect_structure(doc)
                self.assertEqual(result['state'], 'needs_review')
                self.assertEqual(result['numbering'], {'automatic_checked': 0, 'unverified': 1})
                self.assertEqual(result['issues'], [])

    def test_inline_listnum_is_not_silently_excluded_from_numbering(self):
        doc = Document()
        chapter_numbering(doc, [('decimal', '%1)', None)])
        add_toc(doc, [(1, '1) 绪论')])
        word_element(doc.add_paragraph()._p, 'fldSimple', instr=' LISTNUM NumberDefault ')
        number_paragraph(doc.add_heading('绪论', 1)._p, 90)
        result = inspect_structure(doc)
        self.assertEqual(result['state'], 'needs_review')
        self.assertEqual(result['numbering'], {'automatic_checked': 0, 'unverified': 1})
        self.assertFalse(result['issues'])

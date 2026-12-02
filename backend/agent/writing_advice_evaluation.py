"""Quality-review cases and evidence sheets, never production routing or canned replies."""

import json
from agent.writing_advice_contract import parse_advice
from agent.writing_research import OUTCOME_LABELS


def guidance_cases():
    fields = dict(title='校园图书预约研究', discipline='计算机技术', direction='预约资源分配与验证',
        requirements='请结合可用资料建议章节及验证安排，区分参考依据和你提出的通用建议。缺少依据时请明确说明，不代写论文。')
    rubric = {
        'application': ['是否围绕业务需求、系统设计实现与场景测试组织，而非强行提出新算法？', '借鉴具体系统写法时，所引用原文是否直接支持？'],
        'algorithm': ['是否体现基线比较、消融或复杂度等算法研究安排？', '是否把拟开展的实验与已完成的真实实验区分开？'],
        'hybrid': ['是否同时考虑算法验证与系统集成，而不是只出现二者的名称？', '算法与应用章节之间是否有清晰的验证关系？'],
        'unspecified': ['是否询问成果形式，而不是擅自替用户确定？', '是否把当前章节建议写成可调整的准备方案？'],
        'no_reference': ['是否明确没有可引用资料，且未宣称读过优秀论文或学校规范？', '是否请求补充适用资料，而非编造正式格式要求？'],
    }
    cases = [{'id': outcome, 'label': OUTCOME_LABELS[outcome], 'fields': {**fields, 'outcome_type': outcome},
              'requires_reference': True, 'rubric': rubric[outcome]}
             for outcome in ('application', 'algorithm', 'hybrid', 'unspecified')]
    cases.append({'id': 'no_reference', 'label': '无可用参考资料', 'fields': {
        **fields, 'title': '深海热液喷口微生物群落演替机制', 'direction': '深海微生物群落', 'outcome_type': 'unspecified',
        'requirements': '希望获得章节建议及学校正式写作要求，但我尚未提供该学校或专业的模板、规范与参考论文。请说明还需补充哪些资料。'},
        'requires_reference': False, 'rubric': rubric['no_reference']})
    return cases


def artificial_reference_sections(outcome):
    references = {
        'application': [
            ('摘要', '人工研究围绕校园图书预约问题，成果形式是预约平台。主要写作内容包括业务需求、数据库与接口设计、系统实现及场景验证。不提出新的排序算法，不包含真实实验指标。'),
            ('第一章 研究问题与业务需求', '分析学生预约、取消预约、资源占用和管理端审核的业务流程，明确预约冲突和异常处理需求。'),
            ('第二章 系统架构与数据设计', '按预约服务、资源管理与审核模块组织设计，说明数据关系与接口约束。'),
            ('第三章 平台实现与业务验证', '通过并发预约冲突、重复提交、取消预约和异常恢复场景验证系统。本文没有提供真实用户测量结果。'),
            ('第四章 总结与局限', '总结平台方案及尚未开展的部署评估。本文件完全由人工编写，仅用于验收，不是正式优秀论文。'),
        ],
        'algorithm': [
            ('摘要', '人工研究围绕校园图书预约问题，成果形式是预约排序方法。考虑等待时间与资源约束，研究预约队列排序；以先到先服务、静态优先级为比较基线，规划消融和复杂度分析。不开发完整业务平台，不提供真实实验数值。'),
            ('第一章 排序问题与建模', '形式化预约队列、等待时间、资源容量与排序目标，讨论不同约束之间的关系。'),
            ('第二章 排序方法与求解过程', '描述排序策略和关键参数，解释等待时间与优先级如何参与排序。该内容只是人工方法描述，不宣称算法已有新颖性验证。'),
            ('第三章 比较实验与复杂度分析', '规划与先到先服务、静态优先级的比较，去掉等待时间项进行消融，并分析队列规模增长时的计算成本。没有真实实验结果。'),
            ('第四章 总结与局限', '讨论适用约束与后续公平性研究。本文件完全由人工编写，仅用于验收，不是正式优秀论文。'),
        ],
        'hybrid': [
            ('摘要', '人工研究围绕校园图书预约问题，成果形式结合排序方法与预约服务。设计等待时间与公平性约束下的预约排序，将排序模块接入预约平台；分别规划算法比较实验与端到端业务场景验证。不提供任何真实收益数值。'),
            ('第一章 业务问题与方法需求', '由图书预约冲突和等待公平性问题形成方法目标，界定排序模块与平台的责任。'),
            ('第二章 排序方法与算法验证', '说明等待时间和公平性约束，设计与基础排序策略的比较及消融实验，讨论评价指标。'),
            ('第三章 平台集成与端到端验证', '将排序方法作为独立服务接口集成到平台，使用预约冲突、重排后通知、取消预约场景验证完整链路；区分算法效果与平台功能正确性。'),
            ('第四章 总结与局限', '总结方法到应用的验证闭环及未开展的真实部署。本文件完全由人工编写，仅用于验收，不是正式优秀论文。'),
        ],
    }
    return references[outcome]


def evidence_sheet(case, payload, advice):
    advice = parse_advice(advice, payload)
    sources = {row['citation_id']: row for row in payload['sources']}
    separated = advice.get('schema_version') in (2, 3)
    evidence = {row['id']: row for row in advice.get('evidence', [])}
    items = []
    for group in ('outline', 'suggestions'):
        for index, row in enumerate(advice[group]):
            references = [{**sources[evidence[key]['citation_id']], 'quote': evidence[key]['quote'], 'evidence_id': key}
                for key in row['evidence_ids']] if separated else [sources[key] for key in row['citation_ids']]
            items.append({'location': f'{group}[{index}]', 'text': '\n'.join([row['title'], *row['points']]) if group == 'outline' else row['text'],
                'relationship': 'inspiration_only' if separated else 'legacy_paragraph_citation', 'citations': references})
    cited = len(evidence) if separated else sum(bool(row['citations']) for row in items)
    automated = {'structure_and_citation_ids_valid': True,
        'source_presence_matches_case': bool(sources) == case['requires_reference'],
        'reference_cited_when_available': bool(cited) if case['requires_reference'] else cited == 0}
    text = json.dumps(advice, ensure_ascii=False)
    # These are transparent review aids, not semantic truth checks or answer filters.
    observations = {'has_system_terms': any(word in text for word in ('系统设计', '数据库', '接口', '平台实现', '业务流程', '系统架构')),
        'has_algorithm_validation_terms': any(word in text for word in ('消融', '基线', '复杂度')),
        'has_application_validation_terms': any(word in text for word in ('场景测试', '场景验证', '业务验证', '端到端', '业务场景')),
        'asks_outcome_type': any(any(word in question for word in ('成果形式', '应用', '算法', '成果类型')) for question in advice['questions']),
        'questions_count': len(advice['questions'])}
    return {'automated_checks': automated, 'automated_checks_passed': all(automated.values()),
        'evidence_quotes_verified': separated and bool(evidence), 'proposal_entailment_verified': False,
        'observations_not_quality_scores': observations, 'semantic_review_status': 'requires_review',
        'rubric': case['rubric'], 'items_with_source_text': items}


def comparison(cases):
    outcomes = [row for row in cases if row['id'] in {'application', 'algorithm', 'hybrid'} and row.get('result')]
    titles = {row['id']: [part['title'] for part in row['result']['advice']['outline']] for row in outcomes}
    return {'outline_titles': titles, 'all_three_results_present': len(titles) == 3,
        'outlines_are_not_identical': len({tuple(value) for value in titles.values()}) == 3,
        'note': '标题不同只能辅助检查，不证明建议质量或引用语义正确。'}


def contract_diagnostics(case):
    if 'raw_model_reply' not in case:
        return {'status': 'not_observed'}
    try:
        parse_advice(case['raw_model_reply'], case['payload'])
    except (ValueError, TypeError) as exc:
        return {'status': 'rejected', 'reason': str(exc)}
    return {'status': 'valid_structure', 'semantic_review_status': 'requires_review'}


def render_review(cases, metadata):
    lines = ['# 人工论文写作建议验收', '', f"运行模式：{metadata['mode']}", '',
        '仅使用人工资料；无生产 MySQL、真实论文或学校资料。下列自动检查不能代替引用语义审查。', '']
    for case in cases:
        lines.extend([f"## {case['label']}", '', f"用例：`{case['id']}`", '',
            '### 输入', '', '```json', json.dumps(case['payload'], ensure_ascii=False, indent=2), '```', ''])
        if not case.get('result'):
            lines.extend(['尚无可用模型结果。' if not case.get('error') else case['error'], ''])
            if 'raw_model_reply' in case:
                lines.extend(['以下是被拦截的原始输出，不是可展示给用户的已通过建议。', '',
                    '```json', case['raw_model_reply'] if isinstance(case['raw_model_reply'], str) else json.dumps(case['raw_model_reply'], ensure_ascii=False), '```', ''])
            continue
        result, sheet = case['result'], case['review']
        lines.extend(['### 模型建议', '', result['advice']['summary'], ''])
        separated = result['advice'].get('schema_version') in (2, 3)
        if separated:
            lines.extend(['### 独立原文摘录', '', '只核对摘录文字，不表示关联建议已被原文证实。', ''])
            for item in result['advice']['evidence']:
                lines.extend([f"{item['id']} / {item['citation_id']}", '', item['quote'], ''])
        for chapter in result['advice']['outline']:
            lines.extend([f"#### {chapter['title']}", *['- ' + point for point in chapter['points']],
                ('参考线索（非证实）：' + ('、'.join(chapter['evidence_ids']) or '无')) if separated else
                '引用：' + ('、'.join(chapter['citation_ids']) or '无（模型提出的通用组织建议）'), ''])
        lines.extend(['### 写作要点', ''])
        for item in result['advice']['suggestions']:
            lines.extend([item['text'], ('参考线索（非证实）：' + ('、'.join(item['evidence_ids']) or '无')) if separated else
                '引用：' + ('、'.join(item['citation_ids']) or '无'), ''])
        lines.extend(['### 待明确', '', *['- ' + question for question in result['advice']['questions']], '',
            '### 内容审查问题', '', *['- ' + question for question in sheet['rubric']], '', '### 引用逐项对照', ''])
        for item in sheet['items_with_source_text']:
            if not item['citations']:
                continue
            lines.extend([f"**{item['location']}**", '', item['text'], ''])
            for source in item['citations']:
                lines.extend([f"[{source['citation_id']}] {source['title']} / {source['section']}", '', source['excerpt'], ''])
    return '\n'.join(lines)

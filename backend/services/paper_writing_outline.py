"""Build a local writing scaffold from explicitly selected chapter markers, not paper prose."""

import re

from services.paper_writing_guide import paper_writing_guide
from services.paper_reference_index import ReferenceConflict


MAX_OUTLINE_SOURCES = 4
CITATION_ID = re.compile(r'K[a-f0-9]{12}')
CHAPTERS = {
    'background': ('研究背景与问题',
                   ['界定研究对象、使用场景和要回答的问题。', '梳理已有工作的不足，说明本论文的研究范围与预期贡献。'],
                   ['与课题直接相关的文献、现实需求及问题定义。']),
    'design': ('研究方案',
               ['说明准备如何回答研究问题；待确定成果形式后再细化方法或系统章节。'],
               ['研究路线、预期成果与可行性依据。']),
    'method': ('研究方法与设计',
               ['说明方法的输入、输出和主要步骤，交代关键设计为什么必要。', '区分沿用的方法和自己的改进，给出复现所需的设置。'],
               ['方法定义、数据来源、实现设置和拟比较的基线。']),
    'implementation': ('系统设计与实现',
                       ['从使用场景和功能需求出发，交代模块、接口与数据流。', '用一条代表性流程说明从输入到结果的实现，区分已完成与待实现。'],
                       ['需求清单、系统架构、实际实现和流程记录。']),
    'evaluation': ('验证方案与结果分析',
                   ['说明验证对象、数据或用例、对照基线以及评价指标。', '按研究问题组织验证结论和局限；结果以本研究的真实记录为准。'],
                   ['实验或测试方案、原始记录、对照结果和失败案例。']),
    'closing': ('总结与展望',
                ['逐项回顾研究问题与能够支持结论的证据。', '说明适用范围、未解决的问题和可继续推进的工作。'],
                ['与实际结果一致的结论、局限与后续设想。']),
}


def writing_outline(owner, resource_id, payload):
    if not isinstance(payload, dict) or set(payload) != {'expected_sha256', 'subject', 'outcome_type', 'citation_ids'}:
        raise ValueError('请提交当前主题、预期成果和所选章节。')
    subject = payload['subject']
    if not isinstance(subject, str) or not 1 <= len(subject.strip()) <= 200 or '\x00' in subject:
        raise ValueError('请填写论文题目或研究方向后再整理提纲。')
    ids = payload['citation_ids']
    if (not isinstance(ids, list) or not 1 <= len(ids) <= MAX_OUTLINE_SOURCES
            or any(not isinstance(key, str) or not CITATION_ID.fullmatch(key) for key in ids) or len(set(ids)) != len(ids)):
        raise ValueError('请选择一至四个不重复的原论文章节。')

    requested = payload['outcome_type']
    guide = paper_writing_guide(owner, resource_id, payload['expected_sha256'], requested)
    if guide['status'] != 'ready':
        raise ValueError('这篇论文尚无可核对的正文，不能据此整理提纲。')
    available = {row['citation_id']: row for row in guide['sections']}
    if not set(ids) <= available.keys():
        raise ReferenceConflict('所选章节与当前论文或版本不一致，请重新打开写法参考。')
    sources = [available[key] for key in ids]
    kinds = {row['kind'] for row in sources}
    core = {'algorithm': ('method',), 'application': ('implementation',), 'hybrid': ('method', 'implementation')}
    selected_core = tuple(kind for kind in ('method', 'implementation') if kind in kinds)
    layout = ('background', *core.get(requested, selected_core or ('design',)), 'evaluation', 'closing')
    chapters = []
    for kind in layout:
        title, points, materials = CHAPTERS[kind]
        points = list(points)
        if kind == 'implementation' and requested == 'hybrid':
            points.append('说明算法接在哪个模块、以什么输入输出服务于应用流程。')
        if kind == 'evaluation' and requested == 'hybrid':
            points.append('区分算法效果验证与整套系统的场景验证，两者不能互相替代。')
        chapters.append({'kind': kind, 'title': title, 'points': points, 'materials': materials,
                         'citation_ids': [row['citation_id'] for row in sources if row['kind'] == kind]})
    return {'subject': subject.strip(), 'outcome_type': requested, 'method': 'local_template',
            'paper': {key: guide[key] for key in ('resource_id', 'sha256', 'title')}, 'sources': sources, 'chapters': chapters,
            'unassigned_ids': [row['citation_id'] for row in sources if row['kind'] not in layout]}

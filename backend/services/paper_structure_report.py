"""Render a plain-text report from the saved structure-check snapshot."""

from datetime import datetime, timedelta, timezone


TOC_STATES = {'consistent': '目录与正文一致', 'mismatch': '发现目录差异', 'needs_review': '目录待核对'}
TOC_ISSUES = {
    'not_in_body': '正文缺少对应标题', 'not_in_toc': '目录缺项', 'ambiguous_match': '标题对应不明确',
    'duplicate_toc': '目录条目重复', 'title_mismatch': '标题不一致', 'number_mismatch': '编号不一致',
    'level_mismatch': '层级不一致', 'order_mismatch': '顺序不一致', 'body_heading_unstyled': '疑似未设标题样式',
    'unconfirmed_body_heading': '正文标题待核对',
}
CHAPTER_STATES = {'no_obvious_issue': '未发现明显章节组织问题', 'review': '建议复核章节组织', 'unreadable': '章节组织未能确认'}
BODY_STATES = {'supported': '有对应线索', 'insufficient': '证据不足', 'review': '建议人工复核'}
ROLE_REASONS = {'supported': '有正文依据', 'no_sample': '未抽到可用正文', 'limited_sample': '正文样本不足',
                'no_cues': '已读到正文，未发现对应线索', 'weak_cues': '找到部分线索，尚不能确认'}


def _one_line(value):
    return ' '.join(''.join(char if char.isprintable() else ' ' for char in str(value or '')).split())[:400]


def _location(item, key='paragraph'):
    position = item.get(key)
    return f'第 {position} 段' if type(position) is int and position > 0 else '未定位正文段落'


def _section_label(title, item, key='paragraph'):
    return ' · '.join(filter(None, (_one_line(title), _location(item, key))))


def _time(value):
    if not value:
        return '未记录'
    local = timezone(timedelta(hours=8))
    return datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone(local).strftime('%Y-%m-%d %H:%M:%S（UTC+8）')


def _excerpts(lines, evidence):
    for item in evidence:
        at = _section_label(item.get('section_title'), item)
        cues = '、'.join(map(_one_line, item.get('cues') or []))
        lines.append(f"    依据：{at} · {_one_line(item.get('role'))} · {cues}")
        lines.append(f"    摘录：{_one_line(item.get('excerpt'))}")


def structure_review_report(record, data):
    summary = data['summary']
    lines = ['论文结构复核报告', '', f"论文：{_one_line(record['title'])}", f"检测轮次：{record['id']}",
             f"检测完成时间：{_time(record['completedAt'])}",
             '报告来自该轮保存的检查结果。段落号为正文定位线索，不是页码。', '',
             f"一、目录与正文对照：{TOC_STATES.get(data['state'], '未确认')}",
             f"目录 {summary.get('toc_count', 0)} 条；正文标题 {summary.get('heading_count', 0)} 条；"
             f"已对应 {summary.get('matched_count', 0)} 条；差异 {summary.get('mismatch_count', 0)} 项；"
             f"待核对 {summary.get('review_count', 0)} 项。"]
    numbering = data.get('numbering')
    overall = data.get('knowledge_structure')
    if overall:
        block = ['整体结构 · 知识库参照', _one_line(overall['message'])]
        block += ['- '+_one_line(item) for item in overall['findings']]
        for ref in overall['references']:
            block.append('参照：'+_one_line(ref['title'])+'（'+_one_line(ref['basis'])+'）')
            block.extend('  第'+str(ch['chapter'])+'章 '+_one_line(ch['title'])+' · '+_one_line(ch['location']) for ch in ref['chapters'])
        lines[6:6] = block + ['']
    if isinstance(numbering, dict):
        lines.append(f"自动编号已核对 {numbering.get('automatic_checked', 0)} 条；编号未核对 {numbering.get('unverified', 0)} 条。")
    for item in data.get('issues') or []:
        lines.append(f"- {TOC_ISSUES.get(item.get('code'), '目录条目待复核')}")
        if item.get('toc'):
            lines.append(f"  目录：{_one_line(item['toc'])}")
        if item.get('body'):
            lines.append(f"  正文：{_section_label(item['body'], item)}")
    if data.get('truncated'):
        lines.append('以上仅列出本轮已保存的差异明细，汇总可能包含其他差异。')
    for warning in data.get('warnings') or []:
        lines.append(f'- 限制：{_one_line(warning)}')

    reason = data.get('reasonableness') or {}
    lines += ['', f"二、章节组织：{CHAPTER_STATES.get(reason.get('state'), '本轮未记录章节组织结论')}"]
    for item in reason.get('findings') or []:
        lines.append(f"- {_one_line(item.get('message'))}")
        if item.get('title'):
            lines.append(f"  位置：{_section_label(item['title'], item)}")
        if item.get('related_title'):
            lines.append(f"  相关标题：{_section_label(item['related_title'], item, 'related_paragraph')}")
    for item in reason.get('manual_headings') or []:
        lines.append(f"- 疑似未设标题样式：{_section_label(item.get('title'), item)}")
    if (reason.get('manual_heading_count') or 0) > len(reason.get('manual_headings') or []):
        lines.append('其余疑似章标题位置未保存在本轮明细中。')

    alignment = data.get('content_alignment') or {}
    coverage = alignment.get('coverage') or {}
    body_summary = alignment.get('summary') or {}
    lines += ['', '三、标题与正文匹配', '正文仅作抽样核对。证据不足或未纳入检查，不等同于结构不合理。']
    if body_summary:
        partial = alignment.get('partial_count') or 0
        lines.append(f"有对应线索 {body_summary.get('supported', 0)} 章；部分有依据 {partial} 章；"
                     f"证据不足 {max(0, body_summary.get('insufficient', 0) - partial)} 章；"
                     f"建议复核 {body_summary.get('review', 0)} 章。")
    if coverage:
        lines.append(f"按章标题 {coverage.get('chapter_title', 0)} 章；按小节补充 {coverage.get('subheadings', 0)} 章；"
                     f"未纳入 {coverage.get('unclassified', 0)} 章。")
    for chapter in alignment.get('chapters') or []:
        state = '部分有依据' if chapter.get('state') == 'insufficient' and chapter.get('supported_roles') else BODY_STATES.get(chapter.get('state'), '未确认')
        lines.append(f"- {_section_label(chapter.get('title'), chapter)}：{state}")
        if chapter.get('message'):
            lines.append(f"  {_one_line(chapter['message'])}")
        if chapter.get('sample_limited'):
            lines.append('  本章仅抽查部分正文。')
        checks = chapter.get('role_checks') or []
        for item in checks:
            lines.append(f"  {_one_line(item.get('role'))}：{ROLE_REASONS.get(item.get('reason'), '未确认')}；"
                         f"抽查 {item.get('sampled_paragraphs', 0)} 个不同正文段落。")
            for section in item.get('sections') or []:
                lines.append(f"    范围：{_section_label(section.get('title'), section)}")
            if (item.get('section_count') or 0) > len(item.get('sections') or []):
                lines.append('    另有相关小节，未列出全部位置。')
            _excerpts(lines, item.get('evidence') or [])
        if not checks or chapter.get('state') == 'review':
            _excerpts(lines, chapter.get('evidence') or [])
    for item in alignment.get('unclassified_chapters') or []:
        lines.append(f"- 未纳入正文匹配：{_section_label(item.get('title'), item)}")
    if not alignment.get('chapters'):
        lines.append('本轮没有可复核的标题与正文匹配结果。')
    if alignment.get('omitted') or alignment.get('document_truncated'):
        lines.append('文档超过本轮处理范围，未覆盖其余章节。')
    return ('\r\n'.join(lines) + '\r\n').encode('utf-8-sig')

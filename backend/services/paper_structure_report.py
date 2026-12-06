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


def structure_review_report(record, data):
    summary = data['summary']
    lines = ['论文结构复核报告', '', f"论文：{_one_line(record['title'])}", f"检测轮次：{record['id']}",
             f"检测完成时间：{_time(record['completedAt'])}",
             '报告来自该轮保存的检查结果。段落号为正文定位线索，不是页码。', '',
             f"二、规则检查结果 · 目录与正文对照：{TOC_STATES.get(data['state'], '未确认')}",
             f"目录 {summary.get('toc_count', 0)} 条；正文标题 {summary.get('heading_count', 0)} 条；"
             f"已对应 {summary.get('matched_count', 0)} 条；差异 {summary.get('mismatch_count', 0)} 项；"
             f"待核对 {summary.get('review_count', 0)} 项。"]
    numbering = data.get('numbering')
    overall = data.get('knowledge_structure')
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
    chapters = [f"- {_one_line(ch['title'])}" for ch in reason.get('chapters') or []]
    if reason.get('chapters_truncated'):
        chapters.append('仅展示前 60 个一级标题。')
    lines[6:6] = ['一、论文结构', *(chapters or ['本轮没有可定位的一级章节。']), '']
    lines += ['', f"章节组织：{CHAPTER_STATES.get(reason.get('state'), '本轮未记录章节组织结论')}"]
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
    for chapter in alignment.get('chapters') or []:
        if chapter.get('state') == 'review':
            lines.append(f"标题与正文待复核：{_section_label(chapter.get('title'), chapter)} · {_one_line(chapter.get('message'))}")
    lines += ['', '三、结构问题与修改建议']
    semantic = data.get('semantic_review') or {}
    findings = semantic.get('findings') or []
    gaps = [row for row in findings if row.get('status') == 'gap']
    if not semantic:
        lines.append('本轮未记录基于正文的结构建议。')
    elif not gaps:
        lines.append('在本轮可核对的内容中，未发现明显结构问题。' if semantic.get('state') == 'reviewed'
                     and any(r.get('status') == 'supported' for r in findings) else '本轮可核对的依据不足，暂不能给出明确的结构建议。')
    for row in gaps:
        lines.append(f"- {_one_line(row['topic'])}：{_one_line(row['reason'])}")
        lines.append('修改建议：补充能直接验证该研究目标的结果，或收窄目标表述。' if row['axis'] == 'validation'
                     else '修改建议：明确工作说明与对应验证所在的章节，必要时补充交叉引用。')
        for p in row['evidence']:
            lines.append(f"  {p['section']} · 第 {p['paragraph']} 段：{_one_line(p['text'])}")
    for row in findings:
        if row.get('status') == 'supported' and '不必为此另设一章' in row.get('reason', ''):
            lines.append(_one_line(row['reason']))
    if overall:
        block = ['四、相关优秀论文', _one_line(overall['message'])]
        block += ['- '+_one_line(item) for item in overall['findings']]
        for ref in overall['references']:
            block.append(_one_line(ref.get('scope_label') or '参照')+'：'+_one_line(ref['title'])+'（'+_one_line(ref['basis'])+'）')
            tip = ref.get('reading_tip')
            if tip:
                block.append(_one_line(f"  本稿「{tip['student_heading']}」可对照第{tip['reference_chapter']}章「{tip['title']}」：{tip['note']}（{tip['location']}）"))
            for ch in ref['chapters']:
                block.append('  第'+str(ch['chapter'])+'章 '+_one_line(ch['title'])+' · '+_one_line(ch['location']))
                block.extend('    '+_one_line(s['title'])+' · '+_one_line(s['location']) for s in ch.get('sections', []))
        lines.extend(['', *block])
    else:
        lines += ['', '四、相关优秀论文', '本轮未记录参照论文。']
    return ('\r\n'.join(lines) + '\r\n').encode('utf-8-sig')

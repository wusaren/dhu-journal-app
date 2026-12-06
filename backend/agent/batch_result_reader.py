"""Explain saved format outcomes; never infer failed rules from the score."""
from collections import Counter
from math import isfinite


MODULES = {'Title': '标题', 'Abstract': '摘要', 'Keywords': '关键词', 'Content': '正文',
           'TOC': '目录', 'Figure': '图片', 'Table': '表格', 'Formula': '公式', 'References': '参考文献'}


def valid(value):
    return type(value) in (int, float) and isfinite(value) and 0 <= value <= 100


def failures(modules):
    lines, incomplete = [], not bool(modules)
    for module, result in (modules or {}).items():
        checks = result.get('checks') if isinstance(result, dict) and not result.get('error') else None
        if not isinstance(checks, dict) or not checks:
            incomplete = True
            continue
        for name, check in checks.items():
            if isinstance(check, dict) and check.get('skipped') is True:
                continue
            if not isinstance(check, dict) or type(check.get('ok')) is not bool:
                incomplete = True
            elif not check['ok']:
                messages = check.get('messages')
                reason = next((s.strip() for s in messages if isinstance(s, str) and s.strip()), '') if isinstance(messages, list) else ''
                lines.append(f"• {MODULES.get(module, module)} › {check.get('label') or name}" + (f"：{reason[:180]}" if reason else ''))
    if incomplete or not lines:
        lines.append('已保存明细不完整，无法据此确认其他未通过项。' if lines else '没有可核对的未通过项明细，不能从分数反推。')
    return lines


def render(batch, papers, question, load_modules):
    threshold = batch.pass_threshold
    if not valid(threshold):
        return f'批次 #{batch.id} 未保存有效的格式阈值，无法判断哪些论文未达标。'
    below, passed, skipped = [], 0, Counter()
    for paper in papers:
        if paper.review_status == 'not_applicable':
            skipped['格式阈值不适用'] += 1
        elif paper.check_status not in ('completed', 'partial') or not valid(paper.pass_rate):
            reason = {'failed': '执行失败', 'pending': '待检测', 'running': '检测中'}.get(paper.check_status, '无有效格式结果')
            skipped[reason] += 1
        elif paper.pass_rate < threshold:
            below.append(paper)
        else:
            passed += 1
    lines = [f'批次 #{batch.id} · 格式阈值 {threshold:g}%。按现有记录，{len(below)} 篇未达标，{passed} 篇达标。']
    if skipped:
        lines.append('未参与比较：' + '、'.join(f'{s} {n} 篇' for s, n in skipped.items()) + '。')
    # A named follow-up narrows the evidence without changing the batch.
    named = [p for p in below if (p.student_id and p.student_id in question) or
             (p.original_filename and p.original_filename in question)]
    selected = named or below
    for paper in selected[:20]:
        suffix = '（仅格式有结果，其他检测未全部完成）' if paper.check_status == 'partial' else ''
        lines.append(f'\n{paper.original_filename or "未命名论文"}：{paper.pass_rate:g}%{suffix}')
        items = failures(load_modules(paper))
        lines.extend(items[:30])
        if len(items) > 30:
            lines.append('本篇其余检查项请查看原报告。')
    if len(selected) > 20:
        lines.append('以上列出前 20 篇，可用学号或完整文件名查看本批次其他未达标论文。')
    if batch.status not in ('completed', 'failed', 'cancelled'):
        lines.append('批次尚未结束，以上为当前已保存的结果。')
    lines.append('术语结果不计入格式阈值；本次没有重新检测。')
    return '\n'.join(lines)

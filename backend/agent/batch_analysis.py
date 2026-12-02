"""Derive batch facts from saved records, without a model or new detection."""

import math


def analyze_batch(batch, papers):
    counts = {'records': len(papers), 'completed': 0, 'failed': 0, 'pending': 0, 'other_status': 0,
              'threshold_passed': 0, 'needs_revision': 0, 'unknown_pass_rate': 0}
    modules = {}
    readable = 0
    rates = []
    threshold = batch.get('pass_threshold')
    valid_threshold = isinstance(threshold, (int, float)) and not isinstance(threshold, bool) and math.isfinite(threshold) and 0 <= threshold <= 100
    rows = []
    for paper in papers:
        status = paper.get('check_status')
        key = status if status in {'completed', 'failed', 'pending'} else 'other_status'
        counts[key] += 1
        rate = paper.get('pass_rate')
        valid_rate = isinstance(rate, (int, float)) and not isinstance(rate, bool) and math.isfinite(rate) and 0 <= rate <= 100
        outcome = '未完成'
        if status == 'failed':
            outcome = '检测执行失败'
        elif status == 'completed':
            if valid_rate and valid_threshold:
                rates.append(rate)
                outcome = '达到阈值' if rate >= threshold else '需修改'
                counts['threshold_passed' if rate >= threshold else 'needs_revision'] += 1
            else:
                counts['unknown_pass_rate'] += 1
                outcome = '结果数值缺失或无效'
        details = paper.get('module_checks')
        if status == 'completed' and isinstance(details, dict) and details:
            readable += 1
            for name, checks in details.items():
                item = modules.setdefault(name, {'module': name, 'papers_with_checks': 0, 'papers_with_failures': 0,
                                                  'total_checks': 0, 'failed_checks': 0})
                item['papers_with_checks'] += 1
                item['papers_with_failures'] += int(any(not ok for ok in checks))
                item['total_checks'] += len(checks)
                item['failed_checks'] += sum(not ok for ok in checks)
        rows.append({'paper_id': paper['paper_id'], 'filename': paper.get('filename', '')[:200],
                     'check_status': status, 'pass_rate': rate if valid_rate else None,
                     'outcome': outcome, 'details_available': bool(details),
                     'original_available': bool(paper.get('original_available')),
                     'report_available': bool(paper.get('report_available')),
                     'annotated_available': bool(paper.get('annotated_available'))})
    issues = sorted(modules.values(), key=lambda x: (-x['papers_with_failures'], x['module']))
    limits = ['本报告读取已有批次结果，未重新检测；达到阈值不等于所有格式项合格，也不代替人工审核。',
              '平均通过率仅对检测完成且通过率及阈值有效的记录取算术平均，不能称为全批次合格率。',
              '共性问题按每个模块实际有检查记录的论文统计，不将缺失明细当作没有问题；检查项数不是诊断说明条数。',
              '未保存当次模板版本，不能断言历史检测依据与当前模板一致。']
    if batch.get('declared_total') != len(papers):
        limits.append('批次登记总数与现有论文记录数不一致，本报告按现有记录统计。')
    if batch.get('status') not in {'completed', 'failed', 'cancelled'}:
        limits.append('批次尚未结束，本报告是当前时点的阶段性快照。')
    if readable < counts['completed']:
        limits.append(f"仅 {readable}/{counts['completed']} 篇已完成论文有可读取的结构化明细；不能据此推断全批次错误分布。")
    if not valid_threshold:
        limits.append('批次通过阈值缺失或无效，未判定论文是否达到阈值。')
    return {'batch_id': batch['batch_id'], 'status': batch.get('status'), 'created_at': batch.get('created_at'),
            'declared_total': batch.get('declared_total'), 'pass_threshold': threshold if valid_threshold else None,
            'counts': counts, 'average_pass_rate': round(sum(rates) / len(rates), 2) if rates else None,
            'average_sample_count': len(rates), 'details_coverage': {'readable': readable, 'completed': counts['completed']},
            'module_statistics': issues, 'papers': rows, 'limitations': limits,
            'source': {'kind': 'batch_records', 'batch_id': batch['batch_id']}}


def module_checks(raw):
    if not isinstance(raw, dict):
        return None
    if isinstance(raw.get('data'), dict):
        raw = raw['data'].get('results')
    elif 'results' in raw:
        raw = raw['results']
    if not isinstance(raw, dict) or not raw:
        return None
    result = {}
    for name, value in raw.items():
        checks = value.get('checks') if isinstance(value, dict) else None
        if not isinstance(checks, dict) or not checks:
            return None
        if any(not isinstance(c, dict) or type(c.get('ok')) is not bool for c in checks.values()):
            return None
        result[str(name)] = [c['ok'] for c in checks.values()]
    return result

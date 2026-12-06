"""Render evidence from exactly one saved degree-paper run. No detector or model access."""
import re

LABELS = {'format': '格式检测', 'terms': '术语检测', 'numeric': '数值一致性'}
MODULES = {'Title': '标题', 'Abstract': '中文摘要', 'English_Abstract': '英文摘要',
           'Keywords': '关键词', 'Content': '正文', 'TOC': '目录', 'Formula': '公式', 'Figure': '图片',
           'Table': '表格', 'References': '参考文献'}


def obj(value):
    return value if isinstance(value, dict) else {}


def rows(value):
    return value if isinstance(value, list) else []


def text(value):
    return str(value)[:180] if isinstance(value, (str, int, float)) and not isinstance(value, bool) else ''


def count(value):
    return str(value) if type(value) is int and value >= 0 else '未记录'


def limited(lines, limit=12):
    return lines[:limit] + ([f'另有 {len(lines)-limit} 条，请在本轮报告中查看。'] if len(lines) > limit else [])


FORMAT_PAGE_SIZE = 12


def asks_for_remainder(question):
    return bool(re.search(r'剩下|剩余|余下|其余|没(?:有)?(?:列|说|讲|展示)|未(?:列|展示)|'
                          r'(?:继续|接着)(?:列|说|讲|看)|下一页', question)
                or question.strip(' ？?。！!') in ('继续', '接着', '还有呢', '其他的呢'))


def format_items(modules, scope):
    problems, unknown = [], []
    for module in scope:
        result = obj(modules.get(module))
        name = MODULES.get(module, module)
        checks = obj(result.get('checks'))
        if result.get('error') or not checks:
            unknown.append(name)
            continue
        for key, check in checks.items():
            check = obj(check)
            if check.get('skipped') is True:
                continue
            if check.get('error') or type(check.get('ok')) is not bool:
                unknown.append(name)
            elif not check['ok']:
                reason = next((text(s) for s in rows(check.get('messages')) if isinstance(s, str) and s.strip()), '')
                line = f"• {name} › {text(check.get('label') or key)}" + (f'：{reason}' if reason else '')
                problems.append(([module, key], line))
    return problems, unknown


def format_completion(record, selected, scope, listed, unknown):
    whole = selected == scope
    subject = '本轮' if whole else '本轮「' + '、'.join(MODULES.get(k, k) for k in selected) + '」'
    total = record.get('failed')
    if (unknown or record.get('status') != 'completed'
            or whole and (type(total) is not int or total != listed)):
        return f'{subject}已列出可核对的未通过项 {listed} 个，无法确认是否还有其他未通过项。'
    return f'{subject} {listed} 个未通过项已全部列出。' if listed else f'{subject}没有未通过项（0 个）。'


def format_problems(record, data, question, prior):
    modules = obj(data.get('results'))
    scope = rows(record.get('modules')) or list(modules)
    continuing = asks_for_remainder(question)
    missing = (['无法确认上一条答复已列到哪里。请先问“这轮有哪些问题？”，我会按本轮报告列出。'], None)
    if continuing and not prior:
        return missing
    cursor = prior.get('cursor') if continuing else None
    requested = []
    outside = []
    if isinstance(cursor, dict):
        selected = cursor.get('modules')
        if not isinstance(selected, list) or any(k not in scope for k in selected):
            return missing
    else:
        source_question = prior.get('question', '') if continuing else question
        requested = [k for k in dict.fromkeys([*scope, *MODULES]) if MODULES.get(k, k) in source_question]
        selected = [k for k in scope if k in requested] if requested else scope
        outside = [MODULES[k] for k in requested if k not in scope]
        if outside and not selected:
            return ['本轮未检测' + '、'.join(outside) + '，没有对应的检查结果。'], None
    problems, unknown = format_items(modules, selected)
    start = 0
    if continuing:
        if isinstance(cursor, dict):
            start = cursor.get('through')
            if (type(start) is not int or not 0 <= start <= len(problems)
                    or cursor.get('last') != (problems[start-1][0] if start else None)):
                return missing
        else:
            # Pre-pagination replies have no cursor. Only resume an exact prefix from this saved run.
            shown = [s for s in prior.get('answer', '').splitlines() if s.startswith('• ')]
            if not shown or shown != [s for _, s in problems[:len(shown)]]:
                return missing
            start = len(shown)
        lines = []
    elif requested:
        name = '、'.join(MODULES.get(k, k) for k in selected)
        if unknown or record.get('status') == 'partial':
            lines = [f'{name}已保存的明细中可核对到 {len(problems)} 个未通过项。']
        else:
            lines = [f'{name}有 {len(problems)} 个未通过项。' if problems else f'{name}没有未通过项（0 个）。']
        if outside:
            lines.append('本轮未检测' + '、'.join(outside) + '。')
    else:
        lines = ['检测范围：' + ('、'.join(MODULES.get(k, k) for k in scope) or '未记录') + '。',
                 f"本轮共 {count(record.get('total'))} 项，未通过 {count(record.get('failed'))} 项。"]
    end = min(start + FORMAT_PAGE_SIZE, len(problems))
    if continuing:
        lines.append(f'上次未列出的检查项（本次 {end-start} 项）：' if end > start
                     else format_completion(record, selected, scope, end, unknown))
    lines.extend(line for _, line in problems[start:end])
    if end < len(problems):
        lines.append(f'另有 {len(problems)-end} 项未列出，可继续追问。')
    if unknown:
        lines.append('以下模块明细不完整：' + '、'.join(dict.fromkeys(unknown)) + '。')
    if not problems and not continuing and not requested:
        lines.append('所问范围没有可列出的未通过项明细。' if selected != scope or unknown or record.get('failed') != 0 else '本轮已检查项中未发现未通过项。')
    return lines, {'modules': selected, 'through': end, 'last': problems[end-1][0] if end else None}


def term_problems(record, data, question):
    new, pairs = data.get('new_terms'), data.get('similar_pairs')
    lines = [f"本轮识别 {count(record.get('total'))} 个候选术语。以下是待核对线索，不等于用词错误。"]
    for label, entries, display in [
        ('疑似新术语', new, lambda e: text(obj(e).get('term') or e)),
        ('相似术语对', pairs, lambda e: ' / '.join(text(obj(e)[k]) for k in ('term1', 'term2')) if all(obj(e).get(k) for k in ('term1','term2')) else '')]:
        if label == '疑似新术语' and '相似' in question and '新术语' not in question:
            continue
        if label == '相似术语对' and '新术语' in question and '相似' not in question:
            continue
        if not isinstance(entries, list):
            lines.append(f'{label}：本轮未保存明细。')
            continue
        shown = [s for entry in entries if (s := display(entry))]
        lines.append(f'{label}（已保存 {len(entries)} 条）：' + ('；'.join(shown[:8]) or ('未列出可读名称' if entries else '无'))
                     + (f'；另有 {len(entries)-8} 条' if len(entries) > 8 else '') + '。')
    return lines


def numeric_problems(record, data, question):
    lines = []
    for section, label, key in [('comparison', '摘要与结果段落', 'matches'), ('table_comparison', '正文声明与表格', 'findings')]:
        part = obj(data.get(section))
        if not part:
            continue
        summary = obj(part.get('summary'))
        lines.append(f"{label}：已配对 {count(summary.get('matched'))} 项，不一致 {count(summary.get('numeric_mismatch'))} 项，轻微差异 {count(summary.get('near_mismatch'))} 项。")
        details = []
        for item in rows(part.get(key)):
            row = obj(item)
            if row.get('status') not in ('numeric_mismatch', 'near_mismatch'):
                continue
            if section == 'comparison':
                a, b = obj(row.get('claim_a')), obj(row.get('claim_b'))
                where, left, right = text(a.get('property')) or '未命名指标', text(a.get('raw_value')), text(b.get('raw_value'))
            else:
                where = '表{} 第{}行第{}列'.format(*(text(row.get(k)) or '?' for k in ('table','row','column')))
                left, right = text(obj(row.get('claim_source')).get('value') or row.get('abstract_value')), text(row.get('cell'))
            verdict = '不一致' if row['status'] == 'numeric_mismatch' else '轻微差异'
            details.append(f"• {where}：{left or '未记录'} 对照 {right or '未记录'}（{verdict}）")
        lines.extend(limited(details, 8))
    if not lines:
        lines.append('本轮未保存可读的数值对照明细。')
    lines.append('未配对的声明不计为一致；以上仅针对本轮能核对的范围。')
    return lines


def explain(owner, reference, question, lookup, prior=None):
    saved = obj(lookup(owner, reference))
    record, result = obj(saved.get('record')), obj(saved.get('result'))
    kind = reference.rsplit('-', 1)[-1]
    if (record.get('id') != reference or kind not in LABELS or record.get('kind') != kind
            or record.get('formatProfile') != 'master_thesis' or record.get('status') not in ('completed', 'partial')
            or result.get('success') is not True or not isinstance(result.get('data'), dict)):
        return False, '该轮报告不可用或不属于当前账号。未读取其他轮次，也没有重新检测。', None
    lines = [f"《{record.get('title') or '论文'}》 · {LABELS[kind]} · 轮次 {reference[:8]}"]
    if record['status'] == 'partial':
        lines.append('本轮结果不完整，仅列出已保存的记录。')
    cursor = None
    if kind == 'format':
        page, cursor = format_problems(record, result['data'], question, prior)
        lines.extend(page)
    else:
        render = {'terms': term_problems, 'numeric': numeric_problems}[kind]
        lines.extend(render(record, result['data'], question))
    return True, '\n'.join(lines), cursor

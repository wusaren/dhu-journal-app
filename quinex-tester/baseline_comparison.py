"""Recompute a named baseline comparison from two level cells in one results table."""
from collections import defaultdict
from decimal import Decimal, DecimalException, localcontext
from fractions import Fraction
import math
import re
import unicodedata

from duration_units import MS_PER_UNIT


NAME = r'[^,]{1,96}?'
VERSUS = r'(?:相比于|相较于|相对于|相比|相较|比|较)'
CLAUSES = [re.compile(exp) for exp in (
    rf'(?:与|和)(?P<baseline>{NAME})(?:相比|比较),(?P<model>{NAME})的(?P<metric>{NAME})',
    rf'{VERSUS}(?P<baseline>{NAME}),(?P<model>{NAME})的(?P<metric>{NAME})',
    rf'(?P<model>{NAME}){VERSUS}(?P<baseline>{NAME}),(?P<metric>{NAME})',
    rf'(?P<model>{NAME})的(?P<metric>{NAME}){VERSUS}(?P<baseline>{NAME})',
    rf'(?P<model>{NAME}){VERSUS}(?P<baseline>{NAME})的(?P<metric>{NAME})',
)]
CHANGE = re.compile(r'(.+?)(相对|绝对)?(提高|提升|增加|增长|降低|下降|减少)(?:了|为)?$')
RATIO_UNITS = {'%', 'QPS', 'TPS', 'Mbps', 'Gbps', 'Kbps', 'MB', 'GB', 'KB', 'MiB', 'GiB', 'KiB'}
RATE = re.compile(r'准确率|正确率|召回率|精确率|识别率|命中率|错误率|误报率|accuracy|precision|recall', re.I)
NEUTRAL_INTRO = re.compile(r'(?:实验|测试|比较)?结果(?:表明|显示)|'
                          r'对?(?:各|不同|多种)?(?:优化|改进|候选)?(?:方案|模型)(?:进行)?(?:评估|比较|对比)'
                          r'后?(?:得到|选出|确定)了?(?:最优|最佳|最终)模型')


def parse_linked(prefix, between, level, change):
    """Two adjacent, source-anchored clauses share one subject, without borrowing a metric across a sentence."""
    if level['normalized_unit'] != '%':
        return None
    parts = prefix.split(',')
    if len(parts) > 2 or (len(parts) == 2 and not NEUTRAL_INTRO.fullmatch(parts[0])):
        return None
    lead = re.fullmatch(r'(?:最终|优化后|改进后)的?模型的(.+?)(?:达到|达到了|达到的是|为)', parts[-1])
    tail = re.fullmatch(r',(?:与|比|较|相比于|相较于)(?:原始|原有|基线|优化前|改进前)模型(?:相比)?'
                        r'(相对|绝对)?(提升|提高|增加|降低|下降|减少)了?', between)
    if not lead or not RATE.fullmatch(lead[1]) or not tail:
        return None
    basis = ('relative' if tail[1] == '相对' and change['normalized_unit'] == '%' else
             'points' if tail[1] != '相对' and change['normalized_unit'] == '百分点' else None)
    return dict(metric=lead[1], model='优化后模型', baseline='原始模型', basis=basis,
                decrease=tail[2] in ('降低', '下降', '减少'), level_anchor=level)


def parse(text, unit, metric_pattern):
    change = CHANGE.fullmatch(text)
    if not change:
        return None
    for grammar in CLAUSES:
        match = grammar.fullmatch(change[1])
        if not match or not metric_pattern.search(match['metric']):
            continue
        parts = match.groupdict()
        # “甲的准确率比乙的准确率” names the same metric twice.
        parts['baseline'] = parts['baseline'].removesuffix('的' + parts['metric'])
        basis = ('relative' if change[2] == '相对' and unit == '%' else
                 'points' if change[2] != '相对' and unit == '百分点' else None)
        return dict(**parts, basis=basis, decrease=change[3] in ('降低', '下降', '减少'))
    return None


def _decimal(literal):
    value = Decimal(literal)
    if not value.is_finite() or len(value.as_tuple().digits) > 96 or abs(value.as_tuple().exponent) > 350:
        raise ValueError('原文数值精度或量级超出核对范围')
    return value


def _display(value):
    return format(value.normalize(), 'f') if abs(value.adjusted()) <= 24 else str(value.normalize())


def _wire_number(value):
    number = float(value)
    if not math.isfinite(number) or (value and not number):
        raise ValueError('数值超出可展示范围')
    return number


def _compare_reported(claim, derived):
    literal = claim['raw_value'][:claim['number_end'] - claim['start']]
    literal = unicodedata.normalize('NFKC', literal).replace(',', '').replace('−', '-')
    decimal = _decimal(literal)
    reported = Fraction(decimal)
    delta = derived - reported
    diff = float(f'{_wire_number(delta):.12g}')
    if not delta:
        return 'exact_match', '一致', diff, None
    # Round the exact ratio, not its floating-point or display approximation. Scientific
    # notation and unusually long literals do not imply a decimal-place reporting policy.
    places = max(0, -decimal.as_tuple().exponent)
    precision = None
    if 'e' not in literal.lower() and places <= 12:
        scale = 10**places
        whole, rem = divmod(abs(derived.numerator) * scale, derived.denominator)
        half = 2 * rem - derived.denominator
        rounded = (whole + (half >= 0)) * (-1 if derived < 0 else 1)
        rounded_text = ('-' if rounded < 0 else '') + str(abs(rounded) // scale)
        if places:
            rounded_text += f'.{abs(rounded) % scale:0{places}d}'
        precision = dict(places=places, mode='half_up', rounded_value=rounded_text)
        if derived > 0 and reported > 0:
            if rounded == reported * scale:
                return 'rounded_match', '按报告精度一致', diff, precision
            if half == 0 and whole % 2 == 0 and whole == reported * scale:
                raise ValueError('推算值恰在舍入中点，四舍五入与舍入到偶数结论不同，需确认论文取舍规则')
    if derived < 0:
        return 'numeric_mismatch', '增减方向不一致', diff, precision
    if abs(delta) <= Fraction(1, 50) or abs(delta) <= abs(reported) / 500:
        return 'near_mismatch', '轻微差异', diff, precision
    return 'numeric_mismatch', '数值不一致', diff, precision


def _calculate(target, baseline, request):
    left, right = target['scalar'], baseline['scalar']
    if not left or not right:
        raise ValueError('两行需要有单位明确的单个数值')
    unit, other = left['unit'], right['unit']
    a, b = _decimal(left['number']), _decimal(right['number'])
    if unit != other:
        if unit not in MS_PER_UNIT or other not in MS_PER_UNIT:
            raise ValueError('模型与基线的指标单位不同')
        a, b, unit = a * MS_PER_UNIT[unit], b * MS_PER_UNIT[other], 'ms'
    if a < 0 or b < 0:
        raise ValueError('暂不判定含负水平值的变化')
    relative = request['basis'] == 'relative'
    if not relative and unit != '%':
        raise ValueError('百分点之差要求两个原始指标均为百分比')
    if relative and unit not in RATIO_UNITS and unit not in MS_PER_UNIT:
        raise ValueError('该指标单位暂不支持相对变化计算')
    if relative and not b:
        raise ValueError('基线为零，不能计算相对变化率')
    x, y = (b, a) if request['decrease'] else (a, b)
    expr = f'{_display(x)} − {_display(y)}'
    delta = Fraction(x) - Fraction(y)
    value = delta * 100 / Fraction(b) if relative else delta
    _wire_number(value)
    suffix = '%' if relative else ' 个百分点'
    expr = f'({expr}) ÷ {_display(b)} × 100%' if relative else expr
    approx = Decimal(value.numerator) / Decimal(value.denominator)
    displayed = _display(Decimal(format(approx, '.12g')))
    sign = '=' if Fraction(Decimal(displayed)) == value else '≈'
    return value, f'{expr} {sign} {displayed}{suffix}', unit


def _role_pair(cells, dataset):
    scoped = [c for c in cells if c['dataset_key'] == dataset]
    if dataset is None and any(c['dataset_key'] is not None for c in cells):
        raise ValueError('声明未说明表中的数据集')
    if len(scoped) != 2 or len({(c['table'], c['column']) for c in scoped}) != 1 or not all(c['unique'] for c in scoped):
        raise ValueError('不能唯一定位同一指标列的优化前后两行')
    for target, baseline in (scoped, scoped[::-1]):
        name, base = (re.sub(r'\s+', '', unicodedata.normalize('NFKC', c['group'])) for c in (target, baseline))
        # Neither numeric proximity nor row ordering is evidence of model identity.
        if (name in ('优化'+base, '改进'+base, '优化后的'+base, '改进后的'+base) or
            (name in ('最终模型','优化模型','优化后模型','改进模型','改进后模型') and
             base in ('原始模型','基线模型','优化前模型','改进前模型'))):
            return target, baseline
    raise ValueError('行名不能证实两行是同一模型的原始版和改进版')


def _anchored_percent(target, baseline, anchor):
    stated = _decimal(unicodedata.normalize('NFKC', anchor['raw_value'][:anchor['number_end']-anchor['start']])
                      .replace(',', '').replace('−','-'))
    left, right = (c['scalar'] for c in (target, baseline))
    if not left or not right or left['unit'] != right['unit'] or left['unit'] not in ('%', None):
        raise ValueError('原始指标不是两个口径相同的单值')
    a, b = (_decimal(c['number']) for c in (left, right))
    factors = [f for f in ([1] if left['unit'] else [1, 100])
               if a*f == stated and all(0 <= n*f <= 100 for n in (a,b))]
    if len(factors) != 1:
        raise ValueError('同句最终水平不能唯一确认表中百分比刻度')
    f = factors[0]
    note = None if left['unit'] else f"表未标单位；用同句最终水平 {anchor['raw_value']} 确认两行原值均乘 {f} 换算为百分数。"
    def scaled(c, n):
        step = Fraction(10)**n.as_tuple().exponent * f
        return dict(c, scalar=dict(unit='%', number=str(n*f), half_step=step/2))
    return scaled(target,a), scaled(baseline,b), note


def _rounding_can_explain(target, baseline, request, claim):
    def interval(cell):
        s = cell['scalar']
        n = Fraction(_decimal(s['number']))
        return max(Fraction(0), n-s['half_step']), min(Fraction(100), n+s['half_step'])
    a, b = interval(target), interval(baseline)
    if request['basis'] == 'relative' and b[0] <= 0:
        return True
    values = [((x-y)*100/y if request['basis']=='relative' else x-y)
              * (-1 if request['decrease'] else 1) for x in a for y in b]
    literal = unicodedata.normalize('NFKC', claim['raw_value'][:claim['number_end']-claim['start']])
    reported = _decimal(literal.replace(',', '').replace('−','-'))
    half = Fraction(10)**reported.as_tuple().exponent / 2
    return min(values) <= Fraction(reported)+half and max(values) >= Fraction(reported)-half


def derive(requests, levels, notices):
    """Rows can only meet within the same table, column and dataset."""
    findings, used, involved = [], set(), set()
    for claim, request in requests:
        origin = request.get('claim_source')
        def review(message):
            heading = origin['heading'] if origin else '摘要'
            notices.append(f"{heading}“{claim['evidence']}”：{message}，未自动判定。")
        model, base, metric = (request[key] for key in ('model', 'baseline', 'metric'))
        linked = request.get('level_anchor')
        if linked:
            pool = levels.get((metric, None), ())
            involved.update(c['table'] for c in pool)
            try:
                sides = [[c] for c in _role_pair(pool, request['dataset'])]
            except ValueError as exc:
                review(str(exc))
                continue
        else:
            sides = [levels.get((metric, key), ()) for key in (model, base)]
        involved.update(c['table'] for side in sides for c in side)
        if not request['basis']:
            review('提升口径不明确或与单位冲突；请区分相对百分比和百分点')
            continue
        if model == base or claim['normalized_value'] < 0:
            review('比较对象相同，或变化方向与带符号的数值需要复核')
            continue
        ds = request['dataset']
        if ds is None and any(c['dataset_key'] is not None for side in sides for c in side):
            review('表格区分了数据集，但声明未说明数据集')
            continue
        pairs = defaultdict(lambda: [[], []])
        for side, cells in enumerate(sides):
            for cell in cells:
                if cell['dataset_key'] == ds:
                    pairs[cell['table'], cell['column']][side].append(cell)
        pairs = [pair for pair in pairs.values() if all(pair)]
        if not pairs:
            review(f'未在同一结果表、同一实验条件的“{metric}”列找到“{model}”和“{base}”两行')
            continue
        if len(pairs) != 1 or any(len(side) != 1 or not side[0]['unique'] for side in pairs[0]):
            review('模型、基线、指标列或结果表有多个候选')
            continue
        target, baseline = [side[0] for side in pairs[0]]
        scale_note = None
        try:
            with localcontext() as ctx:
                ctx.prec = 110
                conditions = [[v['value'] for v in c.get('configuration',[]) if v['role']=='experiment']
                              for c in (target,baseline)]
                if conditions[0] != conditions[1] or any(not v.strip() for v in conditions[0]):
                    raise ValueError('两行的实验配置不同或未填写，不能直接归因于模型')
                if linked:
                    target, baseline, scale_note = _anchored_percent(target,baseline,linked)
                value, formula, unit = _calculate(target, baseline, request)
                status, label, diff, precision = _compare_reported(claim, value)
                if linked and status in ('near_mismatch','numeric_mismatch') and _rounding_can_explain(target,baseline,request,claim):
                    raise ValueError('原始指标的显示精度可能解释差异，需核对未舍入的值')
        except (ValueError, DecimalException, OverflowError) as exc:
            review(str(exc) if isinstance(exc, ValueError) else '无法可靠计算差值')
            continue
        row = {k: v for k, v in target.items() if k not in ('scalar', 'unique', 'dataset_key')}
        if origin:
            row['claim_source'] = dict(**origin, value=claim['raw_value'], evidence=claim['evidence'])
        else:
            row.update(abstract_value=claim['raw_value'], abstract_evidence=claim['evidence'])
        row.update(status=status, label=label, diff=diff, diff_unit='个百分点', change_basis=request['basis'],
                   baseline_comparison=dict(group=baseline['group'], row=baseline['row'], cell=baseline['cell'],
                        column=baseline['column'], derived=float(value), formula=formula, calculation_unit=unit,
                        direction='decrease' if request['decrease'] else 'increase', claim_offset=claim['start']))
        if precision:
            row['baseline_comparison']['reporting_precision'] = precision
        if scale_note:
            row['baseline_comparison']['scale_note'] = scale_note
        if baseline.get('configuration'):
            row['baseline_comparison']['configuration'] = baseline['configuration']
        findings.append(row)
        used.update((c['table'], c['row'], c['column']) for c in (target, baseline))
    return findings, used, involved

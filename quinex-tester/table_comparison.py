"""Local comparison of scalar claims against named metrics in flat DOCX result tables."""
from collections import Counter, defaultdict
import math
import re
import unicodedata

from candidate_extractors import NUMBER, RESULT_CUE, SENTENCE, UNIT, UNIT_ALIASES, adapt_chinese
from claim_compare import _classify_pair
from duration_units import MS_PER_UNIT
from baseline_comparison import derive as derive_baselines, parse as parse_baseline, parse_linked
import parallel_subtasks
import compound_metrics
import metric_layout
import conclusion_levels


GROUP = re.compile(r'组|负载|条件|工况|场景|方案|方法|算法|模型|数据集|类别|类型|样本|对象')
GENERIC = {'记录值', '数值', '结果', '值', '观测值', '测量值', '平均值'}
DATASET = {'数据集', '测试集', '测试数据集', '评测数据集', '实验数据集'}
MODEL_AXIS = {'模型', '方法', '算法', '方案', '模型名称', '方法名称', '算法名称', '模型名', '方法名'}
MODEL_CONFIG = {'预处理', '预处理方法', '特征提取', '特征提取方法', '优化方法', '其他优化方法', '训练策略', '优化器'}
EXPERIMENT_CONFIG = {'批大小', '批量大小', 'batchsize', '测试设备', '实验设备', '硬件平台', '输入尺寸', '测试条件'}
# In a wide table, an unrecognised axis may qualify *all* observations (e.g. test set or batch size).
METRIC = re.compile(r'(?:准确率|正确率|精确率|精度|召回率|查准率|查全率|识别率|检出率|误报率|错误率|命中率|'
                    r'时延|延迟|耗时|响应时间|运行时间|推理时间|吞吐量|加速比|内存占用|参数量|'
                    r'误差|损失率|损失|F1(?:分数|值|score|-score)?|accuracy|precision|recall|latency|throughput|'
                    r'AUC|IoU|mAP|RMSE|MAE|MSE)$', re.I)


def validate_tables(source):
    if not isinstance(source, dict) or type(source.get('overflow')) is not bool:
        raise ValueError('无法读取 Word 表格范围。')
    entries = source.get('entries')
    if not isinstance(entries, list) or len(entries) > 32 or (source['overflow'] and entries):
        raise ValueError('Word 表格数量超过限制。')
    for number, e in enumerate(entries, 1):
        if (not isinstance(e, dict) or type(e.get('table')) is not int or e['table'] != number
                or type(e.get('anchor')) is not int or not -1 <= e['anchor'] < 160000):
            raise ValueError('无法读取 Word 表格位置。')
        if isinstance(e.get('notice'), str) and 0 < len(e['notice']) <= 96:
            continue
        for field,limit in [('caption',160),('before',450),('after',1000)]:
            if field in e and (not isinstance(e[field],str) or len(e[field])>limit):
                raise ValueError('表格附近的上下文超出范围。')
        rows = e.get('grid')
        if (not isinstance(rows, list) or not 2 <= len(rows) <= 40 or not isinstance(rows[0], list)
                or not 2 <= len(rows[0]) <= 8 or any(
                    not isinstance(r, list) or len(r) != len(rows[0]) or not all(
                        isinstance(x, str) and len(x) <= 96 and (x.strip() or (i > 0 and j > 0))
                        for j, x in enumerate(r)) for i, r in enumerate(rows))):
            raise ValueError('无法读取 Word 表格行列。')
    return entries


def _key(text):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', text))


def _unit(raw):
    match = UNIT.fullmatch(raw.strip())
    return UNIT_ALIASES.get(match['unit'], match['unit']) if match else None


def _dataset(text):
    name = _key(text)
    # “CIFAR-10 数据集” names the same dataset as “CIFAR-10”; keep split and version markers.
    if len(name) > 3 and name.startswith('数据集'):
        return name[3:]
    return name[:-3] if len(name) > 3 and name.endswith('数据集') else name


def _scope(label):
    text = _key(label)
    m = re.fullmatch(r'在([^,]{1,96})上,(.+)', text)
    if m:
        return _dataset(m[1]), m[2]
    m = re.fullmatch(r'([^,]+?)在([^,]{1,96})上的(.+)', text)
    if m:
        return _dataset(m[2]), m[1] + '的' + m[3]
    return None, text


def _gain(label, unit):
    """Do not equate a level, a relative change, and a change in percentage points."""
    m = re.fullmatch(r'(.+?)(相对|绝对)?(?:提升|提高|增长)(?:率|幅度|量)?', label)
    if not m or not METRIC.search(m[1]):
        return label, 'level'
    if m[2] == '相对' and unit == '%':
        return m[1] + '相对提升', 'relative'
    if m[2] != '相对' and unit == '百分点':
        return m[1] + '绝对提升', 'points'
    return label, 'unclear'


def _cell(value, header_unit, *, allow_unitless=False):
    text = unicodedata.normalize('NFKC', value).strip()
    number = NUMBER.match(text)
    if not number:
        return None
    tail = text[number.end():].strip()
    explicit = _unit(tail) if tail else None
    if (tail and not explicit) or (explicit and header_unit and explicit != header_unit):
        return None
    unit = explicit or header_unit
    literal = number[0].replace(',', '').replace('−', '-')
    n = float(literal)
    return {'unit': unit, 'value': n, 'number': literal} if (unit or allow_unitless) and math.isfinite(n) else None


def _header(value):
    name = unicodedata.normalize('NFKC', value).strip()
    match = re.fullmatch(r'([^()]+?)(?:\(([^()]+)\))?', name)
    if not match:
        return _key(name.partition('(')[0]), None, False
    metric = _key(match[1])
    unit = _unit(match[2]) if match[2] else None
    return metric, unit, bool(not match[2] or unit)


def _subjects(abstract, claims, notices, *, conclusion=None):
    """Use source spans, not numeric equality, to associate each value with its literal subject."""
    subjects, baselines = defaultdict(list), []
    def add(label, index):
        dataset, name = _scope(label)
        metric, basis = _gain(name, claims[index]['normalized_unit'])
        if basis == 'unclear':
            notices.append(f"摘要“{claims[index]['evidence']}”：提升口径不明确或与单位冲突，未将百分比与百分点互换。")
        else:
            subjects[dataset, metric].append(index)
    for sentence in SENTENCE.finditer(abstract):
        end = sentence.end()
        while end > sentence.start() and abstract[end-1] in ' 。！？；\t':
            end -= 1
        items = [(i, c) for i, c in enumerate(claims)
                 if sentence.start() <= c['start'] < c['end'] <= end and c.get('normalized_unit')
                 and c.get('source_value_locked') and c.get('statement_type') == 'single_quantity'
                 and abstract[c['start']:c['end']] == c['raw_value']]
        if not items:
            continue
        clause = abstract[sentence.start():end]
        if '分别为' not in clause:
            i, c = items[-1]
            prefix = abstract[sentence.start():c['start']].strip()
            scope, scoped_text = _scope(prefix)
            request = parse_baseline(scoped_text, c['normalized_unit'], METRIC)
            if len(items) == 2:
                level = items[0][1]
                level_scope, lead = _scope(abstract[sentence.start():level['start']])
                linked = parse_linked(lead, _key(abstract[level['end']:c['start']]), level, c)
                if linked:
                    scope, request = level_scope, linked
            if request and not abstract[c['end']:end].strip():
                if conclusion:
                    heading, start = conclusion
                    request['claim_source'] = dict(kind='conclusion', heading=heading,
                        line=1 + abstract.count('\n', 0, c['start']), start=start+c['start'], end=start+c['end'])
                baselines.append((c, dict(**request, dataset=scope)))
                continue
            if conclusion:
                continue
            cue = RESULT_CUE.fullmatch(prefix)
            change = re.fullmatch(r'(.+(?:提升|提高|增长))(?:了)?', prefix)
            if (cue or change) and not abstract[c['end']:end].strip():
                add(cue['label'] if cue else change[1], i)
            continue
        if conclusion:
            continue
        prefix, sep, _ = clause.partition('分别为')
        group, marker, labels = prefix.rpartition('的')
        if not marker or not group.strip():
            continue
        metrics = [_key(x) for x in re.split(r'[、，,]|和|与', labels)]
        pos = sentence.start() + len(prefix) + len(sep)
        values = [(i, c) for i, c in items if c['start'] >= pos]
        if (not 2 <= len(metrics) <= 7 or len(metrics) != len(values) or len(set(metrics)) != len(metrics)
                or not all(METRIC.search(m) for m in metrics)):
            continue
        gaps = [abstract[pos:values[0][1]['start']].strip(), abstract[values[-1][1]['end']:end].strip()]
        if any(gaps) or any(abstract[left['end']:right['start']].strip() not in ('、', '，', ',', '和', '与')
                            for (_, left), (_, right) in zip(values, values[1:])):
            continue
        for metric, (i, _) in zip(metrics, values):
            add(_key(group) + '的' + metric, i)
    return subjects, baselines


def compare_tables(source, windows, raw_claims, abstract, conclusion_passages=None, *, model_context=None):
    findings, notices = [], []
    summary = dict(tables=0, matched=0, exact_match=0, rounded_match=0, near_mismatch=0, numeric_mismatch=0,
                   unlinked_cells=0)
    result = {'summary': summary, 'findings': findings, 'notices': notices}
    if source['overflow']:
        notices.append('文档超过 32 个表格，本次未自动比对表格。')
        return result
    selected = [(entry, title) for entry in source['entries']
                for start, end, title in windows if start <= entry['anchor'] < end]
    if not selected:
        return result
    compound, compound_tables = compound_metrics.compare(selected, abstract, raw_claims, model_context, notices)
    subjects, baselines = _subjects(abstract, raw_claims, notices)
    parallel = parallel_subtasks.requests(abstract,raw_claims,notices)
    task_tables = []
    level_passages = []
    if conclusion_passages is not None:
        passages, warning = conclusion_passages
        scope = dict(headings=[heading for heading, _, _ in passages], recognized=0, matched=0,
                     status='not_found' if not passages else 'checked')
        result['conclusion_scope'] = scope
        if warning:
            scope['status'] = 'partial'
            notices.append('结论：' + warning)
        for heading, start, body in passages:
            try:
                # Baseline grammar needs only source-locked scalars. Do not send the conclusion
                # to the optional cloud prose matcher or start another UIE process for it.
                items = adapt_chinese(body, {})['items']
            except ValueError:
                scope['status'] = 'partial'
                notices.append(f'{heading}：候选数值过多，本节未核对；摘要结果保留。')
                continue
            _, requests = _subjects(body, items, notices, conclusion=(heading, start))
            level_passages.append((heading,start,body,items))
            scope['recognized'] += len(requests)
            baselines.extend(requests)
    wanted = {(r['metric'], r[k]) for _, r in baselines if 'level_anchor' not in r for k in ('model', 'baseline')}
    role_metrics = {r['metric'] for _, r in baselines if 'level_anchor' in r}
    blocked_roles = set()
    levels, unlinked, no_subject = defaultdict(list), set(), []
    explicit = defaultdict(list)
    for (dataset, key), ids in subjects.items():
        if dataset is not None:
            explicit[key].extend(ids)
    missing, choice_counts, relevant = defaultdict(list), Counter(), set()
    gain_claims = {i for (_, key), ids in subjects.items() if key.endswith(('相对提升', '绝对提升')) for i in ids}
    candidates = []
    for entry, section in selected:
        summary['tables'] += 1
        number = entry['table']
        if entry.get('notice'):
            notices.append(f"第{number}个表：{entry['notice']}")
            continue
        head, *rows = entry['grid']
        if number in compound_tables and compound_metrics.layout(head)[-1]:
            continue
        if parallel:
            task_table = dict(entry=entry, section=section, headers=[_header(h) for h in head])
            task_tables.append(task_table)
        axis, condition_col = 0, None
        datasets = [i for i,h in enumerate(head) if _key(h) in DATASET]
        models = [i for i,h in enumerate(head) if _key(h) in MODEL_AXIS]
        possible_roles = role_metrics.intersection(_header(h)[0] for h in head) if models else set()
        if len(models) > 1 or len(datasets) > 1:
            blocked_roles.update(possible_roles)
            notices.append(f'第{number}个表：模型或数据集列不唯一，未自动配对。')
            continue
        if models:
            axis, condition_col = models[0], datasets[0] if datasets else None
        if not GROUP.search(head[axis]):
            notices.append(f'第{number}个表：首列“{head[0]}”未能确认为分组或实验条件。')
            continue
        columns, unsafe, config = [], [], {}
        for i, h in enumerate(head):
            if i in (axis, condition_col):
                continue
            name = _key(h).casefold()
            if name in metric_layout.META:
                continue
            if models and (name in MODEL_CONFIG or name in EXPERIMENT_CONFIG):
                config[i] = 'model' if name in MODEL_CONFIG else 'experiment'
                continue
            metric, unit, valid = _header(h)
            metric, basis = _gain(metric, unit)
            if len(head) > 2 and basis == 'level' and not METRIC.search(metric) and not metric_layout.side_column(h):
                unsafe.append(h)
            columns.append((i, metric, unit, valid, basis))
        if unsafe:
            blocked_roles.update(possible_roles)
            notices.append(f'第{number}个表：“{"、".join(unsafe)}”可能是实验条件或尚未支持的指标，未忽略该列进行配对。')
            continue
        if not columns:
            notices.append(f'第{number}个表：未找到独立的指标列。')
            continue
        def identity(row):
            return _key(row[axis]), _dataset(row[condition_col]) if condition_col is not None else None
        if any(not identity(row)[0] or (condition_col is not None and not identity(row)[1]) for row in rows):
            blocked_roles.update(possible_roles)
            notices.append(f'第{number}个表：模型或数据集名称为空，未推测行归属。')
            continue
        grouped = Counter(identity(row) for row in rows)
        if parallel and models:
            task_table.update(eligible=True, axis=axis, dataset_col=condition_col, config=config)
        metric_count = Counter(metric for _, metric, _, _, _ in columns)
        start = len(candidates)
        eligible, pending = False, False
        for idx, metric, unit, valid_unit, basis in columns:
            col_no, header = idx + 1, head[idx]
            if basis == 'unclear':
                notices.append(f'第{number}个表 · 第{col_no}列：“{header}”未明确相对提升或百分点口径，未判定。')
                continue
            if not metric or metric in GENERIC:
                notices.append(f'第{number}个表 · 第{col_no}列：“{header}”未明确指标，未自动配对。')
                continue
            eligible = True
            for row_no, row in enumerate(rows, 2):
                group, value = row[axis], row[idx]
                group_key, dataset = identity(row)
                keys = (group_key + metric, group_key + '的' + metric)
                ids = sorted({i for key in keys for i in subjects.get((dataset, key), ())})
                relevant.update(i for key in keys for i in explicit.get(key, ()))
                bare_ids = {i for key in keys for i in subjects.get((None, key), ())} if dataset is not None else set()
                if bare_ids:
                    for i in bare_ids:
                        choice_counts[i] += 1
                        if len(missing[i]) < 8:
                            missing[i].append((number, row_no, col_no, row[condition_col]))
                        pending = True
                level = basis == 'level' and bool(models) and (metric, group_key) in wanted
                role = basis == 'level' and bool(models) and metric in role_metrics
                if not ids and not bare_ids:
                    unlinked.add((number, row_no, col_no))
                if not ids and not level and not role:
                    continue
                evidence = dict(table=number, row=row_no, column=col_no, section=section, group=group,
                                header=header, cell=value)
                if condition_col is not None:
                    evidence.update(dataset=row[condition_col], dataset_column=condition_col + 1)
                if config:
                    evidence['configuration'] = [dict(column=j+1, header=head[j], value=row[j], role=kind)
                                                 for j,kind in config.items()]
                if basis != 'level':
                    evidence['change_basis'] = basis
                scalar = _cell(value, unit) if valid_unit else None
                unique = grouped[group_key, dataset] == 1 and metric_count[metric] == 1
                if level:
                    levels[metric, group_key].append(dict(**evidence, scalar=scalar, unique=unique, dataset_key=dataset))
                if role:
                    candidate = _cell(value,unit,allow_unitless=True) if valid_unit else None
                    levels[metric, None].append(dict(**evidence, scalar=candidate, unique=unique, dataset_key=dataset))
                if ids:
                    candidates.append((ids, evidence, scalar, unique))
        if eligible and not pending and len(candidates) == start:
            no_subject.append(number)
    # A second plausible but unreadable table is not evidence that the remaining row pair is unique.
    for metric in blocked_roles:
        levels.pop((metric, None), None)
    derived, used, involved = derive_baselines(baselines, levels, notices)
    task_findings,task_used,task_tables_used = parallel_subtasks.compare(parallel,task_tables,_cell,notices)
    derived.extend(task_findings)
    derived.extend(compound)
    levels_found, recognized = conclusion_levels.compare(level_passages, selected, model_context, notices)
    existing = {f['claim_source']['start'] for f in derived if 'claim_source' in f}
    for f in levels_found:
        if f['claim_source']['start'] not in existing:
            derived.append(f)
            involved.add(f['table'])
            used.add((f['table'],f['row'],f['column']))
    used.update(task_used)
    involved.update(task_tables_used)
    if conclusion_passages is not None:
        scope['recognized'] += recognized
        scope['matched'] = sum('claim_source' in r for r in derived)
    summary['unlinked_cells'] = len(unlinked - used)
    for number in no_subject:
        if number not in involved:
            notices.append(f'第{number}个表：摘要中没有能按分组和指标唯一对应的声明。')
    occurrences = Counter(i for ids, *_ in candidates for i in ids)
    for i in sorted(relevant - occurrences.keys()):
        notices.append(f"摘要“{raw_claims[i]['evidence']}”：未找到相同数据集的对应单元格，不使用其他数据集替代。")
    if summary['tables']:
        for i in sorted(gain_claims - occurrences.keys() - missing.keys() - relevant):
            notices.append(f"摘要“{raw_claims[i]['evidence']}”：未找到口径相符的提升指标列，不用绝对水平或其他提升口径代替。")
    for i, choices in missing.items():
        locations = '；'.join(f'{ds}（第{t}个表第{r}行第{c}列）' for t,r,c,ds in choices)
        more = f'，共 {choice_counts[i]} 处' if choice_counts[i] > 8 else ''
        notices.append(f"摘要“{raw_claims[i]['evidence']}”未说明数据集，候选：{locations}{more}。未自动判定。")
    for ids, e, cell, unique_axes in candidates:
        where = f"第{e['table']}个表 · 第{e['row']}行第{e['column']}列"
        if any(i in missing for i in ids):
            continue
        if len(ids) != 1 or occurrences[ids[0]] != 1 or not unique_axes:
            notices.append(f"{where}：分组与指标有多个可能对应项，未判定。")
            continue
        claim = raw_claims[ids[0]]
        if not cell:
            notices.append(f"{where}：不是单位明确的单个数值，未计算差值。")
            continue
        a = {'unit': claim['normalized_unit'], 'value': claim['normalized_value']}
        status, label, msg, delta, _ = _classify_pair(a, cell, abs_tolerance=.02, relative_tolerance=.002, strict_units=True)
        if delta is None:
            notices.append(f"{where}：{msg}")
            continue
        findings.append({**e, 'abstract_value': claim['raw_value'], 'abstract_evidence': claim['evidence'],
                         'status': status, 'label': label, 'diff': delta,
                         'diff_unit': 'ms' if a['unit'] in MS_PER_UNIT else '个百分点' if a['unit'] in ('%', '百分点') else a['unit']})
        summary['matched'] += 1
        summary[status] += 1
    for finding in derived:
        findings.append(finding)
        summary['matched'] += 1
        summary[finding['status']] += 1
    blocked = {raw_claims[i]['start'] for i in missing.keys() | relevant | occurrences.keys()}
    extra = metric_layout.compare(selected, abstract, raw_claims, findings, notices, blocked)
    if extra:
        linked = {(f['table'],f['row'],f['column']) for f in extra}
        summary['unlinked_cells'] = len(unlinked - used - linked)
        matched_tables = {f['table'] for f in extra}
        for number in matched_tables:
            prefix = f'第{number}个表：'
            notices[:] = [n for n in notices if not (n.startswith(prefix) and
                ('首列“' in n or '摘要中没有能按分组和指标唯一对应的声明' in n))]
        for finding in extra:
            findings.append(finding)
            summary['matched'] += 1
            summary[finding['status']] += 1
    if len(notices) > 100:
        notices[100:] = [f'另有 {len(notices) - 100} 条待核对说明未展开，不计入一致项。']
    return result

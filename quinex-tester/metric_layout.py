"""Resolve scalar observations by their table axes, before looking at their values."""
from decimal import Decimal, localcontext
import re
import unicodedata

from candidate_extractors import SENTENCE


def key(text):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', text)).casefold()


ALIASES = {
    '准确率': ('准确率', 'accuracy'), '精确率': ('精确率', 'precision', '查准率'),
    '召回率': ('召回率', 'recall', '查全率'), 'f1': ('f1', 'f1值', 'f1-score', 'f1score'),
    'auc': ('auc',), 'loss': ('loss', '损失'), 'ssim': ('ssim',),
    'rmse': ('rmse',), 'mae': ('mae',), 'r2': ('r2',), 'psnr': ('psnr',), 'fid': ('fid',),
}
METRICS = {alias: m for m, names in ALIASES.items() for alias in names}
RATES = {'准确率', '精确率', '召回率', 'f1'}
META = {'备注', '说明', 'note', 'notes'}
MODELS = {'模型', '方法', '算法', '方案', 'model', 'method', '模型变体', '实验组', '模块', '配置', '模型配置'}
PROPOSED = r'(?:本文(?:提出的|所提的?)?(?:模型|方法|框架)|所提(?:模型|方法|框架))'
SPLITS = {'测试集': ('test', '测试集'), '验证集': ('validation', '验证集'), '训练集': ('train', '训练集')}
SCALAR = r'[-+]?\d{1,18}(?:\.\d{1,16})?'
READING = re.compile(rf'({SCALAR})(%|分|个|件|/\d{{1,4}})?$')
VALUE_VERB = re.compile(r'(?:约为|达到(?:了)?|等于|为|=)$')


def header(s):
    h = key(s)
    unit = '%' if h.endswith('(%)') else ''
    if unit:
        h = h[:-3]
    for split, names in SPLITS.items():
        for prefix in names:
            if h.startswith(prefix) and h[len(prefix):] in METRICS:
                return METRICS[h[len(prefix):]], split, unit
    return METRICS.get(h), '', unit


def side_column(label):
    return key(label) in META or header(label)[0] is not None


def model_name(s):
    return key(re.sub(r'^[①-⑳]\s*', '', s))


def primary_rows(names, entry):
    # A row is not the proposed model merely because it is last or scores highest.
    ctx = key(entry.get('before', '') + '。' + entry.get('after', ''))
    result = {n for n in names if n in {'完整模型', '完整方法', '本文方法', '本文模型', 'fullmodel', 'ours'}
              or re.search(r'(?:本文提出的|本文所提)' + re.escape(n) + r'(?:模型|方法|框架)', ctx)}
    if not result and '消融' in entry.get('caption', '') and '各模块' in ctx and '进一步加入' in ctx:
        terms = [set(re.split('[与+]', n)) for n in names]
        full = [i for i, s in enumerate(terms) if len(s) >= 3 and all(t < s for j,t in enumerate(terms) if i != j)]
        if (len(full) == 1 and all(n in ctx for n in names)
                and all(a < b for a,b in zip(sorted(terms,key=len),sorted(terms,key=len)[1:]))):
            result.add(names[full[0]])
    return result


def layout(entry):
    grid = entry.get('grid', [])
    if not grid:
        return
    h = list(map(key, grid[0]))
    axis = h[0]
    cols = [j for j in range(1,len(h)) if h[j] not in META]
    if not cols:
        return
    names = [model_name(row[0]) for row in grid[1:]]
    caption = key(entry.get('caption', ''))
    if axis in {'指标','指标名称','评价指标','评价维度','维度','metric'} and all(
            h[j] in {'值','数值','平均分','最高分','最低分','平均值','最大值','最小值'} for j in cols):
        return 'rows', names, cols, set()
    if axis not in MODELS | {'指标','评价指标','metric'}:
        return
    if all(header(n)[0] for n in names) and not any(header(h[j])[0] for j in cols):
        return 'transposed', names, cols, set()
    if axis not in MODELS:
        return
    primary = primary_rows(names, entry)
    if all(header(h[j])[0] for j in cols):
        return 'columns', names, cols, primary
    # Only a genuine table caption can supply the missing metric, not the chapter heading.
    m = re.search(r'\(([^()]+)\)$', caption)
    if m and m[1] in METRICS and not any(header(h[j])[0] for j in cols):
        return 'caption', names, cols, primary


def context_for(sentence, text, item):
    left = key(text[sentence.start():item['start']])
    right = text[item['number_end']:sentence.end()]
    tail = re.match(r'(\s*(?:[%％]|[/／]\s*[0-9０-９]{1,4}|分))?\s*(?=[，,。；;！？!?]|$)',right)
    if not tail or not item.get('source_value_locked') or item['statement_type'] != 'single_quantity':
        return
    clauses = left.split(',')
    verb = VALUE_VERB.search(clauses[-1])
    if not verb:
        return
    prefix = clauses[-1][:verb.start()]
    if re.search('提升|降低|增长|变化|差值|超过|不少于|不超过|并非|并未|未达到|未能|至少|至多',prefix):
        return
    return prefix, clauses[:-1], tail[1] or ''


def mention(label, prefix):
    return re.fullmatch(r'(?:其中|系统|其中系统)?' + re.escape(label) + r'(?:维度)?',prefix)


def row_value(entry, label, prefix, col):
    h = list(map(key,entry['grid'][0]))
    if not mention(label, prefix) and not mention(label+h[col],prefix):
        return False
    return (h[col] in {'值','数值'} or prefix.endswith(h[col])
            or h[col] == '平均分' and '平均分' in key(entry.get('caption',''))
            and not any(s in prefix for s in ('最低','最高')))


def subject(prefix, prev, names, primary):
    def identify(s):
        for n in names:
            if s == n:
                return {n}
        if re.fullmatch(PROPOSED,s):
            return primary
        return set()
    if prefix:
        return identify(prefix)
    # Inherit only across an uninterrupted list of scalar results for the same subject.
    for part in reversed(prev):
        m = re.fullmatch(r'(.+?)的(?:'+'|'.join(map(re.escape,METRICS))+rf')(?:达到|为|=){SCALAR}%?',part)
        if m:
            return identify(m[1])
        if not re.fullmatch(r'(?:'+'|'.join(map(re.escape,METRICS))+rf')(?:达到|为|=){SCALAR}%?',part):
            break
    return set()


def column_refs(plan, entry, prefix, prev):
    kind, names, cols, primary = plan
    h = list(map(key,entry['grid'][0]))
    if kind == 'rows':
        for i,n in enumerate(names,1):
            for j in cols:
                if row_value(entry,n,prefix,j):
                    yield i,j,n,''
        return
    for alias in sorted(METRICS,key=len,reverse=True):
        if prefix.endswith(alias):
            break
    else:
        return
    metric = METRICS[alias]
    lead = prefix[:-len(alias)].removesuffix('的')
    if kind == 'transposed':
        for i,n in enumerate(names,1):
            if header(n)[0] == metric and not header(n)[1]:
                for j in cols:
                    if lead == h[j]:
                        yield i,j,metric,header(n)[2]
        return
    split = re.search(r'在(.+?)(?:上取得|上)$',lead)
    site = split[1] if split else ''
    owner = lead[:split.start()] if split else lead
    owners = subject(owner,prev,names,primary)
    if not owners and kind == 'caption' and not owner and prev:
        prior = re.fullmatch(r'('+PROPOSED+r')在[^,]+数据集上(?:取得)?的'+re.escape(alias)+rf'(?:为|达到){SCALAR}%?',prev[-1])
        if prior:
            owners = primary
    if len(owners) != 1:
        return
    for j in cols:
        if kind == 'caption':
            caption_metric = key(entry['caption']).rsplit('(',1)[1][:-1]
            dataset = site.removesuffix('数据集')
            # A suffixed name is accepted only when used explicitly for this dataset in the table discussion.
            if (METRICS[caption_metric] != metric or not dataset or not site.endswith('数据集') or
                    not (dataset == h[j] or dataset == h[j]+'-bench' and dataset+'数据集' in key(entry.get('after',''))
                         and dataset not in h)):
                continue
            unit = ''
        else:
            m,s,unit = header(h[j])
            if m != metric or s != site:
                continue
        for i,n in enumerate(names,1):
            if n in owners:
                yield i,j,metric,unit


def classify(entry, pos, metric, unit, kind, raw, suffix):
    i,j = pos
    grid = entry['grid']
    m = READING.fullmatch(key(grid[i][j]))
    if not m or not READING.fullmatch(raw+suffix):
        return
    cell_unit = m[2] or unit
    if metric == '物品数':
        as_count = lambda u: '个' if u in ('个','件') else u
        cell_unit,unit,suffix = map(as_count,(cell_unit,unit,suffix))
        if unit and m[2] and unit != as_count(m[2]):
            return
    elif unit and m[2] and unit != m[2]:
        return
    if suffix.startswith('/') and kind == 'rows' and not cell_unit and key(grid[0][j]) == '平均分':
        # A statistic header does not establish the score scale. Require a nearby explicit scale for this dimension.
        label = re.escape(key(grid[i][0]))
        scales = re.findall(label+r'平均分[^。；/]{0,12}?\d+(?:\.\d+)?(/\d+)',key(entry.get('before','')))
        if set(scales) == {suffix}:
            cell_unit = suffix
    if not cell_unit and suffix == '%' and metric in RATES:
        peers = (grid[i][1:] if kind == 'transposed' else [r[j] for r in grid[1:]])
        if all(re.fullmatch(SCALAR,key(v)) and 1 < Decimal(key(v)) <= 100 for v in peers):
            cell_unit = '%'
    if suffix != (cell_unit or ''):
        return
    a,b = Decimal(raw),Decimal(m[1])
    if metric in RATES | {'auc'} and not suffix and not (0 <= a <= 1 and 0 <= b <= 1):
        return
    with localcontext() as ctx:
        ctx.prec = 64
        d = b-a
    status,label = 'exact_match','一致'
    if d:
        with localcontext() as ctx:
            ctx.prec = 64
            quantum = Decimal(1).scaleb(a.as_tuple().exponent)
            if a and b and a*b > 0 and b.as_tuple().exponent < a.as_tuple().exponent and abs(d) < quantum/2:
                status,label = 'rounded_match','按报告精度一致'
            elif abs(d) == quantum/2 and b.as_tuple().exponent < a.as_tuple().exponent:
                return
            elif abs(d) <= Decimal('.02') or a and abs(d/a) <= Decimal('.002'):
                status,label = 'near_mismatch','轻微差异'
            else:
                status,label = 'numeric_mismatch','数值不一致'
    return status,label,float(d)


def competing(entry, metric):
    grid = entry.get('grid', [])
    if not grid:
        return False
    labels = grid[0] + [row[0] for row in grid[1:]]
    return any(header(v)[0] == metric or key(v) == metric for v in labels)


def compare(selected, text, items, existing, notices, blocked):
    plans, unknown = [], []
    for entry, section in selected:
        p = layout(entry)
        if p and p[0] == 'caption':
            ctx = key('。'.join([text,entry.get('before',''),entry.get('after',''),entry.get('caption','')]))
            if any(not re.search(re.escape(key(entry['grid'][0][j])) + r'(?:-bench)?数据集',ctx) for j in p[2]):
                p = None
        if p:
            plans.append((entry,section,p))
        else:
            unknown.append(entry)
    if not plans:
        return []
    out = []
    for sentence in SENTENCE.finditer(text):
        for c in (x for x in items if sentence.start() <= x['start'] < sentence.end()):
            refs = []
            context = context_for(sentence,text,c)
            if not context:
                continue
            lead,prev,original_suffix = context
            suffix = key(original_suffix)
            if c['start'] in blocked or any(re.search(
                    r'假设|预计|目标为|未达|并非|不是|尚未|(?:在|对于).*(?:数据集|集上|条件下|场景下)|对照组中|实验组中',part)
                    and not re.fullmatch(PROPOSED+r'在[^,]+数据集上(?:取得)?的[^,]+(?:为|达到)'+SCALAR+'%?',part)
                    for part in prev):
                continue
            for e,section,p in plans:
                refs.extend((e,section,p[0],i,j,metric,unit) for i,j,metric,unit in column_refs(p,e,lead,prev))
            if not refs:
                continue
            if len(refs) != 1:
                notices.append(f'摘要“{c["evidence"]}”：多个行列或表格符合该声明，未按数值挑选。')
                continue
            e,section,kind,i,j,metric,unit = refs[0]
            if any(competing(other,metric) for other in unknown):
                notices.append(f'摘要“{c["evidence"]}”：另一结果表也含该指标但条件未解析，不能确认唯一证据。')
                continue
            if any(f.get('abstract_evidence') == c['evidence'] and
                   (f.get('claim_offset') == c['start'] or f.get('abstract_value') == c['raw_value']) for f in existing):
                continue
            raw = key(text[c['start']:c['number_end']])
            if not re.fullmatch(SCALAR,raw):
                continue
            result = classify(e,(i,j),metric,unit,kind,raw,suffix)
            if result:
                status,label,diff = result
                grid = e['grid']
                out.append(dict(table=e['table'],section=section,row=i+1,column=j+1,group=grid[i][0],
                    header=grid[0][j],cell=grid[i][j],layout_kind=kind,metric=metric,caption=e.get('caption',''),
                    abstract_value=text[c['start']:c['number_end']]+original_suffix,
                    abstract_evidence=c['evidence'],
                    claim_offset=c['start'],status=status,label=label,diff=diff,
                    diff_unit='个百分点' if suffix=='%' else '分' if suffix.startswith('/') else suffix))
    return out

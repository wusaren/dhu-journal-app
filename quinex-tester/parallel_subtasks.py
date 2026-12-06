"""Bind an ordered list of abstract claims to named subtask columns in one results table."""
from decimal import DecimalException, localcontext
from fractions import Fraction
import re
import unicodedata

from baseline_comparison import _calculate, _compare_reported, _decimal, _rounding_can_explain
from candidate_extractors import SENTENCE


def compact(text):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', text))


INTRO = re.compile(r'(?:(?:基于([^,，]{1,40})数据集的)?(?:实验|测试)结果(?:表明|显示),)?'
                   r'(?:最终(?:优化后|改进后)?的?|完整)模型在(.{2,120}?)([二两三四五六七2-7])个子?任务上'
                   r'的(测试|训练|验证)?(准确率|召回率|精确率|识别率)分别(?:达到|达到了|为)')
CHANGE = re.compile(r',(?:较|比|相较于)(?:基线|原始)模型分别(提升|提高|下降|降低)(?:了)?')
SEP = {'、', ',', '和', '与', '及'}
COUNT = dict(zip('二两三四五六七', [2,2,3,4,5,6,7]))


def requests(text, claims, notices):
    output = []
    for sentence in SENTENCE.finditer(text):
        if '分别' not in sentence[0] or '任务' not in sentence[0]:
            continue
        # Unitless items remain raw: a trailing shared unit belongs to the list, not to the source span.
        items = [c for c in claims if sentence.start() <= c['start'] < c['end'] <= sentence.end()
                 and c.get('statement_type') == 'single_quantity' and c.get('source_value_locked')
                 and text[c['start']:c['end']] == c['raw_value']]
        for k, first in enumerate(items):
            prefix = compact(text[sentence.start():first['start']])
            intro = INTRO.fullmatch(prefix)
            if intro:
                break
        else:
            continue
        tasks = re.split('[、,和与及]', intro[2])
        n = COUNT.get(intro[3]) or int(intro[3])
        rest = items[k:]
        def separators(seq):
            return all(compact(text[a['end']:b['start']]) in SEP for a,b in zip(seq,seq[1:]))
        def warn():
            notices.append('并列子任务：任务名、数值数量、单位或比较口径不唯一，未按顺序猜测。')
        if (len(tasks)!=n or len(set(tasks))!=n or not all(re.fullmatch(r'[\w-]{1,24}', t) for t in tasks)
                or len(rest)<n or not separators(rest[:n]) or any(c['normalized_unit']!='%' for c in rest[:n])):
            warn()
            continue
        levels = rest[:n]
        changes = rest[n:]
        tail = compact(text[rest[-1]['end']:sentence.end()]).rstrip('。；！？')
        if tail and not re.fullmatch(r',(?:同时|并且|且|并)[^,、\d]{1,80}', tail):
            warn()
            continue
        direction = None
        if changes:
            change = CHANGE.fullmatch(compact(text[levels[-1]['end']:changes[0]['start']]))
            if (not change or len(changes)!=n or not separators(changes)
                    or changes[-1]['normalized_unit']!='百分点'
                    or any(c['normalized_unit'] not in ('', '百分点') or c['normalized_value']<0 for c in changes)):
                warn()
                continue
            direction = change[1] in ('下降','降低')
        output.append(dict(tasks=tasks, metric=intro[5], split=intro[4], dataset=intro[1],
                           levels=levels, changes=changes, decrease=direction))
    return output


def _aliases(task, metric, split):
    short = re.sub(r'(?:识别|分类|检测)$', '', task)
    stems = {task, short} - {''}
    return {s+q+metric for s in stems for q in {'', split or ''}}


def _rows(t, r):
    grid, axis = t['entry']['grid'], t['axis']
    rows = list(range(1,len(grid)))
    if t['dataset_col'] is not None:
        d = t['dataset_col']
        if not r['dataset']:
            raise ValueError('表区分数据集，声明未指定')
        rows = [i for i in rows if compact(grid[i][d]).removesuffix('数据集') == r['dataset']]
    names = [compact(grid[i][axis]) for i in rows]
    if not names or len(set(names)) != len(names):
        raise ValueError('模型行或实验配置不唯一')
    bases = [i for i,s in zip(rows,names) if s in ('基线','基线模型','原始模型','Baseline')]
    finals = [i for i,s in zip(rows,names) if s in ('最终模型','完整模型','最终优化模型')]
    if len(bases)!=1 or len(finals)>1:
        raise ValueError('无法唯一定位基线或最终模型')
    if finals:
        return bases[0], finals[0], '按明确的基线与最终模型行名定位'
    entry = t['entry']
    caption, before = compact(entry.get('caption','')), compact(entry.get('before',''))
    number = re.match(r'表\d+(?:[-.]\d+)*', caption)
    if (len(rows)<3 or rows[0]!=bases[0] or not all(re.fullmatch(r'\+[^+].*', s) for s in names[1:])
            or '阶段' not in caption or not number or not re.search(re.escape(number[0])+r'(?![\d.-])',before)
            or not re.search(r'(?:递进式改进|逐阶段累加|逐阶段叠加|逐步叠加)',before)
            or re.search(r'非递进|不是|并非|不叠加|不累加|各阶段独立|独立消融',before)):
        raise ValueError('未证实各阶段按顺序累加，不能把最后一行当作最终模型')
    after = compact(entry.get('after',''))
    def step(name):
        return re.search(re.escape(name[1:])+r'(?:注意力机制|模块|策略|方法)?(?:引入|加入|添加)(?:之)?后',after)
    first, last = step(names[1]), step(names[-1])
    if not first or not last or first.start()>=last.start():
        raise ValueError('阶段行的顺序未得到表后实验说明的印证')
    return rows[0],rows[-1],f'{entry["caption"]}；表前说明逐阶段改进，基线后各行以 + 标记'


UNSIGNED = r'\d+(?:\.\d+)?'


def _calibration(t, col, task, metric, b, f, read):
    """Calibrate using a *different* transition from the one under test, never the claimed final values."""
    grid = t['entry']['grid']
    unit = t['headers'][col][1]
    left, right = (read(grid[i][col],unit,allow_unitless=True) for i in (f,b))
    if not left or not right or left['unit'] != right['unit'] or left['unit'] not in ('%', None):
        raise ValueError('基线与最终行不是同单位的单值')
    a, z = (_decimal(s['number']) for s in (left,right))
    if left['unit']=='%':
        factor, note = 1, '采用指标单元格或表头明确标注的百分比单位'
    else:
        if t['dataset_col'] is not None or not (b < b+1 < f):
            raise ValueError('未找到独立于摘要的百分比刻度依据')
        mid = read(grid[b+1][col],unit,allow_unitless=True)
        if not mid or mid['unit'] is not None:
            raise ValueError('无法读取独立中间阶段的原始指标')
        form = (re.escape(task)+r'(?:的)?(?P<metric>'+re.escape(metric)+r')?从(?P<old>'+UNSIGNED+
                r')(?P<direction>上升到|提升至|下降到|降低至)(?P<new>'+UNSIGNED+
                r'),(?P<verb>增长|提高|提升|降低|下降)了?(?P<gain>'+UNSIGNED+r')个百分点')
        text = compact(t['entry'].get('after',''))
        hits = list(re.finditer(r'(?:^|[。；;,])('+form+r')(?=[。；;,]|$)',text))
        if len(hits)!=1:
            raise ValueError('没有唯一的表后子任务刻度说明')
        m = hits[0]
        if not m['metric']:
            # A semicolon can carry the metric across siblings, not across a new sentence or another metric.
            prefix = re.split(r'[。！？]',text[:m.start(1)])[-1]
            earlier = re.findall(r'([\u4e00-\u9fff]{1,8}率)从\d',prefix)
            if not prefix.endswith(';') or not earlier or not earlier[-1].endswith(metric):
                raise ValueError('独立阶段说明未明确同一指标')
        if _decimal(m['old'])!=z or _decimal(m['new'])!=_decimal(mid['number']):
            raise ValueError('表后的独立阶段说明与表格原值不符')
        difference = _decimal(m['new'])-_decimal(m['old'])
        factors = [k for k in (1,100) if difference and abs(difference)*k==_decimal(m['gain'])
                   and (difference>0)==(m['direction'] in ('上升到','提升至'))==(m['verb'] in ('增长','提高','提升'))]
        if len(factors)!=1:
            raise ValueError('独立阶段的百分点差不能唯一确定刻度')
        factor, note = factors[0], f'据表后“{m[1]}”，表值乘 {factors[0]} 换算为百分数'
    def scale(n):
        if not 0<=n*factor<=100:
            raise ValueError('归一化指标超出百分比范围')
        return dict(scalar=dict(number=str(n*factor),unit='%',half_step=Fraction(10)**n.as_tuple().exponent*factor/2))
    return scale(a),scale(z),note


def compare(groups, tables, read, notices):
    findings, used, involved = [],set(),set()
    for r in groups:
        aliases = [_aliases(task,r['metric'],r['split']) for task in r['tasks']]
        options = []
        for t in tables:
            matches = [[i for i,(h,_,_) in enumerate(t['headers']) if h in names] for names in aliases]
            if all(matches):
                options.append((t,matches))
        if len(options)!=1:
            notices.append('并列子任务：没有唯一包含全部任务指标的结果表，未自动判定。')
            continue
        t,matches = options[0]
        entry = t['entry']
        involved.add(entry['table'])
        cols = [m[0] for m in matches]
        try:
            if (not t.get('eligible') or any(len(m)!=1 for m in matches) or len(set(cols))!=len(cols)
                    or not all(t['headers'][i][2] for i in cols)):
                raise ValueError('列名、列单位或实验条件不明确')
            caption=compact(entry.get('caption',''))
            splits=set(re.findall(r'(训练|验证|测试)(?:集|结果|准确率|召回率|识别率|精确率)',caption))
            if splits and splits!={r['split']}:
                raise ValueError('表题中的实验划分与声明不一致或不唯一')
            b,f,why = _rows(t,r)
            grid = entry['grid']
            if any(kind=='experiment' and (not grid[b][j].strip() or grid[b][j]!=grid[f][j])
                   for j,kind in t['config'].items()):
                raise ValueError('两行实验配置不同或为空')
        except ValueError as exc:
            notices.append(f'并列子任务：{exc}。')
            continue
        def configuration(idx):
            return [dict(column=j+1,header=grid[0][j],value=grid[idx][j],role=kind) for j,kind in t['config'].items()]
        for i,(task,col) in enumerate(zip(r['tasks'],cols)):
            try:
                with localcontext() as ctx:
                    ctx.prec=110
                    target,base,note = _calibration(t,col,task,r['metric'],b,f,read)
                    for gain in (False,True) if r['changes'] else (False,):
                        c = (r['changes'] if gain else r['levels'])[i]
                        req = dict(basis='points',decrease=r['decrease'])
                        value = Fraction(_decimal(target['scalar']['number']))
                        if gain:
                            value,formula,_ = _calculate(target,base,req)
                        status,label,diff,precision = _compare_reported(c,value)
                        if gain and status.endswith('mismatch') and _rounding_can_explain(target,base,req,c):
                            raise ValueError('表中数值的显示精度不足以判错')
                        if not gain and status.endswith('mismatch'):
                            stated = _decimal(compact(c['raw_value'][:c['number_end']-c['start']]).replace(',','').replace('−','-'))
                            slack = target['scalar']['half_step'] + Fraction(10)**stated.as_tuple().exponent/2
                            if abs(value-Fraction(stated))<=slack:
                                raise ValueError('报告水平可能受显示精度影响，未判为不一致')
                        finding = dict(table=entry['table'],row=f+1,column=col+1,section=t['section'],
                            group=grid[f][t['axis']],header=grid[0][col],cell=grid[f][col],abstract_value=c['raw_value'],
                            claim_offset=c['start'],abstract_evidence=c['evidence'],status=status,label=label,diff=diff,
                            diff_unit='个百分点',subtask_evidence=f'{task} → {grid[0][col]}；{why}。{note}。')
                        if t['config']:
                            finding['configuration']=configuration(f)
                        if t['dataset_col'] is not None:
                            j=t['dataset_col']
                            finding.update(dataset=grid[f][j],dataset_column=j+1)
                        if gain:
                            finding.update(change_basis='points',baseline_comparison=dict(group=grid[b][t['axis']],
                                row=b+1,column=col+1,cell=grid[b][col],derived=float(value),formula=formula,
                                calculation_unit='%',direction='decrease' if r['decrease'] else 'increase',
                                claim_offset=c['start']))
                            if not c['normalized_unit']:
                                finding['inherited_unit']='个百分点'
                                finding['subtask_evidence']+=' 增幅沿用同一并列清单末尾的单位“百分点”。'
                            if t['config']:
                                finding['baseline_comparison']['configuration']=configuration(b)
                            if precision:
                                finding['baseline_comparison']['reporting_precision']=precision
                            used.add((entry['table'],b+1,col+1))
                        findings.append(finding)
                        used.add((entry['table'],f+1,col+1))
            except (ValueError,DecimalException,OverflowError) as exc:
                notices.append(f'{task}：{exc}，未对缺少依据的声明作判定。')
    return findings,used,involved

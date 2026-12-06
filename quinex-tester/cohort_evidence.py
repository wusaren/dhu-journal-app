"""Corroborate an omitted subject in a sequence-average report using a second measured outcome."""
from decimal import Decimal
import re

from metric_layout import RATES, SCALAR, key, model_name


DATASET_ID = re.compile(r'[a-z0-9][a-z0-9_.-]*数据集')
POPULATION = (r'(?:在|于)(?:(?P<site>[\w.-]{1,32}?数据集)(?:的|中)?)?'
              r'(?:总计|共计|共)?(?P<count>\d+)条测试序列(?:当中|中|上)')
ITEM_MEAN = (r'[,，]?(?:平均(?:成功)?放置(?:了)?(?P<verb>'+SCALAR+r')(?:个|件)物品'
             r'|平均(?:放置物品数(?:量)?|物品放置数(?:量)?)(?:是|为)(?P<noun>'+SCALAR+r')(?:个|件))')
OUTCOME = r'(?P<label>[a-z\u4e00-\u9fff][\w-]{0,18}?)(?:能够达到|达到了?|为|是|=)(?P<anchor>'+SCALAR+r')%'
PAIR = re.compile(POPULATION+ITEM_MEAN+r','+OUTCOME)
NAMED = re.compile(POPULATION+r',?平均'+OUTCOME)
TOPIC = re.compile(r'(?:(?:其[一二三]|首先|其次),)?(?P<name>[\w.+-]{2,48}?(?:方法|模型|方案))'
                   r'(?:成功|实现|采用|完成|用于|是)')
BLOCK = re.compile(r'并非|并未|未达到|假设|预计|预期|若|如果|假如|可能|另一|改用|切换到|混合使用|中位数|加权平均|剔除|子集|不成立|无效|更正')
TOTAL = re.compile(r'测试集(?:中)?(?:一共有|总计|共有|共含|包含|共)(\d+)条(?:物品|样本|测试)?序列')


def topic_matches(previous, labels, model, rows):
    if not previous:
        return False
    lead = previous[-1]
    if re.match(r'(?:该系统|系统|该方法)(?:完全|依据|采用|使用|通过)',lead):
        if len(previous)<2 or re.search(r'模型|算法|数据集|基线|改为|对比|测试|训练|序列',lead):
            return False
        lead = previous[-2]
    if any(BLOCK.search(s) or re.search(r'相比|相较|替换|对照组|而非',s) for s in previous):
        return False
    m = TOPIC.match(lead)
    if not m:
        return False
    name = m['name']
    if name in labels:
        valid = set(labels[name]) == {model}
    else:
        # A family description is not a row alias. It only admits a candidate passage;
        # identity must still be independently confirmed by the named companion outcome.
        family = re.fullmatch(r'([\w-]{2,24}?)(?:扩展|系列)(?:方法|模型|方案)',name)
        valid = family and any(family[1] in alias and model in ids for alias,ids in labels.items())
    competitors = set(rows)-{model}
    rival_names = competitors | {s for s,ids in labels.items() if competitors.intersection(ids)}
    return valid and not any(n in clause for n in rival_names for clause in previous)


def population_evidence(texts, site, count):
    totals = {}
    for loc,t in texts:
        for m in TOTAL.finditer(t):
            left = t[max(0,m.start()-400):m.start()]
            if BLOCK.search(re.split(r'[。；;]',left)[-1]):
                continue
            declared = re.search(r'(?:测试(?:所)?(?:使用|采用)(?:的)?(?:是)?|测试集(?:为|选用))'
                                 +re.escape(site),left)
            if (not declared or set(DATASET_ID.findall(left[declared.start():]))!={site}
                    or re.search(r'另一个?数据集|外部数据集|新数据集|子集|划分为|更换数据集',left[declared.start():])):
                continue
            totals[m[1]] = f'{loc}：{declared[0]}；{m[0]}'
    return totals.get(count) if len(totals)==1 else None


def item_mean_proof(context, grid, cols, row, target_col, owner, labels, site, count, metrics):
    """The row is already fixed by model/condition. Never use the claimed item count to choose it."""
    if not count or not site.endswith('数据集') or not DATASET_ID.fullmatch(site):
        return None
    rows = [model_name(r[0]) for r in grid[1:]]
    model = rows[row-1]
    aliases = {k for k,ids in labels.items() if set(ids)=={model}}
    if owner not in aliases and owner!=model:
        return None
    aliases.add(model)
    known = aliases | {k for k,ids in labels.items() if set(ids).intersection(rows)} | set(rows)
    names = re.compile(r'(?:^|[:,])(?:其中)?('+'|'.join(re.escape(n) for n in sorted(known,key=len,reverse=True))+r')(?=在|于)')
    texts = [(loc, key(block.replace('\n','。'))) for loc,part in context
             for block in re.split(r'\n\s*\n',part) if block.strip()]
    datasets = set(DATASET_ID.findall('。'.join(t for _,t in texts)))
    population = population_evidence(texts,site,count)
    if not population:
        return None

    def scoped(match):
        return match['count']==count and (match['site']==site if match['site'] else datasets=={site})

    references, rivals, means = {}, set(), []
    for loc,t in texts:
        sentences = re.split('[。！？；;!?]+',t)
        for idx,s in enumerate(sentences):
            if not s or BLOCK.search(s):
                continue
            for name in names.finditer(s):
                m = NAMED.match(s,name.end())
                if m and scoped(m) and (not s[m.end():] or s[m.end()]==','):
                    metric = metrics.get(m['label'])
                    if metric:
                        if name[1] not in aliases:
                            rivals.add((metric,Decimal(m['anchor'])))
                            continue
                        refs = references.setdefault(metric,{})
                        refs[Decimal(m['anchor'])] = f'{loc}：{s[name.start():m.end()].lstrip(",")}'
            m = PAIR.fullmatch(s)
            if m and scoped(m) and topic_matches(sentences[max(0,idx-2):idx],labels,model,rows):
                metric = metrics.get(m['label'])
                if metric:
                    means.append((metric,m['anchor'],Decimal(m['verb'] or m['noun']),f'{loc}：{s}'))

    matches = []
    for metric,raw,reported,source in means:
        if metric not in RATES | {'空间利用率'} or reported < 0:
            continue
        choices = [j for j,c in enumerate(cols,1) if c and c[0]==metric and c[1] in ('',site) and c[3]=='%']
        anchor = Decimal(raw)
        if (len(choices)!=1 or set(references.get(metric,{}))!={anchor} or (metric,anchor) in rivals
                or any(o==metric and Decimal(v)!=anchor for o,v,_,_ in means)):
            continue
        col = choices[0]
        peers = [key(r[col]).removesuffix('%') for r in grid[1:]]
        if not all(re.fullmatch(SCALAR,v) and 0<=Decimal(v)<=100 for v in peers) or Decimal(peers[row-1])!=anchor:
            continue
        half = Decimal(1).scaleb(anchor.as_tuple().exponent)/2
        if any(abs(Decimal(v)-anchor)<=half for i,v in enumerate(peers,1) if i!=row):
            continue
        matches.append((reported,source,references[metric][anchor],col))
    if not matches:
        return None
    # Only now cross-check the independent prose and the already selected table cell.
    cell = re.fullmatch(r'('+SCALAR+r')(?:个|件)?',key(grid[row][target_col]))
    if not cell or {m[0] for m in matches}!={Decimal(cell[1])}:
        return None
    _,source,reference,col = matches[0]
    return (f'{population}；{source}；{reference}。同一批序列的辅助指标“{grid[0][col]}”'
            f'与已定位的 {grid[row][0]} 行相符，且能与其他行区分。')

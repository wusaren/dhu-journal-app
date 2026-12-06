"""Read measured levels in a terminal conclusion, using named rows and explicit experiment scope."""
from collections import defaultdict
from dataclasses import dataclass
import re

from candidate_extractors import SENTENCE
from cohort_evidence import item_mean_proof
from metric_layout import ALIASES, META, MODELS, SCALAR, classify, key, model_name


METRICS = {alias: metric for metric,names in ALIASES.items() for alias in names}
METRICS.update({'空间利用率':'空间利用率', '物品放置数':'物品数', '物品放置数量':'物品数',
                '放置物品数量':'物品数', '放置物品数':'物品数'})
METRIC = '|'.join(map(re.escape, sorted(METRICS,key=len,reverse=True)))
NAME = r'[\w.\-+]{1,64}?'
SITE = r'(?:[\w.\-]{1,40}?数据集|(?:[\w-]{0,24}?)(?:测试集|训练集|验证集))'
SAMPLE = r'(?:的(?P<count>[0-9]+)条(?:测试)?序列(?:中|上))?'
EXPERIMENT = re.compile(rf'(?P<name>{NAME})(?:在|于)(?P<site>{SITE}){SAMPLE}(?:上|中)?(?:取得了?|获得了?|达到)?[,]?')
REPLICATION = re.compile(rf'在(?P<site>{SITE})上的复现结果\(')
READ = re.compile(rf'(?P<mean>平均)?(?P<metric>{METRIC})(?:为|是|达到|=)?(?P<n>{SCALAR})(?P<u>%|个|件)?')
COMP = re.compile(rf'(?P<name>{NAME})\(')
ALIAS = re.compile(r'(?:^|[。；;:：，,\n])(?:本文采用的|本文所用的)?'
                   r'(?P<label>[\w.\-+]{2,60})\((?P<id>[a-z][a-z0-9_.+\-]{1,46})\)')
REPRO = re.compile(r'^,?(?:也就是|即|是)(?:本文|第[一二三四五六七八九十\d]+章)?(?:中)?(?:所)?复现的[^。；,]{1,42}')
UNSAFE = re.compile(r'未能|尚未|取消|假设|预计|预期|可能|如果|并非|不在|没有|未来|目标为')


def supports(grid):
    return bool(grid and key(grid[0][0]) in MODELS)


def named(s):
    return key(s).removesuffix('模型') if s != '模型' else s


@dataclass
class Fact:
    owner: str
    metric: str
    mean: bool
    suffix: str
    raw: str
    start: int
    end: int


def statements(body, items):
    spans = {(c['start'],c['number_end']) for c in items if c['source_value_locked']}
    for sentence in SENTENCE.finditer(body):
        orig = sentence.group()
        normalized, offsets = [], []
        for i,ch in enumerate(orig):
            for letter in key(ch):
                normalized.append(letter)
                offsets.append(i + sentence.start())
        s = ''.join(normalized)
        s0 = re.match(r'(?:实验|研究|测试)?结果(?:显示|表明)[:,]',s)
        begin = s0.end() if s0 else 0
        if UNSAFE.search(s):
            continue
        rep = REPLICATION.match(s,begin)
        intro = rep or EXPERIMENT.match(s,begin)
        if not intro:
            continue
        owner = '@replication' if rep else intro['name']
        if re.search(r'相比|相较|大于|小于|[和与]|优于',owner):
            continue
        pos = intro.end()
        facts = []
        while (m := READ.match(s,pos)):
            stop = m.end()
            if not re.match(r'(?:[。、,)]|$|的(?:最优|最佳)性能)',s[stop:]):
                break
            a,b = offsets[m.start('n')],offsets[m.end('n')-1]+1
            if (a,b) not in spans:
                break
            end = offsets[stop-1]+1
            facts.append(Fact(owner,METRICS[m['metric']],bool(m['mean']),m['u'] or '',body[a:b],a,end))
            if rep and (not s[stop:].startswith(')') or not re.match(r'\)(?:与[^,。]{1,24}一致|[。，,]|$)',s[stop:])):
                facts.clear()
                break
            closed = s[stop:stop+1] == ')'
            if closed and not rep:
                stop += 1
            nxt = re.match(r'(?:的(?:最优|最佳)性能)?[,、](?:超越|优于)|和(?=[\w.-]+\()',s[stop:])
            if nxt and (other := COMP.match(s,stop+nxt.end())):
                owner,pos = other['name'],other.end()
                continue
            if closed or s[stop:stop+1] not in ('、',','):
                break
            pos = stop+1
        if facts:
            yield orig.strip(),intro['site'],None if rep else intro['count'],facts


def aliases(context):
    bindings = defaultdict(dict)
    for loc,part in context:
        s = key(part.replace('\n','。'))
        for m in ALIAS.finditer(s):
            if UNSAFE.search(m['label']):
                continue
            proof = f'{loc}：{m["label"]}（{m["id"]}）'
            bindings[named(m['label'])][m['id']] = proof
            if (role := REPRO.match(s[m.end():])):
                bindings['@replication'][m['id']] = proof + role[0]
    return bindings


def column(h):
    h = key(h)
    unit = re.search(r'\((%|个|件)\)$',h)
    base = h[:unit.start()] if unit else h
    m = re.fullmatch(rf'(?P<site>(?:[\w.-]{{0,28}}?(?:测试集|全集|训练集|验证集|数据集))?)(?P<avg>平均)?(?P<metric>{METRIC})',base)
    if m:
        return METRICS[m['metric']],m['site'],bool(m['avg']),unit[1] if unit else ''


def conditions(site,count,col_site,caption):
    if not caption:
        return False
    if count:
        counts = set(re.findall(r'(\d+)条(?:测试)?序列',caption))
        if counts != {count}:
            return False
    elif re.search(r'\d+条(?:测试)?序列',caption) and not site.endswith('数据集'):
        return False
    if site.endswith('数据集'):
        tag = re.escape(site)
        ids = set(re.findall(r'([a-z0-9][a-z0-9_.-]*)数据集',caption))
        if len(ids)>1 and col_site != site:
            return False
        return (not col_site or col_site == site) and bool(re.search(r'(?<![a-z0-9_.-])'+tag,caption))
    for split in ['测试集','训练集','验证集']:
        if site.endswith(split):
            modifier = site[:-len(split)]
            if col_site and not col_site.endswith(split):
                return False
            if col_site not in ('',split,site):
                return False
            splits = {s for s in ('训练集','验证集','测试集','全集') if s in caption}
            if splits and (split not in splits or not col_site and len(splits)>1):
                return False
            if modifier and col_site != site and modifier+'数据集' not in caption:
                return False
            return bool(col_site or split in caption)
    return False


def mean_proof(fact, metric, site, count, heading, context):
    if not fact.mean or heading:
        return ''
    if not count or fact.owner.startswith('@'):
        return None
    # A number of test sequences alone does not establish an arithmetic mean.
    names = '|'.join(re.escape(a) for a,v in METRICS.items() if v == metric)
    datasets = set(re.findall(r'[a-z0-9][a-z0-9_.-]*数据集',key('。'.join(s for _,s in context))))
    explicit = re.escape(site)+'的'
    qualifier = '(?:'+explicit+')?' if datasets == {site} else explicit
    rx = re.compile(r'(?:^|[。,:；])(?:其中)?'+re.escape(fact.owner)+r'(?:于|在)'+qualifier
                    + re.escape(count)+r'条(?:测试)?序列(?:中|上|当中)[,]?平均(?:'+names+r')')
    for loc,s in context:
        if m := rx.search(key(s)):
            return f'{loc}：{m[0]}'
    return None


def compare(passages, selected, context, notices):
    if not passages:
        return [],0
    models = []
    for e,title in selected:
        if not supports(e.get('grid')):
            continue
        around = list((context or {}).get(e['table'],()))
        around += [(loc,e[k]) for k,loc in [('before','表前'),('after','表后')] if e.get(k)]
        models.append((e,title,around,aliases(around)))
    findings, recognized = [], 0
    for heading,base,body,items in passages:
        for sentence,site,count,facts in statements(body,items):
            recognized += len(facts)
            options = []
            for e,title,ctx,index in models:
                g = e['grid']
                cols = [column(h) for h in g[0][1:]]
                caption = key(e.get('caption',''))
                rows = [model_name(row[0]) for row in g[1:]]
                refs = []
                for f in facts:
                    names = dict(index.get(named(f.owner),{}))
                    if f.owner in rows:
                        names[f.owner] = '结论直接点名：'+f.owner
                    rr = [i for i,n in enumerate(rows,1) if n in names]
                    cc = [(j,c) for j,c in enumerate(cols,1) if c and c[0]==f.metric
                          and conditions(site,count,c[1],caption)]
                    if not rr or not cc:
                        continue
                    # Unknown columns can qualify the observation. Known independent time columns need not.
                    safe = all(c or key(h) in META or re.fullmatch(r'(?:平均)?(?:决策时间|耗时)\((?:s|ms|秒)\)',key(h))
                               for c,h in zip(cols,g[0][1:]))
                    refs.append((f,rr,cc,names,safe))
                # Parenthesised comparators belong to the same experiment as the leading model.
                if refs and refs[0][0] is facts[0]:
                    options.append((e,title,ctx,rows,cols,index,refs))
            if len(options) != 1:
                notices.append(f'{heading}：未能唯一确认“{site}”下的模型与结果表，未按数值选表。')
                continue
            e,title,ctx,rows,cols,index,refs = options[0]
            _,lead_rows,lead_cols,lead_names,lead_safe = refs[0]
            if not lead_safe or (len(lead_rows),len(lead_cols),len(lead_names)) != (1,1,1):
                notices.append(f'{heading}：“{site}”下的主模型、实验条件或首项指标不唯一，未沿用到后续比较。')
                continue
            for f,rr,cc,names,safe in refs:
                if not safe or len(names)!=1 or len(rr)!=1 or len(cc)!=1:
                    notices.append(f'{heading}：“{f.metric}”的模型行、条件或指标列不唯一，未判定。')
                    continue
                i,j = rr[0],cc[0][0]
                metric,_,avg,unit = cc[0][1]
                proof = mean_proof(f,metric,site,count,avg,ctx)
                if proof is None and f.mean and metric=='物品数' and unit in ('个','件'):
                    proof = item_mean_proof(ctx,e['grid'],cols,i,j,f.owner,index,site,count,METRICS)
                if proof is None or (avg and not f.mean):
                    notices.append(f'{heading}：已定位“{e["grid"][i][0]}”在{site}的第{e["table"]}表第{i+1}行第{j+1}列；'
                                   f'“{metric}”的平均口径未核实，未判定。')
                    continue
                suffix = f.suffix
                val = classify(e,(i,j),metric,unit,'columns',key(f.raw),suffix)
                if not val:
                    notices.append(f'{heading}：“{metric}”的单位或读数不能可靠比较。')
                    continue
                status,label,diff = val
                findings.append(dict(table=e['table'],section=title,row=i+1,column=j+1,group=e['grid'][i][0],
                    header=e['grid'][0][j],cell=e['grid'][i][j],status=status,label=label,diff=diff,
                    diff_unit='个百分点' if suffix=='%' else f.suffix,
                    conclusion_binding=dict(model=names[rows[i-1]],condition=site+(f'，{count}条序列' if count else ''),
                                            caption=e['caption'],aggregation=proof),
                    claim_source=dict(kind='conclusion',heading=heading,line=1+body.count('\n',0,f.start),
                                      start=base+f.start,end=base+f.end,value=body[f.start:f.end],evidence=sentence)))
    return findings,recognized

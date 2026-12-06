"""Compare named scalar measurements in a result cell, preserving offsets in the original cell."""
import re
from fractions import Fraction
from unicodedata import normalize

from baseline_comparison import _compare_reported, _decimal
from candidate_extractors import SENTENCE


NAMES = {
    '准确率': r'准确率|正确率|accuracy',
    '宏平均 F1': r'(?:宏平均\s*|macro[\s‐‑–-]*)F[1１](?:\s*(?:值|分数|score))?',
    '微平均 F1': r'(?:微平均\s*|micro[\s‐‑–-]*)F[1１](?:\s*(?:值|分数|score))?',
    '加权 F1': r'(?:加权(?:平均)?\s*|weighted[\s‐‑–-]*)F[1１](?:\s*(?:值|分数|score))?',
    'F1': r'F[1１](?:\s*(?:值|分数|score))?',
}
NAMES = {k:re.compile(v,re.I) for k,v in NAMES.items()}
FIELD = re.compile(r'\s*(?P<label>'+'|'.join(p.pattern for p in NAMES.values())+
                   r')\s*(?:达到(?:了)?|为|是|等于|[：:=＝])?\s*'
                   r'(?P<value>\d+(?:[.．]\d+)?(?:[ \t]*[%％])?)\s*',re.I)
MODEL = r'[A-Za-z][A-Za-z0-9_.+-]{0,39}'
SPLIT = r'训练|验证|测试'
SUBJECT = re.compile(rf'(?:实验结果(?:显示|表明)[，,]\s*)?(?:(?P<winner>{MODEL})\s*(?:的效果|的表现)?'
                     rf'(?:好于|优于)\s*(?P<other>{MODEL})\s*[，,]\s*最终模型|(?P<named>{MODEL})\s*(?:模型)?)'
                     rf'(?:在(?P<split>{SPLIT})集上)?的\s*',re.I)
FACT = re.compile(rf'(?:最终(?:确定|选用|选择|采用)的|最终模型为)\s*(?P<model>{MODEL})\s*(?:模型)?'
                  rf'\s*在\s*(?P<split>{SPLIT})集上(?:取得|达到|获得|进行|的)',re.I)
ROW = re.compile(rf'(?:检查|核对|查看)?\s*({MODEL})\s*(?:模型)?\s*(训练|验证|测试|评估)(?:集)?结果',re.I)
SUBJECT_HEADERS = {'模型','模型名称','测试内容','检测内容','检查内容','测试项目'}
VALUE_HEADERS = {'测试依据','测试结果','实测结果','实验结果','评估结果','检测结果','实测指标',
                 '测试集结果','训练集结果','验证集结果'}
IDS = {'编号','序号','用例编号'}
RADIUS = 6000


def _key(s):
    return re.sub(r'\s+','',normalize('NFKC',s)).casefold()


def _fields(text, start=0, end=None):
    end = len(text) if end is None else end
    parts, fields = list(re.finditer(r'[，,；;、]',text[start:end])), {}
    pos = start
    for stop in [start+p.start() for p in parts]+[end]:
        m = FIELD.fullmatch(text,pos,stop)
        if not m:
            return {}
        key = next(k for k,p in NAMES.items() if p.fullmatch(m['label']))
        if key in fields:
            return {}
        fields[key] = dict(label=m['label'], start=m.start('label'), value=m['value'],
                           value_start=m.start('value'), end=m.end('value'))
        pos=stop+1
    return fields if len(fields)>=2 else {}


def _requests(abstract, claims):
    offsets = {(c['start'],c['end']):c for c in claims if c.get('source_value_locked')
               and c.get('statement_type')=='single_quantity'}
    for sentence in SENTENCE.finditer(abstract):
        end = sentence.start()+len(sentence[0].rstrip('。；！？ \t'))
        start = sentence.start()+len(sentence[0])-len(sentence[0].lstrip())
        m = SUBJECT.match(abstract,start,end)
        if not m:
            continue
        fields = _fields(abstract,m.end(),end)
        if fields and all((f['value_start'],f['end']) in offsets
                          and offsets[f['value_start'],f['end']]['raw_value']==f['value'] for f in fields.values()):
            yield m, {k:offsets[f['value_start'],f['end']] for k,f in fields.items()}


def selection_facts(passages):
    facts = []
    for loc,body in passages:
        for clause in re.split(r'[。；;！？\n]',body):
            if re.search(r'如果|假设|尚未|并非|并未|并不|计划|拟采用|他人|文献',clause):
                continue
            for m in FACT.finditer(clause):
                if m.start() and clause[:m.start()].rstrip()[-1:] not in ('，',',','：',':','\n') and not clause[:m.start()].strip().endswith(('本文','本研究')):
                    continue
                facts.append((_key(m['model']),m['split'],loc+'：'+m[0]))
    return facts


def layout(headers):
    hs = [_key(v) for v in headers]
    subjects = [i for i,v in enumerate(hs) if v in SUBJECT_HEADERS]
    values = [i for i,v in enumerate(hs) if v in VALUE_HEADERS]
    if not subjects or not values:
        return None
    ids = [i for i,v in enumerate(hs) if v in IDS]
    safe = len(subjects)==len(values)==1 and len(ids)<=1 and len(hs)==2+len(ids)
    return subjects[0],values[0],(ids[0] if ids else None),safe


def _compare_value(metric,claim,raw):
    def scalar(s):
        v=_key(s)
        pct=v.endswith('%')
        n=_decimal(v.removesuffix('%'))
        if (metric=='准确率' and not pct) or not 0<=n<=(100 if pct else 1):
            raise ValueError('百分比或分值刻度不明')
        return Fraction(n)/(100 if pct else 1),pct
    a,pct=scalar(claim['raw_value'])
    b,_=scalar(raw)
    status,label,diff,_=_compare_reported(claim,b*(100 if pct else 1))
    if status=='near_mismatch' and abs(b-a)>Fraction(2,10000) and abs(b-a)>a/500:
        status,label='numeric_mismatch','数值不一致'
    return status,label,diff,'个百分点' if pct else 'F1 分值'


def compare(selected, abstract, claims, context, notices):
    tables=[(e,s,layout(e['grid'][0])) for e,s in selected if 'grid' in e]
    tables=[x for x in tables if x[2]]
    findings,handled=[],set()
    if not tables:
        return findings,handled
    for subject,values in _requests(abstract,claims):
        target = _key(subject['named'] or subject['winner'])
        alternatives = {target,_key(subject['other'] or '')}
        candidates=[]
        for entry,section,(sub,val,id_col,safe) in tables:
            grid=entry['grid']
            subject_cols = [sub] if safe else [i for i,h in enumerate(grid[0]) if _key(h) in SUBJECT_HEADERS]
            for row,line in enumerate(grid[1:],2):
                for j in subject_cols:
                    test=ROW.fullmatch(line[j].strip())
                    model=test[1] if test else line[j].strip() if _key(grid[0][j]) in ('模型','模型名称') else None
                    if not model or _key(model)!=target:
                        continue
                    handled.add(entry['table'])
                    split=test[2] if test and test[2]!='评估' else None
                    header_scope=re.fullmatch(r'(训练|验证|测试)集结果',_key(grid[0][val]))
                    valid=safe and not (split and header_scope and split!=header_scope[1])
                    split=split or (header_scope[1] if header_scope else None)
                    if valid and subject['split'] and split and split!=subject['split']:
                        continue
                    candidates.append((entry,section,row,j,val,id_col,valid,split))
        if not candidates:
            continue
        if len(candidates)!=1 or not candidates[0][6]:
            notices.append('同格指标：同一模型有多个结果行，或表中还区分了其他条件，未自动判定。')
            continue
        entry,section,row,sub,col,id_col,_,split=candidates[0]
        grid=entry['grid']
        if subject['winner']:
            # A comparative claim alone is not a model-selection decision.
            facts=[f for f in selection_facts((context or {}).get(entry['table'],())) if f[0] in alternatives]
            evidence=[f[2] for f in facts if f[0]==target and f[1]==(subject['split'] or split)]
            if not evidence or {f[0] for f in facts}!={target} or len(alternatives)!=2:
                notices.append('同格指标：摘要提及多个模型，缺少能独立确认最终模型与数据划分的正文，未判定。')
                continue
            basis=evidence[0]
        else:
            basis='摘要直接点名模型：'+subject['named']
        if subject['split'] and not split:
            notices.append('同格指标：单元格未区分摘要指定的数据划分，未判定。')
            continue
        text=grid[row-1][col]
        fields=_fields(text)
        for metric,claim in values.items():
            if metric not in fields:
                notices.append(f'第{entry["table"]}表第{row}行：未唯一定位“{metric}”的独立单值。')
                continue
            f=fields[metric]
            try:
                status,label,diff,unit=_compare_value(metric,claim,f['value'])
            except ValueError as exc:
                notices.append(f'第{entry["table"]}表第{row}行“{metric}”：{exc}，未判定。')
                continue
            findings.append(dict(table=entry['table'],row=row,column=col+1,section=section,
                group=subject['named'] or subject['winner'],header=metric,cell=f['value'],status=status,
                label=label,diff=diff,diff_unit=unit,abstract_value=claim['raw_value'],
                abstract_evidence=claim['evidence'],claim_offset=claim['start'],
                cell_metric=dict(**f,text=text,header=grid[0][col],caption=entry.get('caption',''),row_subject=grid[row-1][sub],
                                 record=grid[row-1][id_col] if id_col is not None else '',model_basis=basis)))
    return findings,handled

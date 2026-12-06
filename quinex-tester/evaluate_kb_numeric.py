"""Local, evidence-level benchmark; does not convert PDFs into mock DOCX papers."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from candidate_extractors import NUMBER, adapt_chinese, extract_candidates
from table_comparison import compare_tables, validate_tables
from compound_metrics import RADIUS, layout as compound_layout
from conclusion_levels import supports as conclusion_grid
from paper_sections import CONCLUSION, BACK, NUMBERED, OUTLOOK

INSTANCE = Path(__file__).resolve().parents[1] / 'backend' / 'instance'
DEFAULT = INSTANCE / 'evaluations' / 'numeric_kb_v1'
VERDICTS = {'exact_match':'consistent', 'rounded_match':'consistent', 'numeric_mismatch':'inconsistent'}


def verify_sources(papers, instance):
    import fitz
    with sqlite3.connect((instance/'paper_references.sqlite3').resolve().as_uri()+'?mode=ro', uri=True) as db:
        for paper in papers:
            pin = paper['sha256']
            if not re.fullmatch('[0-9a-f]{64}', pin):
                raise ValueError('Invalid source hash')
            row = db.execute('''SELECT p.sha256 FROM reference_pdf_sources p JOIN reference_documents d
                ON d.id=p.document_id AND p.sha256=d.sha256 WHERE d.id=?''', (paper['resource'],)).fetchone()
            path = instance/'excellent_papers'/'pdf'/(pin+'.pdf')
            if row != (pin,) or hashlib.sha256(path.read_bytes()).hexdigest() != pin:
                raise ValueError('Missing or changed knowledge source: '+paper['alias'])
            with fitz.open(path) as doc:
                for item in paper['passages']+paper['tables']:
                    text = re.sub(r'\s+', '', doc[item['page']-1].get_text())
                    anchor = item.get('text') or item['caption']
                    if not anchor or re.sub(r'\s+', '', anchor) not in text:
                        raise ValueError(f"{paper['alias']} PDF page {item['page']}: source anchor not found")


def inputs(paper):
    """Only source material crosses this boundary. No gold values, row selection or verdicts."""
    passages = paper['passages']
    abstract = '\n'.join(p['text'] for p in passages if p['section'] == '摘要')
    tails, offset = [], 0
    for passage in passages:
        if passage['section'] not in ('摘要','结论'):
            raise ValueError('Unsupported annotation section')
        if passage['section'] == '结论':
            tails.append(('结论',offset,passage['text']))
            offset += len(passage['text'])+1
    entries, windows = [], []
    for n, table in enumerate(paper['tables'],1):
        entry = dict(table=n, anchor=n, grid=table['grid'])
        # Same blank-header abstention as the DOCX reader. Never invent an axis label.
        if any(not h.strip() for h in table['grid'][0]):
            entry = dict(table=n, anchor=n, notice='原表含空白表头，未补写列名。')
        entries.append(entry)
        windows.append((n,n+1,table['caption']))
    source = dict(entries=entries,overflow=False)
    validate_tables(source)
    return abstract, tails, windows, source


def score(paper, case, findings, items):
    passage = paper['passages'][case['passage']-1]
    text, literal = passage['text'], case['literal']
    if text.count(literal) != 1 or case['gold'] not in ('consistent','inconsistent','review'):
        raise ValueError('Ambiguous annotation '+literal)
    token = NUMBER.match(literal)
    start = text.index(literal)
    if token is None or not any(m.start()==start and m[0]==token[0] for m in NUMBER.finditer(text)):
        raise ValueError('No numeric anchor: '+literal)
    table = paper['tables'][case['table']-1]
    for row,col in case['cells']:
        if not (2 <= row <= len(table['grid']) and 1 <= col <= len(table['grid'][0])):
            raise ValueError('Invalid annotated cell')
    # Candidate recall is deliberately numeric-span recall, not successful unit interpretation.
    hit = next((i for i in items if i['start']==start and i['number_end']==start+token.end()),None)
    hits = []
    for index, f in enumerate(findings):
        origin = f.get('claim_source',{})
        raw = origin.get('value',f.get('abstract_value',''))
        if not (origin.get('heading','摘要') == passage['section'] and origin.get('evidence',f.get('abstract_evidence')) == text
                and raw and NUMBER.match(raw) and NUMBER.match(raw)[0] == token[0]):
            continue
        offset = sum(len(p['text'])+1 for p in paper['passages'][:case['passage']-1] if p['section']==passage['section'])
        pos = origin.get('start', f.get('claim_offset', f.get('baseline_comparison',{}).get('claim_offset')))
        if (pos == start+offset if pos is not None else sum(m[0]==token[0] for m in NUMBER.finditer(text))==1):
            hits.append((index,f))
    predicted, evidence_ok, index = 'no_verdict', False, None
    if len(hits) == 1:
        index,f = hits[0]
        cells = [[f['row'],f['column']]]
        if 'baseline_comparison' in f:
            b = f['baseline_comparison']
            cells.append([b['row'],b['column']])
        evidence_ok = f['table'] == case['table'] and cells == case['cells']
        predicted = VERDICTS.get(f['status'],f['status'])
    elif hits:
        predicted = 'ambiguous_output'
    return dict(**case, candidate=hit is not None, candidate_source=hit.get('candidate_source') if hit else None,
                candidate_raw=hit['raw_value'] if hit else None, predicted=predicted, correct=predicted==case['gold'] and evidence_ok,
                evidence_ok=evidence_ok, finding_index=index, claim_page=passage['page'], table_page=table['page'],
                caption=table['caption'], section=passage['section'])


def _pdf_context(paper, source, instance):
    """Use page text around the entire verbatim grid, never a gold cell or a hand-selected explanation."""
    import fitz
    contexts = {}
    with fitz.open(instance/'excellent_papers'/'pdf'/(paper['sha256']+'.pdf')) as doc:
        for table,entry in zip(paper['tables'],source['entries']):
            if 'grid' not in entry:
                continue
            page = table['page']-1
            flat = lambda text: re.sub(r'\s+', '', text)
            page_text = doc[page].get_text(sort=True)
            if compound_layout(entry['grid'][0]) or conclusion_grid(entry['grid']):
                pieces=[(page,flat(page_text))]
                boundary = re.compile(rf'(?m)^\s*{NUMBERED}(?:{CONCLUSION}|{BACK}|{OUTLOOK}|摘\s*要)\s*$')
                for direction in (-1,1):
                    budget=RADIUS
                    for other in range(page+direction, -1 if direction<0 else len(doc),direction):
                        body=doc[other].get_text(sort=True)
                        if boundary.search(body):
                            break
                        body=flat(body)
                        pieces.append((other,body[-budget:] if direction<0 else body[:budget]))
                        budget-=len(body)
                        if budget<=0:
                            break
                contexts[entry['table']]=[(f'PDF 第{i+1}页',s) for i,s in sorted(pieces)]
            caption = flat(table['caption'])
            mark = caption + ''.join(flat(v) for row in table['grid'] for v in row)
            # Some PDF table headers wrap: geometric reading order interleaves columns,
            # while the embedded text order still contains the exact complete grid.
            if len(caption)>160:
                continue
            for body in (page_text,doc[page].get_text()):
                text = flat(body)
                if text.count(mark)==1:
                    page_text = body
                    break
            else:
                continue
            letters = list(re.finditer(r'\S',page_text))
            start = text.index(mark)
            before = text[:start]
            if page:
                before = flat(doc[page-1].get_text(sort=True))[-450:] + before
            # Stop at the next numbered table or figure; no cross-table calibration.
            after = page_text[letters[start+len(mark)-1].end():]
            after = re.split(r'(?m)^\s*(?:表|图)\s*\d+[-.]\d+\s',after,maxsplit=1)[0]
            entry.update(caption=caption,before=before[-450:],after=flat(after)[:1000])
    validate_tables(source)
    return contexts


def evaluate(book, instance, extraction, *, table_context=False):
    papers = book['papers']
    verify_sources(papers, instance)
    if len({p['sha256'] for p in papers}) != len(papers):
        raise ValueError('Duplicate source PDF')
    packed = [inputs(p) for p in papers]
    contexts = [_pdf_context(p,src[3],instance) if table_context else {} for p,src in zip(papers,packed)]
    abstracts = [src[0] for src in packed]
    rows = ([adapt_chinese(t,{}) for t in abstracts] if extraction == 'rules' else
            [r for start in range(0,len(abstracts),16) for r in extract_candidates(abstracts[start:start+16],'zh')])
    report = []
    for p,(abstract,tails,windows,source),raw,ctx in zip(papers,packed,rows,contexts):
        out = compare_tables(source, windows, raw['items'], abstract, (tails,''), model_context=ctx)
        candidates, offset = [], 0
        for passage in p['passages']:
            text = passage['text']
            if passage['section'] == '摘要':
                candidates.append([dict(i,start=i['start']-offset,number_end=i['number_end']-offset)
                                   for i in raw['items'] if offset <= i['start'] < offset+len(text)])
                offset += len(text)+1
            else:
                candidates.append(adapt_chinese(text,{})['items'])
        scored = [score(p,c,out['findings'],candidates[c['passage']-1]) for c in p['cases']]
        report.append(dict(alias=p['alias'], cases=scored, findings=out['findings'], notices=out['notices'],
                           unassigned_findings=len(out['findings'])-len({s['finding_index'] for s in scored if s['finding_index'] is not None})))
    return dict(version=book['version'],extractor=extraction,table_context=table_context,papers=report)


def markdown(book, report, digest):
    rows = [c for p in report['papers'] for c in p['cases']]
    gold = Counter(c['gold'] for c in rows)
    determinate = [c for c in rows if c['gold'] != 'review']
    hard = [c for c in rows if c['predicted'] in ('consistent','inconsistent')]
    alerts = [c for c in hard if c['predicted']=='inconsistent']
    correct = sum(c['correct'] for c in rows)
    labels = dict(consistent='一致',inconsistent='不一致',review='待核对',no_verdict='未定位到该声明的判定')
    conflict = (f"{sum(c['correct'] for c in alerts)}/{gold['inconsistent']}" if gold['inconsistent']
                else '不适用（无已标注冲突）')
    review = (f"{sum(c['gold']=='review' for c in hard)}/{gold['review']}" if gold['review']
              else '不适用（无此类标注）')
    lines = ['# 真实论文数值核对：'+book['version'], '',
             f"本地知识库 {len(report['papers'])} 篇，{len(rows)} 条原生声明。{book['status']}。初标文件 SHA-256：`{digest}`。",
             '', '## 本轮结果', '',
             '- '+('包含原 PDF 中紧邻已转录表格的正文。' if report.get('table_context') else '仅使用已转录的声明和表格。'),
             f"- 初标：一致 {gold['consistent']}，不一致 {gold['inconsistent']}，口径或测量精度不足 {gold['review']}。",
             f"- 数字跨度召回：{sum(c['candidate'] for c in rows)}/{len(rows)}。这不代表识别了对象、单位或语义。",
             f"- 可判定声明中，判定及表格坐标均正确：{correct}/{len(determinate)}。",
             f"- 已标注声明中，有明确一致/不一致输出：{len(hard)}/{len(rows)}；真实冲突检出：{conflict}。",
             f"- 不一致告警 {len(alerts)} 条；" + ('告警精确率无分母，不能报告。' if not alerts else f"有证据支持 {sum(c['correct'] for c in alerts)} 条。"),
             f"- 待核对样本被武断判为一致/不一致：{review}。沉默不算正确发出复核提示。",
             f"- 未配到标注的额外输出：{sum(p['unassigned_findings'] for p in report['papers'])}。仅抽标指定声明，不把未标注输出自动算成误报。",
             '', '## 判定依据', '',
             '|论文|声明出处（PDF物理页）|原文数值|结果表（物理页；行:列）|独立初标|系统|复核依据|',
             '|---|---|---|---|---|---|---|']
    for p,result in zip(book['papers'],report['papers']):
        for c in result['cases']:
            cells = '、'.join(f'{r}:{k}' for r,k in c['cells'])
            lines.append(f"|{p['alias']} {p['topic']}|{c['section']} p.{c['claim_page']}|{c['literal']}|{c['caption']} p.{c['table_page']}；{cells}|{labels[c['gold']]}|{labels.get(c['predicted'],c['predicted'])}|{c['why']}|")
    lines += ['', '## 实际运行诊断', '',
              f"候选来源（按标注计）：{dict(Counter(c['candidate_source'] for c in rows))}。uie 表示模型覆盖该数字位置，rule 表示本地规则补召回；并非每个数字都由模型独立识别。"]
    for p in report['papers']:
        lines.append(f"- {p['alias']}：" + ('；'.join(p['notices']) or '无提示。'))
        for f in p['findings']:
            if binding := f.get('conclusion_binding'):
                lines.append(f"  - 结论 {f['claim_source']['value']} → 第{f['table']}表[{f['row']}:{f['column']}]："
                             f"{binding['model']}；{binding['condition']}；{binding['caption']}。"
                             + (f" 平均口径：{binding['aggregation']}。" if binding['aggregation'] else ''))
            if m := f.get('cell_metric'):
                lines.append(f"  - {m['record']} {m['row_subject']}，第{f['row']}行第{f['column']}列："
                             f"“{m['text'][m['start']:m['end']]}”对应“{f['header']}”。模型依据：{m['model_basis']}。")
            if f.get('subtask_evidence'):
                lines.append(f"  - {f['header']}（第{f['row']}行第{f['column']}列）：{f['subtask_evidence']}")
            b = f.get('baseline_comparison')
            if b:
                lines.append(f"  - 实际配对：第{f['table']}表的“{f['header']}”，{f['group']} "
                             f"[{f['row']}:{f['column']}]={f['cell']}，{b['group']} [{b['row']}:{b['column']}]={b['cell']}。"
                             f"{b['formula']}。{b.get('scale_note','')}")
    lines += ['', '## 范围与限制', '',
              '目的性抽样：优先选有可定位数值的摘要/结论，并能在本地归档 PDF 找到结果表。不按论文成绩或系统是否能答对筛选。不同声明可能复用同一张表，不是独立同分布样本。',
              '每次先核对知识库索引、PDF 文件哈希、原句页与表题页。标注时看过表格版面；只去换行和空白，不替换指标、模型名，不补单位，不造错。行列从1开始，包含表头；双坐标依次为目标、基线。',
              '使用已转录的原句和整张已选表格，不向检测器提供标注、目标单元格或期望结果。章节和表格候选由评测者定位，不验证整篇PDF自动解析；结论的基线比较与带明确条件的模型读数分别核对，未支持的声明保留为覆盖缺口。',
              '结果仅针对此批选定声明，不代表全库准确率。已用于修改算法的论文只作为回归样例，不再视为独立测试；仍需其他论文及第二人盲审。']
    return '\n'.join(lines)+'\n'


def blind_review(book):
    lines = ['# 真实论文数值独立复核', '', '请先看原文再填写“一致 / 不一致 / 证据不足”，并写出原始表格行列和计算依据。页码从 PDF 首页起算；不是印刷页码。此表不含初标和检测器答案。']
    for p in book['papers']:
        lines += ['', '## '+p['alias']+' '+p['topic'], '',
                  f"[本地原件](../../excellent_papers/pdf/{p['sha256']}.pdf)", '']
        for n,s in enumerate(p['passages'],1):
            lines.append(f"- 声明 {n}，{s['section']} p.{s['page']}：{s['text']}")
        lines += ['', '|编号|声明|待核对数值|候选表页|复核判定|单元格与计算依据|',
                  '|---|---|---|---|---|---|']
        pages = '、'.join(str(v) for v in sorted({t['page'] for t in p['tables']}))
        for n,c in enumerate(p['cases'],1):
            lines.append(f"|{p['alias']}-{n:02d}|{c['passage']}|{c['literal']}|{pages}| | |")
    return '\n'.join(lines)+'\n'


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--book',type=Path,default=DEFAULT/'cases.json')
    cli.add_argument('--instance',type=Path,default=INSTANCE)
    cli.add_argument('--extractor',choices=['uie','rules'],default='uie')
    cli.add_argument('--table-context',action='store_true',help='Also read nearby source prose for an exact PDF grid.')
    cli.add_argument('--out',type=Path,help='Keep earlier results intact by writing to a separate directory.')
    cli.add_argument('--freeze-baseline',action='store_true',help='Write an exclusive, non-overwriting baseline snapshot.')
    opts = cli.parse_args()
    data = opts.book.read_bytes()
    dataset = json.loads(data)
    result = evaluate(dataset,opts.instance,opts.extractor,table_context=opts.table_context)
    sha = hashlib.sha256(data).hexdigest()
    result['book_sha256'] = sha
    result['source_sha256'] = {name:hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
                               for name in ('candidate_extractors.py','uie_worker.py','table_comparison.py','metric_layout.py','conclusion_levels.py','cohort_evidence.py','paper_sections.py','numeric_pipeline.py','compound_metrics.py','parallel_subtasks.py','baseline_comparison.py','claim_compare.py','duration_units.py','evaluate_kb_numeric.py')}
    base = opts.out or opts.book.parent
    base.mkdir(parents=True,exist_ok=True)
    payload = json.dumps(result,ensure_ascii=False,indent=2)
    if opts.freeze_baseline:
        with (base/f'baseline-{opts.extractor}-{sha[:12]}.json').open('x',encoding='utf-8') as f:
            f.write(payload)
    (base/f'results-{opts.extractor}.json').write_text(payload,encoding='utf-8')
    (base/f'report-{opts.extractor}.md').write_text(markdown(dataset,result,sha),encoding='utf-8')
    form = base/f'blind-review-{sha[:12]}.md'
    if not form.exists():
        form.write_text(blind_review(dataset),encoding='utf-8')
    print(markdown(dataset,result,sha).split('## 判定依据')[0])

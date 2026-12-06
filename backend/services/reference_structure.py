"""Version-bound chapter inventory and evidence-linked reading notes."""
import json
import re
from unicodedata import normalize

from services.structure_reference_topic import parts, title_hits


ORDER = re.compile(r'^(?:第[零一二三四五六七八九十百0-9]+章\s*|[1-9]\d?(?:\.\d+){0,3}[、.)]?\s+)(?=\S)')
LEADER = re.compile(r'\s*(?:[.．·…—-]{3,})\s*(?:\d+|[IVXLCDM]+)\s*$', re.I)
ROLES = {'problem': '问题与研究背景', 'method': '方法与算法设计', 'algorithm_eval': '算法与实验验证',
         'system': '系统设计与集成', 'system_test': '系统测试与验收', 'closing': '总结与局限'}


def inventory(chunks):
    toc, body = {}, {}
    for row in chunks:
        section, _, location = row['section'].partition(' · ')
        if section == '章节标题索引':
            continue
        for raw in row['text'].splitlines():
            line = normalize('NFKC', raw).strip()
            h = LEADER.sub('', line).strip()
            if (not 3 <= len(h) <= 85 or not ORDER.match(h) or re.search(r'[。；;！？?!]|https?://', h)
                    or not re.search(r'[a-zA-Z\u3400-\u9fff]', ORDER.sub('', h))):
                continue
            from_toc = bool(LEADER.search(line))
            if not from_toc and h != normalize('NFKC', section) and not re.match(r'^(?:第.+章|[1-9]\d?\s)', h):
                continue
            target = toc if from_toc else body
            target.setdefault(h, {'heading':h, 'citation_id':row['citation_id'], 'location':location[:90]})
    return list((toc if len(toc) >= 3 else body).values())


def store_structure(db, key, digest):
    chunks = db.execute('SELECT section,text,citation_id FROM reference_chunks WHERE document_id=? ORDER BY ordinal',(key,)).fetchall()
    outline = inventory(chunks)
    db.execute('INSERT OR IGNORE INTO reference_structure_v1(document_id,sha256,outline_json) VALUES(?,?,?)',
               (key, digest, json.dumps(outline,ensure_ascii=False)))
    return len(outline)


def structure_fit(store, candidates, fields):
    from services.paper_structure_knowledge import roles
    requested = set(roles(fields.get('requirements','')))
    requested.update({'algorithm': ('方法设计','验证评价'), 'application': ('系统实现','验证评价'),
                      'hybrid': ('方法设计','系统实现','验证评价')}.get(fields.get('outcome_type'),()))
    scores = {}
    if requested:
        with store.connect() as db:
            for c in candidates:
                row = db.execute('SELECT outline_json FROM reference_structure_v1 WHERE document_id=? AND sha256=?',
                                 (c.get('resource_id'),c.get('sha256'))).fetchone()
                if row:
                    found = {r for item in json.loads(row[0]) for r in roles(item['heading'])}
                    scores[c['resource_id']] = len(found & requested)
    return scores


def chapter_profile(db, key, digest):
    row = db.execute('SELECT c.cards_json FROM reference_chapter_profiles_v1 c JOIN reference_documents d '
                     'ON d.id=c.document_id AND d.sha256=c.sha256 WHERE c.document_id=? AND c.sha256=?',
                     (key,digest)).fetchone()
    return json.loads(row[0]) if row else []


_CHAPTER_FOCUS = {
    '算法评估': r'(?:算法|模型|方法|预测|识别).{0,6}(?:效果|性能|验证|评估|评价)|消融|对比实验',
    '平台测试': r'(?:平台|系统|功能|集成|端到端).{0,4}(?:测试|验收|验证)|联调',
    '系统实现': r'平台|系统设计|系统实现|软件|集成',
    '方法设计': r'算法|建模|模型设计|方法设计',
    '需求分析': r'需求分析|采集|需求与设计',
    '问题背景': r'绪论|引言|研究背景', '理论基础': r'相关工作|理论基础|技术基础',
    '总结局限': r'结论|总结|局限|展望',
}
CHAPTER_FUNCTIONS = frozenset(_CHAPTER_FOCUS)


def rank_chapter_cards(cards, fields):
    focus = fields.get('requirements','')
    research = ' '.join(fields.get(k,'') for k in ('title','direction','completed_work'))
    topic = parts(research)
    ranked = []
    for card in cards:
        role = card['role']
        pattern = _CHAPTER_FOCUS[role]
        explicit = bool(re.search(pattern, focus))
        overlap = len(title_hits(card['title'] + ' ' + card['purpose'], topic))
        if explicit or overlap or re.search(pattern,research):
            ranked.append(((explicit, role in ('算法评估','平台测试') and explicit, min(overlap,8),
                            bool(re.search(pattern,research))), card))
    ranked.sort(key=lambda pair:pair[0],reverse=True)
    # Select different chapter functions before spending the remaining slots on the same one.
    ordered, seen = [], set()
    for _, card in ranked:
        if card['role'] not in seen:
            ordered.append(card)
            seen.add(card['role'])
    return ordered[:3]


def for_generation(store, papers):
    if not papers:
        return []
    eligible = store.states([store.curated_paper(p['resource_id']) for p in papers])
    out = []
    with store.connect() as db:
        for p in papers:
            key, digest = p['resource_id'], p['sha256']
            pdf = eligible.get(key,{}).get('reference_pdf') or {}
            if pdf.get('sha256') != digest or pdf.get('model_excerpts') is False:
                continue
            cards = chapter_profile(db,key,digest)
            if cards:
                notes = [f"第{c['number']}章 {c['title']} · PDF 第{c['page']}页｜{c['role']}：{c['purpose']}" for c in cards]
                out.append({'title':p['title'], 'headings':[f"第{c['number']}章 {c['title']}" for c in cards],
                            'truncated':False,'notes':notes})
                continue
            row = db.execute('SELECT outline_json,reading_json FROM reference_structure_v1 WHERE document_id=? AND sha256=?',(key,digest)).fetchone()
            if not row:
                continue
            outlines, notes = json.loads(row[0]), json.loads(row[1])
            if outlines or notes:
                # Reserve room for different chapter functions before taking a second example.
                by_role = {}
                for note in notes:
                    by_role.setdefault(note['role'], []).append(note)
                sample = [group[i] for i in range(2) for group in by_role.values() if len(group)>i]
                out.append({'title':p['title'], 'headings':[r['heading'] for r in outlines[:100]],
                            'truncated':len(outlines)>100, 'notes':[
                                f"{n['section'][:95]}｜{ROLES[n['role']]}｜{n['quote']}（{n['citation_id']}）" for n in sample]})
    return out

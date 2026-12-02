"""Local, non-normative comparisons of whole chapter sequences with indexed thesis originals."""
from collections import Counter
import re
import sqlite3
from unicodedata import normalize

from flask import current_app, has_app_context

TOP = re.compile(r'^(?:第\s*([一二三四五六七八九十\d]+)\s*章\s*[:：、.．]?\s*|([1-9]\d?)\s*[、.．](?!\d)\s*|([1-9]\d?)\s+)(.+)$')
LEADER = re.compile(r'\s*(?:[.·…．—–-]\s*){3,}\d+\s*$')
ROLES = {
    '引入问题': '绪论|引言|研究背景|概述|introduction',
    '背景基础': '相关工作|理论基础|相关技术|关键技术|技术基础|研究现状|预备知识',
    '方法设计': '算法|方法|模型|建模|需求分析|总体设计|架构|方案设计',
    '系统实现': '系统.{0,10}(实现|开发|设计)|功能实现|模块实现|详细设计|平台.{0,6}(实现|开发)',
    '验证评价': '实验|分析与验证|验证|评估|评测|评价|测试|结果分析|结果与讨论',
    '结论展望': '总结|结论|结语|展望|conclusion',
}
STOP = re.compile('基于|研究|系统|设计|实现|开发|分析|融合|论文|毕业|方法|应用|模型|算法|检测|学生|学位|绪论|总结|实验|测试|平台|参考文献')


def roles(title):
    return [key for key, pattern in ROLES.items() if re.search(pattern, title, re.I)]


def topic_terms(value):
    parts = re.findall(r'[\u3400-\u9fff]+|[a-z][a-z\d-]{1,}', STOP.sub(' ', value.casefold()))
    return {term for part in parts for term in ([part] if part.isascii() else
            [part[i:i+2] for i in range(len(part)-1)])}


def empty(message):
    return {'state': 'insufficient', 'message': message, 'references': [], 'findings': []}


def chapter_sequence(chunks):
    entries = {}
    for chunk in chunks:
        if chunk['section'].startswith('章节标题索引'):
            continue
        for line in chunk['text'].splitlines():
            text = normalize('NFKC', line).strip()
            match = TOP.match(LEADER.sub('', text))
            if not match:
                continue
            token = next(x for x in match.groups()[:3] if x)
            number = int(token) if token.isdecimal() else '零一二三四五六七八九十'.find(token)
            title = match[4].strip()
            if not 1 <= number <= 16 or not 2 <= len(title) <= 45 or re.search(r'[。，；：！？;!?]|^(?:主要|介绍|为|则|中)', title):
                continue
            value = roles(title)
            if value and number not in entries:
                entries[number] = {'chapter': number, 'title': title, 'roles': value,
                                   'location': chunk['section'].split(' · ', 1)[-1], 'citation_id': chunk['citation_id']}
    return [entries[k] for k in sorted(entries)]


def compare_chapters(actual, references):
    if len(references) < 2 or len(actual) < 2:
        return empty('可核对的同类论文或本篇一级章节不足，不给出整体合理性结论。')
    seen = {role: next(i for i, title in enumerate(actual) if role in roles(title))
            for role in ROLES if any(role in roles(title) for title in actual)}
    if len(set(seen)) < 2:
        return empty('一级标题的章节职能不够明确，不能据此判断整篇结构。')
    orders = [{role: min(ch['chapter'] for ch in p['chapters'] if role in ch['roles'])
               for role in ROLES if any(role in ch['roles'] for ch in p['chapters'])} for p in references]
    counts = Counter(role for order in orders for role in set(order))
    findings = []
    for role in ROLES:
        if counts[role] >= 2 and counts[role]*3 >= len(orders)*2 and role not in seen:
            findings.append(f'{counts[role]} 篇参照论文在一级章节体现「{role}」，本篇一级标题未体现。请核对是否合并在其他章或小节。')
    for before, after in [('引入问题','方法设计'), ('方法设计','验证评价'), ('验证评价','结论展望')]:
        comparable = [o for o in orders if before in o and after in o]
        if (len(comparable) >= 2 and all(o[before] < o[after] for o in comparable)
                and before in seen and after in seen and seen[before] > seen[after]):
            findings.append(f'参照论文通常先「{before}」再「{after}」，本篇识别顺序相反，请核对论证顺序。')
    return {'state': 'review' if findings else 'aligned', 'references': references, 'findings': findings,
            'message': ('整体结构有待核对的差异。' if findings else '从可识别的章节职能与顺序看，未发现明显的整体差异。')
                       + '参照是写法范例，不是学校强制标准。'}


def assess(document, headings, filename=''):
    if not has_app_context() or len(headings) < 2:
        return empty('缺少可读取的一级标题或知识库环境，未作整体判定。')
    from services.paper_reference_index import PaperReferenceIndex, reference_database_path
    front = ' '.join(p.text[:120] for p in document.paragraphs[:24])
    subject = str(filename or '') + ' ' + str(document.core_properties.title or '') + ' ' + front
    canonical = lambda text: ''.join(c for c in normalize('NFKC', text).casefold() if c.isalnum())
    degree = '硕士' if '硕士' in front and '本科' not in front else '本科' if '本科' in front else None
    terms = topic_terms(subject + ' ' + ' '.join(headings))
    observed = {r for h in headings for r in roles(h)}
    outcome = ('研究＋系统' if '系统实现' in observed and any(re.search('算法|建模|模型|方法', h) for h in headings)
               else '系统开发' if '系统实现' in observed else '理论研究' if '方法设计' in observed else None)
    try:
        if not reference_database_path().is_file():
            return empty('本地尚无可读取的论文索引，继续进行其他结构检查。')
        store = PaperReferenceIndex()
        ranked = []
        for paper in store.curated_papers():
            meta = paper.get('paper') or {}
            if meta.get('degree') not in ('本科','硕士') or degree and meta['degree'] != degree or canonical(paper['title']) in canonical(subject):
                continue
            overlap = terms & topic_terms(paper['title'])
            hint = meta.get('outcome_hint')
            same = bool(outcome and outcome == hint)
            if len(overlap) < 2 and not same:
                continue
            ranked.append((len(overlap) + 3*same, paper['id'], paper['title'], '主题相近' if len(overlap)>=2 else '成果类型相近'))
        refs = []
        with store.connect() as db:
            for _, key, title, basis in sorted(ranked, key=lambda p:(-p[0],p[1]))[:18]:
                chunks = db.execute('SELECT section,text,citation_id FROM reference_chunks WHERE document_id=? ORDER BY ordinal',(key,))
                seq = chapter_sequence(chunks)
                if len(seq)<3 or seq[0]['chapter'] != 1 or '引入问题' not in seq[0]['roles']:
                    continue
                refs.append({'resource_id':key,'title':title,'basis':basis,'chapters':seq})
                if len(refs)==3:
                    break
        return compare_chapters(headings, refs)
    except (sqlite3.Error, OSError, ValueError):
        current_app.logger.warning('Structure reference lookup unavailable', exc_info=True)
        return empty('本地论文知识库暂不可用；仍继续检查标题、目录与正文。')

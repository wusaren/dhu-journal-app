"""Local, non-normative comparisons of whole chapter sequences with indexed thesis originals."""
from collections import Counter
import json
import re
import sqlite3
from unicodedata import normalize

from flask import current_app, has_app_context
from services.structure_reference_topic import LOCAL, SCOPE_LABELS, WHOLE, document_topic, key, keywords, match_topic

TOP = re.compile(r'^(?:第\s*([一二三四五六七八九十\d]+)\s*章\s*[:：、.．]?\s*|([1-9]\d?)\s*[、.．](?!\d)\s*|([1-9]\d?)\s+)(.+)$')
PAGINATED_HEADER = re.compile(r'^\d+\s+(?=第\s*[一二三四五六七八九十\d]+\s*章)')
CHAPTER_NUMBERS = {name: i for i, name in enumerate(
    ('', '一', '二', '三', '四', '五', '六', '七', '八', '九', '十', '十一', '十二', '十三', '十四', '十五', '十六'))}
LEADER = re.compile(r'\s*(?:[.·…．—–-]\s*){3,}\d+\s*$')
ROLES = {
    '引入问题': '绪论|引言|研究背景|概述|introduction',
    '背景基础': '相关工作|理论基础|相关技术|关键技术|技术基础|研究现状|预备知识',
    '方法设计': '算法|方法|模型|建模|需求分析|总体设计|架构|方案设计',
    '系统实现': '系统.{0,10}(实现|开发|设计)|功能实现|模块实现|详细设计|平台.{0,6}(实现|开发)',
    '验证评价': '实验|分析与验证|验证|评估|评测|评价|测试|结果分析|结果与讨论',
    '结论展望': '总结|结论|结语|展望|conclusion',
}


def roles(title):
    return [key for key, pattern in ROLES.items() if re.search(pattern, title, re.I)]


def empty(message):
    return {'state': 'insufficient', 'message': message, 'references': [], 'findings': []}


def chapter_sequence(chunks):
    candidates = []
    witnesses = Counter()
    for chunk in chunks:
        section = chunk['section'].split(' · ', 1)[0].replace(' ', '').casefold()
        if chunk['section'].startswith('章节标题索引') or section in ('摘要', '中文摘要', '英文摘要', 'abstract', '参考文献'):
            continue
        for line in chunk['text'].splitlines():
            text = normalize('NFKC', line).strip()
            header = PAGINATED_HEADER.match(text)
            line = text[header.end():] if header else text
            heading_line = LEADER.sub('', line)
            match = TOP.match(heading_line)
            if not match:
                continue
            token = next(x for x in match.groups()[:3] if x)
            number = int(token) if token.isdecimal() else CHAPTER_NUMBERS.get(token, 0)
            title = match[4].strip()
            toc = section in ('目录', 'contents')
            if toc and heading_line == line:
                title = re.sub(r'\s+\d+\s*$', '', title)
            if not 1 <= number <= 16 or not 2 <= len(title) <= 45 or re.search(r'[。，；：！？,;:!?]|^(?:主要|介绍|为|则|中)', title):
                continue
            witnesses[number, title] += 1
            # Running headers can corroborate the inner title, never introduce a chapter.
            if not header:
                candidates.append((number, title, toc, bool(match[1]), chunk['section'], chunk['citation_id']))
    entries = {}
    for number, raw, toc, explicit, section, citation in candidates:
        if number in entries:
            continue
        # Split TOC chunks may carry the title as their section label rather than "目录".
        # Strip a trailing bare page number only if the shorter title exists at this chapter.
        short = re.sub(r'\s+\d+\s*$', '', raw)
        title = short if short != raw and witnesses[number, short] else raw
        value = roles(title)
        corroborated = title != raw or witnesses[number, title] > 1
        if value or (explicit and (toc or corroborated)):
            entries[number] = {'chapter': number, 'title': title, 'roles': value,
                               'location': section.split(' · ', 1)[-1], 'citation_id': citation}
    return [entries[k] for k in sorted(entries)]


def experimental_sections(chunks):
    """Use located body subheadings, not TOC page leaders or running page numbers."""
    sections = {}
    for chunk in chunks:
        label, sep, location = chunk['section'].partition(' · ')
        if not sep:
            continue
        heading = normalize('NFKC', label).strip()
        m = re.fullmatch(r'([1-9]\d?)\.([1-9]\d?)\s+([^。，；;,.…·]{2,35})', heading)
        if not m or re.search(r'\s+\d+$', heading) or '验证评价' not in roles(m[3]):
            continue
        if not any(normalize('NFKC', line).strip() == heading for line in chunk['text'].splitlines()):
            continue
        number, sub = int(m[1]), int(m[2])
        sections.setdefault(number, {}).setdefault(sub, {'title': heading, 'location': location, 'citation_id': chunk['citation_id']})
    return sections


def scoped_chapters(seq, scope, chunks=()):
    if scope == WHOLE:
        return seq
    if scope != LOCAL:
        return []
    experiments = experimental_sections(chunks)
    chapters = []
    for ch in seq:
        found = experiments.get(ch['chapter'], {})
        if {'引入问题', '背景基础', '结论展望'}.intersection(ch['roles']):
            continue
        if {'方法设计', '验证评价'}.intersection(ch['roles']) or found and not ch['roles']:
            chapters.append({**ch, 'sections': [found[k] for k in sorted(found)]})
    return chapters


def compare_chapters(actual, references):
    voters = [ref for ref in references if ref.get('scope') == WHOLE]
    local_count = sum(ref.get('scope') == LOCAL for ref in references)
    coverage = f'整篇结构参照 {len(voters)} 篇' + (f'，另有 {local_count} 篇仅供方法与实验章节参考' if local_count else '') + '。'
    if len(voters) < 2:
        msg = (coverage + '整篇参照不足 2 篇，不据此判断整体结构。' if references
               else '未找到主题足够相关且章节可核对的参照论文，不作跨论文整体判定。')
        return {**empty(msg), 'references': references}
    if len(actual) < 2:
        return {**empty(coverage + '本篇可读取的一级章节不足，不给出整体合理性结论。'), 'references': references}
    seen = {role: next(i for i, title in enumerate(actual) if role in roles(title))
            for role in ROLES if any(role in roles(title) for title in actual)}
    if len(set(seen)) < 2:
        return {**empty(coverage + '一级标题的章节职能不够明确，不能据此判断整篇结构。'), 'references': references}
    orders = [{role: min(ch['chapter'] for ch in p['chapters'] if role in ch['roles'])
               for role in ROLES if any(role in ch['roles'] for ch in p['chapters'])} for p in voters]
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
            'message': coverage + ('整体结构有待核对的差异。' if findings else '从可识别的章节职能与顺序看，未发现明显的整体差异。')
                       + '参照是写法范例，不是学校强制标准。'}


_CARD_ROLES = {'问题背景':'引入问题', '理论基础':'背景基础', '需求分析':'方法设计', '方法设计':'方法设计',
               '系统实现':'系统实现', '算法评估':'验证评价', '平台测试':'验证评价', '总结局限':'结论展望'}


def indexed_chapters(db, rid, digest, chunks):
    from services.reference_structure import chapter_profile
    by_id = {c['citation_id']: c for c in chunks}
    cards = chapter_profile(db, rid, digest)
    if cards and all(c['citation_id'] in by_id and c['quote'] in by_id[c['citation_id']]['text'] for c in cards):
        return [{'chapter':c['number'], 'title':c['title'], 'roles':list(dict.fromkeys(
                    roles(c['title']) + [_CARD_ROLES[c['role']]])), 'location':f"PDF 第{c['page']}页",
                 'purpose':c['purpose'], 'card_role':c['role'], 'citation_id':c['citation_id']} for c in cards], 'reviewed_cards'
    seq = chapter_sequence(chunks)
    row = db.execute('SELECT outline_json FROM reference_structure_v1 WHERE document_id=? AND sha256=?',
                     (rid, digest)).fetchone()
    if not row:
        return seq, 'located_headings'
    # Use the indexed outline only for headings corroborated in this version's text.
    located = chapter_sequence([{'section':'目录 · '+h['location'], 'text':h['heading'], 'citation_id':h['citation_id']}
                                for h in json.loads(row[0]) if h['citation_id'] in by_id])
    trusted = {(c['chapter'],key(c['title'])):c for c in located}
    return [trusted.get((c['chapter'],key(c['title'])),c) for c in seq], 'indexed_outline' if any(
        (c['chapter'],key(c['title'])) in trusted for c in seq) else 'located_headings'


def reference_tip(located, chapters):
    for role in ('验证评价','方法设计','系统实现'):
        for source in sorted(chapters, key=lambda c:not c.get('purpose')):
            if role not in source['roles']:
                continue
            def method_names(title):
                return set(re.findall(r'[a-z]{3,}', title.casefold()))
            names = method_names(source['title'])
            for text, label, paragraph, parent_title in sorted(located, key=lambda h:-len(names & method_names(h[1]))):
                if {'引入问题','背景基础','结论展望'}.intersection(roles(parent_title)):
                    continue
                if role not in roles(label):
                    continue
                if role == '方法设计' and '需求分析' in label and '需求' not in source['title']:
                    continue
                if (role == '方法设计' and re.search('算法|模型|方法', source['title'])
                        and not re.search('算法|模型|方法', label) and not names.intersection(method_names(label))):
                    continue
                if role == '验证评价':
                    platform = re.compile('(?:系统|平台|功能|集成)(?:功能)?(?:验收|测试|验证)')
                    if bool(platform.search(label)) != bool(platform.search(source['title']) or source.get('card_role') == '平台测试'):
                        continue
                return {'student_heading':text, 'student_paragraph':paragraph, 'reference_chapter':source['chapter'],
                        'title':source['title'], 'note':source.get('purpose') or '可比较该章如何组织'+role+'内容。',
                        'citation_id':source['citation_id'], 'location':source['location']}


def assess(document, headings, filename='', *, located_headings=()):
    if not has_app_context() or len(headings) < 2:
        return empty('缺少可读取的一级标题或知识库环境，未作整体判定。')
    from services.paper_reference_index import PaperReferenceIndex, reference_database_path
    from services.writing_evidence_review import local_paper_recall, fused_shortlist
    subject, terms, _ = document_topic(document, filename)
    if not subject and not terms:
        return empty('没有提取到可识别的论文题目或关键词，不用通用章名推测研究主题。')
    observed = {r for h in headings for r in roles(h)}
    outcome = ('研究＋系统' if '系统实现' in observed and any(re.search('算法|建模|模型|方法', h) for h in headings)
               else '系统开发' if '系统实现' in observed else '理论研究' if '方法设计' in observed else None)
    try:
        if not reference_database_path().is_file():
            return empty('本地尚无可读取的论文索引，继续进行其他结构检查。')
        store = PaperReferenceIndex()
        axes = [x for x in (subject, *terms) if x]
        fields = {'title':subject, 'direction':'；'.join(terms), 'requirements':''}
        try:
            lexical, semantic, mode, _ = local_paper_recall(store, None, fields, axes, '。'.join(axes))
            recall = dict(fused_shortlist(list(lexical), semantic, limit=12))
        except (sqlite3.Error, OSError, ValueError):
            current_app.logger.warning('Writing retrieval unavailable; retaining structure topic evidence', exc_info=True)
            mode, recall = 'topic_only', {}
        positions = {rid:i for i,rid in enumerate(recall)}
        ranked = []
        refs = []
        with store.connect() as db:
            for paper in store.curated_papers():
                meta, title = paper.get('paper') or {}, paper['title']
                if key(title) == key(subject):
                    continue
                front_chunks = db.execute('SELECT section,text FROM reference_chunks WHERE document_id=? AND ordinal<30 ORDER BY ordinal', (paper['id'],)).fetchall()
                author_terms = keywords(line for row in front_chunks for line in row['text'].splitlines())
                abstract = ' '.join(r['text'] for r in front_chunks if r['section'].partition(' · ')[0].replace(' ','') == '摘要')[:3000]
                match = match_topic(subject, terms, title, author_terms, abstract)
                if match:
                    if match.scope == LOCAL and recall and paper['id'] not in recall:
                        continue
                    rank = positions.get(paper['id'], len(recall))
                    scope = match.scope
                    basis = match.basis
                    if scope == WHOLE and '系统实现' in observed and meta.get('outcome_hint') == '理论研究':
                        scope = LOCAL
                        basis += '成稿包含系统实现，参照论文偏算法研究，仅借鉴方法与实验。'
                    ranked.append((match, scope, basis, rank, outcome == meta.get('outcome_hint'), paper['id'], title))
            for _, scope, basis, _, _, resource_id, title in sorted(ranked, key=lambda p:(
                    p[1] != WHOLE, p[0].scope != WHOLE, -p[0].score, p[3], -p[4], p[5])):
                if any(key(row['title']) == key(title) for row in refs):
                    continue
                chunks = db.execute('SELECT section,text,citation_id FROM reference_chunks WHERE document_id=? ORDER BY ordinal',(resource_id,)).fetchall()
                version = db.execute('SELECT sha256 FROM reference_documents WHERE id=?', (resource_id,)).fetchone()
                digest = version[0] if version else None
                seq, source = indexed_chapters(db, resource_id, digest, chunks)
                if scope == WHOLE and (sum(bool(ch['roles']) for ch in seq) < 3 or seq[0]['chapter'] != 1 or '引入问题' not in seq[0]['roles']):
                    continue
                chapters = scoped_chapters(seq, scope, chunks)
                if not chapters:
                    continue
                refs.append({'resource_id':resource_id,'sha256':digest,'title':title,'scope':scope,'scope_label':SCOPE_LABELS[scope],
                             'basis':basis, 'chapters':chapters, 'structure_source':source,
                             'recall_source':recall.get(resource_id,'topic_anchor'), 'reading_tip':reference_tip(located_headings, chapters)})
                if len(refs)==3:
                    break
        return {**compare_chapters(headings, refs), 'retrieval_mode':mode}
    except (sqlite3.Error, OSError, ValueError):
        current_app.logger.warning('Structure reference lookup unavailable', exc_info=True)
        return empty('本地论文知识库暂不可用；仍继续检查标题、目录与正文。')

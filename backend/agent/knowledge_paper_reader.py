"""Read just the selected paper version; directory entries are not quotations."""
import re

from services.pdf_reading_contents import heading_parts, pdf_outline
from services.paper_reference_index import PaperReferenceIndex, ReferenceConflict
from services.paper_writing_guide import body_locations, reading_contents, CONTENTS_LINE, CHAPTER_PREVIEW
from services.knowledge_papers import is_archived_reference


DOCUMENT_SOURCE_QUERY = re.compile(
    r'(?:(?:这|该|本)(?:份|篇|个)?(?:论文|文献|回答|资料|解读)?的?)?'
    r'(?:原文)?(?:依据|出处|来源)(?:是什么|是什么内容|是哪里|在哪里|在哪儿|在哪|有哪些|呢)?[？?。！!]*')


def valid_target(value):
    return bool(isinstance(value, dict) and set(value) == {'resource_id', 'sha256'}
            and isinstance(value['resource_id'], str) and re.fullmatch(r'[A-Za-z0-9_-]{1,150}', value['resource_id'])
            and isinstance(value['sha256'], str) and re.fullmatch(r'[a-f0-9]{64}', value['sha256']))


def _local_chapters(detail):
    # For documents without PDF navigation, retain only numbered headings tied
    # to an indexed body position. Never manufacture a missing parent title.
    positions = {(h['title'], h['location']) for h in detail['headings']}
    groups = {}
    for c in detail['chunks']:
        title, _, location = c['section'].partition(' · ')
        if ((title, location.partition(' 至 ')[0]) not in positions or CONTENTS_LINE.search(title)
                or CHAPTER_PREVIEW.match(title) or not (parts := heading_parts(title))):
            continue
        path, name = parts
        group = groups.setdefault(path[0], {'number':path[0], 'title':'', 'sections':[]})
        item = {'title':name, 'citation_id':c['citation_id']}
        if len(path) == 1 and not group['title']:
            group.update(item)
        elif len(path) > 1:
            number = '.'.join(map(str,path))
            if not any(s['number'] == number for s in group['sections']):
                group['sections'].append(dict(item,number=number))
    return [groups[i] for i in sorted(groups)]


def _quote(chunk):
    heading = chunk['section'].partition(' · ')[0]
    lines = [s.strip() for s in chunk['text'].splitlines() if s.strip()]
    if lines and lines[0] == heading:
        lines.pop(0)
    if any(CONTENTS_LINE.search(s) for s in lines[:8]):
        return ''
    paragraph = ''
    for s in lines:
        if heading_parts(s):
            break
        if re.search(r'(?:学\s*号|学校代码|中图分类号)\s*[:：]', s):
            return ''
        paragraph += (' ' if paragraph and paragraph[-1].isascii() and s[0].isascii() else '') + s
        if len(paragraph) > 140:
            break
    if len(paragraph) < 12:
        return ''
    sentence = re.split(r'(?<=[。！？])', paragraph, maxsplit=1)[0]
    return sentence[:100] + ('…' if len(sentence)>100 or sentence[-1] not in '。！？.!?' else '')


def render(title, target, chapters, chunks, question, has_directory):
    start = f'《{title}》'
    if not chapters:
        return start + '未找到可核对的章节目录，不能据此推断论文结构。', []
    asked = re.search(r'第\s*([零〇一二三四五六七八九十\d]+)\s*章', question)
    evidence_only = DOCUMENT_SOURCE_QUERY.fullmatch(question.strip()) is not None
    if asked:
        parts = heading_parts('第' + asked[1] + '章 标题')
        chapters = [c for c in chapters if parts and c['number'] == parts[0][0]]
        if not chapters:
            return start + '的已核对章节中没有找到所问章号，未引用其他论文。', []
    elif not evidence_only and not re.search(r'章节|目录|结构|安排|各章|组织|原文|哪几章|怎么分章|几章|大纲|提纲', question):
        return start + '已打开。这里可查看本篇的章节安排，或询问某一章的内容和原文依据。', []
    prefix = '按原论文目录' if has_directory else '未取得完整目录，以下仅按已定位的正文章节'
    lines = [start + '：' + prefix + ('说明。' if asked else f'，可核对 {len(chapters)} 章。')]
    if evidence_only:
        lines = [start + ('的章节安排依据本版原论文目录。' if has_directory else '未取得完整目录，章节安排仅依据本版已定位的正文标题。')]
    by_id = {c['citation_id']: c for c in chunks}
    sources = []
    for chapter in chapters[:24]:
        n, name = chapter['number'], chapter['title'] or '（章名未核实）'
        if not evidence_only:
            lines.append(f'第{n}章 {name}')
        sections = [s for s in chapter['sections'] if s['number'].count('.') == 1]
        if not sections:
            sections = chapter['sections']
        if sections and not evidence_only:
            listed = sections[:8 if asked else 2]
            lines.append('小节：' + '；'.join(f"{s['number']} {s['title']}" for s in listed) + (' 等。' if len(sections)>len(listed) else '。'))
        # One brief passage per chapter, matched by the version's own body link.
        for entry in [chapter, *sections, *chapter['sections']]:
            chunk = by_id.get(entry.get('citation_id'))
            if not chunk or not (quote := _quote(chunk)):
                continue
            location = chunk['section'].partition(' · ')[2]
            label = f'第{n}章 {name} · ' if evidence_only else ''
            lines.append(f'{label}原文（{location}）：“{quote}”')
            sources.append(dict(kind='knowledge_paper', title=title, **target, citation_id=chunk['citation_id'], section=chunk['section']))
            break
        else:
            if not evidence_only:
                lines.append('本章未定位到可核对的正文摘录。')
        if evidence_only and len(sources) == 2:
            break
    if evidence_only and not sources:
        lines.append('未定位到可核对的正文摘录，不能把目录当作正文证据。')
    if len(chapters) > 24 and not evidence_only:
        lines.append('此处仅列前 24 章，可按章号继续查看。')
    return '\n'.join(lines), sources


def explain(owner, target, question):
    if not valid_target(target):
        raise ValueError('无效的论文引用。')
    key, digest = target['resource_id'], target['sha256']
    store = PaperReferenceIndex()
    if is_archived_reference(key):
        row = store.curated_paper(key)
        if not store.states([row]).get(key, {}).get('reference_pdf'):
            if row['sha256'] != digest:
                raise ReferenceConflict('论文版本已变化。')
            return f"《{row['title']}》尚无可核对的正文索引，不能据题名推断章节。", []
    row, path = store.source(owner, key, digest)
    detail = store.get(owner, key, expected=digest)
    if detail['status'] != 'ready':
        return f"《{row['title']}》尚无可核对的正文索引，不能据题名推断章节。", []
    entries, last = pdf_outline(path, digest) if row['file_type'].upper() == 'PDF' else ((), 0)
    if row['file_type'].upper() == 'PDF':
        chapters = reading_contents([{'heading':h, 'page':p} for h,p in entries], body_locations(detail), after_page=last)
    else:
        chapters = _local_chapters(detail)
    return render(row['title'], target, chapters, detail['chunks'], question, bool(entries))

"""Project an archived paper's verified chapter markers and reviewed outcome label."""

import re
from unicodedata import normalize

from agent.writing_research import outcome_type
from services.paper_reference_index import PaperReferenceIndex, ReferenceConflict, reviewable_passage
from services.paper_section_recommendations import recommend_sections
from services.pdf_reading_contents import LEADER, heading_parts, pdf_outline


SHA256 = re.compile(r'[a-f0-9]{64}')
PDF_LINE = re.compile(r'第([1-9]\d*)页第([1-9]\d*)行')
CHAPTER = r'^第[一二三四五六七八九十\d]+章'
CONTENTS_LINE = LEADER
CHAPTER_PREVIEW = re.compile(CHAPTER + r'\s*(?:[：:]\s*[^。]{0,45}[。；]|首先|主要|详细|介绍|阐述|分析了|为(?:绪论|总结|相关技术|.*设计与实现)|'
                             r'[^。]{0,70}(?:阐述了|论述了|讨论了|介绍了|说明了|总结了|分别对))')
SETUP_HEADING = re.compile(r'实验(?:环境|设置|设备|平台)|测试(?:环境|设备)|\b(?:experimental setup|experiment environment|hardware setup)\b', re.I)
SECTION_RULES = tuple((kind, re.compile(pattern, re.I)) for kind, pattern in (
    ('evaluation', r'(?:评估|评价|性能|实验|测试)\s*指标|指标(?:定义|计算)|峰值信噪比|\bPSNR\b|性能(?:评[估价]|测试)|结果分析|效果验证|应用验证|'
                   r'实验(?:方法|方案|结果)|算法(?:评估|验证|测试|对比)|对比(?:实验|方法)|对照实验|消融|'
                   r'\b(?:evaluation metrics?|performance evaluation|experimental results?|ablation)\b'),
    ('implementation', r'(?:系统|平台|原型|软件|模块)(?:的)?\s*(?:整体|总体|详细|功能|架构)?\s*(?:架构|设计|实现|开发|部署)|'
                       r'功能实现流程|系统工作流程|数据库设计|工程实现|\b(?:implementation|deployment|system\s+(?:architecture|design|workflow))\b'),
    ('background', r'绪论|引言|研究(?:背景|动机)|需求分析|问题定义|\b(?:introduction|background|requirements)\b'),
    ('method', r'算法|方法|建模|模型(?:设计|训练)|训练流程|数据预处理|框架设计|\b(?:method(?:ology|s)?|algorithms?|modelling|modeling|model training)\b'),
    ('evaluation', r'实验|测试|验证|\b(?:experiments?|evaluation|validation|tests?|results)\b'),
))
SECTION_KINDS = ('background', 'method', 'implementation', 'evaluation')
OUTCOME_PARTS = {'application': {'implementation'}, 'algorithm': {'method'}, 'hybrid': {'implementation', 'method'}}


def reviewed_outcome(detail, requested):
    resolved = {row['citation_id']: row for row in detail['chunks'] if reviewable_passage(row['section'])}
    profile = detail['profile']
    actual = profile['outcome_type']
    ids = profile['evidence_ids']
    confirmed = (detail.get('outcome_review', {}).get('status') == 'confirmed'
                 and actual in OUTCOME_PARTS and bool(ids) and all(key in resolved for key in ids))
    match = 'unknown'
    if confirmed and requested in OUTCOME_PARTS:
        match = 'same' if actual == requested else 'partial' if OUTCOME_PARTS[actual] & OUTCOME_PARTS[requested] else 'different'
    sources = [{key: resolved[item][key] for key in ('citation_id', 'section')} for item in ids] if confirmed else []
    return {'requested': requested, 'paper': actual if confirmed else 'unspecified', 'match': match, 'sources': sources}


def body_locations(detail):
    indexed = {}
    for chunk in detail['chunks']:
        if not reviewable_passage(chunk['section']) or not chunk['text']:
            continue
        first_line, _, body = chunk['text'].partition('\n')
        if (CONTENTS_LINE.search(first_line) or CHAPTER_PREVIEW.match(first_line)
                or re.match(r'^0\.\d|^第[一二三四五六七八九十\d]+章\s*[:：]?\s*本章', first_line)):
            continue
        # Older indexes can contain the wrapped first line of a table-of-contents entry.
        lines = body.splitlines()[:12]
        if sum(bool(CONTENTS_LINE.search(line)) for line in lines) >= 2:
            continue
        prefix = first_line + ' · '
        if chunk['section'].startswith(prefix):
            location = chunk['section'][len(prefix):].partition(' 至 ')[0]
            body_chars = sum(char.isalnum() for char in body[:400])
            body_rank = 0 if body_chars >= 24 else 1 if body_chars else 2
            indexed.setdefault((first_line, location), (chunk['citation_id'], body_rank))
    return indexed


def original_sections(detail, requested, indexed=None):
    indexed = body_locations(detail) if indexed is None else indexed
    grouped = {kind: [] for kind in SECTION_KINDS}
    seen = set()
    for head in detail['headings']:
        title, location = head['title'], head['location']
        marker = (title, location)
        source = indexed.get(marker)
        position = PDF_LINE.fullmatch(location)
        if not source or not position or marker in seen:
            continue
        label = normalize('NFKC', title)
        for priority, (kind, pattern) in enumerate(SECTION_RULES):
            if pattern.search(label):
                citation, body_rank = source
                rank = (body_rank, bool(SETUP_HEADING.search(label)), priority, int(position[1]), int(position[2]))
                grouped[kind].append((rank, {'kind': kind, 'title': title, 'location': location, 'citation_id': citation}))
                seen.add(marker)
                break
    order = ('implementation', 'evaluation', 'method', 'background') if requested == 'application' else (
        'method', 'implementation', 'evaluation', 'background') if requested == 'hybrid' else ('method', 'evaluation', 'implementation', 'background')
    return [row for kind in order for _, row in sorted(grouped[kind], key=lambda item: item[0])]




def reading_contents(inventory, indexed, *, after_page=0):
    # Match body links by number AND title; a TOC page alone is not a link to the body.
    body = {}
    for (title, location), (citation, rank) in indexed.items():
        parts, position = heading_parts(title), PDF_LINE.fullmatch(location)
        if not parts or not position or int(position[1]) <= after_page:
            continue
        path, name = parts
        key = path, ''.join(name.split()).casefold()
        entry = (rank, int(position[1]), int(position[2]), citation, name)
        body.setdefault(key, []).append(entry)
    groups, seen = {}, set()
    headings = [(parts, row.get('page')) for row in inventory if (parts := heading_parts(row['heading']))]
    if not headings:
        headings = [((path, min(values)[-1]), None) for (path, _), values in body.items()]
    for (path, name), target_page in sorted(headings, key=lambda pair: pair[0][0]):
        key = path, ''.join(name.split()).casefold()
        if key in seen:
            continue
        seen.add(key)
        chapter = groups.setdefault(path[0], {'number': path[0], 'title': '', 'sections': []})
        source = min((entry for entry in body.get(key, ()) if not target_page or entry[1] == target_page), default=None)
        link = {'page': source[1], 'citation_id': source[3]} if source and source[0] < 2 else {}
        if len(path) == 1:
            if not chapter['title']:
                chapter.update(title=name, **link)
        else:
            chapter['sections'].append({'number': '.'.join(map(str, path)), 'title': name, **link})
    return list(groups.values())


def paper_writing_guide(owner, resource_id, expected, requested, *, subject=None, focus=''):
    if not isinstance(expected, str) or not SHA256.fullmatch(expected):
        raise ValueError('请提供本次选择的论文版本。')
    if subject is not None:
        if (not isinstance(subject, str) or not 1 <= len(subject.strip()) <= 200 or '\x00' in subject
                or not isinstance(focus, str) or len(focus.strip()) > 200 or '\x00' in focus):
            raise ValueError('请填写不超过 200 字的写作主题和关注点。')
        subject, focus = subject.strip(), focus.strip()
    requested = outcome_type(requested)
    store = PaperReferenceIndex()
    resource = store.curated_paper(resource_id)
    state = store.states([resource]).get(resource_id, {})
    data = {'title': resource['title'], 'resource_id': resource_id, 'sha256': expected}
    if subject is not None:
        data['recommendation'] = {'subject': subject, 'focus': focus, 'items': []}
    if not state.get('reference_pdf'):
        if resource['sha256'] != expected:
            raise ReferenceConflict('原文版本已变化，无法查看本次核对对应的写法参考。')
        return {**data, 'status': 'catalog_only', 'outcome': None, 'sections': []}
    detail = store.get(owner, resource_id)
    if detail['sha256'] != expected or detail['status'] != 'ready':
        raise ReferenceConflict('原文版本已变化，无法查看本次核对对应的写法参考。')
    indexed = body_locations(detail)
    sections = original_sections(detail, requested, indexed)
    pdf, path = store.pdf_asset(resource_id)
    if pdf['sha256'] != expected:
        raise ReferenceConflict('PDF 版本已变化，请重新打开论文。')
    entries, last_contents_page = pdf_outline(path, expected)
    data['contents'] = reading_contents([{'heading': s, 'page': p} for s, p in entries],
                                        indexed, after_page=last_contents_page) if entries else []
    if subject is not None:
        data['recommendation']['items'] = recommend_sections(sections, detail['chunks'], requested, focus or subject)
    return {**data, 'status': 'ready', 'outcome': reviewed_outcome(detail, requested), 'sections': sections}

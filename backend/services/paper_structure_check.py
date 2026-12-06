"""Inspect Word chapter organization separately from its saved table of contents."""

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass, replace
import re
from unicodedata import normalize

from docx.oxml.ns import qn

from services.check_docx_reader import TOC_STYLE
from services.paper_structure_content import ChapterAlignment
from services.paper_structure_knowledge import assess as assess_knowledge, empty as no_knowledge
from services.paper_structure_numbering import WordHeadingNumbering

P = qn('w:p')
TABLE = qn('w:tbl')
HIDDEN = {qn('w:txbxContent'), qn('w:del'), qn('w:moveFrom')}
NON_BODY = HIDDEN | {TABLE}
EMBEDDED_MATERIAL = {qn('w:drawing'), qn('w:pict'), qn('w:object'), qn('m:oMath')}
HEADING_STYLE = re.compile(r'(?:heading|标题)\s*([1-9])', re.I)
CAPTION_STYLE = re.compile(r'caption|题注', re.I)
FIELD = re.compile(r'^\s*TOC\b', re.I)
INLINE_LIST_NUMBER = re.compile(r'^\s*LISTNUM\b', re.I)
DEPTH = re.compile(r'\\o\s+"([1-9])-([1-9])"', re.I)
SPECIAL_TOC = re.compile(r'(?:^|\s)\\[btf](?=\s|$)', re.I)
CAPTION_TOC = re.compile(r'(?:^|\s)\\[ac](?=\s|$)', re.I)
PAGE_REF = re.compile(r'\bPAGEREF\s+(_Toc[\w]+)', re.I)
CHAPTER = re.compile(r'^第\s*([一二三四五六七八九十百\d]{1,12})\s*章\s*[:、. ]*')
ENGLISH_CHAPTER = re.compile(r'^chapter\s+(\d{1,4})\b\s*[:.\- ]*', re.I)
TOC_END_NUMBER = re.compile(r'(?:\t+|[.\u2026\u00b7]{2,}|\s{2,})\s*(?:\d+|[IVXLCDM]+)\s*$', re.I)
CHAPTER_MENTION = re.compile(
    r'^(?:(?:主要|重点|首先|将|则|中|已|详细|简要|分别|对.{1,12})\s*)?'
    r'(?:介绍|讨论|阐述|描述|给出|列出|分析了|总结了|提出了|展示了|详见|包括)|'
    r'^(?:的|所(?:述|提出|展示|列出)|中(?:的|介绍|使用|提出)|以及|和第|至第|到第|'
    r'(?:will|is|describes?|presents?|covers?|discuss(?:es)?|explains?|shows?)\b)',
    re.I)
SENTENCE_END = re.compile(r'[。！？；!?;]|\.(?=\s|$)')
TOC_TITLES = {'目录', 'table of contents', 'contents'}
UNSTYLED_BOUNDARY = re.compile(r'^(?:参考文献|致谢|附录(?:\s+[A-Z])?|references|acknowledgements?|appendix)$', re.I)
NUMBER = re.compile(r'^(\d+(?:\.\d+){1,8})(?![.\d])\s*[:、. ]*|^(\d+)[.):、\s]+(?=\D)')
EXPLICIT_NUMBER = re.compile(r'\d{1,4}(?:\.\d{1,4}){0,8}')
NON_CHAPTER = re.compile(r'^(?:(?:中英文|中文|英文)?摘要|abstract|致谢|acknowledg(?:e)?ments?|附录|appendix)(?:$|\s|[:：])', re.I)
MAX_ENTRIES = 600
MAX_ISSUES = 120
ROLES = {
    '绪论': r'绪论|引言|研究背景|introduction',
    '背景与相关工作': r'背景|相关工作|国内外.*现状|文献综述|理论基础|related work|literature review',
    '方法与设计': r'方法|算法|模型|需求分析|方案设计|methodology',
    '系统实现': r'系统.*(?:设计|实现)|实现(?:与|及)|system implementation',
    '实验与评价': r'实验|试验|测试|评[估价]|结果|验证|evaluation|experiments?|results',
    '结论': r'总结与展望|总结与讨论|^(?:结论|结语|全文总结|总结|conclusions?)$',
    '参考文献': r'^(?:参考文献|references|bibliography)$',
}
CORE_ROLES = {'方法与设计', '系统实现', '实验与评价'}


@dataclass(frozen=True)
class Entry:
    text: str
    label: str
    number: str
    level: int
    paragraph: int
    bookmarks: tuple
    word_number: bool = False
    number_unresolved: bool = False


def _property(element, name):
    props = element.find(qn('w:pPr'))
    return None if props is None else props.find(qn('w:' + name))


def _style_chain(paragraph, styles):
    style = _property(paragraph, 'pStyle')
    identifier = style.get(qn('w:val')) if style is not None else None
    seen = set()
    while identifier and identifier not in seen:
        seen.add(identifier)
        spec = styles.get(identifier)
        name = spec.find(qn('w:name')) if spec is not None else None
        yield identifier, name.get(qn('w:val'), '') if name is not None else '', spec
        base = spec.find(qn('w:basedOn')) if spec is not None else None
        identifier = base.get(qn('w:val')) if base is not None else None


def _outline_level(paragraph, chain):
    for element in (paragraph, *(spec for _, _, spec in chain if spec is not None)):
        value = _property(element, 'outlineLvl')
        if value is not None:
            level = value.get(qn('w:val'), '')
            return int(level) + 1 if level in '012345678' and len(level) == 1 else None
    for identifier, name, _ in chain:
        match = HEADING_STYLE.fullmatch(identifier) or HEADING_STYLE.fullmatch(name)
        if match:
            return int(match[1])
    return None


def _visible_text(paragraph, *, toc=False, normalize_typography=True):
    parts = []
    for node in paragraph.iter():
        # Ignore nested shapes, fields' deleted content, and inactive tracked text.
        ancestor = node.getparent()
        while ancestor is not None and ancestor is not paragraph and ancestor.tag not in NON_BODY | {P}:
            ancestor = ancestor.getparent()
        if node is not paragraph and ancestor is not paragraph:
            continue
        if node.tag == qn('w:t'):
            parts.append(node.text or '')
        elif node.tag == qn('w:tab') and node.getparent().tag == qn('w:r'):
            parts.append('\t')
    text = ''.join(parts).strip()
    if normalize_typography:
        text = normalize('NFKC', text)
    return TOC_END_NUMBER.sub('', text) if toc else text


def _entry(text, level, index, bookmarks):
    number = ''
    if match := CHAPTER.match(text) or ENGLISH_CHAPTER.match(text):
        digits = '零一二三四五六七八九'
        token = match[1]
        if token.isdecimal():
            number = str(int(token))
        elif token in digits:
            number = str(digits.index(token))
        elif re.fullmatch(r'[一二三四五六七八九]?十[一二三四五六七八九]?', token):
            tens, units = token.split('十')
            number = str(10 * (digits.index(tens) if tens else 1) + (digits.index(units) if units else 0))
        else:
            number = token
    elif match := NUMBER.match(text):
        number = match[1] or match[2]
    label = ' '.join(text[match.end():].split()).casefold() if match else text.casefold()
    return Entry(text, label, number, level, index, tuple(dict.fromkeys(bookmarks)))


def _toc_fields(body):
    # Keep nested PAGEREF fields separate from the outer TOC.
    stack, codes, starts, ends = [], [], set(), set()
    has_listnum = False

    def remember(code):
        nonlocal has_listnum
        has_listnum |= bool(INLINE_LIST_NUMBER.match(code))
        if FIELD.match(code) and not CAPTION_TOC.search(code):
            codes.append(code)
            return True
        return False

    def boundary(positions, node):
        paragraph = next(node.iterancestors(P), None)
        if paragraph is not None:
            positions.add(paragraph)

    for node in body.iter():
        if node.tag == qn('w:fldChar'):
            kind = node.get(qn('w:fldCharType'))
            if kind == 'begin':
                stack.append([])
            elif kind == 'separate' and stack and isinstance(stack[-1], list):
                stack[-1] = remember(''.join(stack[-1]))
                if stack[-1]:
                    boundary(starts, node)
            elif kind == 'end' and stack:
                field = stack.pop()
                if isinstance(field, list):
                    field = remember(''.join(field))
                if field:
                    boundary(ends, node)
        elif node.tag == qn('w:instrText') and stack and isinstance(stack[-1], list):
            stack[-1].append(node.text or '')
        elif node.tag == qn('w:fldSimple') and remember(node.get(qn('w:instr'), '')):
            boundary(starts, node)
            boundary(ends, node)
    return codes, starts, ends, has_listnum


def _has_visible_material(element, *, table=False):
    for node in element.iter():
        if node.tag not in EMBEDDED_MATERIAL and not (table and node.tag == qn('w:t') and (node.text or '').strip()):
            continue
        if not any(parent.tag in HIDDEN for parent in node.iterancestors()):
            return True
    return False


def _is_toc_title(text):
    return text.casefold() in TOC_TITLES or text.replace(' ', '') == '目录'


def _manual_chapter(text, index):
    number = CHAPTER.match(text) or ENGLISH_CHAPTER.match(text)
    if not number or len(text) > 60:
        return None
    label = text[number.end():].strip()
    if (sum(char.isalnum() for char in label) < 2 or SENTENCE_END.search(label)
            or CHAPTER_MENTION.search(label)
            or re.match(r'^(?:是|为)?[^，,：:]{1,24}[，,：:]\s*(?:本章|对.{1,16}进行|介绍|说明|重点|主要|阐述|指出|综述)', label)):
        return None
    return _entry(text, 1, index, ())


def _page_break_before(paragraph):
    marker = _property(paragraph, 'pageBreakBefore')
    if marker is not None and marker.get(qn('w:val'), '1').lower() not in ('0', 'off', 'false'):
        return True
    # A leading page break is also an explicit boundary, unlike Word's generated pagination marks.
    for node in paragraph.iter(qn('w:br'), qn('w:t')):
        if node.tag == qn('w:t') and (node.text or '').strip():
            return False
        if node.tag == qn('w:br') and node.get(qn('w:type')) == 'page':
            return True
    return False


def inspect_structure(document, *, filename='', review_reader=None):
    root = document.element.body
    styles = {node.get(qn('w:styleId')): node for node in document.styles.element.findall(qn('w:style'))}
    codes, toc_starts, toc_ends, has_listnum = _toc_fields(root)
    headings, directory, manual = [], [], []
    alignment = ChapterAlignment()
    numbering = WordHeadingNumbering(document, has_inline_list_fields=has_listnum)
    overall = no_knowledge('章节读取不完整，未作整篇结构判定。')

    def finish(*args):
        return {'knowledge_structure': overall, **_report(*args)}
    coverage, current_chapter, index = {}, None, 0
    in_directory = in_toc_field = toc_ended = False
    for paragraph in root.iter(P, TABLE):
        if paragraph.tag == TABLE:
            if (current_chapter is not None and coverage[current_chapter] == 'empty'
                    and not any(parent.tag in NON_BODY or parent.tag == P for parent in paragraph.iterancestors())
                    and _has_visible_material(paragraph, table=True)):
                coverage[current_chapter] = 'present'
            continue
        index += 1
        ancestors = {parent.tag for parent in paragraph.iterancestors()}
        if ancestors.intersection(HIDDEN | {P}):
            continue
        chain = tuple(_style_chain(paragraph, styles))
        auto_number = numbering.observe(paragraph, chain)
        if TABLE in ancestors:
            continue
        if toc_ended:
            in_directory = in_toc_field = False
        if paragraph in toc_starts:
            in_directory = in_toc_field = True
        toc_ended = paragraph in toc_ends
        style = next((match for ident, name, _ in chain
                      if (match := TOC_STYLE.fullmatch(ident) or TOC_STYLE.fullmatch(name))), None)
        if in_toc_field and not style:
            continue
        level = None if style else _outline_level(paragraph, chain)
        raw = _visible_text(paragraph, toc=style is not None, normalize_typography=bool(style or level))
        text = ' '.join(raw.split())
        if not text:
            if not style and not level and current_chapter is not None and coverage[current_chapter] == 'empty':
                if _has_visible_material(paragraph):
                    coverage[current_chapter] = 'present'
            continue
        if style:
            in_directory = True
            bookmarks = [node.get(qn('w:anchor'), '') for node in paragraph.iter(qn('w:hyperlink'))]
            if not any(bookmarks):
                bookmarks = PAGE_REF.findall(''.join(node.text or '' for node in paragraph.iter(qn('w:instrText'))))
            directory.append(_entry(text, int(style[1]), index, (name for name in bookmarks if name)))
        elif level:
            entry = _entry(text, level, index, (node.get(qn('w:name'), '') for node in paragraph.iter(qn('w:bookmarkStart'))))
            if auto_number is not None:
                number, prefix = auto_number
                if not number or entry.number:
                    entry = replace(entry, number='', number_unresolved=True)
                else:
                    entry = replace(entry, text=f'{prefix} {entry.text}', number=number, word_number=True)
            is_toc_title = _is_toc_title(text)
            in_directory = is_toc_title
            if level == 1:
                alignment.begin(entry.text, entry.label, index)
                current_chapter = None if is_toc_title else index
                if current_chapter is not None:
                    coverage[current_chapter] = 'empty'
            if not is_toc_title:
                if level > 1:
                    alignment.subheading(entry.text, entry.label, level, index)
                headings.append(entry)
            if review_reader is not None:
                review_reader.heading(level, entry.text, index)
        else:
            label = normalize('NFKC', text)
            caption = any(CAPTION_STYLE.fullmatch(ident) or CAPTION_STYLE.fullmatch(name) for ident, name, _ in chain)
            toc_title = not caption and _is_toc_title(label)
            numbered_row = TOC_END_NUMBER.search(normalize('NFKC', raw))
            candidate = _manual_chapter(label, index) if not caption and not numbered_row else None
            if toc_title:
                in_directory = True
            elif in_directory and not caption and not numbered_row:
                if _page_break_before(paragraph) or (not candidate and len(label) >= 20 and SENTENCE_END.search(label)):
                    in_directory = False
            if candidate and not in_directory:
                manual.append(candidate)
            if review_reader is not None and not caption:
                if toc_title or (not in_directory and (candidate or UNSTYLED_BOUNDARY.fullmatch(label)
                        or re.fullmatch(r'(?:中文|英文)?摘\s*要|abstract', label, re.I))):
                    review_reader.heading(1, text, index)
                elif not in_directory and not numbered_row:
                    review_reader.body(index, text)
            if not caption and (toc_title or not in_directory and (candidate or UNSTYLED_BOUNDARY.fullmatch(label))):
                alignment.stop_at_unstyled_boundary()
                if current_chapter is not None and coverage[current_chapter] == 'empty':
                    coverage[current_chapter] = 'uncertain'
                current_chapter = None
            else:
                if not caption and not in_directory and not numbered_row:
                    alignment.add(index, text)
                if current_chapter is not None and coverage[current_chapter] == 'empty':
                    if ((not caption and not in_directory and not numbered_row
                            and any(char.isalnum() for char in text)) or _has_visible_material(paragraph)):
                        coverage[current_chapter] = 'present'
        if len(directory) + len(headings) + len(manual) > MAX_ENTRIES:
            return finish(directory, headings, 0, [], ['目录或正文标题过多，未完成全面对照。'], alignment, coverage, manual)

    chapters = sorted([h for h in headings if h.level == 1] + manual, key=lambda h: h.paragraph)
    located, parent_title = [], ''
    for h in headings:
        if h.level == 1:
            parent_title = h.label
        if not NON_CHAPTER.search(parent_title):
            located.append((h.text, h.label, h.paragraph, parent_title))
    overall = assess_knowledge(document, [h.label for h in chapters if not NON_CHAPTER.search(h.label)], filename,
                               located_headings=located)
    if manual and overall['references']:
        overall['message'] += '部分章标题由编号推定，请确认标题层级。'
    if not directory:
        reason = '自动目录没有可读取的书面条目，请在 Word 中更新整个目录后复检。' if codes else '未识别到可对照的 Word 目录条目；手写目录请人工核对。'
        return finish(directory, headings, 0, [], [reason], alignment, coverage, manual)
    if not headings and not manual:
        return finish(directory, headings, 0, [], ['未识别到带标题样式或大纲级别的正文标题，无法可靠对照。'], alignment, coverage, manual)
    if len(codes) > 1:
        return finish(directory, headings, 0, [], ['识别到多份目录，暂不自动合并或判定。'], alignment, coverage, manual)

    depth = DEPTH.search(codes[0]) if codes and not SPECIAL_TOC.search(codes[0]) else None
    if depth and int(depth[1]) <= int(depth[2]):
        scope = range(int(depth[1]), int(depth[2]) + 1)
    else:
        scope = None
    warnings = [] if scope is not None else ['无法确认目录应覆盖的层级或范围，本次只对照已有目录条目。']
    indexes = [defaultdict(list) for _ in range(3)]
    for heading in headings:
        for name in heading.bookmarks:
            indexes[0][name].append(heading)
        if heading.label:
            indexes[1][heading.label].append(heading)
        if heading.number:
            indexes[2][heading.number].append(heading)
    manual_by_label = defaultdict(list)
    for heading in manual:
        manual_by_label[heading.label].append(heading)
    matched, issues, last = set(), [], 0
    numbering = {'automatic_checked': 0, 'unverified': 0}

    def issue(code, entry=None, heading=None):
        issues.append({'code': code, 'toc': entry.text[:300] if entry else None,
                       'body': heading.text[:300] if heading else None, 'paragraph': heading.paragraph if heading else None})

    uncertain_toc_branch = False
    for entry in directory:
        if entry.level == 1:
            uncertain_toc_branch = False
        anchors = {heading for name in entry.bookmarks for heading in indexes[0].get(name, ())}
        candidates = list(anchors) or indexes[1].get(entry.label, [])
        if not candidates and entry.level == 1:
            unstyled = [heading for heading in manual_by_label.get(entry.label, ())
                        if not entry.number or not heading.number or entry.number == heading.number]
            if unstyled:
                uncertain_toc_branch = True
                issue('body_heading_unstyled' if len(unstyled) == 1 else 'ambiguous_match',
                      entry, unstyled[0] if len(unstyled) == 1 else None)
                continue
        candidates = candidates or indexes[2].get(entry.number, [])
        if len(candidates) > 1 and entry.number and not anchors:
            narrowed = [heading for heading in candidates if heading.number == entry.number]
            candidates = narrowed or candidates
        if len(candidates) > 1:
            issue('ambiguous_match', entry)
            continue
        if not candidates:
            if entry.level == 1 and manual:
                uncertain_toc_branch = True
            issue('unconfirmed_body_heading' if uncertain_toc_branch or not headings else 'not_in_body', entry)
            continue
        heading = candidates[0]
        if heading.paragraph in matched:
            issue('duplicate_toc', entry, heading)
            continue
        matched.add(heading.paragraph)
        if entry.label != heading.label:
            issue('title_mismatch', entry, heading)
        if heading.number_unresolved or bool(entry.number) != bool(heading.number):
            numbering['unverified'] += 1
        elif entry.number and heading.number:
            if heading.word_number:
                numbering['automatic_checked'] += 1
            if _canonical_number(entry.number) != _canonical_number(heading.number):
                issue('number_mismatch', entry, heading)
        if entry.level != heading.level:
            issue('level_mismatch', entry, heading)
        if heading.paragraph < last:
            issue('order_mismatch', entry, heading)
        last = max(last, heading.paragraph)
    ambiguous = any(row['code'] == 'ambiguous_match' for row in issues)
    if scope is not None and not ambiguous:
        for heading in headings:
            if heading.level in scope and heading.paragraph not in matched:
                issue('not_in_toc', heading=heading)
    if numbering['unverified']:
        warnings.append('部分自动生成或手写编号无法可靠读取或对应，未判定这些编号是否一致。')
    return finish(directory, headings, len(matched), issues, warnings, alignment, coverage, manual, numbering)


def _canonical_number(number):
    if EXPLICIT_NUMBER.fullmatch(number):
        return '.'.join(str(int(part)) for part in number.split('.'))
    return number


def _number_path(entry):
    if EXPLICIT_NUMBER.fullmatch(entry.number):
        parts = tuple(int(part) for part in entry.number.split('.'))
        if len(parts) == entry.level:
            return parts
    return None


def _reasonableness(headings, coverage, manual, partial):
    chapters, findings, first = [], [], {}
    main_chapters, parents, sibling_numbers = [], [], {}
    manual_positions = [row.paragraph for row in manual]
    manual_before, unknown_parent = 0, False

    def report(code, message, entry=None, related=None):
        if len(findings) < 20:
            finding = {'code': code, 'message': message, 'title': entry.text[:160] if entry else None,
                       'paragraph': entry.paragraph if entry else None}
            if related is not None:
                finding.update(related_title=related.text[:160], related_paragraph=related.paragraph)
            findings.append(finding)

    if manual:
        report('manual_chapter_headings', '疑似章标题未设置 Word 大纲级别。请核对下方位置，并为确认为章标题的段落应用“标题 1”。')
    elif not headings:
        report('unreadable', '没有可读取的 Word 大纲标题，无法判断章节组织。请设置正文标题样式后复检。')
    if partial:
        report('partial', '标题数量超过处理范围，以下是已读取部分的线索。')
    for entry in headings:
        boundary_count = bisect_left(manual_positions, entry.paragraph)
        if boundary_count != manual_before:
            parents.clear()
            manual_before = boundary_count
            unknown_parent = True
        if entry.level == 1:
            unknown_parent = False
        while parents and parents[-1].level >= entry.level:
            parents.pop()
        parent = parents[-1] if parents else None
        if entry.level > (parent.level if parent else 0) + 1 and (parent or not unknown_parent):
            report('level_jump', '这里跳过了上一级标题，请检查小节是否有正确的上级。', entry)
        path = _number_path(entry)
        if path and (entry.level == 1 or parent and parent.level == entry.level - 1):
            parent_path = _number_path(parent) if parent else None
            if parent_path and path[:-1] != parent_path:
                report('number_parent_mismatch', '小节编号与所属上级的编号不一致。', entry, parent)
            sibling_key = (parent.paragraph if parent else None, path)
            previous = sibling_numbers.setdefault(sibling_key, entry)
            if previous is not entry:
                report('duplicate_heading_number', '同一上级下有两个标题用了相同的编号。', entry, previous)
        parents.append(entry)
        if entry.level != 1:
            continue
        label = entry.label
        if len(label) > 120 or NON_CHAPTER.search(label):
            continue
        roles = [name for name, pattern in ROLES.items() if re.search(pattern, label, re.I)]
        chapters.append({'title': entry.text[:160], 'paragraph': entry.paragraph, 'roles': roles})
        if '参考文献' not in roles and (entry.number or roles):
            main_chapters.append(entry)
        for role in roles:
            first.setdefault(role, entry)
    if headings and not partial:
        if not chapters:
            report('no_top_level', '识别到正文标题，但没有可判断的一级章节。请核对标题层级。')
        else:
            for role in ('绪论', '结论'):
                if role not in first and not manual:
                    report('not_located', f'未从一级标题定位到「{role}」的职能；若正文已覆盖，可保留现有组织。')
            core = [entry for role, entry in first.items() if role in CORE_ROLES]
            if not core and not manual:
                report('no_core', '未从一级标题辨识出方法、实现或验证章节。请复核主体内容是否有清楚的组织线索。')
            if core and '绪论' in first and min(entry.paragraph for entry in core) < first['绪论'].paragraph:
                report('intro_order', '部分研究主体章节出现在绪论之前，请复核章节顺序。', first['绪论'])
            conclusion = first.get('结论')
            if conclusion and any(row['paragraph'] > conclusion.paragraph and CORE_ROLES.intersection(row['roles']) for row in chapters):
                report('conclusion_order', '仍有研究主体章节排在结论之后，请检查是否需要调整。', conclusion)
            references = first.get('参考文献')
            if references and conclusion and references.paragraph < conclusion.paragraph:
                report('references_order', '参考文献排在结论之前，请核对是否符合本论文的组织要求。', references)
            if any(coverage.get(entry.paragraph) == 'present' for entry in main_chapters):
                for entry in main_chapters:
                    if coverage.get(entry.paragraph) == 'empty':
                        report('empty_chapter', '此章只读取到标题或题注，未读取到正文、表格、插图或公式，请核对是否待补。', entry)
    return {'state': 'unreadable' if not headings or not chapters else 'review' if findings else 'no_obvious_issue',
            'chapters': chapters[:60], 'chapters_truncated': len(chapters) > 60, 'findings': findings,
            'manual_headings': [{'title': row.text, 'paragraph': row.paragraph} for row in manual[:20]],
            'manual_heading_count': len(manual)}


def _report(directory, headings, matches, issues, warnings, alignment, coverage, manual, numbering=None):
    uncertain_issues = {'ambiguous_match', 'body_heading_unstyled', 'unconfirmed_body_heading'}
    mismatches = sum(row['code'] not in uncertain_issues for row in issues)
    partial = len(directory) + len(headings) + len(manual) > MAX_ENTRIES
    return {'state': 'mismatch' if mismatches else 'needs_review' if warnings or issues else 'consistent',
            'summary': {'toc_count': len(directory), 'heading_count': len(headings),
                        'matched_count': matches, 'mismatch_count': mismatches, 'review_count': len(issues) - mismatches},
            'warnings': warnings, 'issues': issues[:MAX_ISSUES], 'truncated': len(issues) > MAX_ISSUES,
            'numbering': numbering if numbering is not None else {'automatic_checked': 0, 'unverified': 0},
            'reasonableness': _reasonableness(headings, coverage, manual, partial),
            'content_alignment': alignment.report(document_truncated=partial)}

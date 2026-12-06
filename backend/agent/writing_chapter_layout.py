"""Check explicit placement claims against the final outline, never against retrieved papers."""
import re


ALGORITHM = re.compile(r'(?:算法|模型|方法|预测|检测|异常发现)(?:的)?(?:性能|效果|精度|有效性|对比)?(?:评估|评价|评测|验证|实验)|算法效果|模型性能')
PLATFORM = re.compile(r'(?:平台|系统|功能|端到端|集成|软件)(?:的)?(?:功能|集成|实现与|设计与|功能与)?(?:测试|验证|验收)|联调')
SPLIT = re.compile(r'分章|分别.{0,5}成章|分别.{0,6}(?:两|不同)章|独立成章')
TOGETHER = re.compile(r'合章|合并.{0,5}章|同一章|同章')
NUMBER = re.compile(r'第\s*[一二三四五六七八九十零〇0-9]+\s*[章节]')
STUDENT_CHAPTER = re.compile(r'(?P<owner>本论文|本次目录|本目录|本提纲|建议目录)(?:的)?\s*'
                            r'第\s*(?P<explicit>[1-8一二三四五六七八])\s*章'
                            r'|第\s*(?P<bare>[1-8一二三四五六七八])\s*章')
QUOTED_HEADING = re.compile(r'\s*(?:中(?:的)?|的|标题(?:强调|为)?)?\s*[‘“《「"\']([^’”》」"\']+)[’”》」"\']')
CHAPTER_MESSAGE = '生成的分章说明与目录或参考来源无法对应，本次未保存建议。请重新预览后生成。'
SOURCE_CONTEXT = re.compile(r'参考|原文|原论文|范文|样稿|该文|该论文|文献|摘录|作者|他文|所引')
ASSESSMENT = re.compile(r'(算法|模型|方法)(?:性能|效果|有效性)(评估|评价)')
CHAPTER_FUNCTION = re.compile(r'(?:算法|模型|方法)(?:评估|评价)|功能测试|平台测试|系统测试|系统实现|需求分析')
DRAFT_LOCATION = re.compile(
    r'(?P<intro>(?:^|(?<=[，,。；;！？\n]))\s*(?:建议|可以|可|应当|应|宜|拟|计划)?在'
    r'|放在|放到|安排在|归入|纳入|写在|置于)\s*第\s*(?P<num>[1-8一二三四五六七八])\s*章\s*(?:的\s*)?')
LOCATION_LABEL = re.compile(r'[‘“《「"\']([^’”》」"\']+)[’”》」"\']')


class ChapterClaimError(ValueError):
    pass


def titles(node):
    yield node['title']
    for child in node.get('children', ()):
        yield from titles(child)


def bind_draft_locations(text, chapters, sources, *, link_target=None, evidence_id=None):
    """Resolve a writing destination, not a claim about a chapter in the source paper."""
    student_part = text
    if evidence_id:
        # The reason may state a destination, then independently attribute an idea to its selected source.
        attribution = re.search(r'[,，；;]\s*(?:借鉴|参考|参照|依据|呼应)\s*' + re.escape(evidence_id) + r'(?![A-Za-z0-9])', text)
        if attribution:
            student_part = text[:attribution.start()]
    if (SOURCE_CONTEXT.search(student_part) or re.search(r'借鉴|参照|论文中|文中|该研究|这篇论文|(?<![A-Za-z0-9])E\d+', student_part)
            or any(s.get('title') and s['title'] in student_part for s in sources)):
        return text

    def replace(m):
        token = m['num']
        index = int(token) if token.isascii() else '一二三四五六七八'.index(token) + 1
        if index > len(chapters) or (link_target is not None and index != link_target):
            return m[0]
        tail = student_part[m.end():].lstrip()
        node = chapters[index - 1]
        names = list(titles(node))
        quote = LOCATION_LABEL.match(tail)
        if quote:
            heading, rest = quote[1].strip(), tail[quote.end():].lstrip()
        else:
            # No quotation marks: use an actual complete title delimited by a location word.
            heading = max((h for h in names if tail.startswith(h) and
                           re.match(r'(?:小节|一节|部分|节|中|内|$|[。；;，,])', tail[len(h):])), key=len, default='')
            rest = tail[len(heading):]
        if not heading:
            return m[0]
        if m['intro'].strip() == '在' and not re.match(r'(?:(?:小节|一节|部分|节)?[中内])?(?:说明|安排|介绍|单列|设置|补充|讨论|列出|展示|采用)', rest):
            return m[0]
        if re.match(r'小节|一节|节', rest):
            names = names[1:]
        if heading not in names:
            # Allow a unique short form such as “功能测试” for “功能测试与可用性验证”.
            if len(heading) < 2 or sum(bool(re.match(re.escape(heading) + r'[与及和]', h)) for h in names) != 1:
                return m[0]
        return m['intro'] + '《' + node['title'] + '》的'

    return DRAFT_LOCATION.sub(replace, student_part) + text[len(student_part):]


def _subject_points_to(tail, headings, index):
    """Match a positive subject to exactly one chapter, not arbitrary words anywhere in the sentence."""
    subject = re.sub(r'^\s*(?:中的|的|中)?\s*', '', tail)
    excluded = ''
    if subject.startswith('不'):
        scope = re.match(r'^不(?:出现|涉及|包含|讨论)([^，,；;。！？]+)[，,]\s*(?:确保|聚焦|突出)(.+)', subject)
        if not scope or NUMBER.search(scope[1]):
            return False
        excluded, subject = scope.groups()
    subject = ASSESSMENT.sub(r'\1\2', subject)
    # Accept a whole heading or a known chapter function, never a loose substring of the prose.
    function = CHAPTER_FUNCTION.match(subject)
    candidates = {h for group in headings for h in group if len(h) >= 2 and subject.startswith(h)}
    if function:
        candidates.add(function[0])
    if not candidates:
        return False
    anchor = max(candidates, key=len)
    rest = subject[len(anchor):]
    if rest and not re.match(r'[\s，,。；;！？、：:]|的|不|应|需|可|宜|要|建议', rest):
        return False
    if anchor in ASSESSMENT.sub(r'\1\2', excluded):
        return False
    return [i for i, group in enumerate(headings, 1) if any(anchor in h for h in group)] == [index]


def bind_student_chapter_mentions(advice, payload):
    """Resolve draft ordinals before closure can reorder chapters. Never edit quotations or sources."""
    if advice.get('schema_version') != 3:
        return advice
    chapters = advice['outline']
    reviewed = _has_reviewed_sources(payload)
    headings = [[ASSESSMENT.sub(r'\1\2', h) for h in titles(ch)] for ch in chapters]
    placement = placement_summary(advice, payload['fields'])

    def resolve(text, current=None, *, source_reason=False):
        if not source_reason:
            text = bind_draft_locations(text, chapters, payload['sources'])
        if not reviewed:
            return text
        resolved = []
        def replace(m):
            token = m.group('explicit') or m.group('bare')
            index = int(token) if token.isascii() else '一二三四五六七八'.index(token) + 1
            if index > len(chapters):
                return m[0]
            chapter = chapters[index - 1]
            prefix = re.split(r'[。；！？\n]', text[:m.start()])[-1].strip()
            tail = re.split(r'[。；！？\n]', text[m.end():], maxsplit=1)[0]
            quote = QUOTED_HEADING.match(tail)
            if not m.group('owner'):
                # Legacy advice can contrast two uniquely located draft roles in one sentence.
                # Do not infer a destination from a bare ordinal or a source-side comparison.
                if (not source_reason and placement and placement['mode'] == '分章'
                        and not SOURCE_CONTEXT.search(text) and not re.search(r'借鉴|参照|E\d+', text)
                        and not any(s.get('title') and s['title'] in text for s in payload['sources'])
                        and prefix.endswith('与')):
                    for here, other, left, right in (
                        ('algorithm','platform',ALGORITHM,PLATFORM), ('platform','algorithm',PLATFORM,ALGORITHM)):
                        if placement[other] != [index]:
                            continue
                        start = max(text.rfind(sep, 0, m.start()) for sep in '。；！？\n')
                        anchored = any(n == placement[here][0] and pos > start for n,pos in resolved)
                        if ((anchored and re.fullmatch(r'(?:的)?职责边界清晰[。！]?',tail)) or
                                (left.match(prefix) and right.match(tail.removeprefix('的')))):
                            return '《' + chapter['title'] + '》一章'
                # Within a chapter point, "区别于第N章的X，本章..." compares two draft chapters.
                contrast = (current is not None and current != index and prefix in ('区别于', '不同于', '有别于')
                            and re.search(r'[，,]\s*本章', tail))
                if (source_reason or (prefix and not contrast) or SOURCE_CONTEXT.search(text)
                        or any(s.get('title') and s['title'] in text for s in payload['sources'])
                        or (not quote and not _subject_points_to(tail, headings, index))):
                    return m[0]
                if quote:
                    anchor = ASSESSMENT.sub(r'\1\2', quote[1].strip())
                    if sum(any(anchor in h for h in group) for group in headings) != 1:
                        return m[0]
            if quote and (len(quote[1].strip()) < 2 or not any(quote[1].strip() in title for title in titles(chapter))):
                return m[0]
            resolved.append((index,m.start()))
            return (m.group('owner') + '的' if m.group('owner') else '') + '《' + chapter['title'] + '》一章'
        return STUDENT_CHAPTER.sub(replace, text)

    # Compact responses append source-side explanations after the chapter's own point.
    return {**advice, 'outline':[{**c, 'points':[resolve(p, i, source_reason=bool(j and c.get('evidence_ids')))
                                                for j,p in enumerate(c['points'])]} for i,c in enumerate(chapters,1)],
            'suggestions':[{**s, 'text':resolve(s['text'])} for s in advice['suggestions']]}


def _has_reviewed_sources(payload):
    return any(re.match(r'^第\d+章 .+ · PDF 第\d+页$', s['section']) for s in payload['sources'])


def compatible_chapter(role, node):
    heading = ' '.join(titles(node))
    patterns = {'问题背景':r'绪论|引言|背景|动机','理论基础':r'理论|基础|相关技术|综述',
                '方法设计':r'模型|预测|方法|策略|算法|建模','算法评估':r'评估|实验|评价|性能|误差|对比|检出率',
                '需求分析':r'需求|采集|场景|需求分析','系统实现':r'系统|平台|工具|集成|架构|软件|硬件|实现',
                '平台测试':r'测试|验收|联调|功能验证','总结局限':r'总结|结论|展望|局限'}
    return role in patterns and bool(re.search(patterns[role],heading))


def placement_summary(advice, fields):
    q = fields.get('requirements') or ''
    if advice.get('schema_version') != 3 or not (ALGORITHM.search(q) and PLATFORM.search(q)):
        return None
    groups = [[i for i,ch in enumerate(advice['outline'],1) if any(rule.search(t) for t in titles(ch))]
              for rule in (ALGORITHM, PLATFORM)]
    a,b = groups
    mode = ('同章' if a==b else '分章') if len(a)==len(b)==1 else '待核对'
    return {'algorithm':a,'platform':b,'mode':mode}


def check_chapter_claims(advice, payload):
    if advice.get('schema_version') != 3:
        return
    placement = placement_summary(advice,payload['fields'])
    reviewed = _has_reviewed_sources(payload)
    texts = [s['text'] for s in advice['suggestions']] + [p for c in advice['outline'] for p in c['points']]
    for text in texts:
        # A generated ordinal may point at either a student chapter or a source; display trusted labels instead.
        if reviewed and NUMBER.search(text):
            raise ChapterClaimError('请用章名解释，不要自行填写参考论文章号；编号由系统回填。')
        if not placement:
            continue
        for clause in re.split(r'[。！？；]',text):
            if not ((ALGORITHM.search(clause) and PLATFORM.search(clause))
                    or re.search(r'两(?:类|项|种)(?:测试|验证|评估)',clause)):
                continue
            if re.search(r'若|如果|是否|不(?:宜|必|应|必然)|不一定|避免|无需',clause):
                continue
            if ((SPLIT.search(clause) and placement['mode']!='分章') or
                    (TOGETHER.search(clause) and placement['mode']!='同章')):
                raise ChapterClaimError('分章说明与实际三级目录不一致；按最终目录区分同章、分章或待核对。')

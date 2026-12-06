"""Locate explicit abstract and results headings without treating the whole paper as results."""
import re

MAX_PAPER_CHARS = 160000
MAX_SECTION_CHARS = 6000
NUMBERED = r"(?:(?:\d+(?:[.．]\d+)*(?:[.．、][ \t]*|[ \t]+)|第[ \t]*[一二三四五六七八九十百\d]+[ \t]*章[ \t]*))?"
DOTTED = r"\d+(?:[.．]\d+){1,8}[ \t]*"
CONCLUSION = r"(?:(?:主要)?(?:研究)?结论|全文总结|(?:研究)?工作总结|研究总结|总结|结语)(?:[与及](?:未来工作|展望))?"
OUTLOOK = r"(?:未来(?:工作(?:与?展望)?|展望)|后续(?:工作|研究)|研究展望|展望|不足与展望)"
BACK = r"参考文献|致谢|附录(?:[ \t]*[A-Za-z一二三四五六七八九十\d](?:[ \t]+[^\n：:]{1,64})?)?"
HEADINGS = {
    "zh": (
        r"摘[ \t]*要",
        r"(?:(?:实验|试验|研究|仿真|测试)?结果(?:(?:与|及)?(?:讨论|分析))?"
        r"|(?:实验|试验|仿真|测试)(?:与|及)(?:结果(?:分析|讨论)?|分析|验证|评估)"
        r"|(?:实验|试验|仿真|性能|系统)(?:验证|评估|评价|分析)|性能测试|消融实验|对比实验)",
        r"正文",
        r"关键[ \t]*词|引言|绪论|相关工作|研究背景|理论基础|(?:材料与|实验(?:材料与)?|试验|研究)?方法"
        r"|算法设计|总体设计|系统(?:设计|实现)|实验(?:设计|设置|条件)|讨论|结论(?:与展望)?|总结(?:与展望)?|参考文献|致谢|附录",
    ),
    "en": (
        r"abstract",
        r"(?:experimental[ \t]+)?results(?:[ \t]+(?:and|&)[ \t]+(?:discussion|analysis))?"
        r"|(?:experimental[ \t]+|performance[ \t]+)?evaluation|ablation[ \t]+(?:study|studies)",
        r"main[ \t]+text",
        r"key[ \t]*words|introduction|related[ \t]+work|background|materials[ \t]+and[ \t]+methods|methods|methodology"
        r"|experimental[ \t]+setup|implementation|discussion|conclusions?|references|acknowledg(?:e)?ments|appendix",
    ),
}


def split_paper(text, language):
    abstract, results, _ = inspect_paper_sections(text, language)
    return abstract, results


def inspect_paper_sections(text, language, chapter_offsets=(), heading_offsets=(), *, table_anchors=None):
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= MAX_PAPER_CHARS:
        raise ValueError(f"论文原文须为 1–{MAX_PAPER_CHARS} 字符。")
    if language not in HEADINGS:
        raise ValueError("请选择中文或英文。")
    abstract, results, body, other = HEADINGS[language]
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    names = rf"(?:(?P<abstract>{abstract})|(?P<results>{results})|(?P<body>{body})|(?P<other>{other}))"
    conclusion_lane = language == 'zh' and bool(table_anchors)
    if conclusion_lane:
        names = rf"(?:(?P<conclusion>{CONCLUSION})|(?P<outlook>{OUTLOOK})|(?P<back>{BACK})|{names})"
    suffix = r"[ \t]*(?:[：:][ \t]*|(?=\n|$))"
    marker = re.compile(rf"^[ \t]*{NUMBERED}{names}{suffix}", re.MULTILINE | re.IGNORECASE)
    tight_marker = re.compile(rf"^[ \t]*{DOTTED}{names}[ \t]*(?=\n|$)", re.MULTILINE | re.IGNORECASE)
    for offsets in (chapter_offsets, heading_offsets):
        if (not isinstance(offsets, (list, tuple)) or len(offsets) > 1000
                or any(type(start) is not int or not 0 <= start < len(text) or (start > 0 and text[start - 1] != "\n")
                       for start in offsets)):
            raise ValueError("无法读取 Word 标题位置。")
    markers = {m.start(): (m.end(), m.lastgroup, m[m.lastgroup]) for m in marker.finditer(text)}
    for start in heading_offsets:
        if start not in markers and (match := tight_marker.match(text, start)):
            markers[start] = (match.end(), match.lastgroup, match[match.lastgroup])
    for start in set(chapter_offsets).union(heading_offsets):
        if start not in markers:
            end = text.find("\n", start)
            markers[start] = (len(text) if end == -1 else end, "other", "")
    sections = [(start, *markers[start]) for start in sorted(markers)]
    abstract_index = next((i for i, (_, _, kind, _) in enumerate(sections) if kind == "abstract"), None)
    candidates = [i for i, section in enumerate(sections)
                  if abstract_index is not None and i > abstract_index and section[2] in ("results", "body")]
    result_indices = [i for i in candidates if sections[i][2] == "results"]
    if conclusion_lane and abstract_index is not None:
        back = next((i for i in range(abstract_index+1, len(sections)) if sections[i][2] == 'back'), len(sections))
        result_indices = [i for i in result_indices if i < back]
        candidates = [i for i in candidates if i < back]
    if not result_indices:
        result_indices = [i for i in candidates if sections[i][2] == "body"][:1]
    if abstract_index is None:
        raise ValueError("未定位到摘要，请使用独立的“摘要”标题。")
    if not result_indices:
        raise ValueError("未定位到正文结果段，请保留“实验结果与分析”等标题。")

    def content(index):
        end = sections[index + 1][0] if index + 1 < len(sections) else len(text)
        return text[sections[index][1]:end].strip()

    abstract_text = content(abstract_index)
    windows = [(sections[i][0], sections[i+1][0] if i+1 < len(sections) else len(text), sections[i][3])
               for i in result_indices if sections[i][2] == 'results'] if table_anchors is not None else []
    table_only = any(start <= anchor < end for start, end, _ in windows for anchor in (table_anchors or []))
    included, skipped, bodies, size = [], [], [], 0
    for index in result_indices:
        segment = content(index)
        title = sections[index][3]
        cost = len(segment) + (2 if bodies else 0)
        if not segment and table_only and any(sections[index][0] <= a < (sections[index+1][0] if index+1 < len(sections) else len(text)) for a in table_anchors):
            included.append(title)
            continue
        if not segment or size + cost > MAX_SECTION_CHARS:
            skipped.append(title)
            continue
        bodies.append(segment)
        included.append(title)
        size += cost
    if (not bodies and not table_only) or not 1 <= len(abstract_text) <= MAX_SECTION_CHARS:
        raise ValueError("摘要和结果段均须有可比对内容，摘要与累计结果段各限 6000 字符。")
    extra = {}
    if conclusion_lane and table_only:
        extra['conclusion_passages'] = _conclusion_passages(text, sections, result_indices, chapter_offsets, heading_offsets)
        # Definitions in experimental setup can precede a results subheading. Do not consult
        # the abstract, terminal conclusion or bibliography to prove the conclusion itself.
        stops = [s[0] for s in sections if s[2] in ('conclusion','outlook','back')]
        extra['definition_range'] = (sections[abstract_index+1][0],
                                     min((v for v in stops if v > windows[0][0]),default=len(text)))
    return abstract_text, "\n\n".join(bodies), {
        "results_headings": included[:20], "included_count": len(included),
        "omitted_count": len(skipped), "fallback_to_main_text": sections[result_indices[0]][2] == "body",
        **({"table_windows": windows} if table_anchors is not None else {}),
        **extra,
    }


def _conclusion_passages(text, sections, result_indices, chapter_offsets, heading_offsets):
    """Read the terminal conclusion and explicit conclusion subheadings, not arbitrary tail text."""
    def rank(i):
        start, end, _, _ = sections[i]
        prefix = text[start:end].lstrip()
        if start in chapter_offsets or re.match(r'第\s*[一二三四五六七八九十百\d]+\s*章', prefix):
            return 1
        m = re.match(r'(\d+(?:[.．]\d+)*)', prefix)
        return 1 + len(re.findall(r'[.．]', m[1])) if m else 2 if start in heading_offsets else 1

    stop = next((i for i in range(result_indices[0]+1, len(sections)) if sections[i][2] == 'back'), len(sections))
    last_result = max((i for i in result_indices if i < stop), default=result_indices[0])
    hits = [i for i in range(last_result+1, stop) if sections[i][2] == 'conclusion']
    roots = [i for i in hits if rank(i) == 1]
    if not roots:
        return [], ''
    if len(roots) != 1:
        return [], '出现多个独立结论标题，未推测应核对哪一节。'
    first = roots[0]
    included = [first]
    for i in (index for index in hits if index > first):
        if i != included[-1] + 1:
            break
        included.append(i)
    passages = []
    for i in included:
        start = sections[i][1]
        end = sections[i+1][0] if i+1 < len(sections) else len(text)
        body = text[start:end]
        # A manually typed, unrecognised next chapter may have no Word outline metadata.
        next_heading = re.search(r'^\s*(?:第\s*[一二三四五六七八九十百\d]+\s*章|\d+(?:[.．]\d+)*[ \t]+)[^\n。；！？]{1,80}[ \t]*$', body, re.M)
        if next_heading:
            body = body[:next_heading.start()]
        if body.strip():
            passages.append((sections[i][3], start + len(body)-len(body.lstrip()), body.strip()))
    if sum(len(body) for _, _, body in passages) > MAX_SECTION_CHARS:
        return [], '结论超过 6000 字符，本次未核对结论中的基线声明。'
    return passages, '' if passages else '结论标题下没有可直接读取的文字。'

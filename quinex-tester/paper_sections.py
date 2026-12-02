"""Locate explicit abstract and results headings without treating the whole paper as results."""
import re

MAX_PAPER_CHARS = 160000
MAX_SECTION_CHARS = 6000
NUMBERED = r"(?:(?:\d+(?:[.．]\d+)*(?:[.．、][ \t]*|[ \t]+)|第[ \t]*[一二三四五六七八九十百\d]+[ \t]*章[ \t]*))?"
DOTTED = r"\d+(?:[.．]\d+){1,8}[ \t]*"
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


def inspect_paper_sections(text, language, chapter_offsets=(), heading_offsets=()):
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= MAX_PAPER_CHARS:
        raise ValueError(f"论文原文须为 1–{MAX_PAPER_CHARS} 字符。")
    if language not in HEADINGS:
        raise ValueError("请选择中文或英文。")
    abstract, results, body, other = HEADINGS[language]
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    names = rf"(?:(?P<abstract>{abstract})|(?P<results>{results})|(?P<body>{body})|(?P<other>{other}))"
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
    included, skipped, bodies, size = [], [], [], 0
    for index in result_indices:
        segment = content(index)
        title = sections[index][3]
        cost = len(segment) + (2 if bodies else 0)
        if not segment or size + cost > MAX_SECTION_CHARS:
            skipped.append(title)
            continue
        bodies.append(segment)
        included.append(title)
        size += cost
    if not bodies or not 1 <= len(abstract_text) <= MAX_SECTION_CHARS:
        raise ValueError("摘要和结果段均须有可比对内容，摘要与累计结果段各限 6000 字符。")
    return abstract_text, "\n\n".join(bodies), {
        "results_headings": included[:20], "included_count": len(included),
        "omitted_count": len(skipped), "fallback_to_main_text": sections[result_indices[0]][2] == "body",
    }

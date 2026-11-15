"""Locate explicit abstract and results headings in pasted paper text."""
import re

MAX_PAPER_CHARS = 40000
MAX_SECTION_CHARS = 6000
NUMBERED = r"(?:(?:\d+(?:[.．]\d+)*(?:[.．、][ \t]*|[ \t]+)|第[一二三四五六七八九十百\d]+章[ \t]*))?"
HEADINGS = {
    "zh": (
        r"摘[ \t]*要",
        r"(?:实验|试验|研究)?结果(?:(?:与|及)?(?:讨论|分析))?",
        r"正文",
        r"关键[ \t]*词|引言|绪论|材料与方法|实验(?:材料与)?方法|试验方法|讨论|结论|参考文献|致谢|附录",
    ),
    "en": (
        r"abstract",
        r"(?:experimental[ \t]+)?results(?:[ \t]+(?:and|&)[ \t]+discussion)?",
        r"main[ \t]+text",
        r"key[ \t]*words|introduction|materials[ \t]+and[ \t]+methods|methods|discussion|conclusions?|references|acknowledg(?:e)?ments|appendix",
    ),
}


def split_paper(text, language):
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= MAX_PAPER_CHARS:
        raise ValueError(f"论文原文须为 1–{MAX_PAPER_CHARS} 字符。")
    if language not in HEADINGS:
        raise ValueError("请选择中文或英文。")
    abstract, results, body, other = HEADINGS[language]
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    marker = re.compile(
        rf"^[ \t]*{NUMBERED}(?:(?P<abstract>{abstract})|(?P<results>{results})|(?P<body>{body})|(?P<other>{other}))"
        r"[ \t]*(?:[：:][ \t]*|(?=\n|$))",
        re.MULTILINE | re.IGNORECASE,
    )
    sections = list(marker.finditer(text))
    abstract_index = next((i for i, section in enumerate(sections) if section.lastgroup == "abstract"), None)
    results_index = next((i for kind in ("results", "body") for i, section in enumerate(sections)
                          if abstract_index is not None and i > abstract_index and section.lastgroup == kind), None)
    if abstract_index is None or results_index is None:
        raise ValueError("未定位到摘要或正文结果段，请保留“摘要”“结果与讨论”等章节标题。")

    def content(index):
        end = sections[index + 1].start() if index + 1 < len(sections) else len(text)
        return text[sections[index].end():end].strip()

    extracted = content(abstract_index), content(results_index)
    if not all(1 <= len(section) <= MAX_SECTION_CHARS for section in extracted):
        raise ValueError("摘要与正文结果段均须有内容，每段最多 6000 字符。")
    return extracted

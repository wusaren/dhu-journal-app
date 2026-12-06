"""
PDF解析服务 - 基于MinerU _content_list.json文件
适配新版MinerU输出的 content_list.json 格式
"""
import os
import re
import json
import logging
import html
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple
from collections import defaultdict

logger = logging.getLogger(__name__)

CHEMICAL_ELEMENTS = set(
    'H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni '
    'Cu Zn Ga Ge As Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe '
    'Cs Ba La Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au '
    'Hg Tl Pb Bi Po At Rn Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf Es Fm Md No Lr Rf '
    'Db Sg Bh Hs Mt Ds Rg Cn Nh Fl Mc Lv Ts Og'.split()
)


def is_chemical_formula(text: str) -> bool:
    if not re.fullmatch(r'(?:[A-Z][a-z]?\d*(?:/\d+)?|[+:\-])+', text):
        return False
    elements = re.findall(r'[A-Z][a-z]?', text)
    return bool(elements) and all(element in CHEMICAL_ELEMENTS for element in elements)


def normalize_mineru_text(text: str) -> str:
    """Normalize small HTML fragments and whitespace produced by MinerU."""
    if not text:
        return ''
    text = html.unescape(str(text))
    text = re.sub(r'</?\s*sub\s*>', '', text, flags=re.I)
    text = re.sub(r'<[^>]+>', '', text)
    text = text.replace('\xa0', ' ')
    return re.sub(r'\s+', ' ', text).strip()


def normalize_title_text(text: str) -> str:
    """Normalize title text while preserving punctuation embedded in MinerU tags."""
    title = normalize_mineru_text(text)
    title = normalize_latex_title_text(title)
    title = re.sub(r'\s+([:：,，.;；)\]])', r'\1', title)
    title = re.sub(r'([(\[])\s+', r'\1', title)
    title = re.sub(r'\s*-\s*', '-', title)
    title = re.sub(r'\s*/\s*', '/', title)
    title = re.sub(r'(?<=[A-Za-z0-9])\s*[:\u2236]\s*(?=[A-Z][a-z]?\d)', ':', title)
    return re.sub(r'\s+', ' ', title).strip()


def normalize_latex_title_text(text: str) -> str:
    """Flatten common MinerU/LaTeX math fragments in titles."""
    if not text:
        return ''

    symbols = {
        'alpha': '\u03b1', 'beta': '\u03b2', 'gamma': '\u03b3', 'delta': '\u03b4',
        'epsilon': '\u03b5', 'theta': '\u03b8', 'lambda': '\u03bb', 'mu': '\u03bc',
        'pi': '\u03c0', 'sigma': '\u03c3', 'omega': '\u03c9',
        'langle': '\u27e8', 'rangle': '\u27e9', 'times': '\u00d7',
        'cdot': '\u00b7', 'pm': '\u00b1', 'leq': '\u2264', 'geq': '\u2265',
    }

    def flatten_math(value: str) -> str:
        value = re.sub(r'\\+(?=[A-Za-z])', lambda match: '\\', value)
        value = re.sub(
            r'\\(?:frac|dfrac|tfrac)\s*\{\s*(\d+)\s*\}\s*\{\s*(\d+)\s*\}',
            r'\1/\2', value
        )
        font_commands = {'mathrm', 'mathbf', 'mathit', 'mathsf', 'mathtt', 'textrm',
                         'text', 'operatorname', 'boldsymbol'}
        commands = set(re.findall(r'\\([A-Za-z]+)\b', value))
        if commands - font_commands - set(symbols) - {'left', 'right'}:
            return value.strip()
        value = re.sub(
            r'\\(?:mathrm|mathbf|mathit|mathsf|mathtt|textrm|text|operatorname|boldsymbol)\b',
            '', value
        )
        value = re.sub(r'\\(?:left|right)\b', '', value)
        value = re.sub(
            r'\\([A-Za-z]+)\b',
            lambda match: symbols.get(match.group(1), match.group(0)), value
        )
        value = re.sub(r'\\[ ,;:!]|~', ' ', value)
        # Reduce innermost groups first so nested font wrappers retain scripts.
        while re.search(r'\{[^{}]*\}', value):
            value = re.sub(
                r'\s*[_^]\s*\{([^{}]*)\}',
                lambda match: re.sub(r'\s+', '', match.group(1)), value
            )
            value = re.sub(r'\{([^{}]*)\}', r'\1', value)
        value = re.sub(r'\s*[_^]\s*([A-Za-z0-9+\-])', r'\1', value)
        value = re.sub(r'\b([A-Z])\s+([a-z])(?=\b|\d)', r'\1\2', value)
        value = re.sub(r'(?<=[A-Za-z])\s+(?=\d)', '', value)
        value = re.sub(r'(?<=\d)\s+(?=[+\-])', '', value)
        value = re.sub(r'\s*([/:])\s*', r'\1', value)
        value = re.sub(r'\s+([\u27e9)])', r'\1', value)
        value = re.sub(r'([\u27e8(])\s+', r'\1', value)
        value = re.sub(r'\u27e9\s+(?=[A-Za-z])', '\u27e9', value)
        compact = re.sub(r'\s+', '', value)
        if is_chemical_formula(compact):
            value = compact
        return re.sub(r'\s+', ' ', value).strip()

    text = re.sub(r'\\\((.*?)\\\)|\\\[(.*?)\\\]',
                  lambda match: '$' + (match.group(1) or match.group(2)) + '$', str(text))

    def replace_math(match: re.Match) -> str:
        value = flatten_math(match.group('math'))
        suffix = match.group('suffix') or ''
        if (value.endswith('.')
                and is_chemical_formula(re.sub(r'\s+', '', value[:-1]))
                and re.match(r'\s*-\s*[A-Za-z]', text[match.end():])):
            value = value[:-1].strip()
        if suffix and value[-1:].isdigit() and is_chemical_formula(value + suffix.strip()):
            return value + suffix.strip()
        return value + suffix

    return re.sub(
        r'\$(?P<math>[^$]+)\$(?P<suffix>\s+[A-Z][a-z]?(?=\s|$))?', replace_math, text
    ).strip()


def normalize_author_markup(text: str) -> str:
    """Convert MinerU author markup to plain text before author-list parsing."""
    if not text:
        return ''
    text = html.unescape(str(text))
    text = re.sub(
        r'<\s*sup\s*>\s*([^<]*?[∗*][^<]*?)\s*<\s*/\s*sup\s*>',
        '*',
        text,
        flags=re.I
    )
    text = re.sub(r'<\s*sup\s*>.*?<\s*/\s*sup\s*>', '', text, flags=re.I | re.S)
    text = re.sub(r'<\s*sub\s*>\s*([^<]*?)\s*<\s*/\s*sub\s*>', r'\1', text, flags=re.I | re.S)
    text = re.sub(r'sup\s*[∗*]\s*sup', '*', text, flags=re.I)
    text = re.sub(r'(?<=[A-Za-z\u4e00-\u9fff*])(?:sup|sub)+(?=[\s,]|$)', '', text, flags=re.I)
    text = re.sub(r'\b(?:sup|sub)\b', '', text, flags=re.I)
    text = re.sub(r'<[^>]+>', '', text)
    text = text.replace('∗', '*').replace('，', ',').replace(';', ',')
    text = re.sub(r'\s*,\s*', ', ', text)
    text = re.sub(r'\s+', ' ', text)
    return text.strip(' ,')


def clean_author_name(name: str, allow_cjk: bool = False) -> str:
    """Clean one author name, keeping only commas between authors and trailing stars."""
    if not name:
        return ''
    name = normalize_author_markup(name)
    has_star = '*' in name
    allowed = r'\u4e00-\u9fffA-Za-z\s\*' if allow_cjk else r'A-Za-z\s\*'
    name = re.sub(rf'[^{allowed}]', ' ', name)
    name = re.sub(r'\b\d+\b', ' ', name)
    name = re.sub(r'\s+', ' ', name).strip()
    if allow_cjk:
        name = re.sub(r'([\u4e00-\u9fff])\s+([\u4e00-\u9fff])', r'\1\2', name)
    name = re.sub(r'\s*\*+\s*', '*', name)
    name = re.sub(r'\*+', '*', name)
    if has_star and '*' not in name:
        name = f"{name}*"
    name = re.sub(r'\s+\*$', '*', name)
    return name.strip()


def format_author_list(names: List[str]) -> str:
    """Join author names with English commas."""
    cleaned = []
    seen = set()
    for name in names:
        normalized = name.strip()
        if normalized and normalized not in seen:
            cleaned.append(normalized)
            seen.add(normalized)
    return ', '.join(cleaned)


def parse_english_authors(text: str) -> str:
    """Parse English authors into comma-separated names while preserving stars."""
    text = normalize_author_markup(text)
    affiliation_markers = [
        r'\bCollege\b', r'\bSchool\b', r'\bState Key Laboratory\b', r'\bKey Laboratory\b',
        r'\bLaboratory\b', r'\bDepartment\b', r'\bInstitute\b', r'\bUniversity\b',
        r'\bShanghai\b', r'\bChina\b'
    ]
    affiliation_starts = [
        match.start() for marker in affiliation_markers
        for match in [re.search(marker, text, re.I)] if match
    ]
    if affiliation_starts:
        text = text[:min(affiliation_starts)].strip(' ,')

    if ',' in text:
        return format_author_list(clean_author_name(part) for part in text.split(','))

    pattern = re.compile(r'\b([A-Z][A-Z-]+)\s+(.+?)(?=\s+[A-Z][A-Z-]+\s+|$)')
    names = []
    for match in pattern.finditer(text):
        surname, given = match.groups()
        names.append(clean_author_name(f"{surname} {given}"))
    if names:
        return format_author_list(names)
    return clean_author_name(text)


def parse_chinese_authors(text: str) -> str:
    """Parse Chinese authors into comma-separated names while preserving stars."""
    text = normalize_author_markup(text)
    affiliation_markers = ['东华大学', '学院', '大学', '实验室', '研究院', '中心', '上海', '中国']
    affiliation_starts = [text.find(marker) for marker in affiliation_markers if marker in text]
    if affiliation_starts:
        text = text[:min(affiliation_starts)].strip(' ,')

    if ',' in text:
        return format_author_list(clean_author_name(part, allow_cjk=True) for part in text.split(','))

    names = [
        clean_author_name(match.group(0), allow_cjk=True)
        for match in re.finditer(r'[\u4e00-\u9fff]{2,4}\*?', text)
    ]
    if names:
        return format_author_list(names)
    return clean_author_name(text, allow_cjk=True)


def clean_corresponding_text(text: str) -> str:
    """Extract only corresponding author names from footnote text."""
    text = normalize_mineru_text(text).replace('∗', '*').replace('$@$', '@')
    text = re.sub(r'^\*?\s*', '', text)
    match = re.search(r'Correspondence\s+should\s+be\s+addressed\s+to\s+(.+)$', text, re.I)
    if not match:
        return ''

    value = match.group(1).strip()
    value = re.split(
        r'\bCitation\b|\bReceived\s+date\b|\bFoundation\s+item\b|\bCLC\s+number\b|\bDocument\s+code\b',
        value,
        maxsplit=1,
        flags=re.I
    )[0].strip()

    name_matches = re.findall(
        r'([A-Z][A-Za-zÀ-ÖØ-öø-ÿ-]*\.?(?:\s+[A-Z][A-Za-zÀ-ÖØ-öø-ÿ-]*\.?){0,7})\s*,?\s*[Ee]-?[Mm]ail\b',
        value
    )
    if name_matches:
        return format_author_list(clean_author_name(name) for name in name_matches)[:200]

    value = re.split(r'\s*,?\s*e-?mail\b|\s*,?\s*mail\b|@', value, maxsplit=1, flags=re.I)[0]
    return clean_author_name(value)[:200]


def synchronize_author_stars(authors: str, chinese_authors: str, corresponding: str) -> Tuple[str, str]:
    """Use exact correspondence matches, then align bilingual lists of equal length."""
    english_names = [name.strip() for name in authors.split(',') if name.strip()]
    chinese_names = [name.strip() for name in chinese_authors.split(',') if name.strip()]
    name_key = lambda name: re.sub(r'[^a-z]', '', name.lower())
    corresponding_names = {name_key(name) for name in corresponding.split(',') if name_key(name)}
    starred = {
        idx for idx, name in enumerate(english_names)
        if '*' in name or name_key(name) in corresponding_names
    }
    aligned = (
        len(english_names) == len(chinese_names)
        and bool(english_names)
        and all(re.fullmatch(r'[\u4e00-\u9fff]{2,6}\*?', name) for name in chinese_names)
    )
    if aligned:
        starred.update(idx for idx, name in enumerate(chinese_names) if '*' in name)
        chinese_names = [name.rstrip('*') + ('*' if idx in starred else '')
                         for idx, name in enumerate(chinese_names)]
    english_names = [name.rstrip('*') + ('*' if idx in starred else '')
                     for idx, name in enumerate(english_names)]
    return format_author_list(english_names), format_author_list(chinese_names)


def starts_with_label(text: str, label: str) -> bool:
    """Match labels with optional colon, including forms like 'DOI<sub>:</sub>'."""
    normalized = normalize_mineru_text(text)
    return bool(re.match(rf'^\s*{re.escape(label)}\b\s*(?:[:：])?', normalized, re.I))


def extract_labeled_text(text: str, label: str, stop_patterns: Optional[List[str]] = None) -> str:
    """Extract text following a leading label, accepting missing or tagged colons."""
    normalized = normalize_mineru_text(text)
    match = re.match(rf'^\s*{re.escape(label)}\b\s*(?:[:：]\s*)?(.*)$', normalized, re.I | re.S)
    if not match:
        return ''

    value = match.group(1).strip()
    for pattern in stop_patterns or []:
        stop_match = re.search(pattern, value, re.I)
        if stop_match:
            value = value[:stop_match.start()].strip()
            break
    return value


def trim_at_stop_patterns(value: str, stop_patterns: Optional[List[str]] = None) -> str:
    """Trim a string at the first matching stop pattern."""
    for pattern in stop_patterns or []:
        stop_match = re.search(pattern, value, re.I)
        if stop_match:
            value = value[:stop_match.start()].strip()
            break
    return value


def extract_embedded_labeled_text(text: str, label: str, stop_patterns: Optional[List[str]] = None) -> str:
    """Extract text after a label that may appear in the middle of a footnote."""
    normalized = normalize_mineru_text(text)
    match = re.search(rf'\b{re.escape(label)}\b\s*(?:[:：]\s*)?(.*)$', normalized, re.I | re.S)
    if not match:
        return ''
    return trim_at_stop_patterns(match.group(1).strip(), stop_patterns)


def extract_issue_from_text(text: str) -> str:
    """Extract journal issue from header/footer/plain text."""
    normalized = normalize_title_text(text)
    lower = normalized.lower()
    match = re.search(
        r'Vol\.?\s*(\d+)\s*[,，]?\s*No\.?\s*(\d+)(?:.*?\(?\s*(20\d{2})\s*\)?)?',
        normalized,
        re.I
    )
    if match:
        volume, number, year = match.groups()
        return f"{year}, {volume}({number})" if year else f"{volume}({number})"

    match = re.search(
        r'Journal\s+of\s+Donghua\s+University.*?\b(20\d{2})\s+(\d+)\s+(\d+)\s+\d+\s*-\s*\d+',
        normalized,
        re.I
    )
    if match:
        year, volume, number = match.groups()
        return f"{year}, {volume}({number})"

    if 'journal of donghua university' in lower:
        match = re.search(r'\b(20\d{2})\s*,?\s*(\d+)\s*\(?\s*(\d+)\s*\)?', normalized)
        if match:
            year, volume, number = match.groups()
            return f"{year}, {volume}({number})"
    return ''


def format_citation_authors(author_text: str) -> str:
    """Restore commas between citation author groups."""
    author_text = normalize_mineru_text(author_text)
    author_text = re.sub(r'\s+', ' ', author_text).strip(' ,.')
    if not author_text:
        return ''
    if ',' in author_text:
        author_text = re.sub(r'\s*,\s*', ', ', author_text)
        author_text = re.sub(r'\bet\s+al\.?', 'et al.', author_text, flags=re.I)
        return author_text.strip(' ,.')

    et_al = bool(re.search(r'\bet\s+al\b', author_text, re.I))
    author_text = re.sub(r'\bet\s+al\.?\b', '', author_text, flags=re.I).strip()
    tokens = author_text.split()
    groups = []
    i = 0
    while i < len(tokens):
        name_parts = [tokens[i]]
        i += 1
        while i < len(tokens) and re.fullmatch(r'[A-Z]', tokens[i]):
            name_parts.append(tokens[i])
            i += 1
        if len(name_parts) == 1 and i < len(tokens):
            name_parts.append(tokens[i])
            i += 1
        groups.append(' '.join(name_parts))

    if et_al:
        groups.append('et al.')
    return ', '.join(group for group in groups if group)


def normalize_citation_title(title: str) -> str:
    """Restore obvious title punctuation lost by MinerU."""
    title = normalize_title_text(title).strip(' .')
    words = title.split(maxsplit=2)
    if len(words) >= 2:
        first, second = words[0], words[1]
        uppercase_count = len(re.findall(r'[A-Z]', first))
        looks_like_short_name = (
            len(first) <= 24
            and (uppercase_count >= 2 or re.search(r'\d', first))
            and re.fullmatch(r'[A-Za-z0-9+\-@/]+', first)
        )
        if looks_like_short_name and second[:1].islower() and ':' not in first:
            rest = title[len(first):].strip()
            title = f"{first}: {rest}"
    return title


def restore_citation_formula_tokens(title: str, paper_title: str) -> str:
    """Restore missing chemical digits only when both titles have identical letters."""
    letters = lambda value: ''.join(character.lower() for character in value if character.isalpha())
    if not paper_title or letters(title) != letters(paper_title):
        return title
    for match in re.finditer(r'(?<![A-Za-z0-9])(?:[A-Z][a-z]?\d*)+[+\-]?(?![A-Za-z0-9])', paper_title):
        formula = match.group(0)
        if not any(character.isdigit() for character in formula) or not is_chemical_formula(formula):
            continue
        tokens = re.findall(r'[A-Z][a-z]?|\d+|[+\-]', formula)
        pattern = r'\s*'.join(
            f'(?:{re.escape(token)})?' if token.isdigit() else re.escape(token)
            for token in tokens
        )
        title = re.sub(r'(?<![A-Za-z0-9])' + pattern + r'(?![A-Za-z0-9])', formula, title)
    return normalize_title_text(title)


def normalize_citation_text(citation: str,
                            issue: str = '',
                            page_start: Optional[int] = None,
                            page_end: Optional[int] = None,
                            paper_title: str = '') -> str:
    """Normalize MinerU-flattened citation text for this journal."""
    citation = normalize_mineru_text(citation)
    citation = re.sub(r'\s+', ' ', citation).strip()
    citation = re.sub(r'^Citation\s*[:：]?\s*', '', citation, flags=re.I)

    match = re.match(
        r'(?P<authors>.+?)\.\s+'
        r'(?P<title>.+?)\s*'
        r'(?:\[\s*J\s*\]|J)\s*\.?\s+'
        r'Journal\s+of\s+Donghua\s+University\s+English\s+Edition\s+'
        r'(?P<year>20\d{2})\s+(?P<volume>\d+)\s+(?P<number>\d+)\s+'
        r'(?P<pages>\d+\s*-\s*\d+)\.?\s*$',
        citation,
        re.I
    )
    if not match:
        match = re.match(
            r'(?P<authors>.+?)\.\s+'
            r'(?P<title>.+?)\s*'
            r'(?:\[\s*J\s*\]|J)\s*\.?\s+'
            r'Journal\s+of\s+Donghua\s+University\s*'
            r'(?:\(\s*English\s+Edition\s*\)|English\s+Edition)\s*,?\s+'
            r'(?P<year>20\d{2})\s*,?\s+'
            r'(?P<volume>\d+)\s*(?:\(\s*(?P<number_paren>\d+)\s*\)|\s+(?P<number_plain>\d+))\s*[:：]?\s*'
            r'(?P<pages>\d+\s*-\s*\d+)\.?\s*$',
            citation,
            re.I
        )
    if not match:
        issue_match = re.search(r'(20\d{2})\s*,\s*(\d+)\s*\(\s*(\d+)\s*\)', issue or '')
        partial_match = re.match(
            r'(?P<authors>.+?)\.\s+'
            r'(?P<title>.+?)\s*'
            r'(?:\[\s*J\s*\]|J)\s*\.?\s+'
            r'Journal\s+of\s+Donghua\s+University\s+English\s+Edition\s*-\s*\.?\s*$',
            citation,
            re.I
        )
        if partial_match and issue_match and page_start and page_end:
            year, volume, number = issue_match.groups()
            authors = format_citation_authors(partial_match.group('authors'))
            title = restore_citation_formula_tokens(
                normalize_citation_title(partial_match.group('title')), paper_title
            )
            author_separator = ' ' if authors.endswith('.') else '. '
            return (
                f"{authors}{author_separator}{title}[J]. Journal of Donghua University "
                f"(English Edition), {year}, {volume}({number}): {page_start}-{page_end}."
            )
        return citation

    authors = format_citation_authors(match.group('authors'))
    title = restore_citation_formula_tokens(normalize_citation_title(match.group('title')), paper_title)
    year = match.group('year')
    volume = match.group('volume')
    number = match.groupdict().get('number') or match.groupdict().get('number_paren') or match.groupdict().get('number_plain')
    pages = re.sub(r'\s*-\s*', '-', match.group('pages'))
    author_separator = ' ' if authors.endswith('.') else '. '
    return (
        f"{authors}{author_separator}{title}[J]. Journal of Donghua University "
        f"(English Edition), {year}, {volume}({number}): {pages}."
    )


def looks_like_chinese_title(text: str) -> bool:
    """Return whether a text block looks like a Chinese paper title."""
    normalized = normalize_title_text(text)
    if not normalized or not any('\u4e00' <= ch <= '\u9fff' for ch in normalized):
        return False
    if re.match(r'^(摘\s*要|关键词|参考文献|基金项目|收稿日期|通信作者|作者简介)\b', normalized):
        return False
    if re.match(r'^\d+\s*[.、]', normalized):
        return False
    cjk_count = len(re.findall(r'[\u4e00-\u9fff]', normalized))
    return cjk_count >= 4 and len(normalized) <= 180


def extract_chinese_title_authors_from_tail(pages_dict: Dict[int, List[Dict[str, Any]]],
                                            start_page_idx: int,
                                            end_page_idx: int) -> Tuple[str, str]:
    """Extract Chinese title/authors by scanning the last few pages backwards."""
    min_page = max(start_page_idx, end_page_idx - 2)
    for page_idx in range(end_page_idx, min_page - 1, -1):
        elements = pages_dict.get(page_idx, [])
        for idx, element in enumerate(elements):
            if element.get('type') != 'text':
                continue
            text = element.get('text', '')
            is_heading = element.get('text_level') in (1, 2)
            if not is_heading and not looks_like_chinese_title(text):
                continue
            if not looks_like_chinese_title(text):
                continue

            title = normalize_title_text(text)
            authors = ''
            for next_element in elements[idx + 1:]:
                if next_element.get('type') != 'text':
                    continue
                next_text = next_element.get('text', '').strip()
                if not next_text:
                    continue
                if re.search(r'\b摘要\b|摘\s*要|关键词', normalize_mineru_text(next_text)):
                    break
                authors = parse_chinese_authors(next_text)
                if not authors and re.search(r'大学|学院|实验室|研究院|中心|上海|中国|江苏|南京|徐州|淮安', normalize_mineru_text(next_text)):
                    break
                break
            return title, authors
    return '', ''


def load_content_list_json(json_path: str) -> Dict[int, List[Dict[str, Any]]]:
    """
    加载并解析 _content_list.json 文件，按 page_idx 分组

    参数:
        json_path: _content_list.json 文件路径

    返回:
        Dict[int, List[Dict]]  key=page_idx, value=该页所有元素列表
    """
    try:
        with open(json_path, 'r', encoding='utf-8') as f:
            data = json.load(f)

        if not isinstance(data, list):
            logger.error(f"JSON文件格式错误：期望数组，得到 {type(data)}")
            return {}

        grouped = defaultdict(list)
        for elem in data:
            page_idx = elem.get('page_idx', 0)
            grouped[page_idx].append(elem)

        # 按 page_idx 排序
        sorted_grouped = dict(sorted(grouped.items()))
        logger.info(f"成功加载JSON文件，共 {len(data)} 个元素，{len(sorted_grouped)} 页")
        return sorted_grouped
    except FileNotFoundError:
        logger.error(f"JSON文件不存在: {json_path}")
        return {}
    except json.JSONDecodeError as e:
        logger.error(f"JSON文件解析失败: {str(e)}")
        return {}
    except Exception as e:
        logger.error(f"加载JSON文件失败: {str(e)}")
        return {}


def find_papers_by_doi(pages_dict: Dict[int, List[Dict[str, Any]]]) -> List[int]:
    """
    通过DOI识别论文起始页的 page_idx

    参数:
        pages_dict: 页分组字典（从load_content_list_json返回）

    返回:
        论文起始 page_idx 列表（按出现顺序）
    """
    doi_page_indices = []

    # 遍历所有页的 header 和 text 元素
    for page_idx, elements in sorted(pages_dict.items()):
        for element in elements:
            if element.get('type') in ('header', 'text'):
                text = element.get('text', '')
                if starts_with_label(text, 'DOI') or extract_doi_from_text(text):
                    doi_page_indices.append(page_idx)
                    logger.info(f"发现DOI页 page_idx={page_idx}, 内容: {text[:60]}...")
                    break

    logger.info(f"共发现 {len(doi_page_indices)} 篇论文（DOI页）")
    return doi_page_indices


def extract_doi_from_text(text: str) -> Optional[str]:
    """
    从文本中提取DOI

    参数:
        text: 包含DOI的文本

    返回:
        DOI字符串，如 "10.19884/j.1672-5220.202504002"
    """
    text = normalize_mineru_text(text)
    # 兼容带空格的 DOI，如 "DOI: 10.19884 / j.1672-5220.202504002"
    # 也兼容 "10.19884/j.1672-5220.2025-02001" 这种末尾有连字符的形式
    match = re.search(
        r'10\s*\.\s*19884\s*/?\s*j\s*\.?\s*/?\s*1672\s*-\s*5220\s*\.\s*\d{4}\s*-?\s*\d{3,6}',
        text,
        re.I
    )
    if match:
        doi = match.group(0)
        doi = clean_doi(doi)
        return doi if doi else None
    return None


def doi_to_manuscript_id(doi: Optional[str]) -> Optional[str]:
    """
    DOI转稿件号

    参数:
        doi: DOI字符串

    返回:
        稿件号，如 "E2024-05007"
    """
    if not doi:
        return None
    doi = clean_doi(doi)
    match = re.search(r'\.(\d+)$', doi)
    if not match:
        return None
    tail = match.group(1)
    year = tail[:4]
    seq = tail[4:] or '0000'
    return f"E{year}-{seq}"

def clean_doi(doi: str) -> str:
    """清理DOI中的空格、多余斜杠"""
    if not doi:
        return ''
    doi = normalize_mineru_text(doi)
    doi = re.sub(r'\s*\.\s*', '.', doi)
    doi = re.sub(r'\s*/\s*', '/', doi)
    doi = re.sub(r'\s+', '', doi)
    doi = re.sub(r'^.*?10\.19884', '10.19884', doi, flags=re.I)
    # 末尾稿件号部分的连字符（如 2025-02001 → 202502001）
    # 只处理 "年份(4位)-序号(5位)" 的末尾形式，保留期刊编号中的连字符（如 1672-5220）
    doi = re.sub(r'(\d{4})-(\d{5})$', r'\1\2', doi)
    return doi


def extract_corresponding_from_footnotes(pages_dict: Dict[int, List[Dict[str, Any]]],
                                        start_page_idx: int,
                                        end_page_idx: int) -> str:
    """
    从page_footnote或footer中提取通讯作者

    参数:
        pages_dict: 页分组字典
        start_page_idx: 起始 page_idx
        end_page_idx: 结束 page_idx

    返回:
        通讯作者名称
    """
    supported_types = ['page_footnote', 'footer']

    for page_idx in range(start_page_idx, min(end_page_idx + 1, max(pages_dict.keys()) + 1)):
        elements = pages_dict.get(page_idx, [])
        for element in elements:
            element_type = element.get('type')
            if element_type in supported_types:
                content = element.get('text', '')
                corresponding = clean_corresponding_text(content)
                if corresponding:
                    return corresponding
    return ""


def extract_citations_from_footnotes(pages_dict: Dict[int, List[Dict[str, Any]]],
                                     start_page_idx: int,
                                     end_page_idx: int) -> str:
    """
    提取Citations：查找以"Citation:"开头的page_footnote或footer元素，
    将该元素以及后续的所有page_footnote/footer元素提取并拼接

    参数:
        pages_dict: 页分组字典
        start_page_idx: 起始 page_idx
        end_page_idx: 结束 page_idx

    返回:
        拼接后的citations字符串
    """
    citations = []
    found_citation_start = False
    supported_types = ['page_footnote', 'footer']

    for page_idx in range(start_page_idx, min(end_page_idx + 1, max(pages_dict.keys()) + 1)):
        elements = pages_dict.get(page_idx, [])

        for i, element in enumerate(elements):
            element_type = element.get('type')
            content = element.get('text', '')

            citation_stop_patterns = [
                r'\bReceived\s+date\b',
                r'\bFoundation\s+items?\b',
                r'\bCorrespondence\s+should\s+be\s+addressed\s+to\b'
            ]
            citation_text = extract_labeled_text(
                content,
                'Citation',
                stop_patterns=citation_stop_patterns
            )
            embedded_citation_text = ''
            if element_type in supported_types and not starts_with_label(content, 'Citation'):
                embedded_citation_text = extract_embedded_labeled_text(
                    content,
                    'Citation',
                    stop_patterns=citation_stop_patterns
                )
            if element_type in supported_types and (starts_with_label(content, 'Citation') or embedded_citation_text):
                found_citation_start = True
                if embedded_citation_text:
                    citation_text = embedded_citation_text
                if citation_text:
                    citations.append(citation_text)

                for j in range(i + 1, len(elements)):
                    next_element = elements[j]
                    next_element_type = next_element.get('type')
                    if next_element_type in supported_types:
                        next_content = next_element.get('text', '').strip()
                        if re.match(
                            r'^\s*(Received\s+date|Foundation\s+items?|Correspondence\s+should\s+be\s+addressed\s+to)\b',
                            normalize_mineru_text(next_content),
                            re.I
                        ):
                            break
                        if next_content:
                            citations.append(next_content)
                    else:
                        break
                break
            elif found_citation_start and element_type not in supported_types:
                break

    return normalize_citation_text(' '.join(citations)) if citations else ""


def extract_images_from_json(pages_dict: Dict[int, List[Dict[str, Any]]],
                             start_page_idx: int,
                             end_page_idx: int) -> List[Dict[str, Any]]:
    """
    从JSON中提取指定页码范围内的图片元素

    参数:
        pages_dict: 页分组字典
        start_page_idx: 起始 page_idx
        end_page_idx: 结束 page_idx

    返回:
        图片元素列表（每个元素含 img_path）
    """
    images = []
    for page_idx in range(start_page_idx, min(end_page_idx + 1, max(pages_dict.keys()) + 1)):
        elements = pages_dict.get(page_idx, [])
        for element in elements:
            if element.get('type') == 'image':
                images.append(element)
    return images


def extract_printed_page_range(pages_dict, start_idx, end_idx) -> Tuple[Optional[int], Optional[int]]:
    numbers = {}
    for idx in range(start_idx, end_idx + 1):
        for item in pages_dict.get(idx, []):
            if item.get('type') == 'page_number':
                text = str(item.get('text', '')).strip()
                if re.fullmatch(r'[1-9][0-9]{0,5}', text):
                    numbers.setdefault(idx, set()).add(int(text))

    first = numbers.get(start_idx, set())
    last = numbers.get(end_idx, set())
    if len(first) == 1:
        start = next(iter(first))
        end = next(iter(last)) if len(last) == 1 else start + end_idx - start_idx
        if end >= start:
            return start, end
        return None, None

    # Infer the first printed page only when independent pages agree.
    candidates = {number - (idx - start_idx) for idx, values in numbers.items() for number in values}
    if len(candidates) == 1:
        start = candidates.pop()
        header_matches = any(
            item.get('type') in ('header', 'footer') and str(item.get('text', '')).strip() == str(start)
            for item in pages_dict.get(start_idx, [])
        )
        if start > 0 and (len(numbers) >= 2 or header_matches):
            logger.info('根据论文内印刷页码校验起页: page_idx=%s, page_start=%s', start_idx, start)
            return start, start + end_idx - start_idx
    return None, None


def extract_paper_info_from_json(pages_dict: Dict[int, List[Dict[str, Any]]],
                                 start_page_idx: int,
                                 end_page_idx: int,
                                 output_dir: str = '') -> Dict[str, Any]:
    """
    从指定页码范围提取论文信息

    参数:
        pages_dict: 页分组字典（从load_content_list_json返回）
        start_page_idx: 起始 page_idx（论文"第一页"的 page_idx，即DOI所在页）
        end_page_idx: 结束 page_idx

    返回:
        论文信息字典
    """
    if start_page_idx not in pages_dict:
        logger.error(f"起始页 page_idx={start_page_idx} 不存在")
        return {}

    first_page_elements = pages_dict[start_page_idx]

    result = {
        'title': '',
        'authors': '',
        'first_author': '',
        'corresponding': '',
        'doi': '',
        'manuscript_id': '',
        'issue': '',
        'page_start': None,
        'page_end': None,
        'chinese_title': '',
        'chinese_authors': '',
        'abstract': '',
        'keywords': '',
        'citation': '',
        'is_dhu': False,
        'first_image_path': '',
        'second_image_path': '',
    }

    # ========== DOI ==========
    doi_found = False
    for element in first_page_elements:
        if element.get('type') in ('header', 'text'):
            text = element.get('text', '')
            if starts_with_label(text, 'DOI') or extract_doi_from_text(text):
                result['doi'] = extract_doi_from_text(text)
                if result['doi']:
                    result['manuscript_id'] = doi_to_manuscript_id(result['doi'])
                logger.info(f"提取DOI: {result['doi']}")
                doi_found = True
                break

    result['page_start'], result['page_end'] = extract_printed_page_range(
        pages_dict, start_page_idx, end_page_idx
    )

    # ========== issue（期刊期号）==========
    # MinerU sometimes marks the journal header as plain text instead of header.
    for element in first_page_elements:
        if element.get('type') in ('header', 'text', 'footer', 'page_footnote'):
            result['issue'] = extract_issue_from_text(element.get('text', ''))
            if result['issue']:
                logger.info(f"提取期刊期号: {result['issue']}")
                break

    # ========== title（英文标题）==========
    # DOI所在页的第一个 text_level=1 的 text 元素
    for element in first_page_elements:
        if element.get('type') == 'text' and element.get('text_level') == 1:
            result['title'] = normalize_title_text(element.get('text', ''))
            logger.info(f"提取英文标题: {result['title'][:50]}...")
            break

    # ========== authors（英文作者）==========
    # title 之后第一个 text 元素
    found_title = False
    for element in first_page_elements:
        if element.get('type') == 'text' and element.get('text_level') == 1:
            found_title = True
            continue
        if found_title and element.get('type') == 'text':
            authors_raw = element.get('text', '').strip()
            if authors_raw:
                result['authors'] = parse_english_authors(authors_raw)

                if result['authors']:
                    if ',' in result['authors']:
                        result['first_author'] = result['authors'].split(',')[0].strip()
                    else:
                        parts = result['authors'].split()
                        if len(parts) >= 2:
                            result['first_author'] = ' '.join(parts[:2])
                        else:
                            result['first_author'] = result['authors']
            break

    # ========== corresponding（通讯作者）==========
    result['corresponding'] = extract_corresponding_from_footnotes(pages_dict, start_page_idx, end_page_idx)
    if result['corresponding']:
        logger.info(f"提取通讯作者: {result['corresponding']}")

    # ========== abstract（摘要）==========
    for element in first_page_elements:
        if element.get('type') == 'text':
            content = element.get('text', '')
            abstract_text = extract_labeled_text(content, 'Abstract')
            if abstract_text:
                result['abstract'] = abstract_text
                logger.info(f"提取摘要: {result['abstract'][:50]}...")
                break

    # ========== keywords（关键词）==========
    for element in first_page_elements:
        if element.get('type') == 'text':
            content = element.get('text', '')
            keywords_text = extract_labeled_text(
                content,
                'Keywords',
                stop_patterns=[r'\bCLC\s+number\b', r'\bDocument\s+code\b']
            )
            if keywords_text:
                result['keywords'] = keywords_text
                logger.info(f"提取关键词: {result['keywords']}")
                break

    # ========== citation（引用格式）==========
    result['citation'] = extract_citations_from_footnotes(pages_dict, start_page_idx, end_page_idx)
    if result['citation']:
        result['citation'] = normalize_citation_text(
            result['citation'],
            result['issue'],
            result['page_start'],
            result['page_end'],
            paper_title=result['title']
        )
    if result['citation']:
        logger.info(f"提取Citation: {result['citation'][:50]}...")

    # ========== 中文标题和中文作者（从论文尾部向前兜底扫描）==========
    result['chinese_title'], result['chinese_authors'] = extract_chinese_title_authors_from_tail(
        pages_dict,
        start_page_idx,
        end_page_idx
    )
    if result['chinese_title']:
        logger.info(f"提取中文标题: {result['chinese_title'][:50]}...")
    if result['chinese_authors']:
        logger.info(f"提取中文作者: {result['chinese_authors']}")

    result['authors'], result['chinese_authors'] = synchronize_author_stars(
        result['authors'], result['chinese_authors'], result['corresponding']
    )
    if result['authors']:
        result['first_author'] = result['authors'].split(',')[0].strip()
    for field in ('title', 'chinese_title', 'abstract', 'keywords', 'citation'):
        if '\ufffd' in result[field]:
            logger.warning('论文元数据包含损坏字符，需人工复核: doi=%s, field=%s', result['doi'], field)
        if field in ('title', 'chinese_title', 'citation') and re.search(r'\\[A-Za-z]+\b', result[field]):
            logger.warning('论文元数据包含未处理的LaTeX命令: doi=%s, field=%s', result['doi'], field)

    # ========== 东华大学标记 ==========
    all_text = ' '.join([
        e.get('text', '')
        for elements in pages_dict.values()
        for e in elements
        if e.get('text')
    ])
    result['is_dhu'] = 'donghua university' in all_text.lower() or '东华大学' in all_text

    # ========== 图片路径（取前两张，存储相对路径）==========
    images = extract_images_from_json(pages_dict, start_page_idx, end_page_idx)
    if len(images) >= 1:
        result['first_image_path'] = images[0].get('img_path', '')  # 相对路径，如 images/xxx.jpg
    if len(images) >= 2:
        result['second_image_path'] = images[1].get('img_path', '')  # 相对路径

    return result


def parse_pdf_from_mineru_json(content_list_json_path: str, pdf_path: str, journal_id: int, output_dir: str, mineru_folder: str = None) -> List[Dict[str, Any]]:
    """
    基于MinerU _content_list.json文件解析PDF

    参数:
        content_list_json_path: _content_list.json 文件路径
        pdf_path: PDF文件路径（用于提取图片，已废弃，改用JSON中的img_path）
        journal_id: 期刊ID
        output_dir: 输出目录
        mineru_folder: MinerU输出文件夹名（如 DHDY202602-四排_1777374343），用于定位图片

    返回:
        论文记录列表
    """
    try:
        # 1. 加载JSON文件（按page_idx分组）
        pages_dict = load_content_list_json(content_list_json_path)
        if not pages_dict:
            logger.error("无法加载JSON文件或文件为空")
            return []

        # 2. 查找所有包含DOI的页（识别论文起始页）
        doi_page_indices = find_papers_by_doi(pages_dict)
        if not doi_page_indices:
            logger.warning("未找到包含DOI的页，无法识别论文")
            return []

        all_page_indices = sorted(pages_dict.keys())
        max_page_idx = max(all_page_indices) if all_page_indices else 0

        records = []

        # 3. 为每篇论文确定页码范围并提取信息
        for i, start_page_idx in enumerate(doi_page_indices):
            try:
                # 确定结束页索引
                if i < len(doi_page_indices) - 1:
                    end_page_idx = doi_page_indices[i + 1] - 1
                else:
                    end_page_idx = max_page_idx

                logger.info(f"处理第 {i+1} 篇论文，page_idx范围: {start_page_idx} 到 {end_page_idx}")

                # 4. 提取论文信息
                paper_info = extract_paper_info_from_json(pages_dict, start_page_idx, end_page_idx, output_dir)

                if not paper_info.get('page_start') or not paper_info.get('page_end'):
                    logger.warning(f"论文 {i+1} 缺少页码范围，跳过")
                    continue

                # 5. 构建论文记录
                record = {
                    "file_name": os.path.basename(pdf_path),
                    "pdf_pages": paper_info['page_end'] - paper_info['page_start'] + 1 if paper_info.get('page_end') and paper_info.get('page_start') else None,
                    "start_page": paper_info['page_start'],
                    "title": paper_info['title'],
                    "authors": paper_info['authors'],
                    "first_author": paper_info['first_author'],
                    "corresponding": paper_info['corresponding'],
                    "doi": paper_info['doi'],
                    "manuscript_id": paper_info['manuscript_id'],
                    "issue": paper_info['issue'],
                    "citation": paper_info['citation'],
                    "is_dhu": paper_info['is_dhu'],
                    "page_start": paper_info['page_start'],
                    "page_end": paper_info['page_end'],
                    "chinese_title": paper_info['chinese_title'],
                    "chinese_authors": paper_info['chinese_authors'],
                    "abstract": paper_info['abstract'],
                    "keywords": paper_info['keywords'],
                    "first_image_path": paper_info.get('first_image_path', ''),
                    "second_image_path": paper_info.get('second_image_path', ''),
                    "mineru_folder": mineru_folder,
                }

                records.append(record)
                logger.info(f"提取论文 {i+1}: {paper_info['title'][:50]}...")

            except Exception as e:
                logger.error(f"处理第 {i+1} 篇论文时出错: {str(e)}")
                import traceback
                logger.error(f"详细错误: {traceback.format_exc()}")
                continue

        if not records:
            logger.warning("未从JSON中提取到论文信息")
            return []

        issues = {record['issue'] for record in records if record['issue']}
        if len(issues) > 1:
            logger.warning('同一文档出现不同刊期，需人工确认后修正: %s', sorted(issues))

        logger.info(f"成功解析出 {len(records)} 篇论文")
        return records

    except Exception as e:
        logger.error(f"JSON解析失败: {str(e)}")
        import traceback
        logger.error(f"详细错误: {traceback.format_exc()}")
        return []


# 保持向后兼容的接口
def parse_pdf_to_papers(pdf_path: str, journal_id: int, output_dir: str) -> List[Dict[str, Any]]:
    """
    解析PDF文件（兼容接口，已废弃）
    """
    logger.warning("parse_pdf_to_papers已废弃，请使用parse_pdf_from_mineru_json")
    return []

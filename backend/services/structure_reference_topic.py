"""Extract comparable topic evidence, keeping cover administration and chapter roles out of retrieval."""

from difflib import SequenceMatcher
from pathlib import Path
import re
from typing import NamedTuple
from unicodedata import normalize


def clean(text):
    return normalize('NFKC', text or '').strip()


def key(text):
    return ''.join(c for c in clean(text).casefold() if c.isalnum())


def keywords(lines):
    for line in lines:
        match = re.match(r'^关\s*键\s*[词字]\s*[:：]\s*(.+)', clean(line))
        if match:
            return [item.strip() for item in re.split('[;；,，、]', match[1]) if 2 <= len(item.strip()) <= 40][:10]
    return []


def useful_title(value):
    return (4 <= len(value) <= 110 and not re.search(
        r'学位论文|毕业论文|毕业设计|大学$|学院$|学校代码|学号|申请人|指导教师|学科专业|研究方向|摘要|[:：。；\t]', value))


def document_topic(document, filename):
    lines = [clean(p.text) for p in document.paragraphs[:200] if p.text.strip()]
    cover = lines[:35]
    title = ''
    for i, line in enumerate(cover):
        labeled = re.match(r'^(?:论文)?题\s*[目名]\s*[:：]\s*(.*)', line)
        if labeled:
            value = labeled[1] or next(iter(cover[i+1:i+2]), '')
            if useful_title(value):
                title = value
                break
        if re.fullmatch(r'.{0,12}(?:硕士学位论文|硕士论文|本科毕业论文|本科毕业设计|毕业论文)', line.replace(' ', '')):
            following = next(iter(cover[i+1:i+2]), '')
            if useful_title(following):
                title = following
                break
    title = next((v for v in (title, clean(document.core_properties.title), Path(filename or '').stem) if useful_title(v)), '')
    front = ''.join(cover[:18]).replace(' ', '')
    degree = '本科' if '本科' in front and '硕士' not in front else '硕士' if '硕士' in front and '本科' not in front else None
    return title, keywords(lines), degree


# Broad techniques or organizational vocabulary cannot establish a research topic on their own.
BOUNDARY = re.compile(r'大语言模型|预训练模型|深度学习|机器学习|人工智能|神经网络|理论基础|相关技术|关键技术|'
                      r'基于|面向|及其|中的|一种|结合|研究|系统|设计|实现|分析|模型|优化|技术|方法|算法|应用|的|与|和|及|[\W_]+')


def parts(text):
    return [s for s in BOUNDARY.split(clean(text).casefold()) if len(s) >= 2 and not s.isdigit()]


def title_hits(query, targets):
    hits = set()
    for a in parts(query):
        for b in targets:
            for i, _, size in SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks():
                token = a[i:i+size]
                if size >= 2 and (not token.isascii() or token == a == b):
                    hits.add(token)
    return hits


WHOLE = 'whole_structure'
LOCAL = 'method_experiment'
SCOPE_LABELS = {WHOLE: '整篇结构参照', LOCAL: '仅参照方法与实验'}

# Separate what was studied from how it was studied. Method agreement alone
# cannot justify using another thesis's introduction, background or conclusions.
TASK = re.compile(r'异常(?:检测|发现|识别)|故障(?:诊断|定位)|预测|识别|检测|诊断|分类|分割|检索|推荐|调度|问答|生成|规划|重建|估计|跟踪|分配')
TECHNIQUE = re.compile(r'时间序列|时序|多模态|大规模|端到端|长短期|自监督|有监督|半监督|无监督|'
                       r'强化学习|迁移学习|对比学习|联邦学习|注意力(?:机制)?|(?:空洞|图)?卷积|'
                       r'长短期记忆|transformer|lstm|bert|编码器|解码器|特征(?:提取|融合)|性能|数据驱动|任务')


class TopicMatch(NamedTuple):
    score: int
    scope: str
    basis: str


def object_parts(title):
    return [p for part in parts(title) for p in re.split(r'\s+', TASK.sub(' ', TECHNIQUE.sub(' ', part)))
            if len(p) >= 2 and p not in {'目标', '改进', '优化', '特征', '数据', '性能', '智能', '实时', '自动', '用户'}]


def task_names(text):
    return {'异常检测' if t in ('异常发现', '异常识别') else t for t in TASK.findall(clean(text))}


def match_topic(title, terms, candidate_title, candidate_terms, abstract=''):
    """Require a specific title phrase or independent, corroborating concepts, not overlapping bigrams."""
    candidate_title_parts = parts(candidate_title)
    targets = candidate_title_parts + [p for text in candidate_terms for p in parts(text)]
    title_terms = title_hits(title, targets)
    # Keywords are author-supplied: match whole concepts, not arbitrary slices of them.
    kw = {p for word in terms for p in parts(word) if any(
        p == b or (not p.isascii() and len(p) >= 3 and p in b) for b in targets)}
    distinct = []
    for term in sorted(title_terms | kw, key=lambda s: (-len(s), s)):
        if not any(term in longer for longer in distinct):
            distinct.append(term)
    title_agreement = title_hits(title, candidate_title_parts)
    if not (any(len(t) >= 4 or t.isascii() and len(t) >= 3 for t in title_agreement | (kw & title_terms))
            or len(distinct) >= 2 and (kw or any(len(t) >= 3 for t in title_terms))):
        return None
    score = sum(min(len(x), 8) + (2 if x in title_terms else 0) for x in distinct[:4])
    shared_tasks = task_names(title) & task_names(candidate_title)
    a, b = object_parts(title), object_parts(candidate_title)
    objects = {hit for part in a for hit in title_hits(part, b)
               if hit in a or hit in b or len(hit) >= 3}
    # A more specific object in the student's title can be corroborated by the other
    # author's abstract (e.g. a fabric-defect dataset), not arbitrary full-text mentions.
    grounded = {part for part in a if len(part) >= 3 and part in key(abstract)
                and any(len(hit) >= 2 for hit in title_hits(part, b))}
    objects.update(grounded)
    if objects and shared_tasks:
        anchor = min(objects, key=lambda t: (-len(t), t))
        task = min(shared_tasks, key=lambda t: (-len(t), t))
        where = '（参照论文摘要）' if anchor in grounded and anchor not in key(candidate_title) else ''
        return TopicMatch(score + len(anchor), WHOLE, f'研究对象共同线索：{anchor}{where}；共同任务：{task}。')
    shared = [hit for hit in distinct if TECHNIQUE.search(hit) or len(hit) >= 3 and task_names(hit)]
    if not shared or all(hit in {'目标检测', '图像分类', '图像识别', '数据分析'} for hit in shared):
        return None
    return TopicMatch(score, LOCAL, '方法或任务线索：' + '、'.join((shared or sorted(shared_tasks))[:3])
                      + '；未确认研究对象与任务均相近。')

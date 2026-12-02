"""Bounded DOCX chapter-to-prose alignment using explainable evidence rules."""

from collections import deque
from dataclasses import dataclass, field
import re


MAX_CHAPTERS = 60
HEAD_PARAGRAPHS = 24
TAIL_PARAGRAPHS = 12
MAX_SECTION_WINDOWS = 24
SECTION_HEAD = 4
SECTION_TAIL = 2
MAX_UNCLASSIFIED_DETAILS = 20
MAX_ROLE_LOCATIONS = 3
MAX_PARAGRAPH_CHARS = 900
MIN_TEXT_CHARS = 90
IGNORED_LINE = re.compile(r'^(?:图|表)\s*\d+\s*(?:[-.－—]\s*\d+)?\s*|'
                          r'^(?:fig(?:ure)?\.?|table)\s*\d+\b|[.．…·]{3,}\s*\d+\s*$', re.I)
CUE_CONTEXT_BREAK = re.compile(r'[。！？；!?;]|\.(?=\s|$)')
NEGATED_CUE = re.compile(r'(?:尚未|并未|没有|并未(?:设置|说明)|未(?:设置|开展|设计|提供|定义|报告|采用|实现|部署|给出)|'
                         r'\b(?:no|not|never|without)\b)[^，,]{0,15}$', re.I)


def _cue_hit(text, pattern):
    for match in pattern.finditer(text):
        prefix = CUE_CONTEXT_BREAK.split(text[max(0, match.start() - 35):match.start()])[-1]
        if not NEGATED_CUE.search(prefix):
            return match
    return None


@dataclass(frozen=True)
class Role:
    # A role needs distinct cues, not repeated uses of a single keyword.
    titles: re.Pattern
    cues: dict


def _role(titles, *cues):
    return Role(re.compile(titles, re.I), {name: re.compile(pattern, re.I) for name, pattern in cues})


ROLES = {
    '背景与问题': _role(
        r'绪论|引言|研究背景|相关工作|国内外.{0,6}现状|文献综述|\b(?:introduction|related work|literature review|background)\b',
        ('既有研究', r'已有研究|国内外研究|相关研究|现有(?:研究|方法|方案)|前人|prior work|existing (?:work|research|methods)'),
        ('问题与需求', r'研究问题|面临.{2,32}(?:问题|挑战)|存在.{2,30}(?:瓶颈|不足|局限)|实际需求|research (?:problem|gap)|(?:poses|face) .{2,26}challenges?'),
        ('研究动机', r'研究动机|研究意义|本(?:研究|文)(?:旨在|拟解决|着重解决)|(?:aims?|this study seeks) to')),
    '方法与设计': _role(
        r'算法(?:设计|构建|原理|描述|流程|概述)|(?:研究|提出的|总体)方法|材料与方法|方法与设计|模型(?:设计|构建|训练)|^(?:算法|方法|模型|materials and methods|methods?|methodology)$',
        ('方法流程', r'算法流程|计算步骤|初始化.{2,30}(?:参数|状态)|特征提取|数据预处理|algorithm(?:ic)? (?:steps?|workflow)|feature extraction|preprocess'),
        ('模型定义', r'损失函数|目标函数|模型结构|参数更新|状态转移|loss function|objective function|model architecture|parameter update'),
        ('输入与输出', r'输入.{3,54}输出|特征向量|输入序列|input .{3,55}output|feature vector|input sequence')),
    '系统实现': _role(
        r'(?:系统|软件|平台|原型|模块)(?:的)?(?:总体|整体|详细|功能|架构|模块|界面)?(?:设计|与?实现|开发|部署|架构)|'
        r'工程实现|^(?:实现|系统架构)$|\b(?:system (?:design|architecture|implementation)|implementation|deployment)\b',
        ('系统组成', r'系统架构|功能架构|模块划分|划分为.{3,60}模块|(?:前端|后端)(?:页面|服务|模块)|system architecture|front.?end (?:application|interface)|back.?end service'),
        ('模块交互', r'数据流|接口(?:调用|设计|返回|请求)|(?:请求|响应)(?:体|报文)|API\s*(?:接口|调用|request|response)|界面.{0,12}(?:显示|展示)|数据.{0,12}可视化|data flow|(?:HTTP|API) (?:request|response)|interface design'),
        ('存储与部署', r'数据库表|数据库设计|数据库中|存储到.{0,20}数据库|数据持久化|部署环境|部署在|服务部署|database (?:schema|table)|data persistence|deployed (?:on|to)')),
    '实验与评价': _role(
        r'实验|试验|测试|评[估价]|(?:研究|实验)结果|结果(?:(?:与|及|和)?(?:分析|讨论))|性能验证|\b(?:evaluation|experiments?|testing|validation|results?)\b',
        ('实验条件', r'实验(?:的)?(?:软硬件|硬件|软件)?环境|实验(?:设置|条件|方案)|测试(?:环境|条件|场景|用例)|对照组|训练集.{1,40}测试集|experimental setup|test(?:ing)? (?:environment|scenario|cases)|control group'),
        ('指标与比较', r'(?:评价|评估|衡量|评测)指标|基线(?:方法|模型)|消融实验|对照(?:算法|组|实验)|F1(?:[-\s]?score|分数|值)|evaluation metrics?|baseline (?:models?|methods?)|ablation stud'),
        ('结果与分析', r'(?:实验|测试|对比)结果(?:表明|显示|见)|实测|重复.{1,12}(?:实验|试验)|较基线.{1,30}(?:提高|降低)|'
                       r'(?:experimental|test) results? (?:show|indicate)|measured (?:latency|accuracy|performance)')),
    '结论与展望': _role(
        r'总结与展望|结论与展望|总结与讨论|^(?:结论|结语|总结|全文总结)$|\b(?:conclusions?|future work)\b',
        ('工作回顾', r'本文(?:主要|完成|实现|提出|总结)|主要(?:成果|贡献)|综上所述|in summary|main contributions?|this thesis (?:presented|implemented)'),
        ('局限说明', r'研究局限|仍存在.{2,27}(?:不足|局限)|尚未.{2,26}(?:验证|覆盖|解决)|limitations? of (?:this|the) study|remains (?:uncertain|untested)'),
        ('后续方向', r'未来工作|后续(?:可以|可|将|计划)|下一步|进一步(?:研究|完善)|future work|further research')),
}

SECTION_ROLES = {
    '背景与问题': r'问题定义|研究动机|研究现状|problem (?:definition|statement)',
    '方法与设计': r'算法流程|模型结构|模型框架|任务定义|数据预处理|特征提取|损失函数|model architecture',
    '系统实现': r'模块划分|接口设计|数据库设计|部署环境|界面设计|模块实现|(?:样本|数据)管理|交互操作|(?:展示|集成|录入|查询)模块|database design|interface design',
    '实验与评价': r'^(?:实验|测试|结果|评估|评价)$|(?:实验|试验|测试)(?:设置|环境|条件|方案|验证|用例|结果|设计|与评|与分析)'
              r'|(?:对比|消融|对照)(?:实验|分析)|(?:评价|评估|评测)指标|性能(?:验证|分析|对比|评估)|数据集构建与评'
              r'|\b(?:experiments?|evaluation|validation|performance comparison|experimental results?|test results?)\b',
    '结论与展望': r'主要贡献|研究局限|局限性分析|后续工作|limitations',
}
SECTION_ROLES = {role: re.compile(pattern, re.I) for role, pattern in SECTION_ROLES.items()}
NON_BODY_HEADINGS = {
    '摘要', '内容摘要', '中文摘要', '英文摘要', '中英文摘要', 'abstract', 'references', 'bibliography', '参考文献',
    '致谢', 'acknowledgments', 'acknowledgements', '简历及在学期间所获得的学术成果', '攻读学位期间取得的研究成果',
    '目录', 'tableofcontents', 'contents', '图目录', '表目录', '符号说明',
}


def _roles(label, *, subsection=False):
    return tuple(name for name, rule in ROLES.items()
                 if (subsection and SECTION_ROLES[name].search(label))
                 or ((not subsection or name != '实验与评价') and rule.titles.search(label)))


def _is_body_chapter(label):
    folded = re.sub(r'\s+', '', label.casefold())
    return (bool(folded) and len(label) <= 120 and folded not in NON_BODY_HEADINGS
            and not re.match(r'^(?:附录|appendix\b|个人简历|攻读.{0,10}期间.{0,12}(?:成果|论文))', label, re.I))


@dataclass(frozen=True)
class Section:
    title: str
    paragraph: int
    level: int
    roles: tuple


@dataclass(frozen=True)
class Paragraph:
    index: int
    text: str
    sections: tuple


@dataclass
class SectionWindow:
    section: Section
    head: list = field(default_factory=list)
    tail: deque = field(default_factory=lambda: deque(maxlen=SECTION_TAIL))

    def add(self, sample):
        if len(self.head) < SECTION_HEAD:
            self.head.append(sample)
        else:
            self.tail.append(sample)


@dataclass
class RoleProbe:
    seen: set = field(default_factory=set)
    characters: int = 0
    hits: list = field(default_factory=list)
    points: int = 0

    def add(self, paragraph, normalized, characters, role):
        if normalized in self.seen:
            return
        self.seen.add(normalized)
        self.characters += characters
        matches = [(cue, match) for cue, pattern in ROLES[role].cues.items()
                   if (match := _cue_hit(paragraph.text, pattern))]
        if not matches:
            return
        self.points += len(matches)
        start = max(0, min(match.start() for _, match in matches) - 25)
        end = start + 140
        item = {'paragraph': paragraph.index, 'excerpt': paragraph.text[start:end], 'role': role,
                'cues': [cue for cue, hit in matches if hit.end() <= end]}
        if paragraph.sections:
            location = paragraph.sections[-1]
            item.update(section_title=location.title, section_paragraph=location.paragraph)
        self.hits.append(item)

    @property
    def reason(self):
        if not self.seen:
            return 'no_sample'
        if len(self.seen) < 2 or self.characters < MIN_TEXT_CHARS:
            return 'limited_sample'
        if not self.hits:
            return 'no_cues'
        if len(self.hits) < 2 or len({cue for item in self.hits for cue in item['cues']}) < 2:
            return 'weak_cues'
        return 'supported'

    def excerpts(self):
        if len(self.hits) < 2:
            return self.hits[:1]
        first = self.hits[0]
        second = max(self.hits[1:], key=lambda item: len(set(item['cues']) - set(first['cues'])))
        return [first, second]


@dataclass
class Chapter:
    title: str
    paragraph: int
    title_roles: tuple
    count: int = 0
    clipped: bool = False
    head: list = field(default_factory=list)
    tail: deque = field(default_factory=lambda: deque(maxlen=TAIL_PARAGRAPHS))
    windows: dict = field(default_factory=dict)
    active: list = field(default_factory=list)
    windows_omitted: int = 0

    def subheading(self, title, label, level, paragraph):
        if level not in (2, 3):
            return
        while self.active and self.active[-1].level >= level:
            self.active.pop()
        roles = _roles(label, subsection=True) if len(label) <= 120 else ()
        if roles and len(self.windows) >= MAX_SECTION_WINDOWS:
            self.windows_omitted += 1
            roles = ()
        section = Section(title[:160], paragraph, level, roles)
        self.active.append(section)
        if roles:
            self.windows[paragraph] = SectionWindow(section)

    @property
    def expected(self):
        if self.title_roles:
            return self.title_roles
        return tuple(dict.fromkeys(role for window in self.windows.values() for role in window.section.roles))

    def add(self, index, text):
        if IGNORED_LINE.search(text) or sum(char.isalnum() for char in text[:MAX_PARAGRAPH_CHARS]) < 20:
            return
        self.count += 1
        self.clipped |= len(text) > MAX_PARAGRAPH_CHARS
        sample = Paragraph(index, text[:MAX_PARAGRAPH_CHARS], tuple(self.active))
        if len(self.head) < HEAD_PARAGRAPHS:
            self.head.append(sample)
        else:
            self.tail.append(sample)
        for section in self.active:
            window = self.windows.get(section.paragraph)
            if window is not None:
                window.add(sample)

    def inspect(self, *, document_truncated=False):
        expected = self.expected
        from_sections = not self.title_roles
        sampled = {row.index: row for row in (*self.head, *self.tail)}
        for window in self.windows.values():
            sampled.update((row.index, row) for row in (*window.head, *window.tail))
        samples = sorted(sampled.values(), key=lambda row: row.index)
        sample_limited = document_truncated or self.clipped or bool(self.windows_omitted) or len(samples) < self.count
        probes = {role: RoleProbe() for role in (expected if from_sections else ROLES)}
        seen, chars = set(), 0
        for paragraph in samples:
            normalized = re.sub(r'\s+', '', paragraph.text).casefold()
            characters = sum(char.isalnum() for char in paragraph.text)
            if normalized not in seen:
                seen.add(normalized)
                chars += characters
            for role, probe in probes.items():
                if not from_sections or any(role in item.roles for item in paragraph.sections):
                    probe.add(paragraph, normalized, characters, role)

        reasons = {role: probe.reason for role, probe in probes.items()}
        supported = [role for role in expected if reasons[role] == 'supported']
        alternatives = sorted((role for role, probe in probes.items() if role not in expected
                               and reasons[role] == 'supported' and probe.points >= 3),
                              key=lambda role: -probes[role].points)
        role_checks = []
        for role in expected:
            probe = probes[role]
            sections = [window.section for window in self.windows.values() if role in window.section.roles] if from_sections else []
            role_checks.append({
                'role': role, 'reason': reasons[role], 'sampled_paragraphs': len(probe.seen),
                'sections': [{'title': item.title, 'paragraph': item.paragraph} for item in sections[:MAX_ROLE_LOCATIONS]],
                'section_count': len(sections), 'evidence': probe.excerpts(),
            })
        if len(seen) < 2 or chars < MIN_TEXT_CHARS:
            state, message, basis = 'insufficient', '可读取的正文段落太少，暂不能核对标题与正文是否匹配。', []
        elif len(supported) == len(expected):
            where = '相关小节的正文' if from_sections else '抽查的正文'
            state, message, basis = 'supported', f'在{where}中找到了与标题职能对应的内容线索。', supported
        elif alternatives and not supported and not any(probes[role].points for role in expected) and not sample_limited:
            state, message, basis = 'review', '正文多处线索更接近「' + alternatives[0] + '」，但未找到标题所指职能的明确线索，建议复核。', alternatives[:1]
        else:
            missing = '、'.join(role for role in expected if role not in supported)
            state, message, basis = 'insufficient', f'尚未找到足够的「{missing}」正文线索，不能据此判定不匹配。', supported
        picked, positions = [], set()
        for _ in range(2):
            for role in basis:
                hit = next((item for item in probes[role].excerpts() if item['paragraph'] not in positions), None)
                if hit:
                    positions.add(hit['paragraph'])
                    picked.append(hit)
                if len(picked) >= 2:
                    break
            if len(picked) >= 2:
                break
        return {'title': self.title, 'paragraph': self.paragraph, 'state': state, 'message': message,
                'expected_roles': list(expected), 'evidence': picked,
                'role_source': 'subheadings' if from_sections else 'chapter_title',
                'supported_roles': supported, 'role_checks': role_checks,
                'section_window_count': len(self.windows), 'section_windows_omitted': self.windows_omitted,
                'sampled_paragraphs': len(samples), 'eligible_paragraphs': self.count, 'sample_limited': sample_limited}


class ChapterAlignment:
    def __init__(self):
        self.current = None
        self.chapters = []
        self.omitted = 0

    def begin(self, title, label, paragraph):
        self.current = None
        if not _is_body_chapter(label):
            return
        if len(self.chapters) >= MAX_CHAPTERS:
            self.omitted += 1
            return
        self.current = Chapter(title[:160], paragraph, _roles(label))
        self.chapters.append(self.current)

    def add(self, paragraph, text):
        if self.current is not None:
            self.current.add(paragraph, text)

    def subheading(self, title, label, level, paragraph):
        if self.current is not None:
            self.current.subheading(title, label, level, paragraph)

    def stop_at_unstyled_boundary(self):
        if self.current is not None:
            self.current.clipped = True
            self.current = None

    def report(self, *, document_truncated=False):
        rows, unclassified = [], []
        for chapter in self.chapters:
            if chapter.expected:
                rows.append(chapter.inspect(document_truncated=document_truncated))
            else:
                unclassified.append({'title': chapter.title, 'paragraph': chapter.paragraph})
        counts = {state: sum(row['state'] == state for row in rows) for state in ('supported', 'review', 'insufficient')}
        coverage = {'chapter_title': sum(row['role_source'] == 'chapter_title' for row in rows),
                    'subheadings': sum(row['role_source'] == 'subheadings' for row in rows),
                    'unclassified': len(unclassified)}
        return {'state': 'review' if counts['review'] else 'insufficient' if counts['insufficient'] else 'supported' if rows else 'unavailable',
                'summary': counts, 'coverage': coverage, 'chapters': rows, 'omitted': self.omitted,
                'partial_count': sum(row['state'] == 'insufficient' and bool(row['supported_roles']) for row in rows),
                'unclassified_chapters': unclassified[:MAX_UNCLASSIFIED_DETAILS],
                'document_truncated': document_truncated}

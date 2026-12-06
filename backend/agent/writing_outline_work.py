"""Bind new three-level outlines to student declarations, not to the reference papers."""
import re
from unicodedata import normalize

from agent.writing_work_language import AFFIRM, INACTIVE, ROLES, research_parts


# Unlike reference ranking, a deployment does not prove that a test was run.
TASKS = {key: rule for key, _, rule in ROLES if key not in ('接口与消息流', '部署与测试', '数据准备')}
TASKS.update({key: re.compile(pattern, re.I) for key, pattern in (
    ('数据采集', r'数据采集|指标采集|采集(?:流程|模块|数据|指标)|监控采集|的采集$|^采集$'),
    ('数据准备', r'数据(?:清洗|预处理|标注)|样本构建|构建(?:了)?数据集'),
    ('消息推送', r'(?:消息|告警|报警|通知)(?:的)?(?:推送|分发|通知)|推送(?:机制|流程|模块|策略)|^推送$'),
    ('接口对接', r'接口(?:设计|实现|对接)|数据流|服务对接'),
    ('系统部署', r'部署|上线验证'),
    ('系统测试', r'(?:部署|系统|功能|集成|端到端|压力|并发)(?:与)?(?:测试|验证)|联调'),
    ('功能测试', r'功能(?:测试|验证)'),
    ('压力测试', r'压力测试|负载测试|压测'),
    ('模型调用', r'(?:使用|调用|接入).{0,6}(?:现成|已有|既有|第三方|预训练)模型|调用.{0,5}模型|模型(?:做)?(?:推理|调用|接入)|推理(?:接口|服务)'),
    ('问卷调查', r'问卷(?:调查|设计|回收|分析)|发放.{0,4}问卷'),
    ('用户访谈', r'(?:用户|半结构化|专家|深度)访谈|访谈(?:设计|实施|资料)'),
)})
HIGH_SPECIFICITY = {'模型训练', '消融实验', '对比实验'}
INACTIVE_WORK = re.compile(INACTIVE.pattern + r'|未微调|未采集|未开发|未对比|未使用|未做过|没(?:有)?训练|未单独|未自行|'
                           r'不(?:重新|再|自行)?(?:训练|微调|开发|部署|开展|实施)|计划中|待定')
RESET = re.compile(r'(?:但(?:是)?|不过|而是|[。；;！!？?\n])')
COORD = re.compile(r'(?:、|以及|并且|和(?=消融|部署|系统|消息|告警|模型|功能|基线|对比|数据|接口)|与(?=消融|部署|系统|消息|告警|模型|功能|基线|对比|数据|接口))')
PREFIX = re.compile(r'^(?:(?:我们|本人|我|本课题|本项目|本研究)?(?:已经|目前|已|只|仅|主要|还)?(?:完成了?|实现了?|开展了?|进行了?|做了|搭建了?|开发了?)?)')
CONTEXT = re.compile(r'绪论|引言|相关工作|文献综述|研究现状|理论基础|技术背景|总结与展望|结论与展望|全文总结|后续(?:工作|方向)|未来工作|研究展望|^(?:总结|结论|展望)$')
CONDITIONAL = re.compile(r'若|如果|如已|如有|待确认|是否|不应|不把|不要|避免|不涉及|不包含|无须|无需')
NEG_PREFIX = re.compile(r'^(?:目前|暂时|本次|我们|我|也|还)*(?:尚未|暂未|并未|未|还没|没[有]?|计划|打算|拟|预计|准备|待)'
                        r'(?:自行|单独|实际)?(?:开展|实施|完成|进行|做|安排|添加|纳入)?(?:过|了)?')
NEG_SUFFIX = re.compile(r'(?:尚未|暂未|还没|未|没有)(?:开始|开展|做|进行|完成|实施|安排)(?:过)?$')


class WorkOutlineError(ValueError):
    def __init__(self, missing, extra):
        self.missing, self.extra = sorted(missing), sorted(extra)
        super().__init__('；'.join(part for part in (
            '主体目录缺少：' + '、'.join(self.missing) if missing else '',
            '目录把未声明或未完成的工作列为成果：' + '、'.join(self.extra) if extra else '') if part))


def _labels(text):
    labels = {name for name, rule in TASKS.items() if name in text or rule.search(text)}
    if labels & {'功能测试', '压力测试'} and not re.search(r'(?:系统|部署|集成|端到端)(?:与)?(?:测试|验证)|联调', text):
        labels.discard('系统测试')
    return labels


def _parts(text):
    """Preserve polarity over a list; reset it on contrast or a new explicit achievement."""
    for sentence in RESET.split(normalize('NFKC', text or '')):
        inactive = False
        for clause in re.split(r'[,，]', sentence):
            clause = clause.strip()
            if not clause:
                continue
            if AFFIRM.match(clause) or re.match(r'^(?:实际|只|仅)?(?:调用|使用|采用)', clause):
                inactive = False
            marker = INACTIVE_WORK.search(clause)
            if not marker:
                yield not inactive, clause
                continue
            before, after = clause[:marker.start()], clause[marker.start():]
            # In “消融实验尚未开展” the preceding object belongs to the negation.
            if before and AFFIRM.match(before) and _labels(after):
                yield not inactive, before
                yield False, after
            else:
                yield False, clause
            inactive = True


def work_plan(text):
    buckets = {s: set() for s in ('done','topics','planned','outside')}
    other, excluded_phrases, positive = [], [], set()
    for status, clause in research_parts(normalize('NFKC', text or '')):
        for item in COORD.split(clause):
            item = item.strip(' ：:，,。')
            if not item:
                continue
            labels = _labels(item)
            buckets[status].update(labels)
            if status != 'outside':
                positive.add(PREFIX.sub('', item).strip())
            else:
                literal = NEG_SUFFIX.sub('', NEG_PREFIX.sub('', item)).strip()
                if 3 <= len(literal) <= 80 and literal not in excluded_phrases:
                    excluded_phrases.append(literal)
            if status != 'outside' and not labels:
                subject = PREFIX.sub('', item).strip()
                if len(subject) >= 2:
                    if status == 'done' and subject not in other:
                        other.append(subject)
                    elif status != 'done':
                        buckets[status].add(subject)
    # Different scopes of the same activity cannot be resolved from a role label.
    done, topics, planned, outside = (buckets[k] for k in ('done','topics','planned','outside'))
    ambiguous = ((done | topics | planned) & outside) | (done & planned)
    return {'done': sorted(done - ambiguous), 'outside': sorted(outside - ambiguous),
            'topics': sorted(topics - done - planned - ambiguous), 'planned': sorted(planned - ambiguous),
            'other': other, 'ambiguous': sorted(ambiguous),
            'excluded_phrases': [s for s in excluded_phrases if s not in positive and s not in outside - ambiguous]}


def explicit_work_plan(text):
    """An optional declaration is not a prerequisite for a research outline."""
    if any(state != 'topics' for state, _ in research_parts(text)):
        return work_plan(text)
    return None


def outline_placements(advice, plan):
    if advice.get('schema_version') != 3 or not plan or not any(plan.values()):
        return None
    done, blocked = set(plan['done']), set(plan['outside'])
    unconfirmed = set(plan['topics'] + plan['planned'])
    expected = done | (set(plan['topics']) & TASKS.keys())
    if done or unconfirmed or plan['other']:
        blocked |= HIGH_SPECIFICITY - done - unconfirmed - set(plan['ambiguous'])
    positions, extra = {}, set()

    def check_progress(text):
        for clause in re.split(r'[。；;，,、]|但(?:是)?', text):
            if (not CONDITIONAL.search(clause) and not INACTIVE_WORK.search(clause)
                    and re.search(r'已(?:经)?(?:完成|开展|实现|部署|验证|取得)|(?:完成|实现|部署|开展)了|实测结果表明', clause)):
                extra.update(_labels(clause) & (unconfirmed | blocked))
                extra.update(s for s in unconfirmed if s in clause)

    def walk(rows, prefix=(), contextual=False):
        for i, node in enumerate(rows, 1):
            path = (*prefix, i)
            title = node['title']
            check_progress(title)
            background = contextual or bool(CONTEXT.search(title))
            if not background:
                labels = _labels(title)
                if not (CONDITIONAL.search(title) or INACTIVE_WORK.search(title)):
                    extra.update(labels & blocked)
                    extra.update(s for s in plan['excluded_phrases'] if s.casefold() in title.casefold())
                    literal = {s for s in set(plan['other']) | unconfirmed if s.casefold() in title.casefold()}
                    for label in (labels & (done | unconfirmed)) | literal:
                        if label not in positions or len(positions[label]) < len(path):
                            positions[label] = path
            for point in node.get('points', ()):
                check_progress(point)
                for active, phrase in _parts(point):
                    if active and not CONDITIONAL.search(phrase) and (not background or re.search(
                            r'(?:本文|本研究|本项目|我们|本人)(?:已经|已|实际)?(?:完成|开展|实施|实现|进行)', phrase)):
                        extra.update(_labels(phrase) & blocked)
                        extra.update(s for s in plan['excluded_phrases'] if s.casefold() in phrase.casefold())
            walk(node.get('children', ()), path, background)

    walk(advice['outline'])
    for suggestion in advice.get('suggestions', ()):
        check_progress(suggestion['text'])
    if expected - set(positions) or extra:
        raise WorkOutlineError(expected - set(positions), extra)
    listed = list(dict.fromkeys([*plan['done'], *plan['topics'], *plan['planned'], *plan['other']]))
    return {'mapped': [{'work': label, 'path': list(positions[label])} for label in listed if label in positions],
            'needs_review': [*plan['ambiguous'], *(s for s in listed if s not in positions)]}


def valid_stored_placements(mapping, advice):
    """Replay the saved positions, not today's language rules, when opening a signed snapshot."""
    if (advice.get('schema_version') != 3 or not isinstance(mapping, dict) or set(mapping) != {'mapped', 'needs_review'}
            or not all(isinstance(rows, list) for rows in mapping.values())):
        return False
    labels = list(mapping['needs_review'])
    for row in mapping['mapped']:
        if not isinstance(row, dict) or set(row) != {'work', 'path'}:
            return False
        path, nodes = row['path'], advice['outline']
        if not isinstance(path, list) or not 1 <= len(path) <= 3:
            return False
        for index in path:
            if type(index) is not int or not 1 <= index <= len(nodes):
                return False
            nodes = nodes[index - 1].get('children', [])
        labels.append(row['work'])
    return all(isinstance(s, str) and s.strip() and len(s) <= 3000 for s in labels) and len(labels) == len(set(labels))

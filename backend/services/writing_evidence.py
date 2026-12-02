"""Draft explicit writing conditions and verify them against local PDF evidence."""

from dataclasses import dataclass
import re
from unicodedata import normalize


KINDS = ('object', 'method', 'validation', 'other')
MODES = ('required', 'preferred', 'excluded')
MAX_CONDITIONS = 8
MAX_TERM = 60
LOCATION = re.compile(r' · 第(\d+)页第(\d+)行(?: · 字符(\d+))?(?: 至 第(\d+)页第(\d+)行(?: · 字符(\d+))?)?$')
NON_EVIDENCE = ('目录', '章节标题索引', '参考文献', 'references', 'bibliography', '致谢', 'acknowledgement', '附录', 'appendix', '声明', '攻读学位期间')
BACKGROUND = re.compile(r'研究背景|研究现状|相关工作|文献综述|绪论|引言|introduction|background|relatedwork|literaturereview', re.I)
CONTEXT_BREAK = re.compile(r'[。！？!?；;，,]|(?<!\bet al)\.(?=\s|$)', re.I)
NEGATED = re.compile(r'未(?:使用|用|在|加入|采用|考虑|涉及|开展|进行|验证|应用|捕获|采集|实现)|没有|不(?:使用|考虑|涉及|包括|采用)|无法(?:使用|采用|验证)|并未|未能|缺乏|\b(?:not|never|no|without)\b')
NEGATED_AFTER = re.compile(r'^\s*(?:并未|未(?:被|予|实施|验证|采用)|没有|(?:was|were|is|are)\s+not\b)')
CITED = re.compile(r'等人|前人|已有研究|以往研究|既有研究|\bet\s+al\b', re.I)
HAN_SPACE = re.compile(r'(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])')
EXCLUDED_PREFIX = re.compile(r'^(?:而|也|且)?(?:不是|不要(?:使用|采用|参考|用)?|不(?:使用|采用|考虑|参考|涉及|纳入|用)|禁止(?:使用|采用|参考|用)?|不能用|排除|不以)\s*')
PREFERRED_PREFIX = re.compile(r'^(?:最好|优先|希望|尽量)\s*')
REQUIRED_PREFIX = re.compile(r'^(?:必须|至少要|要求|需要|请找|重点研究|要研究|主要研究|比较)\s*')
METHOD_OBJECT = re.compile(r'^(?:基于|使用|采用|用)(.{2,48}?)(?:来)?(做|进行|识别|预测|评估|判断|检测)(.{2,100})$')
METHOD_OF_OBJECT = re.compile(r'^基于(.{2,32}?)的(.{2,140})$')
NO_SUBSTITUTE = re.compile(r'^不(?:以|用|能用).+?代替(.+)$')
VALIDATION_HINTS = re.compile(r'实验|测试|验证|对比|评测|基准|消融|准确率')
METHOD_HINTS = re.compile(r'采用|使用|基于|方法|模型|算法|仿真|数据|传感器')
ACTION_CUE = r'拿起|拾起|(?:投|推|放|移|送)(?:向|到|入)|[扔丢](?:向|到|入|进|过去)'
COLLOQUIAL = re.compile(ACTION_CUE + r'|没(?:看|见|用)过|圈好|如何|怎么|能不能|可不可以|只给')
DATA_INPUT = re.compile(r'^(?:只|仅|先)?(?:给|提供|收集|标注|用|有)(?:少量|少数|少许|(?:几|[一两二三四五六七八九十]+|\d+)[张篇组条个段例])')
DATA_TASK = re.compile(r'^(?:来|用于|再)?(?:分割|识别|检测|预测|判断|估计|辨识|分类|定位|生成)')
ACTION_JOIN = re.compile(r'并(?:且)?(?=(?:' + ACTION_CUE + r'|将|把|抓取|搬运|投掷|检测|识别|分割|评估|验证|测试))')
SEQUENCE = re.compile(r'^(?:先|再)(?=从|用|采集|提取|计算|使用|处理|研究|分析|训练|验证|测试|识别|评估)|随后|然后|之后|接着|先.{2,48}再')
FIRST_ACTION = re.compile(r'拿起|拾取|抓取|搬运|检测|识别|分割|采集|预处理|提取|评估|验证|测试')
INDIVIDUAL_UNIT = re.compile(r'(?:每(?:一)?[个件片张株台段块颗粒只条份]|逐[个一件片张份]|各个|一个个)(?!\s*(?:类别|种类|类型|品种|批次|组别))')
LABEL_ACTION = re.compile(r'编号|编(?:上|个|一个)?号|标号|标记|标注|标出|(?:打|贴)(?:上)?标签|圈出|圈起来')
OTHER_LABEL_GOAL = re.compile(r'不(?:需(?:要)?|必|用|要|给|对|为|是|想|打算|希望)|无(?:需|须)|取消|禁止|'
                              r'(?:读取|查询|检查|核对|查看|已有).{0,12}(?:编号|标号|标签)|'
                              r'(?:只|仅)(?:需)?(?:统计|计数|分类)|(?:按|按照|根据|依据|所属).{0,5}(?:类别|种类|类型|品种)|(?:类别|分类|类型)标签')


def compact(value):
    return re.sub(r'\s+', '', normalize('NFKC', value)).casefold()


def tidy(text):
    return ' '.join(HAN_SPACE.sub('', normalize('NFKC', text)).split())


def is_individual_label_goal(text):
    for clause in re.split(r'[，,。！？!?；;]', tidy(text)):
        if OTHER_LABEL_GOAL.search(clause):
            continue
        labels = tuple(LABEL_ACTION.finditer(clause))
        if any(abs(label.start() - unit.start()) <= 20 for unit in INDIVIDUAL_UNIT.finditer(clause) for label in labels):
            return True
    return False


def _condition_fragments(clause):
    parts = [part.strip() for part in re.split(r'[，,]+', clause) if part.strip()]
    index = 0
    while index < len(parts):
        sentence = parts[index]
        index += 1
        if DATA_INPUT.search(sentence) and index < len(parts) and DATA_TASK.search(parts[index]):
            sentence += '，' + parts[index]
            index += 1
        yield sentence


def propose_conditions(fields):
    suggestions, seen = [], {}

    def add(text, kind, mode, source, explicit=False):
        text = text.strip(' \t：:，,、。；;')
        if not text:
            return
        key = compact(text)
        long_instruction = len(key) > 17 and re.search(r'并且|然后|才能|必须|用于|通过|能够|如果|只在|不要', text)
        individual_labeling = mode != 'excluded' and kind != 'validation' and is_individual_label_goal(text)
        if individual_labeling:
            kind = 'method'
        needs_review = individual_labeling or COLLOQUIAL.search(text) or SEQUENCE.search(text) or long_instruction or ('，' in text and DATA_INPUT.search(text))
        terms = [text] if 2 <= len(key) and len(text) <= MAX_TERM and not needs_review else []
        row = {'text': text, 'kind': kind, 'mode': mode, 'source': source, 'terms': terms}
        previous = seen.get(key)
        if previous is not None:
            index, prior_explicit = previous
            if explicit and not prior_explicit:
                suggestions[index] = row
                seen[key] = index, True
            elif explicit and prior_explicit and not any(compact(item['text']) == key and item['mode'] == mode for item in suggestions):
                suggestions.append(row)
            return
        seen[key] = len(suggestions), explicit
        suggestions.append(row)

    for source in ('title', 'direction', 'requirements'):
        for clause in re.split(r'[\n。；;！？!?]+', fields[source]):
            inherited_exclusion = False
            for sentence in _condition_fragments(clause):
                substitution = NO_SUBSTITUTE.fullmatch(sentence)
                if substitution:
                    target = substitution.group(1)
                    add(target, 'validation' if VALIDATION_HINTS.search(target) else 'other', 'required', source, True)
                    inherited_exclusion = False
                    continue
                mode = 'excluded' if inherited_exclusion else 'required' if source == 'title' else 'preferred'
                explicit = inherited_exclusion
                for prefix, priority in ((EXCLUDED_PREFIX, 'excluded'), (PREFERRED_PREFIX, 'preferred'), (REQUIRED_PREFIX, 'required')):
                    match = prefix.match(sentence)
                    if match:
                        sentence, mode, explicit = sentence[match.end():], priority, True
                        break
                inherited_exclusion = mode == 'excluded'
                split = METHOD_OBJECT.fullmatch(sentence) if not inherited_exclusion else None
                nominal = METHOD_OF_OBJECT.fullmatch(sentence) if not inherited_exclusion and not split else None
                if split or nominal:
                    method, *target = (split or nominal).groups()
                    add(method, 'method', mode, source, explicit)
                    add(''.join(target), 'object', mode, source, explicit)
                    continue
                connector = ACTION_JOIN.search(sentence) if not inherited_exclusion and not SEQUENCE.search(sentence) else None
                if connector and FIRST_ACTION.search(sentence[:connector.start()]):
                    add(sentence[:connector.start()], 'object', mode, source, explicit)
                    follow_up = sentence[connector.end():]
                    add(follow_up, 'validation' if VALIDATION_HINTS.search(follow_up) else 'method', mode, source, explicit)
                    continue
                kind = ('validation' if VALIDATION_HINTS.search(sentence) else 'method' if DATA_INPUT.search(sentence) and '，' not in sentence
                        else 'object' if source == 'title' else 'method' if METHOD_HINTS.search(sentence) else 'other')
                add(sentence, kind, mode, source, explicit)
    return suggestions[:MAX_CONDITIONS], len(suggestions) > MAX_CONDITIONS


def validate_conditions(rows, *, allow_empty_terms=False):
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_CONDITIONS:
        raise ValueError('请确认一至八条核对条件。')
    result, seen = [], set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'text', 'kind', 'mode', 'terms'} or row['kind'] not in KINDS or row['mode'] not in MODES:
            raise ValueError('核对条件的类型或优先级不正确。')
        text, terms = row['text'], row['terms']
        if not isinstance(text, str) or not text.strip() or len(text) > 200 or '\x00' in text:
            raise ValueError('每条核对条件需要填写简明说明。')
        if not isinstance(terms, list) or not (0 if allow_empty_terms else 1) <= len(terms) <= 5 or any(
                not isinstance(term, str) or not 2 <= len(compact(term)) <= MAX_TERM or len(term) > MAX_TERM or '\x00' in term for term in terms):
            raise ValueError('每条条件需要一至五个有效核对词。')
        key = (row['kind'], tuple(sorted({compact(term) for term in terms})))
        if key in seen:
            raise ValueError('存在重复或相互冲突的核对条件。')
        seen.add(key)
        result.append({**row, 'text': text.strip(), 'terms': [term.strip() for term in terms]})
    if not any(row['mode'] != 'excluded' for row in result):
        raise ValueError('至少需要一条正向参考条件。')
    return result


@dataclass(frozen=True)
class Passage:
    citation_id: str
    section: str
    page: int
    chapter: str
    primary: bool
    text: str


def compile_alias(alias):
    value = tidy(alias).casefold()
    if re.fullmatch(r'[a-z0-9][a-z0-9 -]*', value):
        pattern = r'(?<![a-z0-9])' + re.escape(value).replace(r'\ ', r'\s+') + r'(?![a-z0-9])'
        return re.compile(pattern), False
    return re.compile(re.escape(compact(value))), True


def supported_alias(text, aliases):
    for clause in CONTEXT_BREAK.split(text):
        normalized = compact(clause)
        for value, term, collapse in aliases:
            body = normalized if collapse else clause
            for match in term.finditer(body):
                prefix = body[max(0, match.start() - 35):match.start()]
                if not NEGATED.search(prefix) and not CITED.search(prefix) and not NEGATED_AFTER.match(body[match.end():]):
                    return value
    return None


def passages(chunks, *, front_pages=3):
    for chunk in chunks:
        location = LOCATION.search(chunk['section'])
        if not location or int(location.group(1)) <= front_pages:
            continue
        section = compact(chunk['section'][:location.start()])
        text = tidy(chunk['text']).casefold()
        if section.startswith(NON_EVIDENCE) or compact(text[:38]).startswith(NON_EVIDENCE) or len(text) < 30:
            continue
        numbered = re.match(r'^([0-9]+)\.', section)
        chapter_title = re.match(r'^第([一二三四五六七八九十0-9]+)章', section)
        chapter = numbered.group(1) if numbered else chapter_title.group(1) if chapter_title else section if section in {'摘要', 'abstract'} else ''
        window_size = 420
        tail = max(0, len(text) - window_size)
        for start in (*range(0, tail, 300), tail):
            window = text[start:start + window_size]
            # Discard a clipped clause so a preceding negation is not lost.
            if start:
                boundary = CONTEXT_BREAK.search(window)
                if not boundary:
                    continue
                window = window[boundary.end():]
            yield Passage(chunk['citation_id'], section, int(location.group(1)), chapter, not BACKGROUND.search(section), window)


def linked(source, evidence):
    return (source.citation_id == evidence.citation_id or abs(source.page - evidence.page) <= 2
            or bool(source.chapter and source.chapter == evidence.chapter))


def check_conditions(units, conditions):
    patterns = [[(value, *compile_alias(value)) for value in row['terms']] for row in conditions]
    primary, seen, co_located = {}, {}, []
    required = {i for i, row in enumerate(conditions) if row['mode'] == 'required'}
    core = {i for i in required if conditions[i]['kind'] in ('object', 'method')}
    for unit in units:
        hits = {}
        for i, aliases in enumerate(patterns):
            alias = supported_alias(unit.text, aliases)
            if alias:
                hits[i] = (unit, alias)
                seen.setdefault(i, hits[i])
                if unit.primary:
                    primary.setdefault(i, []).append(hits[i])
        if unit.primary and (core <= hits.keys() if core else bool(required & hits.keys())):
            co_located.append((unit, hits))

    selected = {i: primary[i][0] if i in primary else match for i, match in seen.items()}
    excludes = {i for i, row in enumerate(conditions) if row['mode'] == 'excluded' and i in primary}
    topic_hit = any(conditions[i]['mode'] != 'excluded' and conditions[i]['kind'] != 'validation' for i in seen)
    if excludes:
        status, reason = 'no_match', 'excluded_term'
    elif not topic_hit:
        status, reason = 'no_match', 'topic_unverified'
    elif not required <= primary.keys():
        status, reason = 'borrow', 'required_unverified'
    elif not core:
        status, reason = 'borrow', 'no_required_core'
    else:
        status = 'borrow'
        reason = 'required_not_linked' if co_located else 'core_not_co_located'
        for anchor, hits in co_located:
            supporting = {i: hits.get(i) or next((e for e in primary[i] if linked(anchor, e[0])), None) for i in required}
            if all(supporting.values()):
                selected.update(supporting)
                status, reason = 'direct', 'linked_required'
                break
    checks = [{'condition': row['text'], 'mode': row['mode'],
        'status': ('excluded_match' if i in excludes else 'supported' if i in primary and row['mode'] != 'excluded'
                   else 'background_only' if i in seen and row['mode'] != 'excluded' else 'not_verified'),
        **({'citation_id': selected[i][0].citation_id, 'matched_term': selected[i][1]} if i in selected and (row['mode'] != 'excluded' or i in excludes) else {})}
        for i, row in enumerate(conditions)]
    return status, checks, reason

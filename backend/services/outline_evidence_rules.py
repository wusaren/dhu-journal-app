"""Conservative evidence filters for the local writing refiner, not the PDF index."""

import re
from unicodedata import category


_CAPTION = re.compile(r'^\s*(?:[图表]\s*\d+\s*[-－–.．]\s*\d+|(?:fig(?:ure)?\.?|table)\s*\d+\s*[-–.]\s*\d+)', re.I)
_TABLE_ROW = re.compile(r'^\s*(?:[A-Za-z][A-Za-z\d_.-]{0,23}[ \t]+)?(?:[\[\(]?[+−-]?\d+(?:[.,]\d+)?[\]\)]?[ ,\t]+){2,}')
_PDF_GLYPH = re.compile(r'\(cid:\s*\d+\)|\ufffd', re.I)
_PAGE_FOOTER = re.compile(r'^\s*(?:\d{1,3}|[^。！？]{2,24}(?:硕士|博士)学位论文)\s*$')
_FORMAL_BENCHMARK = re.compile(r'(?:基准(?:测试)?函数|测试基准函数|benchmark\s+(?:test\s+)?functions?\b|synthetic\s+benchmark)', re.I)
_PHYSICAL_VALIDATION = re.compile(r'(?:力学(?:性能|验证|试验|测试)?|物理(?:试验|测试|原型)|实物(?:验证|测试|试验)|实机(?:验证|实验|测试)|'
                                  r'现场(?:验证|测试|试验)|mechanical\s+(?:properties|performance|test\w*)|physical\s+test\w*|field\s+trials?)', re.I)
_ALGORITHM_VALIDATION_REQUEST = re.compile(r'(?:算法\s*(?:基准|性能|验证|对比|对照|比较|测试)|algorithm\s+(?:comparison|benchmark|evaluation|validation))', re.I)
_COMPARATOR = re.compile(r'(?:对照组|对照(?:方法|算法|方案|模型|策略)|对比\s*(?:基准|.{0,8}(?:方法|算法|方案|模型|策略))|'
                         r'(?:两|三|四|多|几|\d+)\s*种\s*基线|(?:作为|用作|设为|作为实验)\s*(?:\S{0,5})?基线|'
                         r'\b(?:compar\w*|us(?:e|ed|ing)|against)\b.{0,32}\bbaselines?\b|\b(?:as (?:a |the )?baseline|control group)\b|'
                         r'\bbaselines?\b.{0,32}\b(?:same|shared|matched)\b)', re.I | re.S)
_INPUT = re.compile(r'(?:输入|提交|上传|获取|接收|登记|填表|\b(?:input[s]?|submit\w*|receiv\w*|load\w*|accept\w*|collect\w*)\b)', re.I)
_PROCESS = re.compile(r'(?:调用|检测|解析|校验|验证|审核|处理|匹配|保存|编码|分包|组装|写回|传输|确认|'
                      r'\b(?:validat\w*|process\w*|verif\w*|pars\w*|match\w*|filter\w*)\b)', re.I)
_OUTPUT = re.compile(r'(?:返回|输出|展示|显示|生成|得到|映射到|转换为|收到.{0,6}(?:结果|提醒|通知)|'
                     r'\b(?:output[s]?|return\w*|produc\w*|generat\w*|display\w*)\b)', re.I)
_WORKFLOW_ORDER = re.compile(r'(?:从.{2,28}(?:开始|到|至)|经(?:过|由).{2,36}(?:最后|再|返回|输出|显示)|'
                             r'(?:首先|先|开始).{3,105}(?:随后|接着|之后|然后|再|最终|最后|返回|输出)|'
                             r'\b(?:first|starts? by)\b.{5,110}\b(?:then|next|finally|returns?|outputs?)\b)', re.I | re.S)
_STEP_MARKER = re.compile(r'(?:^|[\s；;：:])\s*[（(]?[1-9][0-9]?[）)]', re.M)
_HANDOFF = re.compile(r'(?:发送|传送|传输|转发).{1,45}(?:至|到|给).{0,32}(?:接收端|服务端|下游|处理器|终端)|'
                      r'(?:接收端|服务端).{0,36}(?:接收|进入|将|通过|把).{0,52}(?:处理|解析|组装|校验|返回)|'
                      r'\b(?:sends?|forwards?|transmits?)\b.{1,60}\bto\b.{0,35}\b(?:receiver|server|processor)\b', re.I)
_WORKFLOW_NEGATED = re.compile(r'(?:并未|没有|尚未|不会|未能)\s*(?:真正|实际)?(?:发送|接收|传输|提交|返回|处理)|'
                              r'\b(?:did not|does not|never)\s+(?:send|receive|submit|return|process)\b', re.I)
_METRIC_NAMES = (
    ('峰值信噪比', '峰噪声比', 'PSNR', 'peak signal-to-noise ratio'),
    ('均方误差', 'MSE', 'mean squared error'),
    ('平均交并比', '交并比', 'mIoU', 'IoU', 'intersection over union'),
    ('结构相似度', 'SSIM', 'structural similarity'),
    ('准确率', '精度', 'accuracy', 'ACC'), ('召回率', 'recall'), ('精确率', 'precision'),
    ('F1分数', 'F1-score', 'F1 score'), ('mPA', '平均像素准确率'),
    ('响应延迟', '时延', '响应时间', 'latency', 'response time'), ('吞吐量', 'throughput'),
    ('完成率', 'completion rate'), ('成功率', 'success rate'), ('覆盖率', 'coverage rate'),
    ('误报率', 'false positive rate'), ('漏报率', 'false negative rate'), ('丢包率', 'packet loss rate'),
)
METRIC_CUES = ('指标', 'metric', *(name for aliases in _METRIC_NAMES for name in aliases))
_METRIC_MEANING = re.compile(r'(?:定义为|指的是|是指|等于|[:：]?表示.{4,48}(?:程度|水平|比例)|(?:用来|用于|用以)衡量.{4,75}|'
                             r'是.{0,8}衡量.{4,64}(?:的指标|的标准|程度)|\b(?:defined as|is the ratio|measures the|quantifies)\b)', re.I)
_METRIC_MATH = re.compile(r'(?:(?:除以|除法|之比|的比值|求和后取平均|取(?:其|各项)?平均值|并取平均值|平均值(?:得到|作为))|'
                          r'(?:平方差|绝对差|平方误差|绝对误差)的(?:算术)?平均值|'
                          r'\b(?:divided by|ratio of|fraction of|average of|arithmetic mean of)\b|'
                          r'[A-Za-zα-ω][A-Za-zα-ω0-9_ -]{0,18}\s*[=＝]\s*(?=[^。；]{3,65}[+*/÷×−])[^。；]{4,85})', re.I)
_CALCULATION_REQUEST = re.compile(r'(?:计算(?:式|依据|公式|方法|过程|步骤)|(?:如何|怎样|怎么)计算|公式|\b(?:formula|calculat\w*|computation)\b)', re.I)
_NO_CALCULATION_REQUEST = re.compile(r'(?:不(?:需要|要求|用|写|涉及).{0,5}(?:公式|计算式)|\bwithout (?:the |a )?formula\b)', re.I)
_METRIC_NEGATED = re.compile(r'(?:未(?:明确定义|定义|给出|计算)|没有(?:定义|给出|计算)|无法计算|尚待定义|'
                             r'(?:并不|不是|不等于|不能用)[^，,。；;]{0,30}(?:平方差|绝对差|平方误差|绝对误差)|'
                             r'\bnot (?:defined|calculated|specified)\b)', re.I)
_METRIC_SENTENCE = re.compile(r'[^。！？；!?;]+(?:[。！？；!?;]|$)')
_FAILURE_CONTEXT = re.compile(r'(?:失败(?:案例|情形|原因)|误差(?:的)?(?:主要)?(?:来源|成因|原因)|(?:导致|造成).{1,20}(?:误差|失败)|'
                              r'(?:误差|失败).{0,8}(?:源于|来自|是因为|由)|\b(?:failure cases?|causes? of (?:failure|error)|error sources?)\b)', re.I)
_GAP_APPROACH = re.compile(r'(?:现有|已有|传统|以往|过去|先前|主流|常用|旧版|当前).{0,44}(?:方法|做法|方案|应用|技术|模型|流程|系统|工具|设备|策略|框架)|'
                           r'(?:使用|沿用|采用|基于).{3,46}(?:方法|技术|模型|策略|框架)|'
                           r'\b(?:existing|prior|current|conventional|legacy)\b.{0,45}\b(?:tools?|methods?|models?|systems?|workflows?|approach(?:es)?)\b', re.I)
_GAP_CONDITION = re.compile(r'(?:对于.{3,48}(?:来说|而言)|(?:算力|资源|带宽|存储|内存|数据量|样本|标注).{0,12}(?:有限|不足|受限|稀缺|很少|过高|过低)|'
                            r'(?:受到|受)[^，,。；;]{0,10}(?:缺失|不足|缺乏|有限|过高|过低)[^，,。；;]{2,55}(?:限制|制约)|'
                            r'计算密集|(?:由于|受限于|受制于).{3,72}(?:导致|致使|使得|阻碍|难以|无法)|'
                            r'\b(?:limited|scarce|insufficient|restricted|under)\b.{0,45}\b(?:resources?|storage|memory|bandwidth|compute|hardware|data|labels?|samples?)\b)', re.I)
_GAP_OPERATION = re.compile(r'运行|部署|微调|装载|加载|检索|识别|分割|测量|测试|区分|对比|比较|使用|改良|预测|获取|处理|记录|适配|'
                            r'\b(?:train|deploy|tune|run|store|distinguish|measure|process|predict|record|compare|load)\w*\b', re.I)
_GAP_EFFECT = re.compile(r'(?:难以|无法|不能|难于).{3,54}|(?:很|非常|十分|较为|相当)困难|受到.{0,8}阻碍|'
                         r'(?:严重|过度|高度)依赖.{3,38}|(?:存在|引发|导致|造成|带来|增加).{0,23}(?:过载|误差|延迟|偏差|瓶颈|冗余|虚警|漏检|失败|丢失|开销|成本)|'
                         r'(?:耗费|消耗|占用|花费)(?:了|着)?(?:大量|较多|过多|高额)[^。；;]{0,20}(?:人力|时间|材料|财力|资金|资源|算力|存储|内存|带宽|能耗)|'
                         r'\b(?:cannot|can not|fails? to|struggles? to)\b.{7,68}|\b(?:prohibitively expensive|too costly)\b', re.I)
_GAP_DIRECT_LIMIT = re.compile(r'(?:阶段|环节|任务|流程|操作|过程|系统|模型|设备|方法|策略)[^，,。；;]{0,8}?(?:受限于|受制于)'
                               r'[^，,。；;]{0,20}(?:带宽|吞吐量|时延|算力|内存|容量|能耗|成本|样本量|数据量)', re.I)
_GAP_UNVERIFIED = re.compile(r'没有证据.{0,18}(?:表明|说明)|尚(?:不能|未能|无法|未).{0,12}(?:判断|确认|证实)|'
                             r'(?:不能|无法|未能)(?:判断|确认|证实).{0,20}(?:是否|有无)|'
                             r'(?:是否|会不会)\s*(?:受限于|受制于)|'
                             r'(?:没有|不会|无需|并不|无须)(?:耗费|消耗|占用|花费)|(?:不受|未受到)[^，,。；;]{1,48}(?:限制|制约)|'
                             r'(?:未发现|没有发现|不存在).{0,15}(?:局限|不足|瓶颈|问题)|'
                             r'\b(?:no evidence|not established|unclear whether)\b', re.I)
_GAP_NEXT = re.compile(r'^\s*(?:本(?:章|文|研究)(?:提出|采用|实现|构建|设计|开发|将)|后续将|未来将|'
                       r'we (?:propose|present|plan)|our (?:method|system)|future work)', re.I)
_GAP_LINK = re.compile(r'^\s*(?:但|然而|因此|于是|从而|因而|这|该|它|进而|相应地|as a result\b|however\b|therefore\b|consequently\b|this\b|these\b)', re.I)
_GAP_WORDS = re.compile(r'[\u3400-\u9fff]{3,}|[a-z][a-z0-9-]{3,}', re.I)
_GAP_COMMON = {'研究', '方法', '写法', '问题', '不足', '为什么', '怎样写', '如何写', '研究问题', '研究背景', '研究缺口', '研究的', '的方法', '不足的',
               'existing', 'method', 'methods', 'example'}


def _damaged_text(text):
    return bool(_PDF_GLYPH.search(text)) or any(category(char) in ('Co', 'Cs', 'Cc') for char in text if char not in '\n\r\t')


def prose_ranges(text):
    """Contiguous PDF index ranges; never join across layout material."""
    start = offset = 0
    for line in text.splitlines(keepends=True):
        if _CAPTION.match(line) or _PAGE_FOOTER.fullmatch(line) or _damaged_text(line):
            if offset > start:
                yield start, offset
            start = offset + len(line)
        offset += len(line)
    if offset > start:
        yield start, offset


def is_prose_window(quote):
    if _damaged_text(quote):
        return False
    lines = quote.splitlines()
    return not any(_CAPTION.match(line) for line in lines) and sum(bool(_TABLE_ROW.match(line)) for line in lines) < 2


def _term_matches(text, term):
    if term.isascii():
        return re.finditer(r'(?<!\w)' + re.escape(term) + r'(?!\w)', text, re.I | re.ASCII)
    return re.finditer(re.escape(term), text)


def _has_term(text, term):
    return next(_term_matches(text, term), None) is not None


def text_has_any_term(text, terms):
    return any(_has_term(text, term) for term in terms)


def requested_metric_terms(subject):
    return tuple(alias for names in _METRIC_NAMES if text_has_any_term(subject, names) for alias in names)


def _closest_metric_is_requested(text, requested):
    # In a sentence mentioning multiple metrics, don't lend one metric's equation to another.
    mentions = [(hit.end(), len(hit.group()), name) for group in _METRIC_NAMES for name in group for hit in _term_matches(text, name)]
    return not requested or max(mentions, default=(0, 0, ''))[2] in requested


def metric_calculation_requested(subject):
    return bool(_CALCULATION_REQUEST.search(subject) and not _NO_CALCULATION_REQUEST.search(subject))


def metric_evidence_requested(subject):
    return any(_has_term(subject, name) for name in METRIC_CUES) or bool(re.search(r'度量|度量值|评价标准', subject))


def metric_evidence_strength(subject, quote, *, require_calculation=None):
    text = re.sub(r'(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])', '', ' '.join(quote.split()))
    aliases = requested_metric_terms(subject)
    terms = aliases or METRIC_CUES
    calculation_required = metric_calculation_requested(subject) if require_calculation is None else require_calculation
    best = 0
    previous = ''
    for sentence in _METRIC_SENTENCE.finditer(text):
        current = sentence.group()
        named = any(_has_term(current, term) for term in terms)
        linked = previous and re.match(r'^\s*(?:其中|该指标|其计算|具体计算|it\b|this metric\b)', current, re.I)
        if _METRIC_NEGATED.search(current) or not (named or linked and any(_has_term(previous, term) for term in terms)):
            previous = current
            continue
        context = previous if linked else ''
        for math in _METRIC_MATH.finditer(current):
            lhs = re.split('[=＝]', math.group(), maxsplit=1)
            prefix = context + current[:math.start()] + (lhs[0] if len(lhs) > 1 else '')
            if _closest_metric_is_requested(prefix, terms if aliases else ()):
                return 2
        if not calculation_required:
            for meaning in _METRIC_MEANING.finditer(current):
                if _closest_metric_is_requested(context + current[:meaning.start()], terms if aliases else ()):
                    best = 1
        previous = current
    return best


def _topic_terms(text):
    terms = set()
    for fragment in _GAP_WORDS.findall(text.casefold()):
        if fragment.isascii():
            terms.add(fragment)
        else:
            terms.update(fragment[pos:pos + width] for width in (2, 3, 4) for pos in range(len(fragment) - width + 1))
    return terms - _GAP_COMMON


def research_gap_strength(subject, quote):
    text = re.sub(r'(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])', '', ' '.join(quote.split()))
    sentences = [m.group().strip() for m in re.finditer(r'\S.*?(?:[。！？；;!?]|\.(?=\s|$)|\Z)', text)]
    topic = _topic_terms(subject)
    best = 0
    previous = ''
    for current in sentences:
        if _GAP_UNVERIFIED.search(current) or _GAP_NEXT.match(current):
            previous = ''
            continue
        direct_limits = len(_GAP_DIRECT_LIMIT.findall(current))
        if direct_limits:
            overlap = topic & _topic_terms(current)
            best = max(best, 1 + min(18, sum(1 if len(term) == 2 else 2 for term in overlap)) + min(2, direct_limits))
        if _GAP_EFFECT.search(current):
            previous_link = previous + ' ' + current if previous and _GAP_LINK.match(current) else ''
            for context in (current, previous_link):
                if (_GAP_APPROACH.search(context) or (_GAP_CONDITION.search(context) and _GAP_OPERATION.search(context))):
                    overlap = topic & _topic_terms(context)
                    best = max(best, 1 + min(18, sum(1 if len(term) == 2 else 2 for term in overlap)))
        previous = current
    return best


def matches_writing_action(action, quote):
    # Matching a term is not enough for actions whose advice implies an actual procedure.
    text = ' '.join(quote.split())
    if action == 'compare_baselines':
        return bool(_COMPARATOR.search(text))
    if action == 'follow_workflow':
        phases = sum(bool(pattern.search(text)) for pattern in (_INPUT, _PROCESS, _OUTPUT))
        return phases >= 2 and not _WORKFLOW_NEGATED.search(text) and (bool(_WORKFLOW_ORDER.search(text)) or len(_STEP_MARKER.findall(quote)) >= 2
                                or bool(_HANDOFF.search(text) and _PROCESS.search(text)))
    if action == 'trace_inputs':
        return bool(_INPUT.search(text) and _OUTPUT.search(text))
    if action == 'explain_failures':
        return bool(_FAILURE_CONTEXT.search(text))
    return True


def mismatched_validation_scope(subject, outcome, body, quote):
    """Abstain only for an explicit physical-validation request and a different test setting."""
    return bool(outcome == 'application' and _PHYSICAL_VALIDATION.search(subject)
                and not _ALGORITHM_VALIDATION_REQUEST.search(subject) and _FORMAL_BENCHMARK.search(body)
                and not _PHYSICAL_VALIDATION.search(quote))

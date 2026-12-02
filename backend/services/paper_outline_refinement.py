"""Preview and refine a rule outline using only verified, selected local excerpts."""

from hashlib import sha256
import json
import re
from uuid import uuid4

from flask import current_app
from itsdangerous import BadData, URLSafeTimedSerializer

from services.local_outline_model import call_local_outline_model, outline_model_destination
from services.outline_candidate_review import REVIEW_GOALS, review_anchors_match, review_fit, review_supports_action
from services.outline_evidence_rules import (
    METRIC_CUES, matches_writing_action, metric_calculation_requested, metric_evidence_requested, metric_evidence_strength,
    mismatched_validation_scope, prose_ranges, research_gap_strength,
)
from services.outline_evidence_windows import EVIDENCE_LIMIT, EXCERPT_LIMIT, WORKFLOW_EVIDENCE_LIMIT, prose_windows
from services.paper_reference_index import PaperReferenceIndex
from services.paper_writing_outline import writing_outline
from services.writing_advice import AdviceProblem, AdviceRuns


EVIDENCE_PER_ACTION = 3
EVIDENCE_CHAR_BUDGET = 1700
REVIEW_PER_ACTION = 3
PREVIEW_SECONDS = 600
ACTIONS = {
    'background': {
        'define_scope': ('先界定研究对象和适用场景，再说明要解决的问题。', ('对象', '场景', '问题', 'scope', 'problem')),
        'identify_gap': ('按主题归纳已有研究，再明确本课题要补的不足。', ('不足', '局限', '难以', 'limitation', 'gap')),
    },
    'method': {
        'trace_inputs': ('按输入、关键处理、输出的顺序交代自己的方法。', ('输入', '输出', '预处理', 'input', 'output', 'preprocess')),
        'separate_components': ('把方法拆成可解释的组成部分，逐一说明各部分解决什么问题。', ('模块', '组件', '阶段', 'component', 'module', 'stage')),
    },
    'implementation': {
        'connect_modules': ('先给出模块划分和接口，再沿数据流说明各模块如何协同。', ('模块', '接口', '数据流', 'module', 'interface', 'data flow')),
        'follow_workflow': ('用一条代表性使用流程贯穿输入、系统处理和结果展示。',
                            ('流程', '步骤', '提交', '传输', '返回', '发送', '传送', '转发', '输出', 'workflow', 'steps', 'returns', 'sends')),
    },
    'evaluation': {
        'compare_baselines': ('先说明对照方法与共同验证条件，再比较自己的结果。', ('对照', '基线', '对比', 'baseline', 'comparison')),
        'define_metrics': ('在报告结果前定义评价指标，并说明如何计算和解读。', METRIC_CUES),
        'explain_failures': ('单独呈现失败案例或误差来源，并讨论适用边界。', ('误差', '失败', '局限', 'error', 'failure', 'limitation')),
    },
}
CLAUSES = re.compile(r'[^。！？；.!?;,，]+')
NEGATED_PREFIX = re.compile(
    r'(?:没有|并未|尚未|从未|未曾|未能|不能|不曾|不会|未|无|\b(?:no|not|never)\b)'
    r'(?:[^。;]{0,16}(?:设置|设立|给出|提供|定义|设计|采用|开展|视为|使用|报告|记录|交代|比较|讨论|include|define|use|report|compare|provide)'
    r'(?:(?!但是|不过|然而|而是|本文|本研究|\bbut\b|\bhowever\b|\binstead\b)[^。;]){0,22})?'
    r'(?:\s|任何|实际|正式|有关的|the|any|an){0,8}$', re.I)
NEGATED_SUFFIX = re.compile(r'^\s*(?:尚未|并未|没有|未曾|未被|未设置|未定义|未提供|未给出|(?:was|were|is|are)\s+not\b)', re.I)
FUTURE_PREFIX = re.compile(r'(?:后续才会|后续将|计划(?:在|于|要|采用|给出|定义|开展|比较|设置)|拟(?:在|用|采用|定义|比较|给出|引入|设计)|未来将|future work|plan(?:s|ned)? to|will define|will compare)[^，。]{0,24}$', re.I)
OTHER_WORK = re.compile(r'^\s*(?:前人(?:的|们的)?|已有(?:研究|文献|工作|做法)|其他(?:论文|研究|文献)|参考资料(?:的)?|相关文献|prior work|related work|previous (?:work|studies)|other studies)', re.I)


def _signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt='paper-outline-refinement-v1')


def _supported_cue(excerpt, kind, cues, start, end):
    for clause in CLAUSES.finditer(excerpt):
        text = clause.group()
        if kind != 'background' and OTHER_WORK.match(text):
            continue
        for cue in cues:
            for hit in re.finditer(re.escape(cue), text, re.I):
                left, right = clause.start() + hit.start(), clause.start() + hit.end()
                # Inspect the original surrounding clause even when the model quotes only part of it.
                if not start <= left < right <= end:
                    continue
                prefix, suffix = text[:hit.start()], text[hit.end():]
                if not (NEGATED_PREFIX.search(prefix) or NEGATED_SUFFIX.match(suffix) or FUTURE_PREFIX.search(prefix)):
                    return True
    return False


def metric_evidence_summary(subject, outcome, rows):
    sources = {}
    for row in rows:
        if row['kind'] != 'evaluation' or row['state'] != 'usable':
            continue
        excerpt = row['excerpt']
        windows = prose_windows(excerpt, list(prose_ranges(excerpt)), EVIDENCE_LIMIT)
        sources[row['citation_id']] = max((metric_evidence_strength(subject, quote, require_calculation=False)
                                          for _, _, quote in windows if not mismatched_validation_scope(subject, outcome, excerpt, quote)), default=0)
    strongest = max(sources.values(), default=0)
    if not strongest and not metric_evidence_requested(subject):
        return None
    return {'status': ('not_found', 'definition_only', 'calculation')[strongest],
            'calculation_requested': metric_calculation_requested(subject),
            'citation_ids': [key for key, strength in sources.items() if strength and strength == strongest]}


def outline_model_payload(subject, outcome, sources):
    allowed, evidence, ranked, review = {}, {}, {}, {}
    windows, focused = {}, {}
    for row in sources:
        identifier, kind, excerpt = row['citation_id'], row['kind'], row['excerpt']
        windows[identifier] = prose_windows(excerpt, [(0, len(excerpt))], EVIDENCE_LIMIT)
        if kind in ('implementation', 'evaluation'):
            action = 'follow_workflow' if kind == 'implementation' else 'define_metrics'
            limit = WORKFLOW_EVIDENCE_LIMIT if kind == 'implementation' else EVIDENCE_LIMIT
            focused[identifier, action] = prose_windows(excerpt, list(prose_ranges(excerpt)), limit)
    for kind, actions in ACTIONS.items():
        for action, (text, cues) in actions.items():
            choices = []
            for row in sources:
                if row['kind'] != kind:
                    continue
                identifier, excerpt = row['citation_id'], row['excerpt']
                for start, end, quote in focused.get((identifier, action), windows[identifier]):
                    if not matches_writing_action(action, quote) or (kind == 'evaluation' and mismatched_validation_scope(subject, outcome, excerpt, quote)):
                        continue
                    if action == 'define_metrics':
                        matches = metric_evidence_strength(subject, quote)
                    elif action == 'identify_gap':
                        matches = research_gap_strength(subject, quote)
                    else:
                        matches = sum(_supported_cue(excerpt, kind, (cue,), start, end) for cue in cues if cue.casefold() in quote.casefold())
                    if matches:
                        choices.append((matches, identifier, start, end, quote))
            if action == 'identify_gap':
                # Prefer the complete argument to its shorter, semicolon-ended prefix.
                longest = {}
                for _, identifier, start, end, _ in choices:
                    key = (identifier, start)
                    longest[key] = max(longest.get(key, 0), end)
                choices = [row for row in choices if not row[4].endswith(('；', ';'))
                           or row[3] == longest[row[1], row[2]]]
            if choices:
                ranked[kind, action] = (text, sorted(choices, key=lambda row: (-row[0], -len(row[4]), row[2]))[:EVIDENCE_PER_ACTION])
    chars = 0

    def offer(target, kind, action, goal, option):
        nonlocal chars
        _, citation, start, end, quote = option
        key = (citation, start, end)
        if key not in evidence:
            if chars + len(quote) > EVIDENCE_CHAR_BUDGET:
                return False
            evidence[key] = {'evidence_id': f'S{len(evidence) + 1:02}', 'citation_id': citation,
                             'kind': kind, 'excerpt': quote}
            chars += len(quote)
        rule = target.setdefault(kind, {}).setdefault(action, {'goal': goal, 'evidence_ids': [], 'source_ids': []})
        rule['evidence_ids'].append(evidence[key]['evidence_id'])
        if citation not in rule['source_ids']:
            rule['source_ids'].append(citation)
        return True

    # Give each possible action one candidate before adding alternatives.
    for i in range(EVIDENCE_PER_ACTION):
        for (kind, action), (text, choices) in ranked.items():
            if len(choices) > i:
                offer(allowed, kind, action, text, choices[i])

    # Candidates for semantic review are not eligible for the rule-backed path or draft saving.
    for kind, action in (('background', 'identify_gap'), ('evaluation', 'define_metrics')):
        if (kind, action) in ranked:
            continue
        _, goal = REVIEW_GOALS[action]
        candidates = []
        for row in sources:
            if row['kind'] != kind:
                continue
            excerpt = row['excerpt']
            for start, end, quote in prose_windows(excerpt, list(prose_ranges(excerpt)), EVIDENCE_LIMIT):
                if kind == 'evaluation' and mismatched_validation_scope(subject, outcome, excerpt, quote):
                    continue
                if score := review_fit(subject, action, quote):
                    candidates.append((score, row['citation_id'], start, end, quote))
        chosen = []
        for option in sorted(candidates, key=lambda row: (-row[0], -len(row[4]), row[2])):
            _, citation, start, end, _ = option
            if any(old_citation == citation and min(end, old_end) - max(start, old_start) >= .75 * min(end - start, old_end - old_start)
                   for old_citation, old_start, old_end in chosen):
                continue
            if offer(review, kind, action, goal, option):
                chosen.append((citation, start, end))
            if len(chosen) >= REVIEW_PER_ACTION:
                break
    payload = {'subject': subject, 'outcome_type': outcome, 'sources': list(evidence.values()), 'actions': allowed}
    if review:
        payload['review'] = review
    return payload


def prepare_outline_refinement(owner, resource_id, selection):
    outline = writing_outline(owner, resource_id, selection)
    paper = outline['paper']
    detail = PaperReferenceIndex().get(owner, resource_id, expected=paper['sha256'])
    chunks = {row['citation_id']: row['text'] for row in detail['chunks']}
    rows = []
    for source in outline['sources']:
        identifier = source['citation_id']
        heading, _, body = chunks.get(identifier, '').partition('\n')
        body = body.strip()
        if identifier in outline['unassigned_ids']:
            state = 'structure_only'
        elif heading != source['title'] or sum(char.isalnum() for char in body[:EXCERPT_LIMIT]) < 24:
            state = 'heading_only'
        else:
            state = 'usable'
        rows.append({**source, 'state': state, 'excerpt': body[:EXCERPT_LIMIT] if state == 'usable' else '',
                     'excerpt_truncated': state == 'usable' and len(body) > EXCERPT_LIMIT})
    sources = [{key: row[key] for key in ('citation_id', 'kind', 'excerpt')} for row in rows if row['state'] == 'usable']
    return outline, rows, outline_model_payload(outline['subject'], outline['outcome_type'], sources)


def _fingerprint(outline, payload, destination):
    return sha256(json.dumps([outline, payload, destination], ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()


def preview_outline_refinement(owner, scope, resource_id, selection):
    outline, rows, payload = prepare_outline_refinement(owner, resource_id, selection)
    destination = outline_model_destination()
    status = ('no_body' if not any(row['state'] == 'usable' for row in rows) else
              'no_evidence' if not payload['sources'] else 'unconfigured' if destination is None else 'ready')
    result = {key: outline[key] for key in ('paper', 'subject', 'outcome_type')}
    result.update(status=status, sources=rows)
    metric_evidence = metric_evidence_summary(outline['subject'], outline['outcome_type'], rows)
    pending = payload.get('review', {}).get('evaluation', {}).get('define_metrics')
    if destination and pending and metric_evidence and metric_evidence['status'] == 'not_found':
        metric_evidence = {'status': 'review_pending', 'calculation_requested': False, 'citation_ids': pending['source_ids']}
    if metric_evidence is not None:
        result['metric_evidence'] = metric_evidence
    if status == 'ready':
        result.update(expires_in=PREVIEW_SECONDS, preview_token=_signer().dumps({'owner': str(scope), 'nonce': uuid4().hex,
                      'fingerprint': _fingerprint(outline, payload, destination)}))
    return result


def validate_refinements(value, payload):
    if not isinstance(value, dict) or set(value) != {'refinements'}:
        raise ValueError('Invalid outline refinement schema.')
    rows = value['refinements']
    if not isinstance(rows, list) or len(rows) > 6:
        raise ValueError('Invalid refinement count.')
    sources = {row['evidence_id']: row for row in payload['sources']}
    seen, counts, result = set(), {}, []
    for row in rows:
        keys = ('chapter', 'action', 'evidence_id')
        if (not isinstance(row, dict) or set(row) not in (set(keys), set(keys) | {'anchors'})
                or any(not isinstance(row[key], str) for key in keys)):
            raise ValueError('Invalid refinement item.')
        kind, action, identifier = (row[key] for key in keys)
        source = sources.get(identifier)
        rule = payload['actions'].get(kind, {}).get(action)
        review_kind = None
        if 'anchors' in row:
            rule = payload.get('review', {}).get(kind, {}).get(action)
            if (not source or not rule or identifier not in rule['evidence_ids'] or source['kind'] != kind
                    or not review_anchors_match(payload['subject'], action, source['excerpt'], row['anchors'])):
                raise ValueError('Unverified semantic review anchors.')
            if not review_supports_action(action, row['anchors'][1]):
                continue
            review_kind = REVIEW_GOALS[action][0]
        if (not source or source['kind'] != kind or not rule or identifier not in rule['evidence_ids']
                or (kind, action) in seen or counts.get(kind, 0) >= 2):
            raise ValueError('Unverified or unsupported refinement citation.')
        seen.add((kind, action))
        counts[kind] = counts.get(kind, 0) + 1
        item = {'chapter': kind, 'text': rule['goal'], 'citation_id': source['citation_id'], 'quote': source['excerpt']}
        if review_kind:
            item['review_kind'] = review_kind
        result.append(item)
    return result


def refine_outline(owner, scope, resource_id, body):
    if not isinstance(body, dict) or set(body) != {'selection', 'preview_token', 'confirmed'} or body['confirmed'] is not True:
        raise AdviceProblem(400, 'outline_confirmation_required', '请先确认本次细化将使用的主题和原文片段。')
    token = body['preview_token']
    if not isinstance(token, str) or not 1 <= len(token) <= 2048:
        raise AdviceProblem(400, 'outline_preview_required', '请重新打开证据预览。')
    try:
        proof = _signer().loads(token, max_age=PREVIEW_SECONDS)
        if proof['owner'] != str(scope) or not isinstance(proof['nonce'], str):
            raise ValueError('Wrong preview owner.')
    except (BadData, KeyError, TypeError, ValueError):
        raise AdviceProblem(409, 'outline_preview_changed', '预览无效或已过期，请重新确认。') from None

    outline, _, payload = prepare_outline_refinement(owner, resource_id, body['selection'])
    paper = outline['paper']
    destination = outline_model_destination()
    if destination is None:
        raise AdviceProblem(503, 'local_outline_unavailable', '未配置本地生成服务；原提纲仍保留。')
    if not payload['sources'] or proof.get('fingerprint') != _fingerprint(outline, payload, destination):
        raise AdviceProblem(409, 'outline_preview_changed', '主题、所选证据或模型配置有变化，请重新确认。')

    nonce = proof['nonce']
    runs = current_app.extensions.setdefault('writing_outline_runs', AdviceRuns())
    existing = runs.begin(nonce, str(scope))
    if existing is not None:
        return existing
    try:
        raw = call_local_outline_model(destination, payload)
        try:
            rows = validate_refinements(raw, payload)
        except ValueError as exc:
            raise AdviceProblem(502, 'local_outline_invalid', '细化结果未通过出处或摘录校验；原提纲仍保留。') from exc
        PaperReferenceIndex().source(owner, resource_id, paper['sha256'])
        covered = {row['chapter'] for row in rows}
        result = {key: outline[key] for key in ('paper', 'subject', 'outcome_type')}
        result.update(method='local_model_refinement', refinements=rows,
                      unresolved_chapters=[row['kind'] for row in outline['chapters'] if row['kind'] not in covered])
        runs.finish(nonce, result)
        return result
    except Exception:
        runs.finish(nonce)
        raise

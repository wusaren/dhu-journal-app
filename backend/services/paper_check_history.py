"""Owner-scoped business history over the existing request/tool journal."""

from copy import deepcopy
from datetime import date, datetime, time as day_time, timedelta, timezone
import hashlib
import json
import math
import re

from agent.task_store import AgentTaskStore


KINDS = {'format': 'format_check', 'terms': 'term_check', 'numeric': 'numeric_check', 'structure': 'structure_check'}
SUBMISSION_CHECKS = {**{kind: (action,) for kind, action in KINDS.items()},
                     'combined': ('format_check', 'term_check')}
REQUEST_ID = re.compile(r'[A-Za-z0-9_-]{8,64}')
REFERENCE = re.compile(r'([a-f0-9]{32})-([1-9][0-9]*)-(format|terms|numeric|structure)')
ADVICE_ID = re.compile(r'[a-f0-9]{32}')
MASTER_MODULES = ('Title', 'Abstract', 'English_Abstract', 'Keywords', 'Content', 'TOC',
                  'Formula', 'Figure', 'Table', 'References')
_PROFILE = "coalesce(json_extract(t.result_json,'$.data.format_profile'),json_extract(p.plan_json,'$.format_profile'),json_extract(r.file_json,'$.format_profile'),'master_thesis')"
_SOURCE = "CASE WHEN json_extract(r.file_json,'$.history_source')='workspace' THEN 'workspace' ELSE 'agent' END"
_JOINS = """FROM agent_tool_runs t JOIN agent_requests r ON r.task_id=t.task_id
    LEFT JOIN agent_check_plans p ON p.task_id=r.task_id """
_HISTORY_ACTIONS = '(' + ','.join(repr(action) for action in KINDS.values()) + ')'
_SHARED_ACTIONS = "('format_check','term_check')"
_ROWS = _JOINS + f"WHERE r.owner_id=? AND t.action IN {_HISTORY_ACTIONS}"
_SELECT = """SELECT r.task_id,r.request_id,r.file_json,r.created_at,r.status AS request_status,
    t.action,t.file_id,t.status AS tool_status,t.result_json,t.updated_at,p.plan_json """


def _load(value):
    return json.loads(value) if value else {}


def _count(value):
    return int(value) if type(value) in (int, float) and math.isfinite(value) and value >= 0 and value == int(value) else None


def _iso(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat().replace('+00:00', 'Z')


def _filename(value, suffix):
    return isinstance(value, str) and value not in ('', '.', '..') and '/' not in value and '\\' not in value and value.lower().endswith(suffix)


def structure_requires_review(data):
    semantic = data.get('semantic_review') or {}
    if semantic and (semantic.get('state') != 'reviewed' or any(
            row['status'] != 'supported' for row in semantic.get('findings', []))):
        return True
    if (data.get('knowledge_structure') or {}).get('state') == 'review':
        return True
    if isinstance(data.get('content_alignment'), dict) and data['content_alignment'].get('state') == 'review':
        return True
    if isinstance(data.get('reasonableness'), dict):
        return data['reasonableness'].get('state') in ('review', 'unreadable')
    return data.get('state') == 'needs_review' or bool(data.get('warnings'))


def numeric_requires_review(data):
    tables = data.get('table_comparison') or {}
    paired = (data.get('comparison', {}).get('summary', {}).get('matched') or 0)
    return bool(data.get('sections', {}).get('omitted_count') or tables.get('notices')
                or not (paired or tables.get('summary', {}).get('matched')))


def _incomplete(result, kind, modules):
    data = result.get('data') or {}
    if not isinstance(data, dict) or data.get('incomplete') is True:
        return True
    if kind == 'terms':
        return _count(data.get('total_terms')) is None
    if kind == 'numeric':
        return numeric_requires_review(data)
    if kind == 'structure':
        return structure_requires_review(data)
    summary, results = data.get('summary') or {}, data.get('results')
    if not isinstance(summary, dict) or any(_count(summary.get(key)) is None for key in ('total_checks', 'passed_checks', 'failed_checks')):
        return True
    if not isinstance(results, dict) or not results or any(name not in results for name in modules or []):
        return True
    for module in results.values():
        if not isinstance(module, dict) or module.get('error'):
            return True
        checks = module.get('checks')
        if not isinstance(checks, dict) or not checks:
            return True
        if any(not isinstance(check, dict) or check.get('error') or
               (check.get('skipped') is not True and type(check.get('ok')) is not bool) for check in checks.values()):
            return True
    return False


def validate_submission(payload):
    from agent.format_profiles import DEFAULT_PROFILE, ENGLISH_MODULES, ENGLISH_PROFILE, validate_profile

    if not isinstance(payload, dict) or set(payload) - {'request_id', 'file_id', 'kind', 'format_profile', 'modules', 'writing_advice_id', 'checks', 'numeric_language', 'semantic_review'}:
        raise ValueError('检测请求字段不正确。')
    request_id, file_id, kind = payload.get('request_id'), payload.get('file_id'), payload.get('kind')
    if not isinstance(request_id, str) or not REQUEST_ID.fullmatch(request_id):
        raise ValueError('请提供有效且独立的检测请求编号。')
    if type(file_id) is not int or not 1 <= file_id <= 2147483647 or not isinstance(kind, str) or kind not in (*SUBMISSION_CHECKS, 'selection'):
        raise ValueError('论文编号或检测类型不正确。')
    chosen = payload.get('checks')
    if kind == 'selection':
        if (not isinstance(chosen, list) or not 2 <= len(chosen) <= len(KINDS)
                or any(not isinstance(item, str) or item not in KINDS for item in chosen) or len(set(chosen)) != len(chosen)):
            raise ValueError('请选择至少两种不同的检测。')
        chosen = [item for item in KINDS if item in chosen]
    elif 'checks' in payload:
        raise ValueError('单项检测不应附带其他检测类型。')
    else:
        chosen = ['format', 'terms'] if kind == 'combined' else [kind]
    profile = validate_profile(payload.get('format_profile', DEFAULT_PROFILE))
    modules = payload.get('modules', [])
    allowed = ENGLISH_MODULES if profile == ENGLISH_PROFILE else MASTER_MODULES
    if (not isinstance(modules, list) or any(not isinstance(item, str) or item not in allowed for item in modules)
            or len(set(modules)) != len(modules) or bool(modules) != ('format' in chosen)
            or (kind != 'format' and profile == ENGLISH_PROFILE)):
        raise ValueError('请选择有效的检测模块；此选项组合仅适用于学位论文。')
    data = {'request_id': request_id, 'file_id': file_id, 'kind': kind, 'format_profile': profile, 'modules': modules}
    if 'semantic_review' in payload:
        if 'structure' not in chosen or type(payload['semantic_review']) is not bool:
            raise ValueError('模型结构评审仅适用于本轮结构检测。')
        if payload['semantic_review']:
            data['semantic_review'] = True
    if kind == 'selection':
        data['checks'] = chosen
    if 'numeric' in chosen:
        language = payload.get('numeric_language', 'zh')
        if language not in ('zh', 'en'):
            raise ValueError('请选择数值检测语言。')
        data['numeric_language'] = language
    elif 'numeric_language' in payload:
        raise ValueError('未选择数值一致性检测。')
    if 'writing_advice_id' in payload:
        identifier = payload['writing_advice_id']
        if profile != DEFAULT_PROFILE or not isinstance(identifier, str) or not ADVICE_ID.fullmatch(identifier):
            raise ValueError('请选择有效的已保存写作建议；当前仅学位论文支持写作来源关联。')
        data['writing_advice_id'] = identifier
    return data


def submission_kinds(data):
    return data['checks'] if data['kind'] == 'selection' else (
        ['format', 'terms'] if data['kind'] == 'combined' else [data['kind']])


def submission_fingerprint(data):
    return hashlib.sha256(json.dumps({**data, 'modules': sorted(data['modules']), 'source': 'workspace'},
                                    sort_keys=True).encode()).hexdigest()


class PaperCheckHistory:
    """Does not alter MySQL, create new tables, or assign legacy paper ownership."""

    def __init__(self, store=None):
        self.store = store or AgentTaskStore()

    def overview(self, owners):
        """Summarize one authorized page; deserialize at most two original rounds per owner."""
        if (len(owners) > 100 or any(type(owner) is not int or not 1 <= owner <= 2147483647 for owner in owners)):
            raise ValueError('Invalid history overview scope')
        owners = list(dict.fromkeys(str(owner) for owner in owners))
        result = {owner: {'runCount': 0, 'formatRunCount': 0, 'termRunCount': 0,
                          'latestRun': None, 'latestFormatRun': None} for owner in owners}
        if not owners:
            return result
        placeholders = ','.join('?' for _ in owners)
        ordering = 'r.created_at DESC,r.rowid DESC,t.action,t.file_id'
        # Rank metadata first so large historical result JSON is not returned for every round.
        ranked = f"""WITH ranked AS (
            SELECT r.owner_id,t.rowid AS tool_rowid,
            count(*) OVER (PARTITION BY r.owner_id) AS run_count,
            sum(t.action='format_check') OVER (PARTITION BY r.owner_id) AS format_count,
            sum(t.action='term_check') OVER (PARTITION BY r.owner_id) AS term_count,
            row_number() OVER (PARTITION BY r.owner_id ORDER BY {ordering}) AS recent,
            row_number() OVER (PARTITION BY r.owner_id,t.action ORDER BY {ordering}) AS kind_recent
            {_JOINS} WHERE r.owner_id IN ({placeholders})
            AND t.action IN {_SHARED_ACTIONS} AND {_PROFILE}=?
        ) """
        query = ranked + _SELECT + ',x.owner_id,x.run_count,x.format_count,x.term_count,x.recent,x.kind_recent ' + _JOINS + """
            JOIN ranked x ON x.tool_rowid=t.rowid
            WHERE x.recent=1 OR (t.action='format_check' AND x.kind_recent=1)"""
        with self.store._connect() as db:
            rows = db.execute(query, (*owners, 'master_thesis')).fetchall()
        for row in rows:
            overview = result[row['owner_id']]
            overview.update(runCount=row['run_count'], formatRunCount=row['format_count'], termRunCount=row['term_count'])
            original = self._record(row)
            summary = {key: original[key] for key in ('id', 'title', 'kind', 'status', 'incomplete',
                                                       'createdAt', 'total', 'passed', 'failed')}
            if row['recent'] == 1:
                overview['latestRun'] = summary
            if row['action'] == 'format_check' and row['kind_recent'] == 1:
                overview['latestFormatRun'] = summary
        return result

    def _record(self, row):
        file, plan, result = _load(row['file_json']), _load(row['plan_json']), _load(row['result_json'])
        data = result.get('data') if isinstance(result.get('data'), dict) else {}
        kind = next(key for key, action in KINDS.items() if action == row['action'])
        modules = file.get('modules') if file.get('history_source') == 'workspace' else plan.get('modules')
        modules = modules if isinstance(modules, list) and all(isinstance(item, str) for item in modules) else None
        if kind != 'format' and file.get('history_source') == 'workspace':
            modules = []
        reference = f"{row['task_id']}-{row['file_id']}-{kind}"
        status = {'succeeded': 'completed', 'failed': 'failed', 'running': 'running', 'uncertain': 'uncertain'}.get(row['tool_status'], 'uncertain')
        incomplete = status == 'completed' and _incomplete(result, kind, modules)
        if status == 'completed' and result.get('success') is not True:
            status, incomplete = 'uncertain', True
        elif incomplete:
            status = 'partial'
        summary = data.get('summary') if isinstance(data.get('summary'), dict) else {}
        numbers = (data.get('comparison') or {}).get('summary') or {} if kind == 'numeric' else {}
        if kind == 'numeric' and (data.get('table_comparison') or {}).get('summary'):
            table_counts = data['table_comparison']['summary']
            numbers = {k: (numbers.get(k) or 0) + (table_counts.get(k) or 0)
                       for k in ('matched', 'exact_match', 'numeric_mismatch')}
            numeric_passed = numbers['exact_match'] + (table_counts.get('rounded_match') or 0)
        else:
            numeric_passed = numbers.get('exact_match')
        structure = data.get('reasonableness')
        alignment = data.get('content_alignment') or {}
        content_review = _count((alignment.get('summary') or {}).get('review')) or 0
        overall_review = len((data.get('knowledge_structure') or {}).get('findings') or [])
        structure_counts = ((summary.get('heading_count'), None, len(structure.get('findings') or []) + content_review + overall_review)
                            if isinstance(structure, dict) else (summary.get('matched_count'), None, summary.get('mismatch_count')))
        counts = {'format': (summary.get('total_checks'), summary.get('passed_checks'), summary.get('failed_checks')),
                  'terms': (data.get('total_terms'), None, None),
                  'numeric': (numbers.get('matched'), numeric_passed, numbers.get('numeric_mismatch')),
                  'structure': structure_counts}
        total, passed, failed = map(_count, counts[kind])
        artifact = f"/api/agent/tasks/{row['task_id']}/artifacts/{row['file_id']}"
        report_url = artifact + '/report' if kind == 'format' and _filename(data.get('report_filename'), '.txt') else None
        if (kind == 'structure' and status in ('completed', 'partial') and result.get('success') is True
                and isinstance(data.get('summary'), dict) and data.get('state') in ('consistent', 'mismatch', 'needs_review')):
            report_url = f'/api/paper-checks/runs/{reference}/report'
        writing_origin = deepcopy(file.get('writing_origin')) if file.get('history_source') == 'workspace' else None
        if isinstance(writing_origin, dict) and isinstance(writing_origin.get('fields'), dict):
            writing_origin['fields'].pop('stage', None)
        return {'id': reference, 'serverRunId': reference, 'fileId': row['file_id'],
                'title': file.get('title') or f"论文 #{row['file_id']}（原题目未记录）",
                'kind': kind, 'modules': modules, 'formatProfile': data.get('format_profile') or plan.get('format_profile') or file.get('format_profile') or 'master_thesis',
                'source': 'workspace' if file.get('history_source') == 'workspace' else 'agent',
                **({'numericLanguage': file.get('numeric_language', 'zh')} if kind == 'numeric' else {}),
                'writingOrigin': writing_origin,
                'status': status, 'incomplete': bool(incomplete), 'hasResult': bool(row['result_json']),
                'createdAt': _iso(row['created_at']), 'completedAt': _iso(row['updated_at']) if row['result_json'] else None,
                'total': total, 'passed': passed, 'failed': failed,
                'reportUrl': report_url,
                'annotatedUrl': artifact + '/annotation' if kind == 'format' and _filename(data.get('annotated_filename'), '.docx') else None}

    def catalog(self, owner, args, *, shared=False):
        from agent.format_profiles import validate_profile

        query = args.get('q', '').strip()
        kind, source = args.get('kind', ''), args.get('source', '')
        profile = validate_profile(args.get('format_profile', 'master_thesis'))
        page, size = int(args.get('page', 1)), int(args.get('page_size', 20))
        if len(query) > 200 or kind not in ('', *KINDS) or source not in ('', 'workspace', 'agent') or not 1 <= page <= 10000 or not 1 <= size <= 100:
            raise ValueError('历史筛选参数不正确。')
        where, params = _ROWS + f' AND {_PROFILE}=?', [str(owner), profile]
        if shared:
            where += f' AND t.action IN {_SHARED_ACTIONS}'
        if query:
            where += " AND instr(lower(coalesce(json_extract(r.file_json,'$.title'),'')),lower(?))>0"
            params.append(query)
        if kind:
            where += ' AND t.action=?'; params.append(KINDS[kind])
        if source:
            where += f' AND {_SOURCE}=?'; params.append(source)
        if 'writing_advice_id' in args:
            identifier = args['writing_advice_id']
            if not isinstance(identifier, str) or not ADVICE_ID.fullmatch(identifier):
                raise ValueError('写作建议编号不正确。')
            where += " AND json_extract(r.file_json,'$.writing_origin.adviceId')=? AND " + _SOURCE + "='workspace'"
            params.append(identifier)
        days = {}
        for key in ('from_date', 'to_date'):
            value = args.get(key)
            if not value:
                continue
            days[key] = date.fromisoformat(value)
            boundary = datetime.combine(days[key], day_time(), timezone(timedelta(hours=8)))
            if key == 'to_date':
                boundary += timedelta(days=1)
            where += ' AND r.created_at' + ('>=?' if key == 'from_date' else '<?')
            params.append(boundary.timestamp())
        if len(days) == 2 and days['from_date'] > days['to_date']:
            raise ValueError('开始日期不能晚于结束日期。')
        with self.store._connect() as db:
            total = db.execute('SELECT count(*) ' + where, params).fetchone()[0]
            rows = db.execute(_SELECT + where + ' ORDER BY r.created_at DESC,r.rowid DESC,t.action,t.file_id LIMIT ? OFFSET ?',
                              (*params, size, (page - 1) * size)).fetchall()
        return {'items': [self._record(row) for row in rows], 'total': total, 'page': page, 'pageSize': size}

    def result(self, owner, reference):
        match = REFERENCE.fullmatch(reference)
        if not match or int(match.group(2)) > 2147483647:
            return None
        task_id, file_id, kind = match.groups()
        with self.store._connect() as db:
            row = db.execute(_SELECT + _ROWS + ' AND t.task_id=? AND t.file_id=? AND t.action=?',
                             (str(owner), task_id, int(file_id), KINDS[kind])).fetchone()
        if not row:
            return None
        record, result = self._record(row), deepcopy(_load(row['result_json'])) or None
        if result and isinstance(result.get('data'), dict):
            data = result['data']
            for key in ('temp_file_path', 'term_result_path'):
                data.pop(key, None)
            data.pop('report_download_url', None); data.pop('annotated_download_url', None)
            if record['reportUrl']:
                data['report_download_url'] = record['reportUrl']
            if record['annotatedUrl']:
                data['annotated_download_url'] = record['annotatedUrl']
        return {'record': record, 'result': result}

    def request_result(self, owner, request_id):
        if not REQUEST_ID.fullmatch(request_id):
            return None
        snapshot = self.store.get_request('workspace-' + request_id, owner)
        if not snapshot:
            return None
        file = snapshot.get('file') or {}
        if file.get('workspace_check_kind') in ('combined', 'selection'):
            tools = {row['action']: row for row in snapshot['tools']}
            file_id = file['file_id']
            requested = file.get('requested_kinds', ['format', 'terms'])
            checks = [response for kind in requested if KINDS[kind] in tools
                      if (response := self.result(owner, f"{snapshot['task_id']}-{file_id}-{kind}")) is not None]
            first = checks[0] if checks else {'record': None, 'result': None}
            return {**first, 'checks': checks, 'checkKind': 'combined', 'requestId': request_id,
                    **({'requestedKinds': requested} if file['workspace_check_kind'] == 'selection' else {}),
                    'status': snapshot['status'], 'accepted': bool(checks) or snapshot['status'] == 'running',
                    'message': (snapshot['response'] or {}).get('answer', '')}
        tool = next((row for row in snapshot['tools'] if row['action'] in KINDS.values()), None)
        if not tool:
            return {'record': None, 'result': None, 'status': snapshot['status'],
                    'requestId': request_id, 'accepted': snapshot['status'] == 'running', 'message': (snapshot['response'] or {}).get('answer', '')}
        kind = next(key for key, action in KINDS.items() if action == tool['action'])
        response = self.result(owner, f"{snapshot['task_id']}-{tool['file_id']}-{kind}")
        return {**response, 'requestId': request_id, 'status': response['record']['status'], 'accepted': True}

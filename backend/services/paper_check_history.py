"""Owner-scoped business history over the existing request/tool journal."""

from copy import deepcopy
from datetime import date, datetime, time as day_time, timedelta, timezone
import hashlib
import json
import math
import re

from agent.task_store import AgentTaskStore


KINDS = {'format': 'format_check', 'terms': 'term_check'}
REQUEST_ID = re.compile(r'[A-Za-z0-9_-]{8,64}')
REFERENCE = re.compile(r'([a-f0-9]{32})-([1-9][0-9]*)-(format|terms)')
ADVICE_ID = re.compile(r'[a-f0-9]{32}')
MASTER_MODULES = ('Title', 'Abstract', 'English_Abstract', 'Keywords', 'Content', 'TOC',
                  'Formula', 'Figure', 'Table', 'References')
_PROFILE = "coalesce(json_extract(t.result_json,'$.data.format_profile'),json_extract(p.plan_json,'$.format_profile'),json_extract(r.file_json,'$.format_profile'),'master_thesis')"
_SOURCE = "CASE WHEN json_extract(r.file_json,'$.history_source')='workspace' THEN 'workspace' ELSE 'agent' END"
_ROWS = """FROM agent_tool_runs t JOIN agent_requests r ON r.task_id=t.task_id
    LEFT JOIN agent_check_plans p ON p.task_id=r.task_id
    WHERE r.owner_id=? AND t.action IN ('format_check','term_check')"""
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


def _incomplete(result, kind, modules):
    data = result.get('data') or {}
    if not isinstance(data, dict) or data.get('incomplete') is True:
        return True
    if kind == 'terms':
        return _count(data.get('total_terms')) is None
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

    if not isinstance(payload, dict) or set(payload) - {'request_id', 'file_id', 'kind', 'format_profile', 'modules', 'writing_advice_id'}:
        raise ValueError('检测请求字段不正确。')
    request_id, file_id, kind = payload.get('request_id'), payload.get('file_id'), payload.get('kind')
    if not isinstance(request_id, str) or not REQUEST_ID.fullmatch(request_id):
        raise ValueError('请提供有效且独立的检测请求编号。')
    if type(file_id) is not int or not 1 <= file_id <= 2147483647 or not isinstance(kind, str) or kind not in KINDS:
        raise ValueError('论文编号或检测类型不正确。')
    profile = validate_profile(payload.get('format_profile', DEFAULT_PROFILE))
    modules = payload.get('modules', [])
    allowed = ENGLISH_MODULES if profile == ENGLISH_PROFILE else MASTER_MODULES
    if (not isinstance(modules, list) or any(not isinstance(item, str) or item not in allowed for item in modules)
            or len(set(modules)) != len(modules) or (kind == 'format' and not modules)
            or (kind == 'terms' and (modules or profile == ENGLISH_PROFILE))):
        raise ValueError('请选择有效的检测模块；英文期刊当前不提供专用术语检查。')
    data = {'request_id': request_id, 'file_id': file_id, 'kind': kind, 'format_profile': profile, 'modules': modules}
    if 'writing_advice_id' in payload:
        identifier = payload['writing_advice_id']
        if profile != DEFAULT_PROFILE or not isinstance(identifier, str) or not ADVICE_ID.fullmatch(identifier):
            raise ValueError('请选择有效的已保存写作建议；当前仅学位论文支持写作来源关联。')
        data['writing_advice_id'] = identifier
    return data


def submission_fingerprint(data):
    return hashlib.sha256(json.dumps({**data, 'modules': sorted(data['modules']), 'source': 'workspace'},
                                    sort_keys=True).encode()).hexdigest()


class PaperCheckHistory:
    """Does not alter MySQL, create new tables, or assign legacy paper ownership."""

    def __init__(self, store=None):
        self.store = store or AgentTaskStore()

    def _record(self, row):
        file, plan, result = _load(row['file_json']), _load(row['plan_json']), _load(row['result_json'])
        data = result.get('data') if isinstance(result.get('data'), dict) else {}
        kind = next(key for key, action in KINDS.items() if action == row['action'])
        modules = file.get('modules') if file.get('history_source') == 'workspace' else plan.get('modules')
        modules = modules if isinstance(modules, list) and all(isinstance(item, str) for item in modules) else None
        reference = f"{row['task_id']}-{row['file_id']}-{kind}"
        status = {'succeeded': 'completed', 'failed': 'failed', 'running': 'running', 'uncertain': 'uncertain'}.get(row['tool_status'], 'uncertain')
        incomplete = status == 'completed' and _incomplete(result, kind, modules)
        if status == 'completed' and result.get('success') is not True:
            status, incomplete = 'uncertain', True
        elif incomplete:
            status = 'partial'
        summary = data.get('summary') if isinstance(data.get('summary'), dict) else {}
        artifact = f"/api/agent/tasks/{row['task_id']}/artifacts/{row['file_id']}"
        return {'id': reference, 'serverRunId': reference, 'fileId': row['file_id'],
                'title': file.get('title') or f"论文 #{row['file_id']}（原题目未记录）",
                'kind': kind, 'modules': modules, 'formatProfile': data.get('format_profile') or plan.get('format_profile') or file.get('format_profile') or 'master_thesis',
                'source': 'workspace' if file.get('history_source') == 'workspace' else 'agent',
                'writingOrigin': deepcopy(file.get('writing_origin')) if file.get('history_source') == 'workspace' else None,
                'status': status, 'incomplete': bool(incomplete), 'hasResult': bool(row['result_json']),
                'createdAt': _iso(row['created_at']), 'completedAt': _iso(row['updated_at']) if row['result_json'] else None,
                'total': _count(summary.get('total_checks')) if kind == 'format' else _count(data.get('total_terms')),
                'passed': _count(summary.get('passed_checks')) if kind == 'format' else None,
                'failed': _count(summary.get('failed_checks')) if kind == 'format' else None,
                'reportUrl': artifact + '/report' if kind == 'format' and _filename(data.get('report_filename'), '.txt') else None,
                'annotatedUrl': artifact + '/annotation' if kind == 'format' and _filename(data.get('annotated_filename'), '.docx') else None}

    def catalog(self, owner, args):
        from agent.format_profiles import validate_profile

        query = args.get('q', '').strip()
        kind, source = args.get('kind', ''), args.get('source', '')
        profile = validate_profile(args.get('format_profile', 'master_thesis'))
        page, size = int(args.get('page', 1)), int(args.get('page_size', 20))
        if len(query) > 200 or kind not in ('', *KINDS) or source not in ('', 'workspace', 'agent') or not 1 <= page <= 10000 or not 1 <= size <= 100:
            raise ValueError('历史筛选参数不正确。')
        where, params = _ROWS + f' AND {_PROFILE}=?', [str(owner), profile]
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
        tool = next((row for row in snapshot['tools'] if row['action'] in KINDS.values()), None)
        if not tool:
            return {'record': None, 'result': None, 'status': snapshot['status'],
                    'requestId': request_id, 'accepted': snapshot['status'] == 'running', 'message': (snapshot['response'] or {}).get('answer', '')}
        kind = next(key for key, action in KINDS.items() if action == tool['action'])
        response = self.result(owner, f"{snapshot['task_id']}-{tool['file_id']}-{kind}")
        return {**response, 'requestId': request_id, 'status': response['record']['status'], 'accepted': True}

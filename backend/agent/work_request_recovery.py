"""Recover the exact background launch or batch export recorded for a chat request."""

from agent.execution_status import WORK_LAUNCH_KINDS
from agent.request_recovery import reconcile_check_request


WORK_REQUEST_ACTIONS = set(WORK_LAUNCH_KINDS) | {'export_batch_report'}
_RECOVERABLE = {'running', 'partial', 'uncertain', 'unavailable'}
_WORK_PREFIX = 'work:'


def work_launch_record(snapshot):
    records = [row for row in snapshot['tools'] if row['action'] in WORK_LAUNCH_KINDS
               and isinstance(row['file_id'], str) and row['file_id'].startswith(_WORK_PREFIX)]
    return records[0] if len(records) == 1 else None


def work_progress(owner_id, snapshot):
    record = work_launch_record(snapshot)
    if record:
        from services.agent_work_service import get_work
        try:
            job = get_work(owner_id, record['file_id'][len(_WORK_PREFIX):])
        except (ValueError, PermissionError):
            return None
        if job['kind'] == WORK_LAUNCH_KINDS[record['action']]:
            if job['kind'] == 'pdf_extract':
                job.pop('result', None)
            return job
    return None


def reconcile_agent_request(store, service, owner_id, role, snapshot):
    if not snapshot or snapshot['status'] not in _RECOVERABLE:
        return snapshot
    records = [row for row in snapshot['tools'] if row['action'] in WORK_REQUEST_ACTIONS]
    if not records:
        return reconcile_check_request(store, service, owner_id, role, snapshot)
    if role != 'secretary' or snapshot.get('plan'):
        return snapshot

    launch = work_launch_record(snapshot)
    job = work_progress(owner_id, snapshot) if launch else None
    export = records[0] if len(records) == 1 and records[0]['action'] == 'export_batch_report' else None
    export_allowed = False
    if export:
        from services.agent_batch_service import owned_batch
        try:
            owned_batch(owner_id, export['file_id'])
            export_allowed = True
        except (ValueError, PermissionError):
            pass

    def recover(current):
        candidates = [row for row in current['tools'] if row['action'] in WORK_REQUEST_ACTIONS]
        if len(candidates) != 1:
            return None
        row = candidates[0]
        if launch and row['action'] == launch['action'] and row['file_id'] == launch['file_id'] and job:
            intent = 'background_work'
            results = {'background_job': job}
            if job['kind'] == 'batch_format' and job['batch_id']:
                source = 'batch_launch_journal'
                answer = '已找回原批次。下方显示已保存的处理进度，没有重新启动检测。'
                results['batch_reference'] = {'batch_id': job['batch_id']}
            elif job['kind'] == 'pdf_extract' and job['status'] != 'staged':
                source = 'pdf_launch_journal'
                answer = '已找回原 PDF 提取记录。请查看后台任务的进度或结果，未重新上传。'
            else:
                return None
        elif export_allowed and row['action'] == export['action'] and row['file_id'] == export['file_id']:
            outcome = row.get('result') or {}
            data = outcome.get('data') or {}
            if (row['status'] != 'succeeded' or outcome.get('success') is not True
                    or data.get('batch_id') != row['file_id'] or not data.get('artifacts')):
                return None
            papers = data.get('papers') or []
            intent, source = 'batch_report', 'batch_export_journal'
            answer = '已找回原批次报告和汇总表，没有重新生成报告或重新检测。'
            results = {'batch_reference': {'batch_id': data['batch_id']}, 'batch_artifacts': data['artifacts'],
                       'batch_analysis': {**data, 'papers': papers[:10], 'paper_sample_truncated': len(papers) > 10},
                       'evidence_sources': [{'tool': 'export_batch_report', **(data.get('source') or {})}]}
        else:
            return None
        response = service._response(role, intent, 0.0, True, answer, tool_result=results, routed_by='task_recovery')
        response.update(status='completed', recovery={'source': source})
        return response

    return store.reconcile_request(snapshot['task_id'], owner_id, recover, require_plan=False)

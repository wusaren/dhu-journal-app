"""Project business execution separately from the chat reply lifecycle."""

from agent.dynamic_access import CHECK_TOOLS


WORK_LAUNCH_KINDS = {'start_batch_format': 'batch_format', 'start_pdf_extract': 'pdf_extract'}
_JOB_STATES = {
    'staged': 'awaiting_input', 'starting': 'submitting', 'running': 'running',
    'completed': 'completed', 'failed': 'failed', 'cancelled': 'cancelled',
    'cancelling': 'stopping', 'interrupted': 'interrupted',
    'recovery_required': 'unconfirmed', 'submission_unknown': 'unconfirmed',
}
_SAVED = {'succeeded', 'reused'}


def _target(file, paper_task_id=None):
    target = {key: file[key] for key in ('file_id', 'title') if file and key in file}
    if paper_task_id:
        target['paper_task_id'] = paper_task_id
    return target


def check_operations(plan, tools):
    checks = plan['checks']
    statuses = {action: 'reused' for action in plan.get('carried', {}) if action in checks}
    statuses.update({row['action']: row['status'] for row in tools
                     if row['action'] in checks and row['file_id'] == plan['file_id']})
    return [{'action': action, 'status': statuses.get(action, 'not_started')} for action in checks]


def paper_execution(reply_status, plan, operations, file=None):
    statuses = {row['status'] for row in operations}
    if statuses and statuses <= _SAVED:
        state = 'completed'
    elif 'uncertain' in statuses or (reply_status == 'uncertain' and statuses & {'running', 'not_started'}):
        state = 'unconfirmed'
    elif 'running' in statuses or (reply_status in {'running', 'in_progress'} and 'not_started' in statuses):
        state = 'running'
    elif statuses == {'failed'}:
        state = 'failed'
    elif statuses & (_SAVED | {'failed'}):
        state = 'partial'
    else:
        state = 'not_started'
    bound_file = file if file and file.get('file_id') == plan['file_id'] else {'file_id': plan['file_id']}
    return {'kind': 'paper_check', 'state': state, 'checks': plan['checks'],
            'target': _target(bound_file, plan.get('paper_task_id'))}


def background_execution(job):
    if not job or job.get('kind') not in WORK_LAUNCH_KINDS.values() or job.get('status') not in _JOB_STATES:
        return None
    target = {key: job[key] for key in ('job_id', 'batch_id') if job.get(key)}
    if job['kind'] == 'pdf_extract' and job.get('files'):
        target['title'] = job['files'][0]
    state = _JOB_STATES[job['status']]
    if job['kind'] == 'batch_format' and state == 'completed' and job.get('failed'):
        state = 'partial' if job.get('completed') else 'failed'
    return {'kind': job['kind'], 'state': state, 'target': target}


def scope_confirmation(file, paper_task_id, previous_checks, proposed_checks):
    if (not file or not isinstance(proposed_checks, list) or not proposed_checks
            or not all(isinstance(action, str) for action in proposed_checks)
            or not set(proposed_checks) <= CHECK_TOOLS or set(previous_checks) == set(proposed_checks)):
        return None
    return {'kind': 'paper_check', 'state': 'awaiting_confirmation', 'checks': previous_checks,
            'proposed_checks': proposed_checks, 'target': _target(file, paper_task_id)}


def add_reply_execution(response, snapshot=None, paper_task_id=None):
    if (response.get('execution') or {}).get('state') == 'awaiting_confirmation':
        return
    snapshot = snapshot or {}
    plan = snapshot.get('plan')
    file = snapshot.get('file')
    pending = response.get('pending_task') or {}
    result = response.get('tool_result') or {}
    if plan:
        execution = paper_execution(response.get('status'), plan, check_operations(plan, snapshot['tools']), file)
    elif response.get('intent') == 'background_work' or (response.get('status') == 'awaiting_input' and pending.get('task_kind') == 'work'):
        execution = background_execution(result.get('background_job'))
        kind = WORK_LAUNCH_KINDS.get(pending.get('work_action'))
        if response.get('status') == 'awaiting_input' and kind and (not execution or execution['kind'] != kind):
            execution = {'kind': kind, 'state': 'awaiting_input', 'target': {}}
    elif response.get('status') == 'awaiting_input' and pending.get('task_kind') == 'paper_check':
        execution = {'kind': 'paper_check', 'state': 'awaiting_input',
                     'checks': pending.get('requested_checks') or [], 'target': _target(file, paper_task_id)}
    else:
        execution = None
    if execution:
        response['execution'] = execution
    else:
        response.pop('execution', None)

"""Project observable tool milestones without interpreting model messages."""

from agent.dynamic_access import CHECK_TOOLS
from agent.execution_status import WORK_LAUNCH_KINDS, check_operations, paper_execution


_BACKGROUND = set(WORK_LAUNCH_KINDS)
_TRACKED = CHECK_TOOLS | _BACKGROUND | {'statistics', 'export_batch_report'}
_TOOL_STATES = {'running', 'succeeded', 'failed', 'uncertain'}


def request_activity(status, plan, tools, role, file=None):
    permitted = _TRACKED if role == 'secretary' else CHECK_TOOLS
    operations = [{'action': row['action'], 'status': row['status']} for row in tools
                  if row['action'] in permitted and row['status'] in _TOOL_STATES]
    execution = None
    checks = set((plan or {}).get('checks') or [])
    if checks and checks <= permitted & CHECK_TOOLS:
        operations = check_operations(plan, tools)
        execution = paper_execution(status, plan, operations, file)
        if execution['state'] == 'unconfirmed':
            phase = 'execution_unconfirmed'
        elif all(item['status'] in {'succeeded', 'failed', 'reused'} for item in operations):
            phase = 'results_recorded'
        else:
            phase = 'checking'
    elif any(item['status'] == 'uncertain' for item in operations):
        phase = 'execution_unconfirmed'
    elif any(item['status'] == 'running' for item in operations):
        phase = 'tool_running'
    elif any(item['action'] in _BACKGROUND and item['status'] == 'succeeded' for item in operations):
        phase = 'background_recorded'
    elif operations:
        phase = 'tool_recorded'
    else:
        phase = 'processing_request'

    if execution is None:
        launches = [item for item in operations if item['action'] in _BACKGROUND]
        if len(launches) == 1:
            launch = launches[0]
            state = {'running': 'submitting', 'succeeded': 'submitted',
                     'failed': 'failed', 'uncertain': 'unconfirmed'}[launch['status']]
            execution = {'kind': WORK_LAUNCH_KINDS[launch['action']], 'state': state, 'target': {}}
    result = {'phase': phase if status == 'running' else 'receiving_reply',
              'operations': operations, 'pending': status == 'running'}
    if execution:
        result['execution'] = execution
    return result

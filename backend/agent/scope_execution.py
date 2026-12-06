"""Execute only the saved plan after explicit confirmation, without model routing."""

from flask import session

from agent.dynamic_service import _remember_check_result
from agent.execution_diagnostics import execution_diagnostic, journal_tool_statuses
from agent.execution_status import add_reply_execution
from agent.paper_tasks import TASKS, project_task, save_task
from agent.request_recovery import check_outcomes
from agent.result_context import check_result_binding
from agent.scope_proposal import SCOPE_LABELS, attachment_identity
from agent.task_store import successful_check_results
from agent.tools import run_format_check, run_term_check
from models import FormatCheckFile, db


def resolve_scope(service, store, owner, role, task_id, action, proposal):
    def reply(intent, status, success, answer, results=None):
        service._remember_turn(SCOPE_LABELS[action], answer, intent, success)
        response = service._response(role, intent, 0.0, success, answer, tool_result=results,
                                     routed_by='scope_confirmation')
        return {**response, 'status': status}

    if action == 'withdraw':
        return reply('clarification', 'completed', True, '已撤回范围变更。原待办和附件均保留，未启动检测。')

    file = proposal['file']
    file_id = file['file_id']
    record = db.session.get(FormatCheckFile, file_id)
    if attachment_identity(record) != proposal['attachment_identity']:
        return reply('clarification', 'awaiting_input', False, '原附件已不存在或发生变化。原待办仍保留，未启动检测。')
    busy = store.running_tool_for_file(owner, file_id)
    if busy:
        return {**reply('clarification', 'blocked', False, '这篇论文另有检查待确认，未启动新的检测。'),
                'related_request_id': busy['request_id']}

    focus_id = proposal['paper_task_id']
    checks = proposal['checks']
    profile = proposal['format_profile']
    intent = 'paper_check' if len(checks) > 1 else checks[0]
    plan = {'file_id': file_id, 'checks': checks, 'format_profile': profile, 'paper_task_id': focus_id,
            'goal': SCOPE_LABELS[action], 'carried': {}}
    store.bind_file(task_id, owner, file)
    for check in checks:
        def detector():
            if check == 'format_check':
                return run_format_check(record, profile)
            if check == 'term_check':
                return run_term_check(record)
            from services.document_check_tools import run_agent_document_check
            return run_agent_document_check(check, record, store, owner, profile)
        result = store.execute_tool_once(task_id, owner, check, file_id, detector, plan=plan)
        if result.get('status') in {'uncertain', 'in_progress'}:
            break

    snapshot = store.get_task(task_id, owner)
    if not snapshot['plan']:
        return reply('clarification', 'awaiting_input', False, '未能启动检测，原待办仍保留。请先确认该论文没有进行中的检查。')
    outcomes = check_outcomes(snapshot)
    complete = bool(outcomes and all(result['success'] for result in outcomes.values()))
    status = 'completed' if complete else 'partial' if outcomes else 'uncertain'
    results = {**file, **successful_check_results(snapshot), 'success': complete}
    binding = check_result_binding(snapshot, results)
    if binding:
        service._remember_file(record, intent)
        session.pop('agent_history_cursor', None)
        _remember_check_result(service, intent, results, binding, reset_cursor=True)
    if complete:
        results['suggested_prompts'] = service._next_step_prompts(intent)
    answer = (service._fallback_answer(intent, results) if complete else
              '本次检测未全部成功。已保存的结果会保留，请查看待办。' if outcomes else
              '本次检测的完成状态待确认，请查看原请求进度，不要重复提交。')
    pending = None if complete else {'task_kind': 'paper_check', 'goal': plan['goal'],
                                      'requested_checks': checks, 'missing_slots': [], 'format_profile': profile}
    tasks = dict(session.get(TASKS) or {})
    save_task(session, tasks, focus_id, plan['goal'], pending, file, status, task_id, complete, profile)
    project_task(session, focus_id if not complete else None, tasks.get(focus_id))
    session['agent_latest_task_id'] = task_id
    response = reply(intent, status, complete, answer, results)
    response.update(pending_task=pending, file_received=True, tool_statuses=journal_tool_statuses(snapshot, status))
    if binding:
        response['result_binding'] = binding
    diagnostic = execution_diagnostic(response, snapshot)
    if diagnostic:
        response['execution_diagnostic'] = diagnostic
    add_reply_execution(response, snapshot, focus_id)
    return response

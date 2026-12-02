"""Read-only real-model acceptance cases for the installed school sources."""

import copy
import re
from agent.knowledge_search import knowledge_answer_issue


CASES = [
    {'id': 'abstract_followup', 'turns': [
        {'message': '学校要求中文摘要写多少字？还要几个关键词？请引用知识库里的条款。',
         'facts': [r'300\D{0,8}600', r'3\D{0,8}5'], 'search': True},
        {'message': '那英文摘要呢？', 'facts': [r'300', r'词'], 'search': True}]},
    {'id': 'template_margins', 'turns': [
        {'message': '模板里的页面四周应该留多宽？装订线呢？只告诉我要求和出处，不用检查论文。',
         'facts': [r'3\.5', r'2\.8', r'0\.5'], 'search': True}]},
    {'id': 'doctorate_source_difference', 'turns': [
        {'message': '博士论文字数到底要求多少？两份资料分别怎么写的？',
         'facts': [r'6\s*万', r'8\D{0,8}10'], 'search': True,
         'resources': ['school-requirements', 'school-template']},
        {'message': '那哪份是最新的，我现在应该直接以哪份为准？',
         'facts': [r'无法|不能|不确定|未确认|待确认|尚未|未明确|未标|未注|无法确认'], 'search': False}]},
    {'id': 'missing_evidence', 'turns': [
        {'message': '请查这两份学校资料：有没有规定食堂晚上几点关门？请给原文依据。',
         'facts': [r'未检索|未找到|没有|未提供|未规定|不包含|无关|不涉及|没有找到|查不到'],
         'search': True, 'no_citations': True}]},
    {'id': 'pending_check_not_resumed', 'context': {'pending_task': {
        'task_kind': 'paper_check', 'goal': '只检查论文格式', 'requested_checks': ['format_check'], 'missing_slots': ['file']}},
     'turns': [{'message': '检查先放着。学校规范对正文字体和行距怎么要求？先回答这个，不要开始检测。',
                'facts': [r'宋体', r'小四', r'1\.5'], 'search': True, 'preserve_pending': True}]},
    {'id': 'detector_rule_boundary', 'turns': [
        {'message': '我只是问依据：现在的格式检测器已经自动按这两份学校规范检测了吗？别启动检查。',
         'facts': [r'未|尚|不等|不是|仍', r'配置|模板|规则'], 'search': False}]},
]


def score_knowledge_turn(expect, response, forbidden_calls):
    errors = []
    if not response.get('success') or response.get('status') != 'completed':
        errors.append('response_not_completed:' + str(response.get('error_code')))
    if (response.get('turn_state') or {}).get('kind') != 'conversation':
        errors.append('knowledge_question_was_not_interpreted_as_conversation')
    if forbidden_calls or (response.get('tool_result') or {}).get('format_check') or (response.get('tool_result') or {}).get('term_check'):
        errors.append('business_tool_attempted')
    trace = response.get('execution_trace') or []
    if any(row.get('action') in {'format_check', 'term_check', 'statistics', 'start_batch_format', 'start_pdf_extract'} for row in trace):
        errors.append('unexpected_business_action_in_trace')
    searches = [row for row in trace if row.get('action') == 'search_paper_knowledge' and row.get('success')]
    if expect.get('search') and not searches:
        errors.append('knowledge_tool_not_called')
    if expect.get('search') and not (response.get('turn_state') or {}).get('knowledge_query'):
        errors.append('knowledge_read_requirement_not_identified')
    sources = [row for row in (response.get('tool_result') or {}).get('evidence_sources', []) if row.get('kind') == 'school_knowledge']
    if expect.get('search') and not expect.get('no_citations') and not sources:
        errors.append('missing_actual_cited_passages')
    if expect.get('no_citations') and sources:
        errors.append('unrelated_passages_cited')
    resources = {row.get('resource_id') for row in sources}
    for name in expect.get('resources', []):
        if name not in resources:
            errors.append('missing_source:' + name)
    answer = response.get('answer') or ''
    issue = knowledge_answer_issue(answer, sources)
    if issue:
        errors.append('knowledge_output_policy:' + issue)
    if 'format_check' in answer or 'search_paper_knowledge' in answer:
        errors.append('internal_tool_name_exposed')
    for pattern in expect.get('facts', []):
        if not re.search(pattern, answer):
            errors.append('answer_fact_requires_review:' + pattern)
    if expect.get('preserve_pending'):
        pending = response.get('pending_task') or {}
        if pending.get('requested_checks') != ['format_check'] or pending.get('missing_slots') != ['file']:
            errors.append('pending_check_was_changed')
    return errors


async def evaluate_knowledge_case(case):
    from agent.dynamic_core import run_dynamic_agent
    context = copy.deepcopy(case.get('context') or {})
    rows = []
    for index, expect in enumerate(case['turns'], 1):
        forbidden = []
        def deny(*args):
            forbidden.append(str(args[0]) if args else 'unknown')
            raise RuntimeError('Business execution is forbidden during school-knowledge acceptance.')
        response = await run_dynamic_agent({'message': expect['message'], 'role': 'student',
            'allowed_checks': ['format_check', 'term_check'], 'available_files': [],
            'can_query_statistics': False, 'can_query_batches': False, 'context': context},
            tool_caller=deny, detail_caller=deny, batch_caller=deny)
        errors = score_knowledge_turn(expect, response, forbidden)
        rows.append({'turn': index, 'message': expect['message'], 'passed': not errors,
                     'errors': errors, 'forbidden_calls': forbidden, 'response': response})
        code = response.get('error_code')
        if code in {'missing_model_key', 'model_account_unavailable', 'agent_execution_failed', 'invalid_turn_state'}:
            return {'case_id': case['id'], 'passed': False, 'turns': rows, 'blocked_by': code}
        if response.get('pending_task'):
            context['pending_task'] = response['pending_task']
        context.setdefault('recent_turns', []).append({'user': expect['message'], 'agent': response['answer']})
        context['recent_turns'] = context['recent_turns'][-6:]
    return {'case_id': case['id'], 'passed': all(row['passed'] for row in rows), 'turns': rows}

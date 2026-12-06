"""Bound model context around a validated paper task, without granting tools."""

from copy import deepcopy
import re


MAX_CONTEXT_TURNS = 6
MAX_TASK_TURNS = 2


def workspace_snapshot(raw):
    """Read-only UI context; a report locator is not an access grant."""
    if not isinstance(raw, dict) or raw.get('area') not in ('写作指导', '论文检测', '批量检测', '知识库', '检测历史', '期刊论文'):
        return None
    def label(value, limit):
        return ' '.join(value[:limit].split()) if isinstance(value, str) else ''
    selection = raw.get('selection')
    view = {'area': raw['area'], 'phase': label(raw.get('phase'), 48),
            'selection': [label(item, 120) for item in selection[:12] if isinstance(item, str)] if isinstance(selection, list) else [],
            'paper': label(raw.get('paper'), 120)}
    if raw['area'] == '论文检测' and raw.get('paper_state') in ('local_selected', 'saved', 'none'):
        view.update(paper_state=raw['paper_state'], start_available=raw.get('start_available') is True)
    if raw['area'] == '批量检测' and view['phase'] == '解读批次结果':
        target = raw.get('batch_result_id')
        if type(target) is int and 0 < target <= 2147483647:
            view['batch_result_id'] = target
    elif raw['area'] == '批量检测' and view['phase'] != '批次历史':
        from agent.batch_workspace import clean_queue
        queue = clean_queue(raw.get('batch_queue'))
        if queue is not None:
            view.update(batch_queue=queue, start_available=raw.get('start_available') is True)
    if raw['area'] in ('检测历史', '论文检测') and view['phase'] in ('解读结构报告', '解读本轮报告'):
        run = raw.get('report_run')
        if (isinstance(run, str) and re.fullmatch(r'[a-f0-9]{32}-[1-9][0-9]{0,9}-(format|terms|numeric|structure)', run)
                and (view['phase'] != '解读结构报告' or (raw['area'] == '检测历史' and run.endswith('-structure')))):
            view['report_run'] = run
    if raw['area'] == '写作指导' and view['phase'] == '解读写作建议':
        version = raw.get('advice_id')
        if isinstance(version, str) and re.fullmatch(r'[a-f0-9]{32}', version):
            view['advice_id'] = version
    if raw['area'] == '知识库' and view['phase'] == '解读参考论文':
        from agent.knowledge_paper_reader import valid_target
        if valid_target(raw.get('knowledge_paper')):
            view['knowledge_paper'] = dict(raw['knowledge_paper'])
    return view


def detection_page_answer(state, page):
    """Render UI facts only after semantic routing; this path has no file or tool access."""
    view = workspace_snapshot((page or {}).get('workspace'))
    if (not view or view['area'] != '论文检测' or state.get('kind') != 'conversation'
            or not state.get('workspace_status_query') or state.get('knowledge_query')):
        return None
    lines = ['左侧当前选择：' + ('、'.join(view['selection']) or '未选择检测项目') + '。']
    if view['paper']:
        lines.append('页面论文：《' + view['paper'] + '》。')
    if view.get('paper_state') == 'none' and view['phase'] == '待选论文':
        lines.append('还没有选择论文，可以在左侧选择已有论文或 Word 原稿。')
    elif view['phase'] == '待开始' and view.get('start_available'):
        lines.append('尚未开始检测。点击「按页面配置开始检测」即可，无需再向聊天框上传。')
    elif view['phase']:
        lines.append('页面状态：' + view['phase'] + '。')
    return ''.join(lines)


def _turn(row):
    result = {"user": str(row.get("user") or "")[:120],
              "agent": str(row.get("agent") or "")[:180]}
    for key in ("request_id", "intent", "success"):
        if key in row:
            result[key] = row[key]
    return result


def build_task_context(source, *, pending_task=None, active_file=None,
                       paper_task_id=None, paper_task=None, task_turns=()):
    context = deepcopy({key: source.get(key) for key in
                        ("page_context", "last_result_summary", "pending_task")})
    if pending_task is not None:
        context["pending_task"] = deepcopy(pending_task)
    if paper_task_id and paper_task:
        context["pending_task"] = deepcopy(paper_task["pending"])
        file = paper_task.get("file") or {}
        context["task_reference"] = {
            "paper_task_id": paper_task_id, "status": paper_task["status"],
            "file": {key: file[key] for key in ("file_id", "title") if key in file} or None,
        }
    else:
        context["task_reference"] = None

    recent = [_turn(row) for row in (source.get("recent_turns") or [])[-MAX_CONTEXT_TURNS:]]
    signatures = set()
    related = []
    # Persisted task IDs establish relevance; text resemblance is not authority.
    if context["task_reference"]:
        for row in reversed(task_turns):
            turn = _turn(row)
            signature = (turn["user"], turn["agent"])
            if signature not in signatures:
                related.append(turn)
                signatures.add(signature)
            if len(related) == MAX_TASK_TURNS:
                break
    context["relevant_task_turns"] = list(reversed(related))
    recent = [row for row in recent if (row["user"], row["agent"]) not in signatures]
    context["recent_turns"] = recent[-(MAX_CONTEXT_TURNS - len(related)):]
    reference = context["task_reference"]
    expected_file = active_file or ((reference or {}).get("file") if reference else None)
    if ((reference or active_file) and (not expected_file or
            (context.get("last_result_summary") or {}).get("file_id") != expected_file["file_id"])):
        context["last_result_summary"] = None
    return context

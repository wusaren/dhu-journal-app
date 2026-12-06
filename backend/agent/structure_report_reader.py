"""Answer about one saved structure report. The model selects evidence, not verdicts."""
import asyncio
import json
import os


REFERENCE_OVERVIEW = '这份报告的参照论文分别能参考什么？'
FOCUSES = {'references', 'chapters', 'overall', 'unsupported'}


def valid_selection(value, count):
    if (not isinstance(value, dict) or set(value) != {'focus', 'indices'} or
            not isinstance(value['focus'], str) or value['focus'] not in FOCUSES):
        raise ValueError('Unknown report question')
    indices = value.get('indices')
    if not isinstance(indices, list) or len(indices) > count or any(
            type(i) is not int or not 1 <= i <= count for i in indices) or len(set(indices)) != len(indices):
        raise ValueError('Unresolved reference position')
    return value['focus'], indices


async def select_evidence(payload):
    from openjiuwen.core.foundation.llm import Model
    from agent.model_transport import paper_model_configs
    question, count = payload['question'], payload['count']
    if not isinstance(question, str) or not 0 < len(question) <= 12000 or type(count) is not int or not 0 <= count <= 3:
        raise ValueError('Invalid report selection input')
    key = os.getenv('DASHSCOPE_API_KEY') or os.getenv('BAILIAN_API_KEY') or os.getenv('API_KEY')
    if not key:
        raise ValueError('Model unavailable')
    client, config = paper_model_configs(key, timeout=12)
    model = Model(model_client_config=client, model_config=config)
    response = await asyncio.wait_for(model.invoke(tools=None, temperature=0, max_tokens=160,
        response_format={'type':'json_object'}, messages=[
            {'role':'system','content':'只识别当前结构报告的只读问题，不回答，不执行操作。严格输出一个 JSON 对象，只有 focus 和 indices 两个键。'
             '例如，三篇中询问后两篇为何只能作局部参照，输出 {"focus":"references","indices":[2,3]}。'
             '询问第一篇可借鉴的具体章节，输出 {"focus":"chapters","indices":[1]}。询问整篇判断，输出 {"focus":"overall","indices":[]}。'
             '其他问题、指代不明或包含执行请求输出 {"focus":"unsupported","indices":[]}。focus 总是一个字符串，不是数组。'
             'indices 是按报告顺序从1开始的编号，例如三篇里的后两篇是[2,3]。询问全部时用[]。'
             '完整论文名已替换为第几篇；仍不能确定所指论文时用unsupported，不猜。'},
            {'role':'user','content':json.dumps({'question':question,'reference_count':count}, ensure_ascii=False)}]), timeout=14)
    focus, indices = valid_selection(json.loads(response.content), count)
    return {'focus':focus, 'indices':indices}


def explain_report(owner, reference, question, lookup, select):
    saved = lookup(owner, reference)
    record, result = (saved or {}).get('record') or {}, (saved or {}).get('result') or {}
    if (record.get('id') != reference or record.get('kind') != 'structure' or record.get('formatProfile') != 'master_thesis'
            or not result.get('success') or record.get('status') not in ('completed', 'partial')):
        return False, '这份结构报告不存在、不属于当前账号或尚未完成。未读取其他轮次。'
    overall = (result.get('data') or {}).get('knowledge_structure') or {}
    head = f"《{record['title']}》 · 结构报告 {reference[:8]}\n\n"
    if not overall:
        return True, head + '这一轮没有保存知识库结构参照，不能补推参照范围或整体结论。'
    refs = overall.get('references', [])[:3]
    if question.strip() == REFERENCE_OVERVIEW:
        focus, indices = 'references', []
    else:
        try:
            routed_question = question
            for i, ref in sorted(enumerate(refs, 1), key=lambda pair: -len(pair[1]['title'])):
                if ref['title']:
                    routed_question = routed_question.replace(ref['title'], f'第{i}篇')
            focus, indices = valid_selection(select({'question': routed_question, 'count': len(refs)}), len(refs))
        except (ValueError, TypeError, OSError, TimeoutError):
            return False, head + '暂时无法确认你想问哪部分。可以点击「解释本轮参照依据」直接查看，不会重新检测。'
    if focus == 'unsupported':
        return True, head + '当前只解读本轮知识库参照及整体判断。可以指定第几篇、询问参考章节，或退出本轮解读后处理其他任务。'
    summary = overall.get('message') or '本轮未保存整体判断。'
    if focus == 'overall':
        summary = '\n'.join([summary, *(overall.get('findings') or [])[:8]])
        if not indices:
            return True, head + summary
    lines = []
    for i in indices or range(1, len(refs)+1):
        r = refs[i-1]
        scope = {'whole_structure':'整篇结构参照', 'method_experiment':'仅参照方法与实验，不参与整篇结构判断'}.get(
            r.get('scope'), '旧报告未区分参照范围')
        lines.append(f"第{i}篇《{r['title']}》：{scope}。{r.get('basis') or ''}")
        if focus == 'chapters':
            lines.extend(f"第{c['chapter']}章 {c['title']}（{c['location']}）" +
                ''.join(f"；{s['title']}（{s['location']}）" for s in c.get('sections', [])) for c in r.get('chapters', []))
    return True, head + '\n\n'.join([*lines, summary])

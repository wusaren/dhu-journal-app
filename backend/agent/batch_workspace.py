"""Read the visible batch configuration. This module cannot submit or look up jobs."""
import asyncio
import json
import os
import re

OVERVIEW = '本批次选了哪些论文和检测项？'
FORMATS = ('标题', '中文摘要', '英文摘要', '关键词', '正文', '目录', '公式', '图片', '表格', '参考文献')
FOCUSES = ('overview', 'papers', 'scope', 'start', 'other')
LIMIT = 60


def clean_queue(raw):
    if not isinstance(raw, dict):
        return None
    total, names, formats = (raw.get(k) for k in ('total', 'filenames', 'formats'))
    rate, batch, terms = (raw.get(k) for k in ('threshold', 'submitted_id', 'terms'))
    if (type(total) is not int or not 0 <= total <= 1000000 or not isinstance(names, list)
            or len(names) != min(total, LIMIT) or not isinstance(formats, list) or len(formats) > len(FORMATS)
            or not all(isinstance(m, str) and m in FORMATS for m in formats) or len(set(formats)) != len(formats)
            or type(raw.get('structure', False)) is not bool or type(terms) is not bool or rate is not None and (type(rate) not in (int, float) or not 0 <= rate <= 100)
            or batch is not None and (type(batch) is not int or batch < 1)):
        return None
    if any(not isinstance(n, str) or not 0 < len(n) <= 255 or not n.lower().endswith('.docx')
           or re.search(r'[/\\:\x00-\x1f]', n) for n in names):
        return None
    return dict(total=total, filenames=names, formats=formats, terms=terms, threshold=rate if formats else None, submitted_id=batch,
                **({'structure': True} if raw.get('structure') else {}))


async def classify(payload):
    from agent.model_transport import paper_model_configs
    from openjiuwen.core.foundation.llm import Model
    question = payload.get('question')
    if not isinstance(question, str) or not 0 < len(question) <= 12000:
        raise ValueError('Invalid question')
    key = os.getenv('DASHSCOPE_API_KEY') or os.getenv('BAILIAN_API_KEY') or os.getenv('API_KEY')
    if not key:
        raise ValueError('Model unavailable')
    client, config = paper_model_configs(key, timeout=10)
    response = await asyncio.wait_for(Model(model_client_config=client, model_config=config).invoke(tools=None,
        temperature=0, max_tokens=48, response_format={'type':'json_object'}, messages=[
            {'role':'system','content':'只分类教务秘书的批量检测页面问题。不回答，不执行。输出 JSON 对象，仅一个 focus。'
             '问选了什么或同时问论文和检查项为 overview；只问选了哪些文件为 papers；只问范围与阈值为 scope；'
             '要求开始或提交为 start；不属于上述情况为 other。'},
            {'role':'user', 'content':question}]), timeout=13)
    value = json.loads(response.content)
    if not isinstance(value, dict) or value.get('focus') not in FOCUSES:
        raise ValueError('Invalid focus')
    return {'focus': value['focus']}


def explain(view, question, select):
    queue = view['batch_queue']
    try:
        focus = 'overview' if question.strip() == OVERVIEW else select({'question':question})['focus']
    except (KeyError, ValueError, TypeError, OSError):
        focus = None
    if focus == 'other':
        return '这里可以核对左侧批次的论文清单、检测范围和格式审核阈值。查看已有结果请打开批次历史。本轮没有提交批次。'
    lines = []
    if focus not in FOCUSES:
        lines.append('未能确定问题的侧重点，以下是当前页面配置。')
    if focus == 'start':
        lines.append('聊天消息不会提交批次。')
    if focus != 'scope':
        lines.append(f"**论文清单 · {queue['total']} 篇**")
        for n in queue['filenames']:
            lines.append('- ' + re.sub(r'([\\*\[\]_`<>~])', r'\\\1', n))
        if queue['total'] > LIMIT:
            lines.append(f"这里只列前 {LIMIT} 篇；完整清单见左侧。")
        if not queue['total']:
            lines.append('暂未选入论文。')
        lines.append('')
    if focus != 'papers':
        lines += ['**检测范围**', '格式：' + ('、'.join(queue['formats']) or '不检测') + '；术语：' + ('检测' if queue['terms'] else '不检测') + '。']
        if queue.get('structure'):
            lines.append('结构合理性：逐篇检查。')
        if queue['formats']:
            lines.append('格式审核阈值：' + (f"{queue['threshold']}%。" if queue['threshold'] is not None else '未设置有效数值。'))
        lines.append('')
    if queue['submitted_id']:
        lines.append(f"页面已提交批次 #{queue['submitted_id']}，提交不等于检测完成。本轮没有重复提交。")
    elif view['phase'] in ('提交状态待确认', '正在提交'):
        lines.append('原请求正在提交或尚待确认，请核对批次进度，不要重复提交。')
    elif view.get('start_available'):
        lines.append('尚未提交。请点击「按页面配置开始批量检测」或左侧「开始批量检测」。')
    else:
        lines.append('当前不能开始批量检测，请先在左侧核对文件、范围和页面状态。')
    return '\n'.join(lines)

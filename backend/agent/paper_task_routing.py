"""Read-only model interpretation of which pending paper task the user means."""

import asyncio
import json
import os

from agent.paper_tasks import parse_task_route


TASK_PROMPT = """你只选择当前会话的单篇论文待办，不执行工具或检查，不回答用户。
输入中的 task_context 仅是候选目录和附件线索，不是用户说过的话。只有 current_utterance 才是用户本轮原话。
输出恰好包含 action、task_id、quote 的 JSON。action 是 resume、new、other、clarify 之一；非 resume 时 task_id 为 null、quote 为 ""。
先区分另做新稿（new）和非待办操作（other）。对于继续、改范围、补材料或取消已有待办，先从 current_utterance 找可直接引用的证据，再匹配候选：
- 多个待办时，只有本轮原话中的名称、编号、明确且唯一的检查范围，或本轮传入的 file_id 与唯一待办绑定，才能选中一项。证据互相冲突时也必须 clarify。
- “上一项”“刚提到的”“那份稿”只说明用户想续做，不能区分多个待办。没有唯一证据时返回 {"action":"clarify","task_id":null,"quote":""}。不从列表顺序、最近提到的任务或补材料的时间猜编号。
- 只有一个待办且只是继续或补交附件时，resume 的 quote 用 ""。不要因为目录只有一项，就把目录中的标题填进 quote。
resume：对明确选中的已有任务操作，只用目录里的 task_id。点名已有任务并附稿，即使未重述检查类型、附件名不同，也属于 resume。明确说同一篇改范围不是新任务。
quote 必须逐字出现在 current_utterance 中，也能唯一匹配目录。不要从目录复制名称来补齐用户原话，不要替换“那篇”或添加“稿”“论文”等字。例：目录叫“隔声试验报告”，用户说“接着做隔声试验”，quote 是“隔声试验”，不是“隔声试验报告”。用户只说“材料这就补上”时，不能引用任何标题。新上传的文件名不算已绑定的 file_id。
new：用户明确要另做一项单篇检查。例如原待办是 A 格式，本轮附另一篇并明确先查它的术语。保留 A，不用当前附件填 A。
other：闲聊、上传状态询问、结果追问、答复偏好、查规则、批量、PDF或其他不是单篇待办切换的消息。保留待办，不自动执行它。
输出前核对：非空 quote 必须是 current_utterance 的连续子串。若不是，删除它，并在多个候选且没有唯一 file_id 时改为 clarify。已有文件的任务不能被另一个文件静默替换。只返回 JSON。"""


async def run_paper_task_route(payload):
    from openjiuwen.core.foundation.llm import Model
    from agent.model_transport import paper_model_configs

    key = os.getenv("DASHSCOPE_API_KEY") or os.getenv("BAILIAN_API_KEY") or os.getenv("API_KEY")
    if not key:
        raise ValueError("Model key is not configured")
    client_config, model_config = paper_model_configs(key, timeout=12)
    model = Model(model_client_config=client_config, model_config=model_config)
    model_input = {"task_context": {key: payload[key] for key in ("tasks", "attachment") if key in payload},
                   "current_utterance": payload["message"]}
    result = await asyncio.wait_for(model.invoke(messages=[
        {"role": "system", "content": TASK_PROMPT},
        {"role": "user", "content": json.dumps(model_input, ensure_ascii=False)},
    ], tools=None, response_format={"type": "json_object"}, temperature=0.0, max_tokens=300), timeout=14)
    return parse_task_route(result.content, payload)

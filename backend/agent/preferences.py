"""Explicit, role-scoped preferences; never a store for instructions or paper data."""

import re
import time

from agent.task_store import AgentTaskStore


PRIORITY_THREE = "priority_three"
PRIORITY_THREE_INSTRUCTION = (
    "这是用户确认的展示偏好：解读已有检测结果时，先列最多三项有证据的修改建议，"
    "不足三项不要凑数；只在已读取的范围内给出建议，不把顺序当成整篇论文的严重等级。"
    "只影响答复展示，不改变工具、页数或读取范围。用户本轮明确要求完整明细或其他格式时，按本轮要求。"
)


def preference_proposal_is_explicit(action, quote):
    if not isinstance(quote, str):
        return False
    if action == "enable_priority_three":
        return (bool(re.search(r"记住|以后|今后|往后|每次|设为偏好", quote))
                and bool(re.search(r"[三3]\s*(?:项|条|个|点)", quote))
                and bool(re.search(r"结果|解读|建议|修改|优先", quote))
                and not bool(re.search(r"不要|不用|不必|不需要|别|取消|忘掉", quote)))
    if action == "clear_priority_three":
        return bool(re.search(r"删除|清除|移除|忘掉|取消|不要记|关闭", quote) and re.search(r"偏好|[三3]\s*[项条个点]", quote))
    return False


class AgentPreferenceStore(AgentTaskStore):
    def __init__(self, path=None):
        super().__init__(path)
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS agent_answer_preferences (
                owner_id TEXT NOT NULL, role TEXT NOT NULL, result_style TEXT NOT NULL
                    CHECK(result_style='priority_three'), updated_at REAL NOT NULL,
                PRIMARY KEY(owner_id,role))""")

    def get_result_style(self, owner, role):
        with self._connect() as db:
            row = db.execute("SELECT result_style FROM agent_answer_preferences WHERE owner_id=? AND role=?",
                             (str(owner), role)).fetchone()
        return row["result_style"] if row else None

    def save_result_style(self, owner, role, style):
        if style != PRIORITY_THREE:
            raise ValueError("Unsupported answer style.")
        with self._connect() as db:
            db.execute("""INSERT INTO agent_answer_preferences VALUES (?,?,?,?)
                ON CONFLICT(owner_id,role) DO UPDATE SET result_style=excluded.result_style,updated_at=excluded.updated_at""",
                       (str(owner), role, style, time.time()))

    def clear_result_style(self, owner, role):
        with self._connect() as db:
            db.execute("DELETE FROM agent_answer_preferences WHERE owner_id=? AND role=?", (str(owner), role))

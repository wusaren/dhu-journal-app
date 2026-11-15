"""Jiuwen Core tool wrappers for existing paper system capabilities."""

from typing import Any, Dict

from agent.tools import get_statistics


def create_statistics_tool():
    """Create a Jiuwen Core local tool for statistics query."""
    from openjiuwen.core.foundation.tool import tool

    @tool(
        name="paper_statistics_query",
        description="查询论文检测系统统计数据，包括格式检查数量、批量检测论文数和最近批次状态。",
        input_params={
            "type": "object",
            "properties": {
                "scope": {
                    "type": "string",
                    "description": "统计范围。第一版可传 all，表示查询当前系统汇总统计。",
                }
            },
            "required": [],
        },
    )
    def paper_statistics_query(scope: str = "all") -> Dict[str, Any]:
        return get_statistics()

    return paper_statistics_query


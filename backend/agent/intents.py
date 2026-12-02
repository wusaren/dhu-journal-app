"""Lightweight intent detection for the first Agent MVP."""

from pathlib import Path
from typing import Dict, Iterable, List, Tuple


CLARIFICATION_OPTIONS = [
    {"intent": "format_check", "label": "格式检查", "message": "帮我检查这篇论文格式", "score": 0.78},
    {"intent": "term_check", "label": "术语检查", "message": "帮我检查这篇论文术语", "score": 0.72},
    {"intent": "paper_check", "label": "综合检查", "message": "同时检查这篇论文的格式和术语", "score": 0.86},
]


def needs_clarification(message: str, filenames: Iterable[str]) -> bool:
    text = (message or "").lower().strip()
    names = [name or "" for name in filenames]
    if not text:
        return bool(names)

    explicit_words = [
        "统计",
        "汇总",
        "通过率",
        "批量",
        "多篇",
        "mineru",
        "信息提取",
        "论文提取",
        "格式",
        "规范",
        "版式",
        "术语",
        "专业词",
        "新术语",
        "名词",
        "综合检查",
        "整体检查",
        "有没有问题",
        "有什么问题",
    ]
    if any(word in text for word in explicit_words):
        return False

    vague_words = ["处理", "弄一下", "看一下", "看看", "帮我看", "检查一下", "检测一下"]
    return bool(names) and any(word in text for word in vague_words)


def references_previous_file(message: str) -> bool:
    text = (message or "").lower().strip()
    previous_words = [
        "上一篇",
        "上一个",
        "刚才",
        "刚刚",
        "之前",
        "前面",
        "继续",
        "还是这篇",
        "这篇继续",
    ]
    return any(word in text for word in previous_words)


def is_upload_confirmation(message: str) -> bool:
    text = (message or "").lower().strip()
    confirmation_words = [
        "上传好了",
        "已上传",
        "传好了",
        "我上传了",
        "文件传了",
        "文件上传了",
        "好了",
    ]
    return any(word in text for word in confirmation_words)


def has_explicit_check_type(message: str) -> bool:
    text = (message or "").lower().strip()
    explicit_words = [
        "格式",
        "规范",
        "版式",
        "术语",
        "专业词",
        "新术语",
        "名词",
        "综合检查",
        "整体检查",
        "有没有问题",
        "有什么问题",
    ]
    return any(word in text for word in explicit_words)


def is_result_followup(message: str) -> bool:
    text = (message or "").lower().strip()
    followup_words = [
        "哪里错",
        "哪儿错",
        "哪些错",
        "哪里有问题",
        "哪些问题",
        "有什么问题",
        "怎么改",
        "如何修改",
        "修改建议",
        "改哪里",
        "解释一下",
        "说明一下",
        "严重",
        "重点",
        "刚才的结果",
        "检测结果",
        "检查结果",
        "未通过",
        "通过率",
        "相似术语",
        "新术语",
        "术语对",
    ]
    return any(word in text for word in followup_words)


def clarification_payload(reason: str = None) -> Dict:
    return {
        "missing_slots": ["task_type"],
        "reason": reason or "用户上传了论文，但没有明确说明要执行格式检查、术语检查还是综合检查。",
        "next_action": "ask_user_to_choose_task_type",
        "candidate_intents": [
            {"intent": option["intent"], "label": option["label"], "score": option["score"]}
            for option in CLARIFICATION_OPTIONS
        ],
        "clarification_options": CLARIFICATION_OPTIONS,
    }


def missing_file_payload(required_file_type: str = "docx") -> Dict:
    return {
        "missing_slots": ["file"],
        "reason": f"该任务需要先上传 {required_file_type} 文件。",
        "next_action": "ask_user_to_upload_file",
        "required_file_type": required_file_type,
    }


def is_business_related(message: str, filenames: Iterable[str]) -> bool:
    text = (message or "").lower().strip()
    names = [name or "" for name in filenames]
    if names:
        return True

    business_words = [
        "论文",
        "格式",
        "术语",
        "专业词",
        "新术语",
        "检查",
        "检测",
        "综合检查",
        "统计",
        "汇总",
        "通过率",
        "批量",
        "mineru",
        "提取",
        "报告",
        "批注",
    ]
    return any(word in text for word in business_words)


def detect_intent(message: str, filenames: Iterable[str]) -> Tuple[str, float]:
    text = (message or "").lower()
    names = [name or "" for name in filenames]
    suffixes = {Path(name).suffix.lower() for name in names}

    if any(word in text for word in ["统计", "汇总", "通过率", "批次结果", "多少篇"]):
        return "statistics", 0.90

    if len(names) > 1 or any(word in text for word in ["批量", "多篇", "一批", "整批"]):
        return "batch_check", 0.88

    if ".pdf" in suffixes or any(word in text for word in ["mineru", "信息提取", "论文提取", "提取论文信息", "解析pdf"]):
        return "mineru_extract", 0.86

    has_term = any(word in text for word in ["术语", "专业词", "新术语", "名词"])
    has_format = any(word in text for word in ["格式", "规范", "版式", "检查", "检测", "批注"])
    has_vague_paper_check = any(word in text for word in ["看看", "看一下", "有没有问题", "有什么问题", "整体检查", "综合检查"])

    if has_term and has_format:
        return "paper_check", 0.82
    if has_term:
        return "term_check", 0.82
    if names and has_vague_paper_check:
        return "paper_check", 0.78
    if has_format or names:
        return "format_check", 0.72

    return "unknown", 0.30

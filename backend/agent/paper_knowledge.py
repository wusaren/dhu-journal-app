"""Inspectable project knowledge used by the dynamic Agent, without Flask imports."""

import json
import hashlib
from pathlib import Path
from agent.format_profiles import DEFAULT_PROFILE, ENGLISH_PROFILE, ENGLISH_MODULES, validate_profile


TEMPLATE_DIR = Path(__file__).resolve().parents[1] / "services" / "Chinese_paper_detect_templates"
TOPICS = {
    "format": {
        "scope": "依据项目现有中文论文模板检查格式；不等同于任意期刊的投稿标准。",
        "tool": "format_check",
        "requires": ["docx_file"],
        "sources": ["services/Chinese_paper_detect_templates", "services/paper_format_service.py"],
    },
    "terms": {
        "scope": "识别候选术语、疑似新术语和相似术语对；相似或新术语需要人工核对，不代表一定错误。",
        "tool": "term_check",
        "requires": ["docx_file"],
        "sources": ["services/term_detector.py"],
    },
    "submission": {
        "scope": "尚未接入目标期刊规则。先收集期刊名称和投稿要求；只能说明现有模板检查的适用范围。",
        "requires": ["target_journal", "submission_rules"],
        "sources": [],
    },
    "results": {
        "scope": "先读摘要，再按需分页查询已保存检测明细；不是读取全文，不能定位未返回的段落。",
        "tool": "get_result_details",
        "requires": ["check_result"],
        "sources": ["agent/service.py"],
    },
}


def template_directory(format_profile):
    validate_profile(format_profile)
    return TEMPLATE_DIR if format_profile == DEFAULT_PROFILE else Path(__file__).resolve().parents[1] / 'services' / 'paper_detect_templates'


def get_guidance(topic, format_profile=DEFAULT_PROFILE):
    if topic not in TOPICS:
        return {"success": False, "message": "可查询主题：format、terms、submission、results。"}
    data = dict(TOPICS[topic])
    if topic == "format":
        directory = template_directory(format_profile)
        if format_profile == ENGLISH_PROFILE:
            data.update(scope='依据项目英文期刊模板进行单篇DOCX格式检查，不等同于任意目标期刊规范；不包含英文参考文献和目录检测。',
                sources=['services/paper_detect', 'services/paper_detect_templates', 'services/english_paper_format_service.py'],
                format_profile=format_profile)
        rules = []
        for path in sorted(directory.glob("*.json")):
            if format_profile == ENGLISH_PROFILE and path.stem not in ENGLISH_MODULES:
                continue
            try:
                template = json.loads(path.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                continue
            # Expose the human-readable rules already used by the checker.
            descriptions = {key: value for key, value in template.items()
                            if key.endswith("_rule") and isinstance(value, str)}
            if descriptions:
                rules.append({"module": path.stem, "rules": descriptions,
                              "source": 'services/' + directory.name + '/' + path.name})
        data["template_rules"] = rules
    return {"success": True, "topic": topic, "data": data}


def knowledge_index():
    return {**{topic: info["scope"] for topic, info in TOPICS.items()},
            'english_journal_format': 'format_profile=english_journal可调用format_check检查英文期刊DOCX，get_format_rules读取相应项目模板；不检查PDF格式，不新增英文专用术语或批量检测。',
            'school_standards': 'search_paper_knowledge 查询已明确导入的学校规范与模板；本地全文检索，保留来源与条款。适用版本优先关系待确认，未关联检测器。'}


def get_format_rules(module="", section="overview", format_profile=DEFAULT_PROFILE):
    directory = template_directory(format_profile)
    catalog = {path.stem: path for path in directory.glob("*.json")
               if format_profile != ENGLISH_PROFILE or path.stem in ENGLISH_MODULES}
    sections = {"overview", "format_rules", "structure_rules", "check_rules"}
    if not isinstance(module, str) or not isinstance(section, str) or section not in sections:
        return {"success": False, "message": "规则模块或查询部分不正确。"}
    if not module:
        return {"success": True, "data": {"available_modules": sorted(catalog),
                                          "available_sections": sorted(sections)}}
    path = catalog.get(module)
    if path is None or not path.resolve().is_relative_to(directory.resolve()):
        return {"success": False, "message": "请选择目录中的真实规则模块。", "available_modules": sorted(catalog)}
    try:
        raw = path.read_bytes()
        template = json.loads(raw.decode("utf-8-sig"))
    except (OSError, ValueError):
        return {"success": False, "message": "该规则文件无法读取。"}
    if not isinstance(template, dict):
        return {"success": False, "message": "该规则文件结构不正确。"}
    if section == "overview":
        rules = {key: value for key, value in template.items() if key.endswith("_rule") and isinstance(value, str)}
    else:
        if section not in template:
            return {"success": False, "message": "该模块未提供这一部分规则。", "available_sections": list(template)}
        rules = template[section]
    return {"success": True, "data": {"module": module, "section": section, "rules": rules,
            "available_sections": [name for name in sections if name == "overview" or name in template],
            'format_profile': format_profile,
            "source": {"kind": "project_template", "path": 'services/' + directory.name + '/' + path.name,
                       "sha256": hashlib.sha256(raw).hexdigest()}}, "interpretation_limits": [
        "这是当前项目模板，不是任意目标期刊的官方投稿要求；不代表系统已核验规则的外部权威性。",
        "当前模板可能与历史检测时的版本不同，未保存历史版本时不能声称二者完全一致。",
        "结合检测器实际明细解释；不能把当前模板中未写出的参数编造为强制要求。",
        "font_size_pt 的单位是磅（pt），不能将数值直接称为中文几号字；line_spacing 为行距倍数。",
    ]}

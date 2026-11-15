"""Quinex 调用封装模块 — 将 Quinex 原始输出解析为结构化字段"""
import builtins
import os

from quinex import Quinex

_orig_open = builtins.open
_json_patch_installed = False


def _install_quinex_utf8_open_patch():
    """Force Quinex static JSON resources to be read as UTF-8 on Windows."""
    global _json_patch_installed
    if _json_patch_installed:
        return

    try:
        from quinex_utils.parsers.unit_parser import CONFIG
        static_dir = os.path.abspath(os.fspath(CONFIG["static_resources_dir"]))
    except Exception:
        static_dir = ""

    def _patched_open(file, mode="r", *args, **kwargs):
        if (
            static_dir
            and "b" not in mode
            and "r" in mode
            and "encoding" not in kwargs
            and str(file).lower().endswith(".json")
            and os.path.abspath(os.fspath(file)).startswith(static_dir)
        ):
            kwargs["encoding"] = "utf-8"
        return _orig_open(file, mode, *args, **kwargs)

    builtins.open = _patched_open
    _json_patch_installed = True

_qn = None


def _get_quinex():
    global _qn
    if _qn is None:
        _install_quinex_utf8_open_patch()
        _qn = Quinex()
    return _qn


def _safe(obj):
    """如果 obj 为 None，返回空结构；否则原样返回。用于安全访问嵌套字典。"""
    return obj if obj is not None else {}


def _extract_norm_fields(q_item: dict) -> tuple:
    """从单个 normalized quantity 项中提取数值、单位文本、原始文本。"""
    unit_text = ""
    unit_raw_text = ""
    num_value = None
    value_raw_text = ""

    if q_item:
        unit_norm = q_item.get("unit") or {}
        unit_norm_list = unit_norm.get("normalized") or []
        if unit_norm_list:
            unit_text = unit_norm_list[0].get("text", "")
            unit_raw_text = unit_norm_list[0].get("raw_text", "")

        val_norm = q_item.get("value") or {}
        val_norm_inner = val_norm.get("normalized") or {}
        num_value = val_norm_inner.get("numeric_value")
        value_raw_text = val_norm.get("text", "")

    return num_value, unit_text, value_raw_text, unit_raw_text


def extract_quantities(text: str) -> list[dict]:
    """
    输入一段文本，返回结构化的数值提取结果列表。
    当 statement_type 为 list 时，将每个列表元素展开为独立的结果卡片。
    """
    qn = _get_quinex()
    results = qn(text)

    parsed = []

    for item in results:
        claim = _safe(item.get("claim"))
        qualifiers = _safe(item.get("qualifiers"))

        q = _safe(claim.get("quantity"))
        normalized = _safe(q.get("normalized"))

        statement_type = normalized.get("type")
        individual = normalized.get("individual_quantities") or {}
        norm_list = individual.get("normalized") or []

        entity_d = _safe(claim.get("entity"))
        property_d = _safe(claim.get("property"))
        entity_text = entity_d.get("text", "")
        prop_text = property_d.get("text", "")
        measurement_type = f"{entity_text} {prop_text}".strip()

        spatial_scope_d = _safe(qualifiers.get("spatial_scope"))
        temporal_scope_d = _safe(qualifiers.get("temporal_scope"))
        method_d = _safe(qualifiers.get("method"))
        qualifier_d = _safe(qualifiers.get("qualifier"))

        if statement_type == "list" and norm_list:
            # 列表类型：每个元素展开为独立结果
            for q_item in norm_list:
                num_value, unit_text, value_raw_text, unit_raw_text = _extract_norm_fields(q_item)
                # 拼接 individual raw_value（数值 + 单位）
                if value_raw_text and unit_raw_text:
                    individual_raw = f"{value_raw_text} {unit_raw_text}".strip()
                elif value_raw_text:
                    individual_raw = value_raw_text
                elif unit_raw_text:
                    individual_raw = unit_raw_text
                else:
                    individual_raw = ""

                parsed.append({
                    "raw_value": individual_raw,
                    "normalized_value": num_value,
                    "normalized_unit": unit_text,
                    "is_range": False,
                    "is_uncertainty": False,
                    "entity": entity_text,
                    "property": prop_text,
                    "measurement_type": measurement_type,
                    "spatial_scope": spatial_scope_d.get("text"),
                    "temporal_scope": temporal_scope_d.get("text"),
                    "determination_method": method_d.get("text"),
                    "qualifier": qualifier_d.get("text"),
                    "statement_type": statement_type,
                })
        else:
            # 单数量 / range 等类型：取第一个元素
            first_q = norm_list[0] if norm_list else {}
            num_value, unit_text, _, _ = _extract_norm_fields(first_q)

            parsed.append({
                "raw_value": q.get("text", ""),
                "normalized_value": num_value,
                "normalized_unit": unit_text,
                "is_range": statement_type == "quantity_range",
                "is_uncertainty": False,
                "entity": entity_text,
                "property": prop_text,
                "measurement_type": measurement_type,
                "spatial_scope": spatial_scope_d.get("text"),
                "temporal_scope": temporal_scope_d.get("text"),
                "determination_method": method_d.get("text"),
                "qualifier": qualifier_d.get("text"),
                "statement_type": statement_type,
            })

    return parsed

"""Language-specific candidates with original-text evidence."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import re
import subprocess
import unicodedata
from duration_units import MS_PER_UNIT

ROOT = Path(__file__).resolve().parent
UIE_PYTHON = ROOT.parent / ".venv-uie" / "Scripts" / "python.exe"
MAX_CANDIDATES = 100
NUMBER = re.compile(
    r"(?<![a-zA-Z0-9０-９_.])[-+＋−－]?(?:[0-9０-９]{1,3}(?:,[0-9０-９]{3})+|[0-9０-９]+)"
    r"(?:[.．][0-9０-９]+)?(?:[eE][-+＋−－]?[0-9０-９]+)?(?![0-9０-９.．])"
)
UNIT = re.compile(
    r"[ \t]*(?P<unit>\(N[·.]mm\)/mm|N[·.]mm/mm|mAh/g|mAh/cm[²2]|mA/cm[²2]|"
    r"mS/cm|g/cm[³3]|mm/s|m/s|L/h|mg/L|mmol/L|μmol/L|mg/mL|"
    r"MPa|GPa|kPa|Pa|kHz|MHz|GHz|Hz|μm|nm|mm|cm|mL|μL|mg|kg|"
    r"Gbps|Mbps|Kbps|TPS|QPS|GiB|MiB|KiB|GB|MB|KB|ms|μs|ns|min|"
    r"°C|℃|°|％|%|个百分点|百分点|小时|分钟|纳秒|微秒|毫秒|秒|次|倍|度|mol|m|g|s|h|L|V|A|C)"
    r"(?![A-Za-z0-9²³/])"
)
SENTENCE = re.compile(r"[^。！？；\n]+[。！？；]?")
RESULT_CUE = re.compile(r"(?P<label>.+?)(?:约为|达到|测得|等于|为)\s*$")
COMPLEX = re.compile(r"±|[~～–—]|[0-9０-９]\s*(?:至|到|-)\s*[0-9０-９]|[×x]\s*10")
UNIT_ALIASES = {"纳秒": "ns", "微秒": "μs", "毫秒": "ms", "秒": "s", "分钟": "min", "小时": "h", "个百分点": "百分点"}


class ExtractorUnavailable(RuntimeError):
    pass


def run_uie(texts):
    if not UIE_PYTHON.is_file():
        raise ExtractorUnavailable("未配置中文提取环境，请检查本地安装。")
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    env.pop("PYTHONPATH", None)
    for name in ("DASHSCOPE_API_KEY", "BAILIAN_API_KEY", "API_KEY"):
        env.pop(name, None)
    try:
        result = subprocess.run(
            [str(UIE_PYTHON), str(ROOT / "uie_worker.py")],
            input=json.dumps({"texts": texts}, ensure_ascii=False),
            capture_output=True, encoding="utf-8", env=env, timeout=130,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode != 0:
            raise ExtractorUnavailable("中文提取未能运行，请检查本地依赖及模型权重。")
        data = json.loads(result.stdout)
        if not isinstance(data, list) or len(data) != len(texts) or not all(
                isinstance(item, dict) for item in data):
            raise ValueError("Unexpected UIE output")
        return data
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        raise ExtractorUnavailable("中文提取响应无效或超时。") from exc


def extract_candidates(texts, language, *, hybrid=True):
    if language == "en":
        from quinex_test import extract_quantities

        return [dict(items=extract_quantities(text), extractor="Quinex") for text in texts]
    if language != "zh":
        raise ValueError("请选择中文或英文。")
    return [adapt_chinese(text, predictions, hybrid=hybrid)
            for text, predictions in zip(texts, run_uie(texts))]


def adapt_chinese(text, predictions, *, hybrid=True):
    spans = []
    for label, entries in predictions.items():
        for entry in entries:
            start, end = entry.get("start"), entry.get("end")
            if (type(start) is int and type(end) is int and 0 <= start < end <= len(text)
                    and text[start:end] == entry.get("text")):
                spans.append((start, end, label, round(float(entry["probability"]), 4)))
    items = []
    for sentence in SENTENCE.finditer(text):
        found = list(NUMBER.finditer(sentence.group()))
        complex_value = bool(COMPLEX.search(sentence.group()))
        for token in found:
            start, number_end = sentence.start() + token.start(), sentence.start() + token.end()
            supporting = [(label, probability) for left, right, label, probability in spans
                          if left <= start and number_end <= right]
            if not hybrid and not supporting:
                continue
            number = unicodedata.normalize("NFKC", token.group()).replace(",", "").replace("−", "-")
            value = float(number)
            if not math.isfinite(value):
                continue
            unit_match = UNIT.match(text, number_end, sentence.end())
            end = unit_match.end() if unit_match else number_end
            unit = unicodedata.normalize("NFKC", unit_match["unit"]) if unit_match else ""
            unit = UNIT_ALIASES.get(unit, unit)
            if unit in MS_PER_UNIT and re.match(r"[ \t]*[·⋅*/／^²³⁻]", text[end:sentence.end()]):
                unit = ""  # A prefix of a compound unit is not a scalar duration.
            cue = RESULT_CUE.fullmatch(sentence.group()[:token.start()].strip())
            # This narrow local lane pairs only single scalar statements with identical wording.
            signature = None
            prop = ""
            if len(found) == 1 and cue and unit and not complex_value:
                prop = cue["label"].split("的")[-1].strip("，、： ")
                signature = re.sub(r"\s+", "", text[sentence.start():start] + "{value}"
                                   + ("{duration}" if unit in MS_PER_UNIT else unit)
                                   + text[end:sentence.end()]).rstrip("。！？；")
            items.append({
                "raw_value": text[start:end], "normalized_value": value, "normalized_unit": unit,
                "start": start, "end": end, "number_end": number_end,
                "evidence": sentence.group().strip(), "property": prop, "local_signature": signature,
                "statement_type": "single_quantity" if not complex_value else "complex",
                "candidate_source": "uie" if supporting else "rule",
                "uie_labels": sorted({label for label, _ in supporting}),
                "uie_probability": max((prob for _, prob in supporting), default=None),
                "source_value_locked": True,
            })
    if len(items) > MAX_CANDIDATES:
        raise ValueError("候选数值过多，请缩短到一个摘要或结果段落。")
    return {"items": items, "extractor": "PaddleNLP UIE", "model": "uie-nano",
            "uie_count": sum(item["candidate_source"] == "uie" for item in items),
            "rule_count": sum(item["candidate_source"] == "rule" for item in items),
            "uie_span_count": len(spans)}

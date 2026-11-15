"""Flask 后端 — 提供 /api/extract 接口，调用 Quinex 进行数值提取"""
import sys
import io
import os
import locale

# --- 强制全局 UTF-8 编码（解决 Windows GBK 问题） ---
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")
os.environ["PYTHONIOENCODING"] = "utf-8"
os.environ["PYTHONUTF8"] = "1"
locale.setlocale(locale.LC_ALL, "")

# --- Patch Jinja2 FileSystemLoader，确保模板以 UTF-8 读取 ---
from jinja2 import FileSystemLoader
_orig = FileSystemLoader.get_source
def _utf8_get_source(self, environment, template):
    source, filename, uptodate = _orig(self, environment, template)
    if isinstance(source, bytes):
        try:
            source = source.decode("utf-8")
        except UnicodeDecodeError:
            source = source.decode("gbk", errors="replace")
    return source, filename, uptodate
FileSystemLoader.get_source = _utf8_get_source

from flask import Flask, render_template, request, jsonify
from candidate_extractors import ExtractorUnavailable, extract_candidates
from numeric_pipeline import compare_texts

app = Flask(__name__, template_folder="templates")


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/extract", methods=["POST"])
def extract():
    data = request.get_json(silent=True)
    text = data.get("text", "") if isinstance(data, dict) else ""
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 6000:
        return jsonify({"success": False, "error": "请输入 1–6000 字符的文本。"}), 400
    try:
        extraction = extract_candidates([text.strip()], data.get("language", "en"))[0]
        results = extraction.pop("items")
        return jsonify(success=True, data=results, count=len(results), extraction=extraction)
    except (ValueError, ExtractorUnavailable) as exc:
        return jsonify(success=False, error=str(exc)), 503 if isinstance(exc, ExtractorUnavailable) else 400


@app.route("/api/compare", methods=["POST"])
def compare():
    try:
        return jsonify(compare_texts(request.get_json(silent=True)))
    except (ValueError, ExtractorUnavailable) as exc:
        return jsonify(success=False, error=str(exc)), 503 if isinstance(exc, ExtractorUnavailable) else 400


@app.route("/api/llm-status", methods=["GET"])
def llm_status():
    """Report whether the running Flask process can see the LLM config."""
    return jsonify({
        "has_dashscope_key": bool(os.getenv("DASHSCOPE_API_KEY")),
        "model": os.getenv("BAILIAN_MODEL", "qwen-plus"),
    })


@app.route("/api/debug-raw", methods=["POST"])
def debug_raw():
    """临时调试接口：打印 quinex 原始返回结构"""
    data = request.get_json(silent=True) or {}
    text = data.get("text", "")
    if not text:
        return jsonify({"error": "请输入文本"}), 400
    try:
        from quinex_test import _get_quinex

        qn = _get_quinex()
        raw = qn(text)
        return jsonify({"raw": raw})
    except Exception as e:
        import traceback
        return jsonify({"error": str(e), "trace": traceback.format_exc()}), 500


if __name__ == "__main__":
    app.run(debug=True, port=5000, use_reloader=False)

"""Run locally with installed release assets. No network or user manuscript required."""
import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from docx import Document

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

SAMPLES = {
    "zh": ["关键词：时间序列；异常检测；神经网络", "第一章 绪论",
           "本文利用深度神经网络对时间序列进行异常检测。时间序列预测模型结合注意力机制提取特征。",
           "实验采用时间序列预测模型识别运维日志中的异常。深度神经网络根据时间序列的上下文预测异常。"],
    "en": ["Keywords: anomaly detection; neural networks", "Introduction",
           "We propose a recurrent neural network for anomaly detection in time series.",
           "Recurrent neural networks extract temporal features. The recurrent neural network predicts anomalies."],
}


def check(language):
    from services.term_detector import detect_terms_from_file
    with TemporaryDirectory() as folder:
        path = Path(folder) / "sample.docx"
        doc = Document()
        for paragraph in SAMPLES[language]:
            doc.add_paragraph(paragraph)
        doc.save(path)
        result = detect_terms_from_file(str(path))
    assert result["success"], result
    data = result["data"]
    json.dumps(result, allow_nan=False)
    print(json.dumps({"language": data["language"], "candidates": data["total_terms"],
                      "ner": data.get("sner_terms", data.get("scibert_terms", []))[:4],
                      "runtime": data["runtime"]}, ensure_ascii=False), flush=True)
    assert data["language"] == language
    assert data["total_terms"] == len(data["all_candidate_terms"]) > 0
    assert data["runtime"]["degraded"] is False
    assert data.get("sner_terms" if language == "zh" else "scibert_terms")
    assert isinstance(data["similar_pairs"], list)
    if language == "en":
        assert data["term_variants"] and data["runtime"]["variant_similarity"] == "minilm_and_lexical"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("language", choices=SAMPLES)
    check(parser.parse_args().language)

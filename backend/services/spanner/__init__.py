# encoding: utf-8
"""SpanNER 中文术语检测模块封装

提供惰性单例加载的 ChineseTermDetector，供 term_detector 分流调用。
模型权重缺失时 S+NER 自动降级禁用，启发式 + IC-Value 统计通道仍可用。
"""
import os
import logging

logger = logging.getLogger(__name__)

_MODULE_DIR = os.path.dirname(os.path.abspath(__file__))
_SNER_CKPT = os.path.join(_MODULE_DIR, "sner_terms.ckpt")
_SNER_BERT_DIR = os.path.join(_MODULE_DIR, "roberta-cnki-mlm")
_IDF_DICT = os.path.join(_MODULE_DIR, "computer_science_idf.json")
_STOPWORDS = os.path.join(_MODULE_DIR, "stopwords.txt")
_TEXT2VEC_DIR = os.path.join(_MODULE_DIR, "text2vec-base-chinese")

_detector = None


def get_chinese_term_detector():
    """获取中文术语检测器单例（线程内惰性初始化）"""
    global _detector
    if _detector is None:
        from services.spanner.chinese_term_detector import ChineseTermDetector
        # sner_bert_dir 只有当 safetensors 已下载时才传入（WSD 消歧需要完整模型）
        bert_dir = _SNER_BERT_DIR if os.path.exists(
            os.path.join(_SNER_BERT_DIR, "model.safetensors")) else None
        ckpt = _SNER_CKPT if os.path.exists(_SNER_CKPT) else None
        _detector = ChineseTermDetector(
            sner_bert_dir=bert_dir or "roberta-cnki-mlm",
            sner_ckpt_path=ckpt,
            text2vec_model_dir=_TEXT2VEC_DIR if os.path.isdir(_TEXT2VEC_DIR) else None,
            idf_dict_path=_IDF_DICT if os.path.exists(_IDF_DICT) else "computer_science_idf.json",
            stopwords_path=_STOPWORDS if os.path.exists(_STOPWORDS) else "stopwords.txt",
        )
        if ckpt is None:
            logger.warning("S+NER 权重 (sner_terms.ckpt) 不存在，深度学习通道已禁用，"
                           "仅使用关键词/引号/IC-Value 统计通道")
    return _detector


def detect_chinese_terms(docx_path: str) -> dict:
    """便捷函数：对中文 docx 论文执行术语检测"""
    detector = get_chinese_term_detector()
    return detector.detect_terms(docx_path)

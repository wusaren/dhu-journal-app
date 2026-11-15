"""Serializable capability evidence, not a claim of detector accuracy."""


def build_runtime_status(spacy_loaded, scibert_loaded, similarity_method, scibert_failed=False):
    warnings = []
    if not spacy_loaded:
        warnings.append('未加载 SpaCy 英文模型，词性过滤与词形归一能力受限。')
    if not scibert_loaded or scibert_failed:
        warnings.append('本次未完成 SciBERT 科学术语提取。')
    if similarity_method == 'edit_distance':
        warnings.append('相似术语仅按编辑距离比较，未使用语义相似度；相似不代表使用错误。')
    elif similarity_method == 'not_run':
        warnings.append('候选术语不足两个，未执行相似术语比较。')
    return {'spacy_english_loaded': bool(spacy_loaded), 'scibert_loaded': bool(scibert_loaded),
            'scibert_extraction_completed': bool(scibert_loaded and not scibert_failed),
            'similarity_method': similarity_method,
            'degraded': not spacy_loaded or not scibert_loaded or scibert_failed or similarity_method == 'edit_distance',
            'warnings': warnings}

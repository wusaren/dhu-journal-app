"""Small, source-derived observations shared by execution and session memory."""


def summarize_terms(data):
    pairs = data.get("similar_pairs") or []
    new_terms = data.get("new_terms") or []
    severity_counts = {}
    for pair in pairs:
        level = pair.get("severity") if isinstance(pair, dict) else None
        level = level if level in {"high", "medium", "low"} else "unspecified"
        severity_counts[level] = severity_counts.get(level, 0) + 1
    result = {"total_terms": data.get("total_terms", 0), "new_term_count": len(new_terms),
            "similar_pair_count": len(pairs), "new_terms": new_terms[:8], "similar_pairs": pairs[:8],
            "similar_pairs_truncated": len(pairs) > 8, "severity_counts": severity_counts}
    runtime = data.get('runtime')
    if isinstance(runtime, dict):
        result['runtime'] = runtime
    else:
        result['runtime'] = {'status': 'unknown', 'warnings': ['历史结果未记录运行模式，不能确认是否使用完整算法。']}
    return result

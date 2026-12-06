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
        if runtime.get('new_term_detection_supported') is False:
            result['new_term_count'] = None
    else:
        result['runtime'] = {'status': 'unknown', 'warnings': ['历史结果未记录运行模式，不能确认是否使用完整算法。']}
    return result


def document_observation(data):
    """Summarize document checks without sending full headings, paragraphs or tables to the model."""
    if 'knowledge_structure' in data:
        match = data.get('knowledge_structure') or {}
        return {'overview': match.get('message') or '本轮没有可用的整体结构结论。',
                'references': [r['title'] + ('（'+r['scope_label']+'）' if r.get('scope_label') else '')
                               for r in match.get('references', [])[:3]],
                'findings': match.get('findings', [])[:3], 'directory_state': data.get('state'),
                'directory_summary': data.get('summary') or {}}
    if 'comparison' in data or 'table_comparison' in data:
        prose = (data.get('comparison') or {}).get('summary') or {}
        table = (data.get('table_comparison') or {}).get('summary') or {}
        message = f"段落配对 {prose.get('matched', 0)} 项，表格配对 {table.get('matched', 0)} 项。未配对不代表一致。"
        return {'overview': message, 'paragraph_counts': prose, 'table_counts': table}
    return {}

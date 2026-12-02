"""Research-output labels describe retrieval intent, not mandatory chapter templates."""

OUTCOME_LABELS = {'unspecified': '尚未确定', 'application': '应用为主', 'algorithm': '算法研究为主', 'hybrid': '算法与应用结合'}


def outcome_type(value):
    if not isinstance(value, str) or value not in OUTCOME_LABELS:
        raise ValueError('请选择有效的论文成果形式。')
    return value

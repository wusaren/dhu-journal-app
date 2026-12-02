"""Small real-model probe. Counts candidate recall, not document-level accuracy."""
from collections import Counter
import json
import time

from candidate_extractors import adapt_chinese, run_uie

CASES = [
    ("摘要", "样品甲的拉伸强度为 450.0 MPa。\n样品甲的弹性模量为 72 GPa。\n样品甲的断裂伸长率为 12.50%。",
     ["450.0", "72", "12.50"]),
    ("正文", "样品甲的拉伸强度为 462.5 MPa。\n样品甲的弹性模量为 72 GPa。\n样品甲的断裂伸长率为 12.51%。",
     ["462.5", "72", "12.51"]),
    ("条件与结果", "在温度为 25 ℃ 的条件下，溶液浓度为 0.15 mg/L，检出率为 96.4%。",
     ["25", "0.15", "96.4"]),
    ("列表", "对照组、处理甲和处理乙的检出率分别为 82.1%、87.5% 和 91.2%。",
     ["82.1", "87.5", "91.2"]),
    ("图号", "图 2 显示，反应时间为 15 秒，最大电流为 0.45 A。",
     ["15", "0.45"]),
    ("复合单位", "电极的首次放电容量为 152.4 mAh/g，循环后容量为 120.9 mAh/g。",
     ["152.4", "120.9"]),
    ("科学记数法和负数", "频率由 1.2e3 Hz 调整为 2.4e3 Hz，峰值温度为 −5.2 ℃。",
     ["1.2e3", "2.4e3", "−5.2"]),
    ("不确定度", "样品 Z3 的结果为 2.0 ± 0.1 mg/L。",
     ["2.0", "0.1"]),
    ("未列入指标提示", "图 3 记录的样品甲的回收率为 91.8%。", ["91.8"]),
]


def main():
    start = time.perf_counter()
    predictions = run_uie([text for _, text, _ in CASES])
    rows = []
    for (name, text, expected), output in zip(CASES, predictions):
        gold = Counter(expected)
        uie = adapt_chinese(text, output, hybrid=False)["items"]
        hybrid = adapt_chinese(text, output)["items"]
        observed = [Counter(text[row["start"]:row["number_end"]] for row in candidates)
                    for candidates in (uie, hybrid)]
        rows.append({"case": name, "gold": expected, "uie_hits": sum((gold & observed[0]).values()),
                     "hybrid_hits": sum((gold & observed[1]).values()),
                     "uie_missed": list((gold - observed[0]).elements()),
                     "extra_candidates": list((observed[1] - gold).elements())})
    print(json.dumps({"model": "uie-nano", "synthetic_only": True,
                      "gold_count": sum(len(row["gold"]) for row in rows),
                      "uie_hits": sum(row["uie_hits"] for row in rows),
                      "hybrid_hits": sum(row["hybrid_hits"] for row in rows),
                      "elapsed_seconds": round(time.perf_counter() - start, 2),
                      "cases": rows}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

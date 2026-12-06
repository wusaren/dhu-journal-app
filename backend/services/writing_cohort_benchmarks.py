"""Frozen v1 local observations. PDF pages include cover, contents and end matter."""
from statistics import median


# (PDF pages, references listed in Chinese, references listed in English).
# Descending roster score; source details and counting conventions in docs/writing-cohort-benchmarks.md.
SAMPLES_V1 = {
    'algorithm': ((53, 7, 45), (50, 14, 6), (54, 13, 8)),
    'application': ((65, 0, 75), (87, 2, 18), (67, 5, 15)),
    'hybrid': ((90, 8, 26), (61, 3, 23), (47, 12, 8)),
}


def cohort_benchmarks(outcome):
    groups = SAMPLES_V1 if not outcome or outcome == 'unspecified' else {outcome: SAMPLES_V1[outcome]}
    summaries = []
    for label, rows in groups.items():
        totals = [zh + en for _, zh, en in rows]
        lengths = [pages for pages, _, _ in rows]
        pages, zh, en = min(rows, key=lambda r: (abs(r[1]+r[2]-median(totals)), abs(r[0]-median(lengths))))
        summaries.append({'outcome': label, 'pages': [min(lengths), max(lengths)], 'references': [min(totals), max(totals)],
                          'example': {'pages': pages, 'total': zh+en, 'zh': zh, 'en': en}})
    return {'version': 1, 'samples_per_type': 3, 'groups': summaries}

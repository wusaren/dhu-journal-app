"""Curated regression cases on installed catalog metadata and read-only school clauses.

No production app, MySQL, private uploads, CAJ body reads or model calls.
These hand-selected cases are a regression check, not a general relevance benchmark.
"""

import argparse
import hashlib
import json
from pathlib import Path
import sys
from uuid import uuid4

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from flask import Flask
from agent.knowledge_search import DEFAULT_ROOT as SCHOOL_ROOT
from services.knowledge_papers import DEFAULT_ROOT as PAPER_ROOT, PaperResources
from services.writing_requirements import empty_fields
from services.writing_resource_matches import match_writing_resources


def cases():
    return [
        dict(name='specific_segmentation', direction='语义分割', discipline='电子信息', papers=['wangyicong']),
        dict(name='off_topic_same_discipline', direction='古代诗词意象', discipline='电子信息', papers=[]),
        dict(name='unavailable_privacy_topic', direction='数据隐私', discipline='电子信息', papers=[]),
        dict(name='large_model_not_any_model', direction='大模型', discipline='电子信息', papers=['huangjiacui']),
        dict(name='robot_grasping', direction='机器人抓取', discipline='控制科学与工程', papers=['lianghaotian']),
        dict(name='grasping_catalogs', direction='抓取', papers=['lianghaotian', 'huangjiacui']),
        dict(name='point_cloud', title='三维点云降采样', discipline='电子信息', papers=['zhouzhaoyi']),
        dict(name='backdoor', direction='后门攻击', discipline='电子信息', papers=['lidenghui']),
        dict(name='operation_metrics', direction='运维指标预测', discipline='电子信息', papers=['shenzijian']),
        dict(name='medical_multimodal', direction='多模态肿瘤诊断', discipline='计算机技术', first='zhenghanyao'),
        dict(name='only_discipline', discipline='电子信息', count=7),
        dict(name='no_content', count=0),
        dict(name='generic_words', title='基于模型的系统设计与分析', count=0),
        dict(name='abstract_clause', requirements='中文摘要字数', clause='中文摘要'),
        dict(name='references_clause', requirements='参考文献格式', clause='参考文献'),
        dict(name='topic_and_clause', direction='语义分割', discipline='电子信息', requirements='中文摘要字数',
             papers=['wangyicong'], clause='中文摘要'),
    ]


def evaluate(app):
    reports = []
    with app.app_context():
        for case in cases():
            fields = {**empty_fields(), **{key: case[key] for key in empty_fields() if key in case}}
            data = match_writing_resources('offline-evaluation', fields, {'papers': 1, 'standards': 1}, 20)
            papers = data['groups']['papers']['items']
            ids = [item['resource']['id'].removeprefix('dhu-master-2025-') for item in papers]
            clauses = [excerpt for item in data['groups']['standards']['items'] for excerpt in item['excerpts']]
            checks = []
            if 'papers' in case:
                checks.append(set(ids) == set(case['papers']))
            if 'first' in case:
                checks.append(bool(ids) and ids[0] == case['first'])
            if 'count' in case:
                checks.append(len(ids) == case['count'])
            if 'clause' in case:
                checks.append(any(case['clause'] in excerpt['section'] + excerpt['excerpt'] for excerpt in clauses))
            reports.append(dict(name=case['name'], fields=fields, passed=all(checks), expected={
                key: case[key] for key in ('papers', 'first', 'count', 'clause') if key in case},
                status=data['status'], paper_match_mode=data.get('paper_match_mode'),
                paper_ids=ids, paper_titles=[item['resource']['title'] for item in papers],
                clauses=[{'citation_id': row['citation_id'], 'title': row['title'], 'section': row['section']} for row in clauses]))
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--label', choices=('before', 'after'), default='after')
    parser.add_argument('--allow-failures', action='store_true')
    args = parser.parse_args()
    manifest, index = PAPER_ROOT / 'resources.json', SCHOOL_ROOT / 'index.sqlite3'
    if not manifest.is_file() or not index.is_file():
        raise RuntimeError('Install the real paper catalog and school index before running this optional check.')
    fingerprints = {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in (manifest, index)}
    output = BACKEND / 'temp' / ('writing_relevance_' + args.label + '_' + uuid4().hex[:8])
    output.mkdir(parents=True)
    app = Flask(__name__)
    app.config.update(KNOWLEDGE_CATALOG_DB=str(output / 'empty_catalog.sqlite3'),
                      KNOWLEDGE_PAPER_DIR=str(PAPER_ROOT), AGENT_KNOWLEDGE_DIR=str(SCHOOL_ROOT))
    reports = evaluate(app)
    unchanged = all(hashlib.sha256(Path(path).read_bytes()).hexdigest() == digest for path, digest in fingerprints.items())
    assert unchanged, 'Source metadata/index must remain unchanged'
    result = dict(label=args.label, cases=reports, passed=sum(row['passed'] for row in reports), total=len(reports),
        installed_papers=len(PaperResources().resources()), source_sha256=fingerprints, source_files_unchanged=unchanged,
        model_calls=0, caj_body_reads=0, private_uploads_included=False, production_mysql_used=False,
        note='Hand-selected regression cases, not a general relevance benchmark.')
    (output / 'evaluation.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(dict(passed=result['passed'], total=result['total'], failed=[row['name'] for row in reports if not row['passed']],
                         output=str(output)), ensure_ascii=False))
    if result['passed'] != result['total'] and not args.allow_failures:
        raise SystemExit(1)


if __name__ == '__main__':
    main()

"""Install reviewed local sources; never calls a model or changes detector rules."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.knowledge_ingest import read_blocks
from agent.knowledge_search import DEFAULT_ROOT, install_documents


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--review-manifest', required=True, type=Path)
    parser.add_argument('--output', type=Path, default=DEFAULT_ROOT)
    parser.add_argument('--replace', action='store_true')
    args = parser.parse_args()
    reviewed = json.loads(args.review_manifest.read_text(encoding='utf-8-sig'))
    documents = []
    for item in reviewed:
        path = Path(item['source'])
        asset = path.read_bytes()
        digest = hashlib.sha256(asset).hexdigest()
        if digest != item['sha256'] or not item.get('unchanged'):
            raise ValueError('Source changed since local review: ' + path.name)
        template = path.suffix.lower() == '.doc'
        normalized = Path(item['converted']) if template else path
        if template and not normalized.is_relative_to(args.review_manifest.resolve().parent):
            raise ValueError('Converted inspection copy must be next to the review manifest.')
        metadata = {
            'id': 'school-template' if template else 'school-requirements',
            'title': '东华大学研究生论文格式模板' if template else '东华大学关于研究生学位论文格式的统一要求（修订）',
            'category': 'templates' if template else 'standards',
            'kind': 'school_template' if template else 'writing_standard',
            'kind_name': '学校论文模板' if template else '论文写作规范',
            'source': '东华大学研究生论文格式模板' if template else '东华大学研究生院（据文件正文）',
            'version': '发布版本未注明' if template else '正文注明自2022-09-01起执行',
            'scope': '东华大学研究生；封面示例为专业学位博士/硕士，具体适用版本待确认' if template else '东华大学研究生博士、硕士；学科特殊要求以原文条件为准',
            'description': '本地全文索引；与另一份资料的适用版本和优先关系待确认；未接入检测规则。',
            'filename': path.name, 'size': len(asset), 'sha256': digest,
            'created_at': datetime.now(timezone.utc).isoformat(),
        }
        documents.append({'metadata': metadata, 'asset': asset,
                          'blocks': read_blocks(normalized, 'template' if template else 'requirements')})
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError('Source changed during extraction.')
    if len(documents) != 2 or {doc['metadata']['id'] for doc in documents} != {'school-template', 'school-requirements'}:
        raise ValueError('Expected the two reviewed school sources.')
    print(json.dumps(install_documents(args.output, documents, args.replace), ensure_ascii=False))


if __name__ == '__main__':
    main()

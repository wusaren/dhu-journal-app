"""Materialize the paired synthetic manuscripts used by the browser acceptance."""
import json
from pathlib import Path
import sys
from docx import Document

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.test_structure_semantic_review import example_document


def main(destination):
    destination.mkdir(parents=True, exist_ok=False)
    manifest = {}
    for key, name, measured in [('measured','运维告警平台_含误报率对比',True), ('missing','运维告警平台_仅预测误差与耗时',False)]:
        path = destination / (name + '.docx')
        example_document(measured).save(path)
        manifest[key] = {'file': path.name, 'paragraphs':[p.text for p in Document(path).paragraphs]}
    a, b = (x['paragraphs'] for x in manifest.values())
    assert len(a) == len(b) and [i for i, pair in enumerate(zip(a,b),1) if pair[0] != pair[1]] == [14]
    (destination / 'sources.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main(Path(sys.argv[1]))

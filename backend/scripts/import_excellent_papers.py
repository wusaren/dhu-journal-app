"""Archive a reviewed public thesis catalog and local CAJ originals without changing detectors."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.knowledge_papers import DEFAULT_ROOT, install_paper_resources


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-dir', required=True, type=Path)
    parser.add_argument('--manifest', type=Path, default=Path(__file__).parent / 'data/dhu_masters_2025.json')
    parser.add_argument('--output', type=Path, default=DEFAULT_ROOT)
    parser.add_argument('--replace', action='store_true')
    args = parser.parse_args()
    result = install_paper_resources(args.output, args.source_dir,
        json.loads(args.manifest.read_text(encoding='utf-8-sig')), args.replace)
    print(json.dumps({'changed': result['changed'], 'count': len(result['resources']),
        'content_index': 'catalog_only', 'resources': result['resources']}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

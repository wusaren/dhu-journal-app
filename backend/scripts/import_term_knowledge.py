"""Import user-provided corpus resources locally, without model/detector calls."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.knowledge_terms import DEFAULT_ROOT, install_term_resources


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--idf', required=True, type=Path)
    parser.add_argument('--stopwords', required=True, type=Path)
    parser.add_argument('--output', type=Path, default=DEFAULT_ROOT)
    parser.add_argument('--replace', action='store_true')
    args = parser.parse_args()
    result = install_term_resources(args.output, args.idf, args.stopwords, args.replace)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

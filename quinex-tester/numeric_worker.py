"""Local JSON process entrypoint, shared with the standalone prototype."""
from contextlib import redirect_stdout
import json
import sys

from candidate_extractors import ExtractorUnavailable
from numeric_pipeline import compare_texts


if __name__ == "__main__":
    try:
        with redirect_stdout(sys.stderr):
            result = compare_texts(json.load(sys.stdin))
    except (ValueError, ExtractorUnavailable) as exc:
        result = {"success": False, "message": str(exc),
                  "status": 503 if isinstance(exc, ExtractorUnavailable) else 400}
    except Exception:
        result = {"success": False, "message": "数值检测未能完成，请检查本地检测环境。", "status": 503}
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))

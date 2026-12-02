"""Inspect local term-detector dependencies without installing or downloading anything."""

import argparse
import importlib.util
import importlib.metadata
import json
from pathlib import Path
import sys

BACKEND = Path(__file__).resolve().parents[1]


def inspect_runtime(probe=False):
    packages = {}
    for module, distribution in [("docx", "python-docx"), ("numpy", "numpy"), ("spacy", "spacy"),
                                  ("sklearn", "scikit-learn"), ("torch", "torch"), ("transformers", "transformers"),
                                  ("en_core_web_sm", "en-core-web-sm")]:
        try:
            present = importlib.util.find_spec(module) is not None
        except (ImportError, ValueError):
            present = False
        try:
            version = importlib.metadata.version(distribution)
        except importlib.metadata.PackageNotFoundError:
            version = None
        packages[module] = {"discoverable": present, "version": version}
    model = BACKEND / "services" / "scibert-NER-finetuned-improved"
    report = {"python": sys.executable, "python_version": sys.version.split()[0], "packages": packages,
              "model_assets": {"directory_exists": model.is_dir(), "config": (model / "config.json").is_file(),
                 "weights": (model / "pytorch_model.bin").is_file() or bool(list(model.glob("*.safetensors"))),
                 "tokenizer": (model / "tokenizer.json").is_file() or (model / "vocab.txt").is_file()},
              "probe_performed": probe, "model_weights_loaded": False,
              "limits": "Package presence is not proof that imports, the NLP model or inference work. No installation or download is performed."}
    if probe:
        sys.path.insert(0, str(BACKEND))
        try:
            from services import term_detector
            report["detector_runtime"] = {"spacy_english_loaded": bool(term_detector._spacy_available),
                                          "sklearn_imported": bool(term_detector._sklearn_available),
                                          "torch_transformers_imported": bool(term_detector._transformers_available)}
        except Exception as exc:
            report["import_error"] = {"type": type(exc).__name__, "message": str(exc)[:500]}
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe-imports", action="store_true", help="Import the detector; may load the local SpaCy model, never SciBERT weights.")
    args = parser.parse_args()
    print(json.dumps(inspect_runtime(args.probe_imports), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

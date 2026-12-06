"""Install the five pinned final-merge release assets without trusting LFS pointers."""
from hashlib import sha256
from pathlib import Path
import shutil
import subprocess

SERVICES = Path(__file__).resolve().parents[1] / "backend" / "services"
EN = ".term-models/scibert"
BASE = "https://github.com/wusaren/dhu-journal-app/releases/download/model-weights-v1/"
ASSETS = (
    ("computer_science_idf.json", "spanner/computer_science_idf.json", "1493b9eae4f57858c45a367dd0593502ab12f62027b9212f6212a74f0157d891"),
    ("roberta-cnki-mlm.model.safetensors", "spanner/roberta-cnki-mlm/model.safetensors", "06aeeba5435e57724c896ab4c8abca285e092f02244860f2696e23bc454eb954"),
    ("text2vec-base-chinese.model.safetensors", "spanner/text2vec-base-chinese/model.safetensors", "0c855515479137398ce4ea985628548d4e8ed8c5764656dac966d6a24f39e721"),
    ("scibert-NER-finetuned-improved.model.safetensors", EN + "/model.safetensors", "f607b0bb318b1085d55a964d28cc6d61bbc6f9f1330652762a88c890d1aff41c"),
    ("sner_terms.ckpt", "spanner/sner_terms.ckpt", "b853e7d224c6ba7fea4f3e0912f8ceb1cbfaa15c1eb139778d36db2819979888"),
)


def digest(path):
    h = sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 22), b""):
            h.update(block)
    return h.hexdigest()


if __name__ == "__main__":
    (SERVICES / EN).mkdir(parents=True, exist_ok=True)
    for name in ("config.json", "special_tokens_map.json", "tokenizer_config.json", "tokenizer.json", "vocab.txt"):
        shutil.copyfile(SERVICES / "scibert-NER-finetuned-improved" / name, SERVICES / EN / name)
    for name, dest, expected in ASSETS:
        path = SERVICES / dest
        if path.exists() and digest(path) == expected:
            print("Already verified:", name, flush=True)
            continue
        part = path.with_name(path.name + ".part")
        print("Downloading:", name, flush=True)
        subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location",
                        "--retry", "2", "--connect-timeout", "20", "--speed-limit", "1024",
                        "--speed-time", "45", "--continue-at", "-", "--output", str(part), BASE + name], check=True)
        if digest(part) != expected:
            raise ValueError(f"SHA-256 mismatch: {part}; not installed")
        part.replace(path)
        print("SHA-256 verified:", name, flush=True)
    # MiniLM is a Git LFS asset in the same donor commit, not part of the Release.
    name = "backend/services/all-MiniLM-L6-v2/model.safetensors"
    expected = "53aa51172d142c89d9012cce15ae4d6cc0ca6895895114379cacb4fab128d9db"
    root = SERVICES.parents[1]
    path = root / name
    if not path.exists() or digest(path) != expected:
        part = path.with_suffix(".part")
        pointer = f"version https://git-lfs.github.com/spec/v1\noid sha256:{expected}\nsize 90868376\n"
        with part.open("wb") as dest:
            subprocess.run(["git", "lfs", "smudge", "--", name], input=pointer.encode("ascii"),
                           stdout=dest, cwd=root, check=True)
        if digest(part) != expected:
            raise ValueError("MiniLM LFS checksum mismatch; not installed")
        part.replace(path)
    print("SHA-256 verified: English MiniLM")

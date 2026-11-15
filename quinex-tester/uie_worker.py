"""Run PaddleNLP in its own Windows CPU environment."""
from contextlib import redirect_stdout
import json
import os
from pathlib import Path
import sys

MODEL = "uie-nano"
SCHEMA = ["数值", "测量值", "强度", "弹性模量", "断裂伸长率", "检出率", "准确率",
          "容量", "温度", "时间", "浓度", "电压", "电流", "pH值", "频率", "流量", "距离"]


def extract(texts):
    with redirect_stdout(sys.stderr):
        from paddlenlp import Taskflow

        task = Taskflow("information_extraction", model=MODEL, schema=SCHEMA,
                        home_path=str(Path(__file__).resolve().parent / ".uie-cache"),
                        device_id=-1, num_threads=2, batch_size=8, max_seq_len=512,
                        position_prob=0.30)
        return task(texts)


if __name__ == "__main__":
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    payload = json.load(sys.stdin)
    texts = payload["texts"]
    if not isinstance(texts, list) or not 1 <= len(texts) <= 16 or any(
            not isinstance(value, str) or not 1 <= len(value) <= 6000 for value in texts):
        raise ValueError("Invalid UIE input")
    result = extract(texts)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))

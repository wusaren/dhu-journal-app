# 术语检测与结构演示

术语检测来自 `origin/final-merge` 的 `d40594bf`。学位论文单篇、助手工具和教务秘书批量检测调用同一个 DOCX 入口 `services.term_detector.detect_terms_from_file`。根据前 120 个段落的中文字符占比（超过 15%）分流，不根据文件名判断；双语稿件可能需要人工确认语言。

- 中文：关键词、IC-Value 与 SpanNER 召回并融合，中文句向量查可能的同义混用，RoBERTa 核对术语上下文。返回的是候选和复核线索，不是断言术语使用错误。中文算法不判定“新术语”。
- 英文：spaCy、C-value 与 SciBERT 提取候选；词形及包含关系产生变体，MiniLM 与词形相似度为变体排序。保留当前系统的新术语和相似对结果。旧报告无需重跑。
- 模型仅在本机执行。五个 Release 文件的固定哈希见安装脚本；英文 MiniLM 单独来自该分支的 Git LFS。不要把权重、真实论文或生成的报告提交到 Git。

本机已安装。需要在新环境复测时，用项目后端的 Python 安装兼容的 PyTorch（支持 `weights_only=True`）、Transformers、jieba、sentence-transformers，以及与 spaCy 匹配的 `en_core_web_sm`；Windows 启动器默认用 `.venv-backend`。在项目根目录运行：

```powershell
.\.venv-backend\Scripts\python.exe scripts/download_term_release.py
.\.venv-backend\Scripts\python.exe -X utf8 backend/tests/run_term_release_smoke.py zh
.\.venv-backend\Scripts\python.exe -X utf8 backend/tests/run_term_release_smoke.py en
```

两个冒烟用例各生成一个临时 DOCX，检查语言、真实 NER 输出、模型状态及报告 JSON 可序列化；不是检测准确率评测。

## 结构合理性演示

在“学位论文 → 论文检测”仅勾“结构合理性”，上传 `outputs/real-thesis-structure-demo/毕业论文_结论前置与小节重号_演示稿.docx`。不要提前更新 Word 目录。对照原稿可以演示：

1. 论文结构：第 4 章提前使用“全文总结与展望”，但第 5 章还在介绍系统。检查会提示结论后仍有研究主体，而不是规定必须写几章。
2. 编号：同一上级下，“数据集”和“评估指标”均用了 4.4.2。
3. 目录对照：83 个条目可定位，原稿没有不一致；演示稿恰有两处，分别是第 4 章标题、评估指标编号。

这三类现象均已通过本地规则实测，不依赖模型临场发挥。文件是演示改稿，不代表原论文有这些问题。

# 期刊稿件管理与格式检测系统（dhu-journal-app）

面向期刊编辑部的稿件管理 + 论文格式检测 + 术语检测系统，支持中文/英文论文。

- **后端**：Flask（Python 3.11）+ MySQL 8 + Redis（会话存储），端口 5000
- **前端**：Vue 3 + Vite + Element Plus，端口 5173（`front/dhu-Journal-app` 稿件管理端、`paper-format-checking-front` 格式检测操作端）
- **AI 能力**：minerU PDF 提取、论文格式检测与 Word 批注、英文术语检测（SciBERT）、中文术语检测（SpanNER）

---

## 一、环境要求

| 组件 | 版本要求 | 说明 |
|---|---|---|
| Python | 3.11 | 虚拟环境建议放在项目同级目录 `../journal_venv`（`start.bat` 默认引用该路径）|
| Node.js | 16+ | 前端构建 |
| MySQL | 8.x | 数据库名 `journal`，凭据配置在 `backend/.env` |
| Redis | 任意稳定版 | 后端登录会话存储（`SESSION_TYPE=redis`），必须先启动 |
| NVIDIA GPU | 可选 | 术语检测深度学习推理用（MX450 实测可用）；无 GPU 会回退 CPU，较慢 |

## 二、快速启动

```bat
:: 1. 后端依赖（torch 建议 CPU/GPU 版按需安装，requirements 里为 cu118 版）
D:\APPS\Python\python.exe -m venv D:\Apro\journal_venv
D:\Apro\journal_venv\Scripts\python.exe -m pip install -r backend/requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

:: 2. 前端依赖（两个前端都要装）
cd front/dhu-Journal-app && npm install && cd ../..
cd paper-format-checking-front && npm install && cd ..

:: 3. 确保 MySQL 已启动、journal 库存在、Redis 已启动
::    数据库表结构与代码模型不一致时，运行自动迁移（只加列不删改，安全）：
D:\Apro\journal_venv\Scripts\python.exe backend\auto_migrate.py

:: 4. 一键启动（后端 :5000 + 前端 :5173）
start.bat
```

手动启动：

```bat
:: 后端
cd /d backend
D:\Apro\journal_venv\Scripts\python.exe app.py

:: 前端（另开终端）
cd front/dhu-Journal-app
npm run dev
```

浏览器访问 `http://localhost:5173`，默认账号 `admin / admin123`（数据库 `users` 表）。

## 三、大模型权重文件（重要，仓库不含）

以下大文件**不随 git 仓库分发**（超过 GitHub 100MB 单文件限制 / LFS 免费配额，已加入 `.gitignore`），统一存放在本仓库的 **[Releases · model-weights](https://github.com/wusaren/dhu-journal-app/releases/tag/model-weights-v1)** 页面。

**缺失这些文件时系统仍能启动**，对应功能自动降级（如术语检测的深度学习通道禁用、格式检测照常）。

| 下载文件名 | 大小 | 用途 | 放置路径（下载后改名/放对位置） |
|---|---|---|---|
| `scibert-NER-finetuned-improved.model.safetensors` | 437MB | **英文术语检测**：SciBERT 科学命名实体识别模型权重 | `backend/services/scibert-NER-finetuned-improved/model.safetensors` |
| `sner_terms.ckpt` | 1.2GB | **中文术语检测**：SpanNER S+NER 深度学习抽取模型（RoBERTa span prediction）| `backend/services/spanner/sner_terms.ckpt` |
| `roberta-cnki-mlm.model.safetensors` | 409MB | **中文术语检测**：S+NER 底座模型（CNKI 学术语料继续预训练的中文 RoBERTa）| `backend/services/spanner/roberta-cnki-mlm/model.safetensors` |
| `computer_science_idf.json` | 168MB | **中文术语检测**：计算机领域 IDF 词典（IC-Value 统计抽取用）| `backend/services/spanner/computer_science_idf.json` |
| `text2vec-base-chinese.model.safetensors` | 409MB | **中文术语检测**：中文句向量模型（同义词一致性检测 / WSD 上下文消歧用）| `backend/services/spanner/text2vec-base-chinese/model.safetensors` |

下载放置示例（PowerShell，其余文件同理）：

```powershell
$rel = "https://github.com/wusaren/dhu-journal-app/releases/download/model-weights-v1"
Invoke-WebRequest "$rel/sner_terms.ckpt" -OutFile "backend/services/spanner/sner_terms.ckpt"
```

其余说明：

- `backend/services/all-MiniLM-L6-v2/`（英文术语变体检测的句向量模型，约 88MB）**仍在仓库内**但走 Git LFS 存储，克隆后需执行 `git lfs pull` 才能拿到真实文件（否则是指针文本）。本地需安装 [git-lfs](https://git-lfs.com)。
- SciBERT 权重**已从 LFS 移出**（改为 Release 分发）；若在旧提交历史中检出该文件，同样需要 `git lfs pull`。
- 中文术语检测代码位于 `backend/services/spanner/`（源自 SpanNER 项目改造），英文术语检测位于 `backend/services/term_detector.py`；`detect-terms` 接口按文档中文字符占比 >15% 自动分流。

## 四、常见问题

- **登录报 500 / 会话丢失**：确认 Redis 已启动（`SESSION_TYPE=redis`，见 `backend/app.py`；无 Redis 的机器可改用其下方注释的 filesystem 方案）。
- **页面报 Unknown column 类数据库错误**：代码模型比数据库新，运行 `backend/auto_migrate.py` 自动补列。
- **pip 装 torch 慢/失败**：`requirements.txt` 中 torch 为 cu118 版（约 2.5GB），国内建议清华镜像；无 N 卡可改装 CPU 版。
- **MySQL 连接被拒**：核对 `backend/.env` 的 `DB_PASSWORD` 等配置与本地 MySQL 一致。

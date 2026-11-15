# 写作需求附件与账号草稿

## 本次完成

入口：学位论文 → 学生 → 写作指导。右侧论文助手保持不变。

- 需求附件从“只记录文件名”改为真实上传、本地解析和私有保存。
- 支持 DOCX（段落和表格）、TXT/MD、文字型 PDF；旧 DOC 提示另存为 DOCX，扫描 PDF 暂不做 OCR。
- 单个附件不超过 20 MB，提取文字不超过 10 万字，PDF 不超过 80 页；不满足条件时明确报错，不静默截断。
- 可以预览、编辑提取文字，再主动“填入写作需求”。已有需求会先确认替换；写作需求仍限制 3,000 字。
- 上传附件不会覆盖或顺便保存手写表单；点“保存需求”才保存表单文字。附件上传成功后会单独保存。
- 保存后刷新可恢复；原附件可下载、更换、移除，损坏附件解析失败不会替换原件。
- 旧版本机草稿保留，提供主动载入入口，不自动上传、不自动迁移。
- 多页面保存采用版本校验，发生冲突时保留当前输入，由用户确认是否重新加载。

## 数据边界

正式配置的默认位置：

- 草稿库：`backend/instance/writing_requirements.sqlite3`。
- 附件：`backend/uploads/writing_requirements/<账号标识哈希>/<随机编号>.<后缀>`。
- 可用 Flask 配置 `WRITING_DRAFT_DB`、`WRITING_ATTACHMENT_FOLDER` 覆盖这两个位置。

SQLite 的 `writing_drafts` 表每账号一行，包含：

| 字段 | 内容 |
| --- | --- |
| owner | 登录用户的 `fs_uniquifier`，不信任前端传入的账号编号 |
| revision | 递增版本，清空后也不重置，用于防止过期页面覆盖 |
| fields_json | 题目、专业、方向、写作阶段、需求正文 |
| attachment_json | 原文件名、随机存储名、大小、SHA-256、解析文字等 |
| updated_at | 带时区的保存时间 |

读取、下载、修改和删除均限定当前登录账号。附件不进入共享知识库，不发给模型；本次没有修改 MySQL 表结构，也没有把写作需求接入 Agent 的记忆系统。部署备份时需要同时备份草稿 SQLite 和附件目录。

## 接口与代码

接口前缀：`/api/writing-requirements/draft`。

| 方法与路径 | 用途 |
| --- | --- |
| GET / PUT / DELETE | 读取、保存、清空当前账号需求 |
| POST /attachment | 上传、解析并替换需求附件 |
| DELETE /attachment | 移除附件，保留表单文字 |
| GET /attachment/text | 获取解析文字 |
| GET /attachment/download | 下载原件 |

写操作必须携带当前 `revision`，版本过期返回 409。不自动重试上传或覆盖保存；传输结果不明确时应重新加载核对。

主要代码：

- `backend/services/writing_requirements.py`：本地解析、文件存储、账号隔离、版本控制。
- `backend/blueprints/writing_requirements.py`：登录认证和接口。
- `front/dhu-Journal-app/src/components/WritingRequirementsPane.vue`：写作需求表单、附件与预览。
- `front/dhu-Journal-app/src/api/writingRequirementsService.ts`：接口调用。

## 验证结果

- 12 项新增后端测试通过；加上论文列表、检测历史、批量接口回归，共 36 项通过。
- 真实 HTTP 验收：使用人工 DOCX/PDF 和隔离 SQLite，验证实际解析、表格文字、原件下载哈希、刷新恢复、账号隔离、失败替换保留原件，以及多页面冲突保留输入。
- 1440、1024、390、320 四种宽度的真实浏览器验收通过，未发现页面脚本异常和横向溢出。
- 旧版草稿页面测试及四类导航综合页面测试分别通过四种宽度回归，后者使用模拟接口，不计为真实检测器验收。
- 前端生产构建通过。定向类型检查仍有原有的 `authService.ts` 三项、`axios.ts` 一项报错，本次新文件未新增类型诊断。

真实验收记录与截图：`backend/temp/writing_live_20261115_44b1a207/`。本次没有模型调用、没有使用真实论文、没有启动检测任务或访问正式 MySQL。

复验（使用已装好的 Python 依赖环境及 Playwright）：

```powershell
cd C:\Users\57189\dhu-journal-app\backend
$env:PYTHONPATH='C:\Users\57189\Downloads\setup_scripts_windows\setup_scripts_windows\agent-studio\backend\.venv\Lib\site-packages'
$env:NODE_PATH='C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1112-737-0_26.1112.737.0_x64__3k8sg7r9htsxt\dependencies\node\node_modules'
$env:PYTHONIOENCODING='utf-8'
..\.venv-agent-tests\Scripts\python.exe -B scripts/verify_workspace_live.py --writing-only
```

## 演示顺序

1. 登录 → 学位论文 → 学生 → 写作指导，输入主题和一小段需求。
2. 上传一份 DOCX，确认手写需求不变，点“查看内容”预览附件文字。
3. 按需编辑提取内容，点“填入写作需求”并确认替换，再点“保存需求”。
4. 刷新页面查看恢复结果，下载原件或移除附件。

当前仍未实现个性化写法/优秀论文推荐，按钮保持不可用。师生关联按之前约定暂缓，未用演示数据冒充真实关联记录。

# 优秀论文参考区更新

入口：学位论文 → 学生 → 写作指导 → 优秀论文参考。

## 已完成

- 可按题名、作者、专业关键词搜索目录资料。
- 可筛选评选年度和文件类型，选项来自当前账号可见的真实资料。
- 每页 4 篇，支持翻页，不再只展示固定的前 4 篇。
- 点击题名或“查看详情”可打开详情抽屉，展示作者、学校、学位、专业、评选年度、收录来源等信息。
- CAJ 展示目录信息和下载入口，并明确标注正文暂不可在线预览；没有新增 CAJ 解密或全文解析。
- 对原接口已能解析的文本、DOCX、表格资料，详情可展示已有预览内容；被截断的内容有明确提示。
- 可从列表或详情下载原件，不会把参考论文当作当前待检测论文，也不会改写需求表单。
- 支持加载失败重试；快速连续搜索时，旧请求不会覆盖新查询结果。
- 工作区变窄时改用单栏，右侧论文助手保留。窄屏助手仍沿用原有覆盖式面板，可用“收起助手”返回资料页。

当前是目录检索与资料浏览，不是基于需求的个性化推荐；“获取写作建议”仍未接入。师生关联和 Agent 设计继续暂缓。

## 数据边界

复用 `/api/knowledge/resources`、资料详情和原件下载接口，沿用原有“自己的私人资料 + 已共享资料”可见范围。

目录查询新增可选参数 `year`、`file_type`，仅在 `category=templates&kind=excellent_paper` 时接受，返回附加字段：

```json
{ "paper_filters": { "years": [2025], "file_types": ["CAJ", "PDF"] } }
```

以上仅示意返回格式，实际选项按资料计算。普通上传资料没有评选年度时不猜测年份，不使用上传年份替代评选年度；按年度筛选时不计入这类资料。筛选选项不会泄露其他账号私人资料的格式。

没有修改 MySQL 表结构、导入新的正式论文、改变检测规则、调用模型或接入 Embedding。

## 主要代码

- `front/dhu-Journal-app/src/components/PaperReferenceBrowser.vue`：搜索、筛选、分页与详情抽屉。
- `front/dhu-Journal-app/src/views/DegreePapersView.vue`：工作区接入和可用宽度适配。
- `front/dhu-Journal-app/src/components/WritingRequirementsPane.vue`：窄工作区的表单布局适配。
- `backend/services/knowledge_catalog.py`：筛选、可见资料选项、目录元数据搜索。
- `backend/blueprints/knowledge.py`：可选筛选参数接入。

## 验证

- 知识库、论文目录、写作需求、论文列表、检测历史和批量接口相关回归共 **61 项通过**。
- 真实 HTTP/浏览器验收使用人工资料和隔离 SQLite，**1440、1100、1024、390、320** 五种宽度通过；验证搜索、筛选、分页、文本预览、CAJ 目录展示、下载 SHA-256 一致和表单内容保留。
- 模拟接口额外验证列表/详情错误重试、慢请求过期保护、正文按纯文本展示和不安全来源链接过滤。
- 前端构建通过。定向类型检查仍有原有 `authService.ts` 三项、`axios.ts` 一项报错，新增代码未出现类型诊断。
- 真实验收没有调用模型、没有启动检测，也未访问正式 MySQL 或改动正式知识库。

本次真实验收记录：`backend/temp/references_live_20261115_0f36951a/acceptance.json`。

截图：

- `backend/temp/references_live_20261115_0f36951a/screenshots/reference-list-1440.png`
- `backend/temp/references_live_20261115_0f36951a/screenshots/reference-list-1100.png`
- `backend/temp/references_live_20261115_0f36951a/screenshots/reference-detail-320.png`

这些是明确标识的人工验收资料，不代表真实优秀论文的正文或评选记录。

## 查看顺序

1. 重启后端并刷新前端，进入“学位论文 → 学生 → 写作指导”。
2. 在参考区搜索已收录论文的作者或题名，试用年度/格式筛选。
3. 清除搜索或筛选，翻页查看后续论文。
4. 打开论文详情，核对收录来源，下载原件查看。

可复用隔离验收脚本，命令为 `python -B scripts/verify_workspace_live.py --references-only`，依赖环境设置与上一份写作需求更新说明相同。

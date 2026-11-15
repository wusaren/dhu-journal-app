# 论文检测工作台真实联调验收

## 本次验证了什么

这次没有用模拟接口返回检测结果，而是运行现有前端、真实 HTTP 接口、规则检测器、报告生成器及批次后台线程。

使用两篇新建的人工 DOCX 样稿和隔离 SQLite，未使用真实学生论文、正式 MySQL、模型 Key 或远端模型。测试结束后自动关闭临时前后端，不停止现有业务服务。

本次通过的验收目录：`backend/temp/workspace_live_20261115_d220fba5/`。

## 实际结果

| 流程 | 验证结果 |
| --- | --- |
| 登录与上传 | 使用实际登录页面与服务端认证，上传人工论文并保存记录 |
| 单篇格式检测 | 10 个硕士模块，25 个检查项，10 项通过、15 项未通过 |
| 报告与批注 | 通过页面下载实际 TXT 报告和 Word 批注文档；该样稿生成 11 条有锚点的批注 |
| 重检与历史 | 同一论文再检查“标题、表格”，产生独立轮次；上一轮结果和报告哈希不变 |
| 刷新恢复 | 清除本机历史缓存并刷新，仍从服务器恢复检测记录 |
| 批量检测 | 上传两篇文件时不启动检测；明确提交后由实际后台线程处理，2/2 完成，执行失败 0 篇 |
| 批次审核 | 两篇通过率分别为 40%、52%，阈值 85%；执行成功 2 篇，审核通过 0 篇，需修改 2 篇 |
| 下载与导出 | 经实际下载接口保存单篇报告、批注和批次 Excel；Excel 包含实际两篇结果 |

25 个检查项、15 个未通过检查项、检测说明条数和 11 条批注是不同统计单位。无法可靠定位的问题不会强行插入批注。本次未验证判定标准是否覆盖全部学校要求，也不是算法准确率评价。

## 发现并修正的问题

1. **硕士模块配置混入了其他模板模块**：页面默认选择“中文部分”，但硕士模板没有对应文件。现已让页面与提交校验对齐检测器实际支持的 10 个默认模块。未复制或捏造规则模板，英文期刊的对应模块仍保留。
2. **汇总表混淆执行成功与审核通过**：Excel 和批次文本汇总改为分别展示“检测执行成功”“检测执行失败”“审核通过”，不再将 `BatchJob.passed` 直接称为审核通过。
3. **0% 被当成无数据**：批次文本汇总现在保留 `0.0%`，不再误显示为 `N/A`。
4. **批次创建时间少显示 8 小时**：模型创建时间使用 UTC，旧接口未标注时区；现在序列化时明确 UTC，不改变存储时间或旧的开始/完成时间语义。
5. **聊天侧栏展开后结果操作被挤出可视区**：调整结果表列宽，桌面展开助手时可见原文、报告与批注操作，窄屏仍使用逐篇列表。

以上是配置、报告表达和显示修复，没有修改检测判定算法、阈值或 Agent 决策。

## 运行截图

- [单篇实际结果](/C:/Users/57189/dhu-journal-app/backend/temp/workspace_live_20261115_d220fba5/screenshots/01-single-result.png)
- [独立轮次历史](/C:/Users/57189/dhu-journal-app/backend/temp/workspace_live_20261115_d220fba5/screenshots/02-history-rounds.png)
- [实际后台批量检测结果](/C:/Users/57189/dhu-journal-app/backend/temp/workspace_live_20261115_d220fba5/screenshots/03-real-batch-results.png)
- [刷新后的批次历史详情](/C:/Users/57189/dhu-journal-app/backend/temp/workspace_live_20261115_d220fba5/screenshots/04-batch-history.png)

## 生成的文件

- [单篇检测报告](/C:/Users/57189/dhu-journal-app/backend/temp/workspace_live_20261115_d220fba5/downloads/single-round-1-report.txt)
- [单篇论文批注](/C:/Users/57189/dhu-journal-app/backend/temp/workspace_live_20261115_d220fba5/downloads/single-round-1-annotation.docx)
- [批次内单篇报告](/C:/Users/57189/dhu-journal-app/backend/temp/workspace_live_20261115_d220fba5/downloads/batch-paper-1-report.txt)
- [批次内单篇批注](/C:/Users/57189/dhu-journal-app/backend/temp/workspace_live_20261115_d220fba5/downloads/batch-paper-1-annotation.docx)
- [批次 Excel 汇总](/C:/Users/57189/dhu-journal-app/backend/temp/workspace_live_20261115_d220fba5/downloads/batch-summary.xlsx)

## 完整性与回归

- 原始样稿、上传保存的原稿和批次原稿副本的 SHA-256 校验一致，没有把批注写回原件。
- 下载的 Word 包可解析，批注 ID 与正文批注起止、引用锚点一致。
- Excel 校验了两篇论文的实际记录、检测状态及执行/审核统计口径。
- 模块范围、历史、论文列表和导出共 24 项隔离回归通过；前端构建通过，改动文件无新增类型诊断。旧依赖类型问题未在此扩修。
- 运行证据在同目录的 `browser-evidence.json` 和 `verification.json`，包含实际请求、轮次、结果摘要与文件哈希。

复用验收入口为 `backend/scripts/verify_workspace_live.py`。它会创建新的独立目录、启动本机临时端口并在结束时清理自己启动的服务，不覆盖既有验收库。

## 尚未涵盖

- 正式启动器、MySQL、Redis 和多人使用环境的完整部署验收。
- 师生关联、论文与批次细粒度权限、批量启动的后端幂等和崩溃恢复。
- 需求附件真实保存/解析、个性化优秀论文推荐。
- 术语算法、PDF/MinerU、数值一致性、模型问答与 Agent 规划质量。

因此，这一步说明常用 DOCX 业务链路已通过真实实现验证，不代表全部业务需求或正式上线条件都已完成。正式后端空闲时重启，并刷新前端后，才能应用本轮修复。

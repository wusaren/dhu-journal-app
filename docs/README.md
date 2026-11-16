# 项目文档入口

更新日期：2026-11-16。

本日新增：[导师查看学生检测历史](reports/supervision-update-20261116.md)。此前未接入的学生历史已接入第一版只读共享，需由学生在个人中心明确建立关联。

## 当前先看这三份

- [改版后功能与需求对照](reports/project-status-20261116.md)：目前能做什么，哪些已经达到需求，哪些仍不完整。
- [代码结构与职责](architecture/project-structure.md)：页面、API、业务服务、检测器和 Agent 分别在哪里。
- [备份核查与本次结构整理](reports/backup-and-refactor-20261116.md)：没有找到哪一版、备份了哪一版、具体改了什么、如何验证。

## 开发与演示

- 从项目根目录运行 `start_agent_system.bat`；状态和停止入口是 `status_agent_system.bat`、`stop_agent_system.bat`。本次未更改启动方式。
- [Agent 说明和历次验收](../README_AGENT.md)：顶部说明动态模式；其中旧工作流章节和各日期记录不应全部当成最新设计。
- [学位论文演示步骤](../degree_workspaces_demo_20261115.md)。
- [写作建议与检测关联](../writing_check_links_update_20261115.md)。
- [检测恢复行为](../check_recovery_update_20261115.md)。
- [批量工作区](../batch_workspace_update_20261115.md)。
- [本地安全启动说明](../本地安全启动.md)。

根目录的其他 `*_update_*.md` 是分阶段记录，不是统一的现状说明。例如 11 月 14 日记录中的“仅本机草稿”“附件未解析”“推荐未接通”，已有后续实现；请以当前功能对照为准。为保留已有链接，本次没有批量移动这些历史文档。

## 验证入口

前端目录为 `front/dhu-Journal-app`：

```powershell
npm.cmd run type-check:workspace
npm.cmd run test:recovery
npm.cmd run test:workflow
npm.cmd run build
```

`npm.cmd run type-check:all` 是全项目严格检查，当前仍有遗留诊断，不能用构建成功代替该检查通过。详细结果见本次结构整理记录。

本地源码备份可在项目根目录运行：

```powershell
.\.venv-agent-tests\Scripts\python.exe -B scripts/archive_project_source.py --label my_local_checkpoint
```

这是筛选后的私有源码快照，不包含数据库、上传论文、运行环境等全部恢复材料，也不是可直接公开上传的发布包。

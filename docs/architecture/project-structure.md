# 代码结构与职责

核对日期：2026-11-16。本文描述当前项目，不表示所有目录已完成全面重构。

## 总体判断

整体分层方向合理：Vue 工作区负责操作和展示，Flask 负责业务及数据，检测器执行规则，独立 Jiuwen Core 服务负责动态 Agent。主要问题不是缺少框架，而是迭代后职责有混放、部分大文件较重、源码版本留存不连续。

因此本次采用小范围拆分和兼容转发，没有移动检测算法目录、重写全部接口或更改数据库。

```mermaid
flowchart TD
    UI[Vue 工作区与右侧论文助手] --> HTTP[前端 API 服务]
    HTTP --> Flask[Flask 蓝图：登录与参数校验]
    Flask --> Business[业务服务：论文、写作、知识库、任务]
    Business --> Detector[原有格式与术语检测器]
    Business --> Data[MySQL / 应用 SQLite / 文件产物]
    Flask --> AgentService[Agent 应用层：会话、任务、授权、上下文]
    AgentService --> Core[独立 Jiuwen Core ReAct Agent]
    Core --> Model[大模型理解与工具决策]
    Core --> Tools[受约束的业务工具]
    Tools --> Business
```

图中是职责关系，不是说所有数据读写已统一为单一服务。已有旧接口仍保留。

## 前端

根目录：`front/dhu-Journal-app/src`。

| 位置 | 职责与例子 |
| --- | --- |
| `views/` | 页面入口与业务视角，例如 `DegreePapersView.vue`、`JournalPapersView.vue`、`KnowledgeView.vue` |
| `components/` | 可独立展示或操作的部分，例如论文检测、写作建议、批量工作区和聊天栏 |
| `api/` | 后端 HTTP 契约与调用，例如 `paperCheckHistoryService.ts`、`writingRequirementsService.ts` |
| `features/degree/` | 学位论文领域的纯逻辑；本次从这里开始归置，与 HTTP 和 Vue 生命周期分开 |
| `composables/` | Vue 生命周期相关逻辑；本次新增检测恢复记录的读取和跨标签页监听 |
| `stores/` | 跨组件的界面状态和已选论文等，不替代服务端事实记录 |

### 本次拆出的检测恢复结构

```text
features/degree/checkRecovery.ts
    记录格式、存储键、读取校验、恢复结果判定
            |
composables/useCheckBookmarks.ts
    Vue refs、账号变化判断、storage 监听和卸载清理
            |
components/ThesisDetectionPane.vue
    请求查询、检测提交、结果装载等业务协调
            |
components/CheckRecoveryPanel.vue
    只展示记录并发出操作事件，不直接提交或取消检测
```

旧的 `api/checkRecovery.ts` 保留为重导出入口，所以旧调用方不用同时全部修改。存储键、恢复记录结构、接口路径及“恢复不自动重检”行为没有改变。

后续新增纯业务规则不要继续混进 `api/`；已有其他 `*Ui.ts` 辅助文件可在实际修改对应功能时逐步迁移，不做一次性大搬家。

## 后端

| 位置 | 职责 |
| --- | --- |
| `backend/blueprints/` | HTTP 边界、认证、参数验证与返回；例如 `paper_checks.py`、写作与知识库相关蓝图 |
| `backend/services/` | 可复用业务逻辑，例如 `paper_check_history.py`、`writing_resource_matches.py`、`writing_advice.py` |
| `backend/services/paper_detect/` 等原检测目录 | 既有检测实现，本次不更改其判定方法 |
| `backend/models.py` | 既有业务模型；部分新功能另有应用 SQLite 存储，尚未统一成一个 ORM 迁移体系 |
| `backend/agent/` | Agent 应用状态、工具权限、上下文组织、任务日志与动态执行 |
| `backend/agent_core_service.py` | 独立 Core 服务的 HTTP 入口 |
| `backend/tests/` | 单元与隔离业务测试 |
| `backend/scripts/` | 导入、评测及临时 SQLite 的验收工具；不要与正式启动混用 |
| `scripts/` | 项目级启动、进程管理和本地源码快照工具 |

### Agent 相关代码

- `agent/service.py`：入口选择，默认动态 `react` 模式；保留旧工作流兼容分支。
- `agent/dynamic_service.py`：Flask 侧准备当前会话、任务、论文引用和工具访问条件。
- `agent/dynamic_core.py`：Jiuwen Core ReAct Agent、工具接入与执行结果处理。
- `agent/prompts/paper_agent.py`：本次独立出来的主提示词；内容与拆分前完全一致。
- `agent/turn_state.py`、`task_context.py`：本轮任务理解和面向当前任务的上下文。
- `agent/conversations.py`、`task_store.py`：应用层持久化消息、任务及工具执行事实。
- `agent/context_summary.py`、`context_summary_core.py`：带来源的会话内讨论摘要，不能作为执行授权。
- `agent/preferences.py`：经确认的有限答复偏好，不是任意内容的长期记忆库。

这里延续 Harness 式的职责分工，但没有引入一个名为 Harness 的替代框架。Jiuwen Core 仍负责 Agent 执行；业务归属、工具授权和持久化不能由模型答复代替。

## 本次没有强行处理的结构债务

1. `AgentChatPanel.vue`、`dynamic_core.py`、部分旧蓝图仍较大，应按会话列表、附件、工具卡片等实际边界逐步拆分。
2. `api/` 里仍有纯展示辅助逻辑，尚未全部迁移。
3. 全项目严格 TS 检查仍有 73 项诊断；这次只修正了工作区依赖中的 HTTP 响应类型和未使用变量，并对齐配置。
4. 构建仍有大分包警告，不以关闭警告或放宽严格检查冒充优化完成。
5. 数据库、上传文件、源码分别需要备份；源码 ZIP 不是全系统恢复方案。
6. 工作区有大量历史未提交改动。建立经过敏感信息检查的“当前改版基线”很重要，但不能把它冒充改版前旧版。

本次已用隔离测试核对主要行为不变，但没有承诺所有历史页面或所有外部依赖均已重新验收。

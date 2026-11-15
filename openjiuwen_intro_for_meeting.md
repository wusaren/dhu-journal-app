# openJiuwen 产品简介与项目应用思路

这部分主要用于组会中简单介绍 openJiuwen 是什么，以及它和我们论文检测项目之间的关系。

## 1. openJiuwen 是什么

openJiuwen 是一个面向智能体应用开发的开源平台体系。

它不是单一的聊天机器人工具，而是围绕 Agent 的开发、调试、运行和部署提供了一整套能力。

可以简单理解为：

```text
openJiuwen = 一套 Agent 开发与运行平台
```

它支持开发者构建能够完成复杂任务的智能体，例如：

```text
理解用户意图
调用外部工具
执行多步骤工作流
进行知识检索
完成多 Agent 协作
接入实际业务系统
```

因此，openJiuwen 更适合用于构建业务型 Agent，而不只是普通问答助手。

## 2. openJiuwen 的主要组成

从产品体系上看，openJiuwen 主要包括以下几个部分：

```text
Agent Studio
Agent Core
Agent Runtime
DeepSearch
JiuwenSwarm
```

这些模块分别对应智能体开发、底层框架、运行环境、知识检索和多智能体协作等不同能力。

## 3. Agent Studio

Agent Studio 是 openJiuwen 的可视化智能体开发平台。

它主要用于通过页面方式开发和调试智能体。

在 Agent Studio 中，可以完成：

```text
配置大模型
编写提示词
创建插件
编排工作流
调试智能体
发布智能体
```

也就是说，Agent Studio 更适合低代码或零代码方式开发 Agent。

它的优势是上手快、可视化程度高，适合做原型验证和组会展示。

可以这样理解：

```text
Agent Studio = Agent 的可视化开发平台
```

如果我们想快速验证论文检测 Agent 的基本流程，比如格式检查、术语检查、统计查询等，就可以先用 Studio 搭一个原型。

## 4. Agent Core

Agent Core 是 openJiuwen 的底层 Python SDK 和 Agent 开发框架。

它更偏代码开发，适合正式工程落地。

通过 Agent Core，开发者可以在自己的后端代码中实现：

```text
Agent 创建
工作流定义
大模型调用
工具调用
异步执行
流式处理
状态保存
中断接续
```

也就是说，Core 不再是通过页面拖拽配置，而是通过 Python 代码开发 Agent。

可以这样理解：

```text
Agent Core = Agent 的底层开发引擎
```

对于我们的论文检测项目，如果后续要正式落地，把 Agent 深度接入现有后端系统，那么 Core 会比 Studio 更合适。

原因是我们的项目已经有比较完整的后端能力，例如：

```text
MinerU 论文信息提取
论文格式检查
术语检查
批量检测
统计分析
用户登录
角色权限控制
数据库管理
```

这些能力如果通过 Core 接入，就可以直接在后端代码中调用，而不需要完全依赖 Studio 的平台配置。

## 5. Agent Runtime

Agent Runtime 是智能体运行时。

它负责让已经开发好或发布后的 Agent 真正运行起来。

Runtime 主要承担：

```text
接收外部请求
加载智能体配置
执行工作流
调用模型
调用工具
返回结果
```

可以这样理解：

```text
Agent Runtime = Agent 的运行环境
```

如果使用 Agent Studio 发布智能体，那么 Runtime 通常是必须的，因为发布后的智能体需要 Runtime 来运行。

如果使用 Agent Core 直接嵌入我们自己的后端，那么也可以先不单独使用 Runtime，而是由我们自己的后端负责运行 Agent。

## 6. DeepSearch

DeepSearch 主要提供知识检索和深度搜索能力。

它可以用于：

```text
知识库检索
文档问答
RAG 检索增强生成
复杂知识查询
```

对于论文检测项目来说，如果后续需要接入：

```text
学校论文格式规范
术语标准库
教务文件
论文模板说明
```

那么就可以考虑使用类似 DeepSearch 的能力做知识检索。

不过在项目初期，可以先不重点使用 DeepSearch，而是先把格式检查、术语检查和统计分析这些核心流程跑通。

## 7. JiuwenSwarm

JiuwenSwarm 更偏向多智能体协作。

它适合处理多个 Agent 分工合作的复杂任务。

例如：

```text
一个 Agent 负责理解用户需求
一个 Agent 负责检索知识
一个 Agent 负责调用检测工具
一个 Agent 负责生成报告
```

不过结合当前项目情况，前期不一定需要多 Agent。

我们的论文检测系统目前更适合：

```text
单 Agent + 多工作流
```

也就是由一个统一的论文检测 Agent，根据用户意图选择不同工作流，例如格式检查、术语检查、论文信息提取和统计分析。

## 8. 和论文检测项目的关系

结合我们的论文检测项目，openJiuwen 可以作为 Agent 化改造的技术基础。

比较合理的路线是：

```text
前期：使用 Agent Studio 快速搭建原型
后期：使用 Agent Core 深度接入现有后端
```

前期使用 Studio 的原因是：

```text
可视化开发，上手快
适合快速验证 Agent 流程
方便组会展示
可以先配置模型、插件和工作流
```

后期考虑 Core 的原因是：

```text
更适合正式工程落地
可以直接接入现有后端代码
权限控制更可靠
知识库和记忆可以自己管理
不容易受 Studio 发布限制影响
```

因此，openJiuwen 在本项目中的定位可以理解为：

```text
Studio 用于原型验证
Core 用于正式开发
Runtime 用于运行发布后的智能体
DeepSearch 可用于后续知识检索
JiuwenSwarm 可用于更复杂的多智能体协作扩展
```

## 9. 项目中的初步应用设想

如果把论文检测项目改造成 Agent 系统，可以采用下面的方式：

```text
现有论文检测前端
  ↓
新增 Agent 系统入口
  ↓
Agent 接收用户自然语言请求
  ↓
识别用户意图和角色
  ↓
调用现有后端能力
  ↓
返回检测结果和解释说明
```

其中，现有后端继续负责核心业务能力：

```text
MinerU 论文解析
格式检查
术语检查
批量检测
统计分析
权限校验
```

Agent 主要负责：

```text
理解用户问题
选择对应工作流
调用后端工具
整理结果
用自然语言返回解释
```

这样可以避免重写原有系统，同时又能增加智能体交互能力。

## 10. Jiuwen Core 和 LangGraph 的区别

如果项目后续进入正式开发阶段，除了 Jiuwen Core，也可以考虑 LangGraph 这类代码型 Agent 框架。

二者都可以用于代码级 Agent 开发，但定位和生态有所不同。

可以简单理解为：

```text
Jiuwen Core = openJiuwen 体系内的 Agent SDK
LangGraph = LangChain 生态中的通用 Agent 工作流框架
```

### 10.1 Jiuwen Core 的特点

Jiuwen Core 是 openJiuwen 的底层开发框架，适合和 openJiuwen 体系结合使用。

它支持：

```text
Agent 创建
WorkflowAgent
ReActAgent
大模型调用
工具调用
工作流编排
Runner 运行 Agent
```

如果项目希望后续和 openJiuwen Studio、Runtime 等模块形成一套完整技术路线，那么使用 Jiuwen Core 会比较顺。

它的优势是：

```text
和 openJiuwen 生态一致
可以承接 Studio 原型验证后的开发
适合讲成“Studio 原型 + Core 落地”的路线
已经提供 Agent、Workflow、Runner 等封装
```

它的不足是：

```text
目前生态相对新
文档和案例没有 LangGraph 丰富
遇到问题时可参考资料相对少
```

### 10.2 LangGraph 的特点

LangGraph 是 LangChain 生态中的图式 Agent 工作流框架。

它主要通过代码定义：

```text
State：状态
Node：节点
Edge：边
Conditional Edge：条件路由
Tool：工具调用
Memory：记忆或状态持久化
```

它的优势是：

```text
生态更成熟
资料和案例更多
对流程、状态和分支控制更细
适合复杂业务系统深度定制
和现有后端集成比较灵活
```

它的不足是：

```text
没有 Studio 这种可视化开发平台
前期需要写更多代码
原型展示不如低代码平台直观
需要自己封装运行接口和管理逻辑
```

### 10.3 对本项目的影响

本项目的 Agent 流程大致是：

```text
用户输入
  ↓
识别意图
  ↓
校验角色权限
  ↓
选择格式检查 / 术语检查 / MinerU 提取 / 统计分析流程
  ↓
调用现有后端工具
  ↓
整理结果
  ↓
返回给用户
```

这种流程 Jiuwen Core 和 LangGraph 都可以实现。

如果使用 Jiuwen Core，可以形成如下路线：

```text
前期使用 Jiuwen Studio 做原型
后期使用 Jiuwen Core 嵌入后端正式开发
```

如果使用 LangGraph，则更偏向：

```text
从一开始就在后端代码中定义 Agent 状态图和工具调用流程
```

因此，两者的选择可以这样理解：

| 对比项 | Jiuwen Core | LangGraph |
| --- | --- | --- |
| 定位 | openJiuwen 体系内的 Agent SDK | 通用 Agent 工作流框架 |
| 开发方式 | Python SDK | Python / JS SDK |
| 是否有平台配套 | 可与 Studio、Runtime 结合 | 默认没有完整可视化平台 |
| 原型展示 | 可先用 Studio 验证 | 主要靠代码实现 |
| 工程可控性 | 较强 | 很强 |
| 生态成熟度 | 相对较新 | 更成熟 |
| 文档和案例 | 相对较少 | 更多 |
| 适合情况 | 希望采用 openJiuwen 体系 | 希望通用、稳定、深度定制 |

### 10.4 初步选型建议

结合目前项目阶段，可以采用比较稳妥的表述：

```text
当前阶段先基于 openJiuwen 体系进行方案验证；
前期使用 Jiuwen Studio 快速搭建原型；
后续正式开发时，可在 Jiuwen Core 和 LangGraph 之间进一步评估。
```

如果项目后续明确要求使用 openJiuwen，那么 Jiuwen Core 会更合适。

如果项目不绑定 openJiuwen，而是更关注工程稳定性、资料丰富度和复杂流程控制，那么 LangGraph 也可以作为正式开发的备选方案。

对于本项目来说，可以先这样判断：

```text
组会汇报和原型验证：Jiuwen Studio / Jiuwen Core 路线更完整
正式工程开发：Jiuwen Core 和 LangGraph 都可选，LangGraph 更成熟，Core 更贴合 openJiuwen 体系
```

## 11. 组会表述总结

组会中可以这样概括：

> openJiuwen 是一个面向智能体应用开发的开源平台体系，主要包括 Agent Studio、Agent Core、Agent Runtime、DeepSearch 和 JiuwenSwarm 等模块。其中 Studio 偏可视化低代码开发，适合快速搭建和调试智能体；Core 偏代码级 SDK，适合将智能体能力深度集成到现有后端系统；Runtime 负责智能体发布后的运行；DeepSearch 提供知识检索能力；JiuwenSwarm 面向多智能体协作。

> 结合本项目，前期可以使用 Agent Studio 验证论文检测 Agent 的交互和工作流设计，后续正式落地时可以考虑基于 Agent Core 将 Agent 能力接入现有论文检测后端。项目原有的 MinerU 提取、格式检查、术语检查和统计分析能力继续保留在后端中，Agent 主要负责理解用户意图、选择工作流、调用后端工具并生成自然语言解释。

> 在正式开发选型上，Jiuwen Core 和 LangGraph 都可以实现本项目所需的工作流式 Agent。Jiuwen Core 更适合延续 openJiuwen 体系，形成“Studio 原型验证 + Core 工程落地”的路线；LangGraph 生态更成熟、资料更多，对复杂状态流转和条件路由的控制更细，可以作为后续正式开发的备选方案。

## 12. 一句话总结

```text
openJiuwen 可以作为论文检测项目 Agent 化的开发基础：
Studio 负责快速验证，Core 负责正式落地，Runtime 负责运行，DeepSearch 和 JiuwenSwarm 可作为后续扩展能力。
```

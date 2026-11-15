# 第二周组会笔记：引入大模型辅助数值条件归属

## 1. 本周目标

上周原型已经完成了双文本数值提取与对比的基本闭环，但在测试中发现一个关键问题：

```text
数值本身可以被 Quinex 提取出来，
但该数值所属的实验条件 condition 可能缺失或错归属。
```

例如：

```text
66.36 (N.mm)/mm
```

理论上应归属到：

```text
optimal plasma treatment
```

但规则或 Quinex 后处理可能将其错归到其他条件，导致无法正确和正文/图注中的 `66.39` 匹配。

因此，本周目标是：**引入大模型 API 辅助判断每条数值 Claim 的实验条件归属。**

## 2. 本周完成的工作

### 2.1 接入阿里云百炼 API

新增了一个大模型条件归属模块：

```text
llm_condition_resolver.py
```

当前默认调用：

```text
qwen-plus
```

通过环境变量配置 API Key：

```powershell
$env:DASHSCOPE_API_KEY="..."
$env:BAILIAN_MODEL="qwen-plus"
```

### 2.2 新增可选 LLM 校正流程

前端新增了：

```text
使用百炼校正条件
```

勾选后，系统流程变为：

```text
文本 A/B
  ↓
Quinex 提取数值
  ↓
规则 Claim 标准化
  ↓
构建候选 condition 池
  ↓
百炼 LLM 校正每条 Claim 的 condition
  ↓
规则系统继续做匹配和数值比较
```

需要强调的是：**大模型不直接判断数值是否一致，只负责 condition 归属校正。**

最终差值计算和一致性判断仍由规则程序完成。

### 2.3 设计了候选条件约束

为了避免大模型自由生成不稳定的 condition，当前系统会先构建一个候选条件池，例如：

```text
untreated
optimal plasma treatment
optimal laser treatment
laser-plasma co-treatment
```

然后要求大模型只能从候选池中选择一个条件，或者返回 `unknown`。

输入给大模型的信息包括：

```text
单条数值 Claim
数值附近的局部上下文
候选 condition 列表
```

输出格式为严格 JSON：

```json
{
  "condition": "optimal plasma treatment",
  "confidence": 0.91,
  "evidence": "The sentence describes optimal plasma processing parameters before reporting 66.36.",
  "needs_review": false
}
```

### 2.4 前端展示 LLM 结果

前端现在可以展示：

```text
condition 来源：rule / llm
LLM 置信度
LLM 判断依据
是否需要人工复核
```

这样可以更清楚地看到大模型具体修正了什么，而不是只看到最终匹配结果。

### 2.5 初步验证结果

本周测试中，接入大模型后，之前未能正确识别的 case 已经可以被修正。

典型 case：

| Case | 规则版问题 | LLM 校正后 |
|---|---|---|
| 66.36 vs 66.39 | condition 错归属，导致未正确匹配 | 成功归属为 `optimal plasma treatment` 并完成比较 |

这说明当前错误的主要来源确实不是数值比较算法，而是：

```text
数值 Claim 与实验条件之间的语义对齐问题
```

大模型在这一环节具有明显帮助。

## 3. 当前系统的具体流程

```text
前端输入文本 A/B
  ↓
POST /api/compare
  ↓
Quinex 提取原始数值声明
  ↓
规则层转为标准 Claim
  ↓
如果启用 LLM：
    构建候选 condition 池
    调用百炼为每条 Claim 选择 condition
  ↓
A/B Claim 匹配
  ↓
计算 diff 和 relative_diff
  ↓
输出一致性判断报告
```

其中 Claim 的主要字段包括：

```text
value
unit
property
material
condition
modifier
source_window
condition_source
condition_confidence
llm_evidence
```

## 4. 当前仍存在的问题

### 4.1 候选条件池仍有硬编码成分

目前候选条件池主要来自手写规则词典，例如：

```text
optimal plasma processing parameters -> optimal plasma treatment
optimal laser processing parameters -> optimal laser treatment
```

也就是说，当前系统已经验证了：

```text
给定候选条件后，LLM 可以辅助完成数值条件归属。
```

但候选条件本身还没有完全自动化生成。

### 4.2 Claim 标准化与候选池构建仍然耦合

当前原型里，候选池构建和 Claim 标准化都依赖同一套 alias 规则。

因此两者功能有一定重叠：

```text
候选池：这篇文章里有哪些可选实验条件？
Claim 标准化：某条数值应该归属到哪个实验条件？
```

理想情况下，这两个步骤应该解耦。

### 4.3 仍缺少系统化评估集

当前验证主要基于少量人工 case。后续需要整理更多 gold cases，用于比较：

```text
规则版
LLM 校正版
不同 prompt 版本
不同模型版本
```

## 5. 后续优化方向

### 5.1 自动构建候选 condition 池

下一步可以让 LLM 从全文中动态抽取实验条件，而不是依赖硬编码 alias。

目标输出：

```json
[
  {
    "canonical": "optimal plasma treatment",
    "aliases": [
      "optimal plasma processing parameters",
      "optimal plasma treatment"
    ],
    "type": "treatment",
    "evidence": "..."
  }
]
```

这样候选池就可以变成当前论文自己的实验条件目录。

### 5.2 解耦候选池与 Claim 标准化

后续理想流程：

```text
先从全文构建 condition schema
再让每条 Claim 基于该 schema 选择归属
```

也就是：

```text
候选池 = 全文层面的实验条件目录
Claim 标准化 = 单条数值层面的条件归属
```

### 5.3 增加 Top-K 候选匹配展示

当前系统只展示最佳匹配。后续可以展示每条 A Claim 的 Top-K 候选：

```text
A: 66.36 average peel strength

候选 B:
1. 66.39 optimal plasma treatment score 0.94
2. 103.76 optimal laser treatment score 0.62
3. 113.02 laser-plasma co-treatment score 0.60
```

这样更方便定位错误来自：

```text
condition 归属错误
property 标准化错误
匹配权重设置不合理
```

### 5.4 建立小型评估集

整理当前已经分析过的样例，形成小型 gold cases：

```json
{
  "abstract_value": 66.36,
  "body_value": 66.39,
  "expected_condition": "optimal plasma treatment",
  "expected_result": "near_mismatch"
}
```

每次修改规则、prompt 或模型后，都可以进行回归测试。

## 6. 当前阶段结论

本周工作验证了一个关键方向：

```text
LLM 不需要直接判断论文数值是否矛盾；
它更适合放在 Claim 标准化阶段，辅助完成实验条件归属。
```

当前系统已经能够通过百炼模型修正部分 condition 错归属问题，并解决之前 `66.36` 未能正确匹配 `66.39` 的 case。

后续重点应从“是否能调用 LLM”转向：

```text
如何自动构建候选条件池，
如何让 Claim 标准化更加通用，
如何建立评估集证明 LLM 校正确实提升效果。
```


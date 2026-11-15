# 第三周组会笔记：LLM 结构化 Claim 与语义匹配

## 1. 本周目标

前两周系统已经完成了英文论文双文本数值对比的基本闭环，并尝试用大模型校正数值所属 condition。

但在跨领域样例测试中发现，仅靠规则候选池和 condition 校正仍然不够，主要问题包括：

- Quinex 会把条件参数也提取成数值，例如 `0.1 C`、`1 C`、`200 cycles`。
- 不同领域的实体、属性、条件表达差异较大，硬编码 alias 难以覆盖。
- LLM 输出的字段表达有时不统一，导致后续规则匹配困难。

因此本周将系统优化为：

```text
Quinex 负责提取候选数值；
LLM 负责结构化 Claim 和语义匹配；
规则系统负责数值计算和最终判断。
```

## 2. 当前系统总流程

```text
文本 A / 文本 B
  ↓
Quinex 提取所有候选数值
  ↓
LLM Claim Structurer
  ↓
过滤 result_value
  ↓
LLM Semantic Matcher
  ↓
全局最优 Claim 匹配
  ↓
数值差异计算
  ↓
可解释报告输出
```

## 3. 各模块分工

### 3.1 Quinex：候选数值提取

Quinex 当前主要负责从英文科学文本中提取候选数值及初步上下文。

输出字段包括：

```text
raw_value
normalized_value
normalized_unit
entity
property
qualifier
statement_type
```

此时系统不急着判断这些数值是否都应该进入对比。

例如：

```text
0.1 C
152.4 mAh/g
200 cycles
91.6%
```

都会先作为候选数值进入下一步。

### 3.2 LLM Claim Structurer：数值声明结构化

新增模块：

```text
llm_claim_structurer.py
```

它读取：

```text
原文
Quinex 提取结果
```

然后为每个候选数值判断角色：

```text
result_value          实验结果值，进入最终对比
condition_parameter   实验条件参数，只用于限定结果值
metadata              图号、数量描述等元信息
ambiguous             不确定项
```

同时补全标准 Claim 字段：

```text
value
unit
property
material
measured_object
condition
modifier
evidence
```

例如：

```text
At 0.1 C, the electrode delivered a discharge capacity of 152.4 mAh/g.
```

会被结构化为：

```json
{
  "value": 152.4,
  "unit": "mAh/g",
  "claim_role": "result_value",
  "property": "discharge capacity",
  "material": "LiFePO4 cathode",
  "condition": "0.1 C"
}
```

而：

```text
0.1 C
```

会被识别为：

```json
{
  "claim_role": "condition_parameter"
}
```

### 3.3 只比较 result_value

LLM 结构化后，系统只将：

```text
claim_role = result_value
```

的 Claim 送入最终 A/B 对比。

这样可以避免把条件数值误当成论文结果来比较。

例如以下数值不会直接进入最终对比：

```text
0.1 C
1 C
200 cycles
5 C
```

但它们会作为 condition 附着在结果值上。

### 3.4 LLM Semantic Matcher：语义匹配

新增模块：

```text
llm_semantic_matcher.py
```

它负责判断 A/B 中的两个 result Claim 是否语义可比。

判断维度包括：

```text
same_property
same_material
same_condition
```

它不判断数值是否一致，只判断两条 Claim 是否描述同一个指标、同一个对象、同一个条件。

例如：

```text
LiFePO4 cathode
LFP electrode
```

可以被判断为同一对象。

```text
0.1 C
at a current rate of 0.1 C
```

可以被判断为同一条件。

### 3.5 规则匹配与数值判断

LLM 给出语义匹配分后，系统仍由规则层完成最终判断。

规则层负责：

```text
全局最优匹配
Top-K 候选展示
差值计算
相对差异计算
一致性分类
```

当前分类包括：

```text
exact_match          完全一致
near_mismatch        轻微差异
numeric_mismatch     数值不一致
missing_counterpart  未找到对应项
ambiguous_match      疑似对应但信息不足
extraction_issue     疑似提取错误
```

数值计算逻辑：

```text
diff = B.value - A.value
relative_diff = abs(diff) / abs(A.value)
```

## 4. 当前系统特点

### 4.1 LLM 不直接判断论文是否矛盾

当前系统没有让 LLM 直接回答：

```text
这两个文本是否存在数值矛盾？
```

而是让 LLM 处理更适合它的语义环节：

```text
数值角色分类
Claim 字段标准化
A/B Claim 语义可比性判断
```

最终是否一致仍由程序计算。

### 4.2 规则硬编码显著减少

上一版系统依赖较多硬编码 alias，例如：

```text
optimal plasma processing parameters -> optimal plasma treatment
AA 6061 -> 6061 aluminum alloy
```

本周优化后，主要语义任务转移到 LLM：

```text
LLM Claim Structurer
LLM Semantic Matcher
```

当前仍保留的硬编码主要用于：

- Quinex 输出字段适配。
- LLM 输出 schema 约束。
- 匹配权重和阈值。
- 数值差异计算。
- 异常兜底和 Top-K 展示。

### 4.3 支持更广泛领域样例

新流程不再只依赖某一篇材料论文中的固定实体和条件。

它可以更好处理：

```text
LiFePO4 / LFP
PCE / power conversion efficiency
DN hydrogel / double-network hydrogel
0.1 C / 1 C
400 °C / 500 °C
```

## 5. 当前不足

当前系统仍有一些问题需要后续优化：

1. **单位换算尚不完善**

例如：

```text
0.25 uM
250 nM
```

理想上应判断等价，但当前系统主要依赖单位文本和 LLM 语义。

2. **LLM 输出质量仍依赖 prompt**

Claim Structurer 和 Semantic Matcher 的效果受 prompt、模型和上下文长度影响。

3. **缺少系统化评估集**

目前主要使用人工构造的测试样例，需要后续建立 gold cases。

4. **中文论文支持尚未接入**

当前重点仍是英文文本流程落地，中文提取后续需要单独设计。

## 6. 下一步计划

后续可以从以下几个方向继续推进：

1. **建立小型评估集**

覆盖不同领域：

```text
材料
电池
催化
光伏
水凝胶
吸附
```

并标注正确匹配关系和一致性判断。

2. **加入单位换算能力**

支持常见单位等价：

```text
uM <-> nM
mm <-> um
W/mK <-> W m-1 K-1
mAh/g <-> mAh g-1
```

3. **优化 prompt 与失败案例回归**

将每次失败案例整理为测试集，持续改进 Claim Structurer 和 Semantic Matcher。

4. **扩展到文档级输入**

后续从双文本输入扩展到：

```text
Abstract
正文段落
Figure caption
Table caption
Table content
```

## 7. 本周总结

本周系统从“规则主导的 Claim 标准化”升级为：

```text
LLM-first Claim Structuring + LLM Semantic Matching
```

现在系统的核心分工更加清晰：

```text
Quinex：提取候选数值
LLM：理解数值角色和语义可比性
规则：计算差值并输出最终一致性判断
```

这使系统从针对单一材料样例的 demo，进一步接近可泛化的论文数值一致性检测原型。


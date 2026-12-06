<template>
  <section class="table-evidence" aria-label="数值声明与结果表格对照">
    <h4>{{ scope ? '数值声明与结果表格对照' : '摘要与结果表格对照' }}</h4>
    <p v-if="data.summary.tables">{{ data.summary.tables }} 个结果表格 · 已配对 {{ data.summary.matched }} 项<template v-if="data.summary.exact_match"> · 完全一致 {{ data.summary.exact_match }} 项</template><template v-if="data.summary.rounded_match"> · 按报告精度一致 {{ data.summary.rounded_match }} 项</template><template v-if="data.summary.near_mismatch"> · 轻微差异 {{ data.summary.near_mismatch }} 项</template> · 不一致 {{ data.summary.numeric_mismatch }} 项</p>
    <p v-else-if="!data.notices.length">未在已识别的结果章节中找到 Word 表格。</p>
    <p v-if="scope" class="scope">{{ scopeText }}</p>
    <article v-for="row in ordered" :key="[row.table, row.row, row.column, row.claim_source?.kind ?? 'abstract', row.claim_source?.start ?? row.claim_offset ?? row.baseline_comparison?.claim_offset ?? 'level'].join(':')">
      <header><strong>{{ row.group }}<template v-if="row.baseline_comparison"> 对比 {{ row.baseline_comparison.group }}</template> · {{ row.header }}</strong><span v-if="row.dataset" class="dataset">数据集：{{ row.dataset }}</span>
        <el-tag size="small" :type="['exact_match', 'rounded_match'].includes(row.status) ? 'success' : row.status === 'numeric_mismatch' ? 'danger' : 'warning'">{{ row.label }}</el-tag></header>
      <template v-if="row.baseline_comparison">
        <p>{{ row.claim_source?.heading ?? '摘要' }}{{ row.baseline_comparison.direction === 'decrease' ? '降幅' : '增幅' }}：{{ row.claim_source?.value ?? row.abstract_value }}{{ row.inherited_unit }}　按表推算：{{ row.baseline_comparison.formula }}</p>
        <p v-if="row.baseline_comparison.reporting_precision">按声明保留 {{ row.baseline_comparison.reporting_precision.places }} 位小数，四舍五入为 {{ row.baseline_comparison.reporting_precision.rounded_value }}{{ row.change_basis === 'points' ? ' 个百分点' : '%' }}。</p>
        <p>舍入前差值（推算 − 声明）：{{ row.diff > 0 ? '+' : '' }}{{ row.diff }} {{ row.diff_unit }}</p>
      </template>
      <p v-else>{{ row.claim_source?.heading ?? '摘要' }}：{{ row.claim_source?.value ?? row.abstract_value }}　表格：{{ row.cell }}　差值（表格 − 声明）：{{ row.diff > 0 ? '+' : '' }}{{ row.diff }} {{ row.diff_unit }}</p>
      <details><summary>{{ row.section }} · 文档第 {{ row.table }} 个表 · 第 {{ row.row }} 行第 {{ row.column }} 列</summary>
        <template v-if="row.conclusion_binding">
          <p>模型依据：{{ row.conclusion_binding.model }}</p>
          <p>实验条件：{{ row.conclusion_binding.condition }} · {{ row.conclusion_binding.caption }}</p>
          <p v-if="row.conclusion_binding.aggregation">统计口径：{{ row.conclusion_binding.aggregation }}</p>
        </template>
        <template v-if="row.cell_metric">
          <p><template v-if="row.cell_metric.caption">{{ row.cell_metric.caption }} · </template>{{ row.cell_metric.record }} {{ row.cell_metric.row_subject }} · {{ row.cell_metric.header }}</p>
          <p>单元格原文：{{ cellPart(row.cell_metric.text, 0, row.cell_metric.start) }}<mark>{{ cellPart(row.cell_metric.text, row.cell_metric.start, row.cell_metric.end) }}</mark>{{ cellPart(row.cell_metric.text, row.cell_metric.end) }}</p>
          <p>模型依据：{{ row.cell_metric.model_basis }}</p>
        </template>
        <p v-if="row.subtask_evidence">子任务配对依据：{{ row.subtask_evidence }}</p>
        <p v-if="row.dataset && row.dataset_column">数据集依据：第 {{ row.row }} 行第 {{ row.dataset_column }} 列“{{ row.dataset }}”</p>
        <p v-if="row.configuration?.length">模型行配置：{{ row.configuration.map(c => c.header + '：' + (c.value || '未填写')).join('；') }}</p>
        <template v-if="row.baseline_comparison">
          <p>模型原值：{{ row.group }} · 第 {{ row.row }} 行第 {{ row.column }} 列：{{ row.cell }}</p>
          <p>基线原值：{{ row.baseline_comparison.group }} · 第 {{ row.baseline_comparison.row }} 行第 {{ row.baseline_comparison.column }} 列：{{ row.baseline_comparison.cell }}</p>
          <p v-if="row.baseline_comparison.configuration?.length">基线行配置：{{ row.baseline_comparison.configuration.map(c => c.header + '：' + (c.value || '未填写')).join('；') }}</p>
          <p>计算所用原值单位：{{ row.baseline_comparison.calculation_unit }}</p>
          <p v-if="row.baseline_comparison.scale_note">{{ row.baseline_comparison.scale_note }}</p>
        </template>
        <p v-if="row.change_basis">变化口径：{{ row.change_basis === 'relative' ? '相对变化率（%）' : '绝对变化（百分点）' }}</p>
        <p v-if="row.claim_source">声明出处：{{ row.claim_source.heading }} · 节内第 {{ row.claim_source.line }} 行</p>
        <blockquote>{{ row.claim_source?.evidence ?? row.abstract_evidence }}</blockquote></details>
    </article>
    <p v-if="data.summary.unlinked_cells">另有 {{ data.summary.unlinked_cells }} 个单元格未关联到数值声明，不计入一致项。</p>
    <details v-if="data.notices.length" class="notices"><summary>待核对 · {{ data.notices.length }} 条</summary>
      <ul><li v-for="(notice, i) in data.notices" :key="i">{{ notice }}</li></ul></details>
  </section>
</template>
<script setup lang="ts">
import type { NumericTableComparison } from '@/api/numericTableEvidence'
import { computed } from 'vue'
const props = defineProps<{ data: NumericTableComparison }>()
const cellPart = (text: string, from: number, to?: number) => Array.from(text).slice(from, to).join('')
const scope = computed(() => props.data.conclusion_scope)
const scopeText = computed(() => {
  const s = scope.value
  if (!s) return ''
  if (s.status === 'not_found') return '未定位到独立结论章节，本次仅核对摘要。'
  if (s.status === 'partial') return '结论未完整核对，原因见待核对说明。'
  if (!s.recognized) return '结论中未识别出可按表核对的数值声明，不计为一致。'
  return `结论数值声明：识别 ${s.recognized} 项，已按表核对 ${s.matched} 项。`
})
const rank = (status: string) => status === 'numeric_mismatch' ? 0 : status === 'near_mismatch' ? 1 : 2
const ordered = computed(() => [...props.data.findings].sort((a, b) =>
  rank(a.status) - rank(b.status) || a.table - b.table || a.row - b.row || a.column - b.column))
</script>
<style scoped>
.table-evidence { min-width: 0; border-top: 1px solid #d9e1e0; padding-top: 10px; overflow-wrap: anywhere; }
.table-evidence h4, .table-evidence p { margin: 4px 0; }
.table-evidence article { padding: 9px 0; border-bottom: 1px solid #e1e7e6; }
.table-evidence header { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.dataset { color: #496459; font-size: 13px; }
.scope { color: #52616a; }
.table-evidence summary { cursor: pointer; color: #43685a; }
.table-evidence blockquote { margin: 6px 0; padding-left: 10px; border-left: 2px solid #91ada3; }
.table-evidence mark { color: inherit; background: #fff1b8; }
.notices { margin-top: 8px; }
</style>

<template>
  <section class="numbers-result" aria-label="摘要与结果章节对照">
    <el-alert v-if="data.llm?.error" :title="data.llm.error" type="warning" :closable="false" />
    <p v-if="data.sections">比对范围：摘要 ↔ {{ data.sections.results_headings.join('、') }}<template v-if="data.sections.included_count > data.sections.results_headings.length">等 {{ data.sections.included_count }} 节</template><template v-if="data.sections.fallback_to_main_text">（未定位独立结果章节）</template></p>
    <el-alert v-if="data.sections?.omitted_count" :title="`另有 ${data.sections.omitted_count} 节为空或超过比对长度，未纳入本次检测。`" type="warning" :closable="false" />
    <h4 v-if="data.table_comparison">摘要与结果段落对照</h4>
    <div class="number-summary">
      <span>已配对 <strong>{{ summary.matched ?? 0 }}</strong></span>
      <span>一致 <strong>{{ summary.exact_match ?? 0 }}</strong></span>
      <span>轻微差异 <strong>{{ summary.near_mismatch ?? 0 }}</strong></span>
      <span>不一致 <strong>{{ summary.numeric_mismatch ?? 0 }}</strong></span>
    </div>
    <el-table v-if="data.comparison.matches.length" :data="data.comparison.matches">
      <el-table-column label="数值声明" min-width="140"><template #default="{ row }">{{ row.claim_a.property || '待核对指标' }}</template></el-table-column>
      <el-table-column label="摘要" prop="claim_a.raw_value" min-width="95" />
      <el-table-column label="结果章节" min-width="95"><template #default="{ row }">{{ row.claim_b?.raw_value || '—' }}</template></el-table-column>
      <el-table-column label="差值（结果 − 摘要）" min-width="138"><template #default="{ row }">{{ row.diff == null ? '—' : (row.diff > 0 ? '+' : '') + row.diff }}<template v-if="row.diff != null && row.diff_unit"> {{ row.diff_unit }}</template></template></el-table-column>
      <el-table-column label="判定" prop="label" min-width="110" />
    </el-table>
    <p v-if="!summary.matched">摘要与结果段落未配对，不计为数值一致。</p>
    <NumericTableEvidence v-if="data.table_comparison" :data="data.table_comparison" />
    <details v-if="sides.some(side => data.raw[side].length)">
      <summary>原文证据与候选</summary>
      <div v-for="side in sides" :key="side"><h5>{{ side === 'A' ? '摘要' : '结果章节' }} · {{ data.raw[side].length }} 项</h5>
        <ul><li v-for="(item, index) in data.raw[side]" :key="index"><strong>{{ item.raw_value }}</strong> {{ item.evidence }}</li></ul>
      </div>
    </details>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import NumericTableEvidence from './NumericTableEvidence.vue'
import type { NumericTableComparison } from '@/api/numericTableEvidence'
const sides = ['A', 'B'] as const
const props = defineProps<{ data: {
  llm?: { error: string | null }; raw: Record<'A' | 'B', { raw_value: string; evidence?: string }[]>
  sections?: { results_headings: string[]; included_count: number; omitted_count: number; fallback_to_main_text: boolean }
  comparison: { summary: Record<string, number>; matches: unknown[] }
  table_comparison?: NumericTableComparison
} }>()
const summary = computed(() => props.data.comparison.summary)
</script>

<style scoped>
.numbers-result { display: grid; gap: 10px; font-size: 13px; }
.number-summary { display: flex; flex-wrap: wrap; gap: 8px 18px; color: #52616a; }
.numbers-result p, .numbers-result h5 { margin: 0; }
.numbers-result details { border-top: 1px solid #e2e8eb; padding-top: 9px; }
.numbers-result summary { cursor: pointer; margin-bottom: 6px; }
.numbers-result ul { margin: 6px 0 12px; padding-left: 20px; overflow-wrap: anywhere; }
</style>

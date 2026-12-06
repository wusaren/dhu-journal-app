<template>
  <details v-if="result?.status === 'completed'" class="batch-terms">
    <summary>候选 {{ result.total_terms }} <template v-if="result.language !== 'zh'">· 疑似新术语 {{ result.new_count }}</template> · 相似 {{ result.similar_count }} 组</summary>
    <div v-if="result.candidate_terms?.length"><strong>候选术语</strong><p>{{ result.candidate_terms.join('、') }}</p></div>
    <div v-if="result.new_terms?.length"><strong>疑似新术语</strong><p>{{ result.new_terms.join('、') }}</p></div>
    <div v-if="result.similar_pairs?.length"><strong>相似术语对</strong><ul><li v-for="(pair, index) in result.similar_pairs" :key="index">{{ pair.term1 }} / {{ pair.term2 }}</li></ul></div>
    <p v-for="warning in result.warnings || []" :key="warning" class="term-warning">{{ warning }}</p>
  </details>
  <span v-else-if="result">{{ result.status === 'pending' ? '术语待检测' : '术语未完成' }}</span>
  <span v-else>未选择</span>
</template>

<script setup lang="ts">
import type { BatchTermCheck } from '@/api/operatorService'
defineProps<{ result?: BatchTermCheck | null }>()
</script>

<style scoped>
.batch-terms { min-width: 0; font-size: 13px; line-height: 1.6; overflow-wrap: anywhere; }
.batch-terms summary { cursor: pointer; color: #38584e; }
.batch-terms div { margin-block: 5px; }
.batch-terms p, .batch-terms ul { margin: 0; }
.batch-terms ul { padding-inline-start: 18px; }
.term-warning { color: #855d35; }
</style>

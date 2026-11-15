<template>
  <section class="writing-origin-summary" aria-label="关联的写作来源">
    <header><div><span>写作来源</span><strong>{{ origin.fields.title || origin.fields.direction }}</strong></div><el-button v-if="openable" text :icon="Reading" :disabled="disabled" @click="emit('open', origin.adviceId)">查看原建议</el-button></header>
    <div class="origin-meta"><span>{{ origin.fields.discipline || '专业未填写' }}</span><span>{{ writingStageLabels[origin.fields.stage] || origin.fields.stage }}</span><span>生成 {{ adviceTime(origin.generatedAt) }}</span><span>建议 {{ origin.adviceId.slice(0, 8) }}</span></div>
    <details><summary>生成时需求</summary><dl><div><dt>研究方向</dt><dd>{{ origin.fields.direction || '未填写' }}</dd></div><div><dt>具体需求</dt><dd>{{ origin.fields.requirements || '未填写' }}</dd></div></dl></details>
  </section>
</template>

<script setup lang="ts">
import { Reading } from '@element-plus/icons-vue'
import type { WritingAdviceOrigin } from '@/api/paperCheckHistoryService'
import { adviceTime, writingStageLabels } from '@/api/writingAdviceUi'
withDefaults(defineProps<{ origin: WritingAdviceOrigin; openable?: boolean; disabled?: boolean }>(), { openable: true })
const emit = defineEmits<{ open: [id: string] }>()
</script>

<style scoped>
.writing-origin-summary { min-width: 0; padding: 18px 0; border-top: 1px solid #e6ecef; border-bottom: 1px solid #e6ecef; margin: 18px 0; }.writing-origin-summary header { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; flex-wrap: wrap; }.writing-origin-summary header > div { min-width: 0; flex: 1; }.writing-origin-summary header span { display: block; font-size: 11px; color: #84948c; margin-bottom: 9px; }.writing-origin-summary strong { font-size: 13px; color: #536871; line-height: 1.8; font-weight: 500; overflow-wrap: anywhere; }.writing-origin-summary header .el-button { font-size: 12px; padding: 0; min-height: 28px; flex-shrink: 0; }.origin-meta { display: flex; flex-wrap: wrap; gap: 7px 18px; color: #8a98a1; font-size: 11px; line-height: 1.8; margin-top: 12px; overflow-wrap: anywhere; }.writing-origin-summary details { margin-top: 14px; }.writing-origin-summary summary { font-size: 12px; color: #72867d; cursor: pointer; }.writing-origin-summary dl { margin: 12px 0 0; font-size: 12px; line-height: 1.9; }.writing-origin-summary dl > div { display: grid; grid-template-columns: 80px minmax(0, 1fr); gap: 10px; margin-top: 8px; }.writing-origin-summary dt { color: #8c9aa3; }.writing-origin-summary dd { margin: 0; color: #637781; white-space: pre-wrap; overflow-wrap: anywhere; }
@media (max-width: 600px) { .writing-origin-summary dl > div { grid-template-columns: minmax(0, 1fr); gap: 2px; } }
</style>

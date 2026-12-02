<template>
  <section class="format-run-result" aria-label="格式检测结果">
    <header class="run-heading">
      <h3>{{ record.title }}</h3>
      <span class="result-state" :class="{ 'is-incomplete': status !== '已完成' }">{{ status }}</span>
    </header>
    <div class="run-meta">
      <time :datetime="record.createdAt">{{ date }}</time>
      <span v-if="scope">{{ scope }}</span>
      <span>轮次 {{ record.id.slice(0, 8) }}</span>
    </div>
    <dl class="result-numbers">
      <div><dt>检查项</dt><dd><strong>{{ record.total ?? '--' }}</strong></dd></div>
      <div><dt>通过</dt><dd><strong>{{ record.passed ?? '--' }}</strong></dd></div>
      <div><dt>未通过</dt><dd><strong class="is-failed">{{ record.failed ?? '--' }}</strong></dd></div>
    </dl>
    <div v-if="$slots.actions" class="run-actions"><slot name="actions" /></div>
    <el-alert v-for="warning in model?.warnings || []" :key="warning" :title="warning" type="warning" :closable="false" />
    <FormatCheckDetails v-if="model" :key="record.id" :model="model" />
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type { FormatResultDetails } from '@/api/formatResultUi'
import type { PaperCheckRun } from '@/api/paperCheckHistoryService'
import { thesisModules } from '@/stores/degreeWorkspace'
import FormatCheckDetails from './FormatCheckDetails.vue'

const props = defineProps<{ record: PaperCheckRun; model: FormatResultDetails | null }>()
const date = computed(() => new Date(props.record.createdAt).toLocaleString('zh-CN', {
  year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false,
}))
const scope = computed(() => props.record.modules?.map(id => thesisModules.find(module => module.id === id)?.label || id).join('、'))
const status = computed(() => {
  if (props.record.status === 'running' || props.record.status === 'uncertain') return '待确认'
  if (props.record.status === 'failed') return '未能检查'
  return props.record.incomplete || props.model?.incomplete || props.record.status === 'partial' ? '待核对' : '已完成'
})
</script>

<style scoped>
.format-run-result { min-width: 0; color: #35454f; }
.run-heading { display: flex; align-items: baseline; justify-content: space-between; gap: 8px 14px; }
.run-heading h3 { min-width: 0; margin: 0; font-size: 17px; line-height: 1.4; font-weight: 600; overflow-wrap: anywhere; }
.result-state { flex-shrink: 0; color: #356e5d; font-size: 12px; }
.result-state.is-incomplete { color: #885a26; }
.run-meta { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 12px; margin: 5px 0 10px; font-size: 12px; color: #61707a; line-height: 1.5; overflow-wrap: anywhere; }
.result-numbers { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px 16px; margin: 0 0 10px; }
.result-numbers > div { display: flex; flex-wrap: wrap; align-items: baseline; gap: 1px 7px; }
.result-numbers dt { color: #5f6d75; font-size: 12px; }
.result-numbers dd { order: -1; margin: 0; font-variant-numeric: tabular-nums; }
.result-numbers strong { color: #365e56; font-size: 22px; font-weight: 600; line-height: 1.2; }
.result-numbers .is-failed { color: #a24739; }
.run-actions { display: flex; flex-wrap: wrap; gap: 6px 8px; margin-bottom: 4px; }
.run-actions :deep(.el-button) { margin: 0; }
.format-run-result > .el-alert { margin-top: 8px; }
</style>

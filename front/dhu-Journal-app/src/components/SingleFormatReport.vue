<template>
  <el-dialog :model-value="modelValue" title="单篇论文格式检测报告" width="min(960px, calc(100vw - 24px))" top="5vh" class="single-format-report" append-to-body @update:model-value="emit('update:modelValue', $event)">
    <div v-loading="loading" class="single-report-body">
      <el-alert v-if="error" :title="error" type="error" :closable="false" />
      <template v-if="report">
        <div class="report-identity"><h3>{{ report.title }}.docx</h3><span>{{ report.format_profile_label || '规则检测' }}</span></div>
        <div class="report-summary"><div><span>检查项</span><strong>{{ report.summary.total_checks ?? '-' }}</strong></div><div><span>通过</span><strong class="passed">{{ report.summary.passed_checks ?? '-' }}</strong></div><div><span>未通过</span><strong class="failed">{{ report.summary.failed_checks ?? '-' }}</strong></div><div><span>通过率</span><strong>{{ report.summary.pass_rate == null ? '-' : report.summary.pass_rate + '%' }}</strong></div></div>
        <div class="report-source"><span>来源：已保存的检测报告</span><span v-if="report.template_snapshot?.sha256">项目模板快照：{{ report.template_snapshot.sha256.slice(0, 12) }}</span></div>
        <pre class="single-report-text">{{ report.report_text }}</pre>
      </template>
    </div>
    <template #footer><el-button @click="emit('update:modelValue', false)">关闭</el-button><el-button v-if="report" type="primary" :icon="Download" @click="download">下载 TXT 报告</el-button></template>
  </el-dialog>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import { Download } from '@element-plus/icons-vue'
import apiClient from '@/api/axios'

interface FormatReport {
  file_id: number; title: string; report_text: string; sha256: string
  summary: { total_checks: number | null; passed_checks: number | null; failed_checks: number | null; pass_rate: number | null }
  template_snapshot?: { sha256: string }
  format_profile_label?: string
}
const props = defineProps<{ modelValue: boolean; fileId: number | null }>()
const emit = defineEmits<{ 'update:modelValue': [value: boolean] }>()
const loading = ref(false), error = ref(''), report = ref<FormatReport | null>(null)
let revision = 0
watch(() => [props.modelValue, props.fileId], async () => {
  const current = ++revision
  if (!props.modelValue || !props.fileId) return
  report.value = null; error.value = ''; loading.value = true
  try {
    const response = await apiClient.get(`/agent/files/${props.fileId}/format-report`) as unknown as { success: boolean; data: FormatReport }
    if (current === revision) report.value = response.data
  } catch (failure: any) { if (current === revision) error.value = failure.message || '报告暂时无法读取' }
  finally { if (current === revision) loading.value = false }
}, { immediate: true })
const download = () => { if (report.value) window.open(`/api/agent/files/${report.value.file_id}/format-report?download=1`, '_blank', 'noopener') }
</script>

<style scoped>
.single-report-body { min-height: 220px; }
:global(.single-format-report) { max-height: 90dvh; display: flex; flex-direction: column; }
:global(.single-format-report .el-dialog__body) { overflow: auto; min-height: 0; }
.report-identity { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; }
.report-identity h3 { font-size: 18px; margin: 0 0 18px; overflow-wrap: anywhere; }
.report-identity > span { color: #8a929d; font-size: 12px; white-space: nowrap; }
.report-summary { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); padding: 16px 0; border-top: 1px solid #e7eaee; border-bottom: 1px solid #e7eaee; gap: 12px; }
.report-summary > div { display: flex; flex-direction: column; gap: 9px; }
.report-summary span { color: #8a929d; font-size: 12px; }
.report-summary strong { color: #29313e; font-size: 24px; line-height: 1.3; }
.report-summary .passed { color: #26815c; }
.report-summary .failed { color: #bb4438; }
.report-source { display: flex; flex-wrap: wrap; gap: 6px 18px; margin: 13px 0; color: #8a929d; font-size: 12px; }
.single-report-text { margin: 0; padding: 18px; background: #f7f8fa; color: #364152; line-height: 1.8; font-size: 13px; white-space: pre-wrap; overflow-wrap: anywhere; max-height: 47dvh; overflow: auto; }
@media (max-width: 500px) { .report-summary { grid-template-columns: repeat(2, minmax(0, 1fr)); } .report-summary strong { font-size: 20px; } .single-report-text { font-size: 12px; padding: 12px; max-height: 34dvh; } }
</style>

<template>
  <section class="numeric-workbench">
    <header class="numeric-heading">
      <div>
        <h2>论文数值一致性检测</h2>
        <p>摘要与结果章节 · 数值声明对比</p>
      </div>
    </header>

    <form @submit.prevent="compare">
      <div class="numeric-toolbar">
        <h3 class="file-heading">论文文档</h3>
        <el-radio-group v-model="language" size="small" aria-label="检测语言" :disabled="busy">
          <el-radio-button value="zh">中文</el-radio-button>
          <el-radio-button value="en">英文</el-radio-button>
        </el-radio-group>
      </div>
      <input ref="fileInput" type="file" accept=".docx" aria-label="论文文件" :disabled="busy" hidden @change="pickFile">
      <div class="paper-file">
        <div class="paper-icon"><el-icon><Document /></el-icon></div>
        <div class="paper-name">
          <strong>{{ paperFile?.name || '未选择论文' }}</strong>
          <span>{{ paperFile ? fileDescription : 'DOCX · 最大 10 MB' }}</span>
        </div>
        <el-tag v-if="paperFile" :type="result ? 'success' : busy ? 'warning' : 'info'" effect="plain">
          {{ result ? '检测完成' : busy ? '检测中' : '待检测' }}
        </el-tag>
        <el-button :icon="Upload" :disabled="busy" @click="fileInput?.click()">
          {{ paperFile ? '更换文件' : '选择论文' }}
        </el-button>
      </div>
      <div class="numeric-toolbar numeric-submit">
        <div v-if="qwenConfigured" class="numeric-model">
          <el-checkbox v-model="useLLM" :disabled="busy">允许将摘要与结果段发送至云端进行语义匹配</el-checkbox>
        </div>
        <el-button native-type="submit" type="primary" :icon="Search" :loading="busy"
          :disabled="!paperFile">开始检测</el-button>
      </div>
    </form>

    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <section v-if="result" class="numeric-results" aria-label="检测结果">
      <div class="numeric-result-heading">
        <h3>检测报告</h3>
        <el-tag :type="result.mode === 'qwen' ? 'success' : 'info'" effect="plain">
          {{ result.mode === 'qwen' ? '语义匹配 · 规则判差' : result.mode === 'local_exact' ? '本地同表述初筛' : '英文规则初筛' }}
        </el-tag>
      </div>
      <el-alert v-if="result.llm.error" :title="result.llm.error" type="warning" :closable="false" />
      <h4 v-if="result.table_comparison">摘要与结果段落对照</h4>
      <dl class="numeric-metrics">
        <div v-for="metric in metrics" :key="metric.label">
          <dt>{{ metric.label }}</dt>
          <dd :class="metric.color">{{ metric.value }}</dd>
        </div>
      </dl>
      <div v-if="result.language === 'zh'" class="source-strip">
        <span v-for="side in sides" :key="side">
          {{ sectionNames[side] }}：模型提取 <strong>{{ result.extraction[side].uie_count }}</strong> ·
          规则补召回 <strong>{{ result.extraction[side].rule_count }}</strong>
        </span>
      </div>
      <div v-if="result.comparison.matches.length" class="numeric-table-scroll">
        <table class="numeric-table">
          <thead><tr><th>数值声明</th><th>摘要</th><th>正文结果</th><th>差值（正文 − 摘要）</th><th>判定</th></tr></thead>
          <tbody>
            <tr v-for="row in result.comparison.matches" :key="row.claim_a.index">
              <td>{{ row.claim_a.property || '待核对指标' }}</td>
              <td>{{ row.claim_a.raw_value }}</td>
              <td>{{ row.claim_b?.raw_value ?? '—' }}</td>
              <td>{{ row.diff == null ? '—' : (row.diff > 0 ? '+' : '') + row.diff }}<template v-if="row.diff != null && row.diff_unit"> {{ row.diff_unit }}</template></td>
              <td><el-tag size="small" effect="light" :type="tagType(row.status)">{{ row.label }}</el-tag></td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-else class="numeric-empty">没有可直接比较的结果声明，候选仍可在下方核对。</p>
      <p v-if="unresolved" class="numeric-empty">未配对或未进入比较的候选 {{ unresolved }} 项，不计为一致。</p>
      <details class="numeric-evidence">
        <summary>候选与原文证据</summary>
        <section v-for="side in sides" :key="side">
          <h4>{{ sectionNames[side] }} · {{ result.raw[side].length }} 个候选</h4>
          <ul>
            <li v-for="(item, index) in result.raw[side]" :key="index">
              <strong>{{ item.raw_value }}</strong>
              <el-tag size="small" effect="plain" :type="item.candidate_source === 'rule' ? 'info' : 'success'">
                {{ item.candidate_source === 'uie' ? '模型提取' : item.candidate_source === 'rule' ? '规则补召回' : '英文提取' }}
              </el-tag>
              <span v-if="item.evidence">{{ item.evidence }}</span>
            </li>
          </ul>
        </section>
      </details>
      <NumericTableEvidence v-if="result.table_comparison" :data="result.table_comparison" />
    </section>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { Document, Search, Upload } from '@element-plus/icons-vue'
import apiClient from '@/api/axios'
import NumericTableEvidence from '@/components/NumericTableEvidence.vue'
import type { NumericTableComparison } from '@/api/numericTableEvidence'

type Side = 'A' | 'B'
type Candidate = { raw_value: string; evidence?: string; candidate_source?: 'uie' | 'rule' }
type Claim = { index: number; property: string; raw_value: string }
type Match = { status: string; label: string; claim_a: Claim; claim_b: Claim | null; diff: number | null; diff_unit?: string | null }
type Result = {
  success: true
  language: 'zh' | 'en'
  mode: 'local_exact' | 'english_rules' | 'qwen'
  llm: { error: string | null }
  extraction: Record<Side, { uie_count?: number; rule_count?: number }>
  raw: Record<Side, Candidate[]>
  comparison: { summary: Record<string, number>; matches: Match[] }
  table_comparison?: NumericTableComparison
}
const emit = defineEmits<{ busy: [value: boolean] }>()

const sides = ['A', 'B'] as const
const sectionNames = { A: '摘要', B: '正文结果' }
const language = ref<'zh' | 'en'>('zh')
const fileInput = ref<HTMLInputElement | null>(null)
const paperFile = ref<File | null>(null)
const maxFileBytes = 10 * 1024 * 1024
const qwenConfigured = ref(false)
const useLLM = ref(false)
const busy = ref(false)
const error = ref('')
const result = ref<Result | null>(null)
const fileDescription = computed(() => {
  const bytes = paperFile.value?.size ?? 0
  const size = bytes >= 1024 * 1024 ? (bytes / (1024 * 1024)).toFixed(1) + ' MB' : Math.ceil(bytes / 1024) + ' KB'
  return 'DOCX · ' + size
})

const metrics = computed(() => {
  const values = result.value?.comparison.summary
  return [
    { label: '已配对', value: values?.matched ?? 0, color: '' },
    { label: '一致', value: values?.exact_match ?? 0, color: 'consistent' },
    { label: '轻微差异', value: values?.near_mismatch ?? 0, color: 'warning' },
    { label: '数值不一致', value: values?.numeric_mismatch ?? 0, color: 'mismatch' }
  ]
})
const unresolved = computed(() => result.value
  ? Math.max(0, result.value.raw.A.length + result.value.raw.B.length - 2 * (result.value.comparison.summary.matched ?? 0)) : 0)

onMounted(async () => {
  try {
    const status = await apiClient.get('/numeric-consistency/status') as unknown as { qwen_configured: boolean }
    qwenConfigured.value = status.qwen_configured
  } catch { /* Local controls remain available. */ }
})
watch([language, useLLM], () => { result.value = null; error.value = '' })
const pickFile = (event: Event) => {
  const input = event.target as HTMLInputElement
  const selected = input.files?.[0]
  input.value = ''
  if (!selected || busy.value) return
  result.value = null
  error.value = ''
  if (!/\.docx$/i.test(selected.name) || !selected.size || selected.size > maxFileBytes) {
    paperFile.value = null
    error.value = '请选择不超过 10 MB 的非空 DOCX 论文。'
    return
  }
  paperFile.value = selected
}
const tagType = (status: string) => status === 'exact_match' ? 'success'
  : status === 'numeric_mismatch' ? 'danger' : status === 'near_mismatch' ? 'warning' : 'info'
const compare = async () => {
  if (busy.value || !paperFile.value) return
  busy.value = true
  emit('busy', true)
  error.value = ''
  result.value = null
  try {
    const form = new FormData()
    form.append('file', paperFile.value)
    form.append('language', language.value)
    form.append('useLLM', String(useLLM.value))
    const reply = await apiClient.post('/numeric-consistency/compare', form, {
      timeout: 285000, headers: { 'Content-Type': 'multipart/form-data' }
    }) as unknown as Result
    if (!reply?.success || !reply.comparison) throw new Error('未取得有效的检测结果，请重试。')
    result.value = reply
  } catch (failure) {
    error.value = failure instanceof Error ? failure.message : '检测未完成，请重试。'
  } finally { busy.value = false; emit('busy', false) }
}
</script>

<style scoped>
.numeric-workbench { max-width: 1160px; margin: 0 auto; padding: 24px; color: #26333c; }
.numeric-heading, .numeric-toolbar, .numeric-result-heading { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; }
.numeric-heading h2 { margin: 0; font-size: 22px; }
.numeric-heading p { margin: 7px 0 0; color: #61707b; font-size: 13px; }
.numeric-toolbar { margin: 16px 0 12px; }
.file-heading { margin: 0; font-size: 16px; }
.paper-file { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; min-height: 76px; box-sizing: border-box; padding: 14px 16px; border: 1px solid #dce5e9; border-radius: 6px; background: #f8fafb; }
.paper-icon { display: grid; place-items: center; flex: 0 0 36px; height: 40px; border-radius: 5px; color: #32658a; background: #eaf2f7; font-size: 20px; }
.paper-name { display: grid; gap: 5px; flex: 1 1 150px; min-width: 0; overflow-wrap: anywhere; font-size: 14px; }
.paper-name span { color: #64727d; font-size: 12px; }
.numeric-model { display: flex; align-items: center; flex-wrap: wrap; gap: 0 10px; min-width: 0; }
.numeric-empty { color: #64727d; font-size: 13px; }
.numeric-model :deep(.el-checkbox) { max-width: 100%; height: auto; white-space: normal; }
.numeric-submit { border-bottom: 1px solid #dfe6eb; padding-bottom: 16px; }
.numeric-submit > .el-button { margin-left: auto; }
.numeric-result-heading h3 { margin: 0; font-size: 17px; }
.numeric-metrics { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); margin: 12px 0 0; border-block: 1px solid #e0e6eb; background: #f5f8fa; }
.numeric-metrics div { padding: 12px; border-right: 1px solid #e0e6eb; }
.numeric-metrics div:last-child { border-right: 0; }
.numeric-metrics dt { font-size: 12px; color: #61707b; }
.numeric-metrics dd { margin: 3px 0 0; font-size: 24px; font-weight: 650; }
.consistent { color: #19734c; } .warning { color: #9a580e; } .mismatch { color: #ab3039; }
.source-strip { display: flex; gap: 6px 24px; flex-wrap: wrap; padding: 12px 0; font-size: 13px; color: #52616d; }
.numeric-table-scroll { max-width: 100%; overflow: auto; }
.numeric-table { width: 100%; border-collapse: collapse; min-width: 490px; font-size: 13px; }
.numeric-table th, .numeric-table td { padding: 10px 8px; text-align: left; border-bottom: 1px solid #e0e6eb; overflow-wrap: anywhere; }
.numeric-table th { background: #f5f8fa; color: #52616d; font-weight: 600; }
.numeric-evidence { margin-top: 14px; font-size: 13px; }
.numeric-evidence summary { cursor: pointer; color: #32658a; }
.numeric-evidence ul { padding-left: 20px; }
.numeric-evidence li { padding: 5px 0; overflow-wrap: anywhere; }
.numeric-evidence li > * { margin-right: 8px; }
@media (max-width: 760px) {
  .numeric-workbench { padding: 15px; }
  .numeric-metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>

<template>
  <el-dialog v-model="visible" title="核对参考论文" width="min(840px, calc(100vw - 24px))" append-to-body
    :close-on-click-modal="false" :close-on-press-escape="!busy || !!termProgress" :show-close="!busy || !!termProgress"
    @close="cancelTermLookup" @closed="afterClose">
    <section :aria-busy="busy" class="condition-review">
      <el-alert v-if="error" :title="error" type="error" :closable="false" />
      <el-alert v-if="stale" :title="historyId ? '写作需求已修改，请重新读取历史条件。' : '写作需求已修改，请重新提议条件。'" type="warning" :closable="false" />
      <header class="review-heading"><h3>核对条件</h3><el-button v-if="!historyId || !previewToken || stale" :icon="Refresh" :loading="busy && !previewToken" :disabled="busy" @click="propose">{{ historyId ? '重新读取条件' : '重新提议' }}</el-button></header>
      <dl v-if="reusedFrom" class="review-context">
        <dt>条件来源</dt><dd>{{ reusedFrom.subject || '未命名主题' }} · {{ adviceTime(reusedFrom.checked_at) }}</dd>
        <dt>本次主题</dt><dd>{{ fields.title.trim() || fields.direction.trim() || '当前写作需求' }}</dd>
      </dl>
      <p v-if="limited" class="notice">只列出前 8 条提议，其余可按需补充。</p>
      <p v-if="!rows.length && !busy" class="notice">暂无可用条件</p>
      <div class="condition-rows">
        <div v-for="(row, i) in rows" :key="row.id" class="condition-row">
          <div class="condition-top">
            <div class="condition-tools"><span class="condition-origin">{{ i + 1 }} · {{ row.source ? origins[row.source] : '手动添加' }}</span>
              <el-tag v-if="row.text.trim() && !rowTerms(row).length" type="warning" size="small" effect="plain">{{ row.mode === 'excluded' ? '待填排除词' : '待确认核对词' }}</el-tag></div>
            <div class="condition-tools"><el-button v-if="row.mode !== 'excluded'" text :icon="Search" :loading="termRow === row.id" :disabled="busy || stale || !previewToken || !row.text.trim() || row.text.length > 200" @click="findTerms([row])">查找核对词</el-button>
              <el-tooltip content="删除条件"><el-button text :icon="Delete" :disabled="busy" :aria-label="`删除条件 ${i + 1}`" @click="rows.splice(i, 1)" /></el-tooltip></div>
          </div>
          <el-input v-model="row.text" maxlength="200" placeholder="条件说明" :disabled="busy" :aria-label="`条件说明 ${i + 1}`" />
          <div class="condition-settings">
            <el-select v-model="row.kind" :disabled="busy" :aria-label="`条件类别 ${i + 1}`"><el-option v-for="(name, key) in kinds" :key="key" :label="name" :value="key" /></el-select>
            <el-select v-model="row.mode" :disabled="busy" :aria-label="`条件优先级 ${i + 1}`"><el-option v-for="(name, key) in modes" :key="key" :label="name" :value="key" /></el-select>
            <el-input v-model="row.termsText" maxlength="304" placeholder="核对词，用顿号隔开" :disabled="busy" :aria-label="`核对词 ${i + 1}`" />
          </div>
          <div v-if="termResult(row) && !stale" class="term-results">
            <p v-if="termResult(row)?.status !== 'available'" class="notice">{{ termResult(row)?.status === 'unavailable' ? '本地术语建议不可用，可手动填写。' : '未找到有原文出处的合适用语。' }}</p>
            <ul v-else class="term-list" aria-label="论文用语建议"><li v-for="item in termResult(row)?.suggestions" :key="item.term">
              <div><strong>{{ item.term }}</strong><small>{{ item.title }}</small></div>
              <div class="condition-tools"><el-button text :icon="View" @click="showExcerpt(item, item.citation_id)">查看出处</el-button><el-button text :icon="Plus" :disabled="busy || rowTerms(row).length >= 5 || hasTerm(row, item.term)" @click="useTerm(row, item.term)">{{ hasTerm(row, item.term) ? '已加入' : '加入核对词' }}</el-button></div>
            </li></ul>
          </div>
        </div>
      </div>
      <div class="review-actions">
        <el-button text :icon="Plus" :disabled="busy || rows.length >= 8" @click="add">添加条件</el-button>
        <el-button v-if="pendingTerms.length || (termProgress && termProgress.total > 1)" :icon="Search" :loading="!!termProgress && termProgress.total > 1"
          :disabled="busy || stale || !previewToken" @click="findTerms(pendingTerms.slice(0, 3))">查找待补核对词</el-button>
        <el-button v-if="termProgress" :icon="CircleClose" @click="cancelTermLookup">停止查找</el-button>
        <el-button type="primary" :icon="Search" :disabled="busy || stale || !previewToken || !valid" @click="verify">确认并核对</el-button>
      </div>
      <p v-if="busy" role="status" class="notice">{{ termProgress ? `正在查找核对词（${termProgress.current}/${termProgress.total}）…` : previewToken ? '正在本地核对原文…' : historyId ? '正在读取历史条件…' : '正在提议条件…' }}</p>
      <WritingEvidenceResults v-if="result" :result="result" :can-advise="canAdvise" can-guide :disabled="busy || stale || saving" @source="showExcerpt" @advice="useForAdvice" @guide="showGuide">
        <template #actions>
          <el-button v-if="result.save_token" size="small" :icon="savedRecordId ? Check : DocumentAdd" :loading="saving"
            :disabled="busy || stale || !!savedRecordId || deletedRecord" @click="saveRecord">{{ deletedRecord ? '已删除' : savedRecordId ? '已保存' : '保存核对' }}</el-button>
          <el-tooltip v-if="savedRecordId" content="查看已保存核对"><el-button size="small" :icon="Clock" aria-label="查看已保存核对" @click="openSaved" /></el-tooltip>
          <el-button size="small" :icon="Download" :disabled="busy || stale" @click="downloadRecord">下载核对记录</el-button>
        </template>
      </WritingEvidenceResults>
    </section>
    <template #footer><el-button :disabled="busy && !termProgress" @click="visible = false">关闭</el-button></template>
  </el-dialog>
  <KnowledgeExcerpt v-model="excerptOpen" :citation-id="excerptId" :expected-sha256="excerptHash" :expected-resource-id="excerptResource" />
  <PaperWritingGuide ref="writingGuide" v-model="guideOpen" :target="guideTarget" />
</template>

<script setup lang="ts">
import { computed, onUnmounted, ref, shallowRef, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Check, CircleClose, Clock, Delete, DocumentAdd, Download, Plus, Refresh, Search, View } from '@element-plus/icons-vue'
import { writingRequirementsService as service, writingFieldsSignature, type EvidenceCandidate, type EvidenceCondition, type EvidenceConditionPreview,
  type EvidenceTermSuggestions, type WritingFields } from '@/api/writingRequirementsService'
import { adviceTime, downloadWritingEvidence, evidenceKindLabels as kinds, evidenceModeLabels as modes, type WritingEvidenceRecord } from '@/api/writingAdviceUi'
import KnowledgeExcerpt from './KnowledgeExcerpt.vue'
import WritingEvidenceResults from './WritingEvidenceResults.vue'
import PaperWritingGuide from './PaperWritingGuide.vue'
import type { WritingGuideTarget } from '@/api/paperReferenceService'

const props = defineProps<{ fields: WritingFields; disabled: boolean; canAdvise: boolean }>()
const emit = defineEmits<{ advice: [token: string]; history: [id: string] }>()
type Origin = 'title' | 'direction' | 'requirements' | 'history'
type Row = Omit<EvidenceCondition, 'terms'> & { id: number; termsText: string; source?: Origin }
const origins: Record<Origin, string> = { title: '题目', direction: '研究方向', requirements: '写作需求', history: '历史条件' }
const visible = ref(false), busy = ref(false), error = ref(''), rows = ref<Row[]>([]), limited = ref(false)
const previewToken = ref(''), basis = ref(''), record = shallowRef<WritingEvidenceRecord | null>(null)
const historyId = ref(''), reusedFrom = shallowRef<EvidenceConditionPreview['reused_from']>()
const result = computed(() => record.value?.result ?? null)
const savedRecordId = ref(''), saving = ref(false), deletedRecord = ref(false)
const termRow = ref<number | null>(null), termReplies = ref<Record<number, { key: string; result: EvidenceTermSuggestions }>>({})
const termProgress = ref<{ current: number; total: number } | null>(null)
const excerptOpen = ref(false), excerptId = ref(''), excerptHash = ref(''), excerptResource = ref('')
const guideOpen = ref(false), guideTarget = shallowRef<WritingGuideTarget | null>(null)
const writingGuide = ref<InstanceType<typeof PaperWritingGuide>>()
let rowId = 0, sequence = 0
let termRequest: AbortController | null = null
const stale = computed(() => !!basis.value && basis.value !== writingFieldsSignature(props.fields))
const rowTerms = (row: Row) => row.termsText.split(/[、，,；;\n]/).map(term => term.trim()).filter(Boolean)
const asCondition = (row: Row): EvidenceCondition => ({ text: row.text.trim(), kind: row.kind, mode: row.mode, terms: rowTerms(row) })
const payload = computed(() => rows.value.map(asCondition))
const valid = computed(() => payload.value.length > 0 && payload.value.some(row => row.mode !== 'excluded') && payload.value.every(row =>
  row.text.length > 0 && row.text.length <= 200 && row.terms.length >= 1 && row.terms.length <= 5 && row.terms.every(term => term.length >= 2 && term.length <= 60)))
watch(payload, () => { record.value = null; excerptOpen.value = false })
watch(stale, value => { if (value) { record.value = null; excerptOpen.value = false } })
watch(record, () => { savedRecordId.value = ''; deletedRecord.value = false; guideOpen.value = false; guideTarget.value = null })

function add() {
  if (rows.value.length >= 8 || busy.value) return
  rows.value.push({ id: ++rowId, text: '', kind: 'other', mode: 'required', termsText: '' })
}
function reset() {
  cancelTermLookup()
  ++sequence; busy.value = false; rows.value = []; previewToken.value = ''; basis.value = ''; error.value = ''; record.value = null
  historyId.value = ''; reusedFrom.value = undefined
  excerptOpen.value = false; limited.value = false; termReplies.value = {}; termRow.value = null
}
function afterClose() { if (!visible.value) reset() }
function open(id = '') {
  if (props.disabled || visible.value) return false
  reset(); historyId.value = id; visible.value = true; void propose()
  return true
}
function openOutlineDraft() { if (!visible.value) writingGuide.value?.openDraft() }
defineExpose({ open, openOutlineDraft })

async function propose() {
  if (busy.value) return
  const current = ++sequence, fields = { ...props.fields }, sourceId = historyId.value
  const fallback = sourceId ? '未能读取这条历史记录的条件。' : '未能提议核对条件。'
  busy.value = true; error.value = ''; record.value = null; previewToken.value = ''; termReplies.value = {}; reusedFrom.value = undefined
  try {
    const reply = await (sourceId ? service.reuseEvidence(sourceId, fields) : service.evidencePreview(fields))
    if (current !== sequence) return
    if (!reply.success || !reply.data) throw new Error(reply.message || fallback)
    if (sourceId && reply.data.reused_from?.id !== sourceId) throw new Error(fallback)
    reusedFrom.value = reply.data.reused_from
    rows.value = reply.data.conditions.map(row => ({ id: ++rowId, text: row.text, kind: row.kind, mode: row.mode, termsText: row.terms.join('、'), source: sourceId ? 'history' : row.source }))
    previewToken.value = reply.data.preview_token; basis.value = writingFieldsSignature(fields); limited.value = reply.data.limited
  } catch (failure) {
    if (current === sequence) error.value = failure instanceof Error ? failure.message : fallback
  } finally { if (current === sequence) busy.value = false }
}

const termKey = (row: Row) => JSON.stringify([row.text.trim(), row.kind, row.mode, rowTerms(row)])
const normalizedTerm = (value: string) => value.normalize('NFKC').toLowerCase().replace(/\s+/g, '')
const hasTerm = (row: Row, term: string) => rowTerms(row).some(value => normalizedTerm(value) === normalizedTerm(term))
function termResult(row: Row) {
  const entry = termReplies.value[row.id]
  return entry?.key === termKey(row) ? entry.result : null
}
const canFindTerms = (row: Row) => row.mode !== 'excluded' && !!row.text.trim() && row.text.trim().length <= 200
const pendingTerms = computed(() => rows.value.filter(row => canFindTerms(row) && !rowTerms(row).length && !termResult(row)))
function finishTermLookup() {
  termRequest = null; termRow.value = null; termProgress.value = null; busy.value = false
}
function cancelTermLookup() {
  if (!termRequest) return
  ++sequence
  termRequest.abort()
  finishTermLookup()
}
async function findTerms(rowsToCheck: Row[]) {
  const targets = rowsToCheck.filter(canFindTerms)
  if (busy.value || stale.value || !previewToken.value || !targets.length) return
  const current = ++sequence, fields = { ...props.fields }, token = previewToken.value
  const request = new AbortController()
  termRequest = request
  busy.value = true; error.value = ''
  try {
    for (const [index, row] of targets.entries()) {
      const key = termKey(row)
      termRow.value = row.id; termProgress.value = { current: index + 1, total: targets.length }
      const reply = await service.evidenceTerms(fields, token, asCondition(row), request.signal)
      if (current !== sequence || stale.value || key !== termKey(row)) return
      if (!reply.success || !reply.data) throw new Error(reply.message || '未能查找核对词。')
      termReplies.value[row.id] = { key, result: reply.data }
    }
  } catch (failure) {
    if (current === sequence) error.value = failure instanceof Error ? failure.message : '未能查找核对词。'
  } finally { if (current === sequence) finishTermLookup() }
}
function useTerm(row: Row, term: string) {
  const suggestions = termResult(row)
  if (busy.value || stale.value || row.mode === 'excluded' || hasTerm(row, term) || rowTerms(row).length >= 5 || !suggestions) return
  row.termsText = [...rowTerms(row), term].join('、')
  termReplies.value[row.id] = { key: termKey(row), result: suggestions }
}

async function verify() {
  if (busy.value || stale.value || !valid.value || !previewToken.value) return
  const current = ++sequence, conditions = payload.value, fields = { ...props.fields }
  busy.value = true; error.value = ''; record.value = null
  try {
    const reply = await service.evidenceCheck(fields, previewToken.value, conditions)
    if (current !== sequence || stale.value || conditions !== payload.value) return
    if (!reply.success || !reply.data) throw new Error(reply.message || '本地核对未完成。')
    record.value = { subject: fields.title.trim() || fields.direction.trim(), checkedAt: reply.data.checked_at || new Date().toISOString(), conditions, result: reply.data }
  } catch (failure) {
    if (current === sequence) error.value = failure instanceof Error ? failure.message : '本地核对未完成。'
  } finally { if (current === sequence) busy.value = false }
}
function downloadRecord() {
  if (record.value && !busy.value && !stale.value && record.value.conditions === payload.value) downloadWritingEvidence(record.value)
}
async function saveRecord() {
  const current = record.value, token = current?.result.save_token
  if (!current || !token || busy.value || stale.value || saving.value || savedRecordId.value || deletedRecord.value || current.conditions !== payload.value) return
  saving.value = true
  try {
    const reply = await service.saveEvidence(token)
    if (record.value !== current) return
    if (reply.code === 'history_deleted') deletedRecord.value = true
    if (!reply.success || !reply.data?.id) throw new Error(reply.message || '本次核对未确认保存。')
    savedRecordId.value = reply.data.id
    ElMessage.success('本次核对已保存')
  } catch (failure) {
    if (record.value === current) ElMessage.error(failure instanceof Error ? failure.message : '本次核对未确认保存。')
  } finally { saving.value = false }
}
function openSaved() {
  if (!savedRecordId.value || busy.value || stale.value) return
  visible.value = false
  emit('history', savedRecordId.value)
}
function useForAdvice(token: string) {
  if (!props.canAdvise || busy.value || stale.value) return
  visible.value = false
  emit('advice', token)
}
function showExcerpt(paper: { resource_id: string; sha256: string }, id: string) {
  excerptId.value = id; excerptHash.value = paper.sha256; excerptResource.value = paper.resource_id; excerptOpen.value = true
}
function showGuide(paper: EvidenceCandidate) {
  if (!record.value || busy.value || stale.value) return
  guideTarget.value = { resource_id: paper.resource_id, sha256: paper.sha256, evidence_status: paper.status,
    outcome_type: props.fields.outcome_type, outline_subject: paper.status === 'no_match' ? undefined : record.value.subject.trim(),
    section_focus: props.fields.direction.trim() && props.fields.direction.trim() !== record.value.subject.trim() ? props.fields.direction.trim() : undefined }
  guideOpen.value = true
}
onUnmounted(reset)
</script>

<style scoped>
.condition-review { min-width: 0; font-size: 14px; }
.review-heading, .condition-top, .review-actions { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; }
.condition-tools { display: flex; align-items: center; flex-wrap: wrap; gap: 5px; }
.condition-tools .el-button { margin: 0; }
.review-heading h3 { margin: 0; color: #293b43; font-size: 16px; }
.review-context { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 4px 12px; padding: 8px 0; margin: 0; border-bottom: 1px solid #e4e9ec; color: #556971; }
.review-context dd { margin: 0; overflow-wrap: anywhere; color: #293b43; }
.condition-review > .el-alert { margin-bottom: 10px; }
.condition-row { border-bottom: 1px solid #e4e9ec; padding: 9px 0; }
.condition-top { margin-bottom: 4px; }
.condition-origin, .notice { color: #556971; }
.notice { line-height: 1.6; margin: 8px 0; }
.condition-settings { display: grid; grid-template-columns: minmax(0, 130px) minmax(0, 120px) minmax(0, 1fr); gap: 6px; margin-top: 7px; }
.condition-settings .el-select { min-width: 0; }
.term-list { list-style: none; padding: 0; margin: 6px 0 0; }
.term-list li { display: flex; align-items: center; flex-wrap: wrap; justify-content: space-between; gap: 4px 8px; padding: 4px 0; border-top: 1px solid #eff3f4; }
.term-list li > div:first-child { flex: 1 1 200px; min-width: 0; overflow-wrap: anywhere; }
.term-list small { display: block; color: #556971; }
.review-actions { justify-content: flex-end; margin: 12px 0; }
@media (max-width: 600px) { .condition-settings { grid-template-columns: repeat(2, minmax(0, 1fr)); } .condition-settings .el-input { grid-column: 1 / -1; } }
</style>

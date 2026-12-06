<template>
  <section v-if="generating || result || error" ref="panel" class="writing-advice" aria-label="论文结构建议" :aria-busy="generating">
    <header class="advice-heading"><div><h3>结构建议</h3><span v-if="generating" role="status">正在生成…</span><span v-else-if="result">{{ new Date(result.generated_at).toLocaleString('zh-CN', { hour12: false }) }}</span></div><div class="advice-tools"><el-tooltip :content="deleted ? '该条历史已删除；新生成的建议可另行保存' : result?.save_token ? '保存生成时的需求、建议和引用快照' : '旧版结果没有保存凭证，仍可下载'"><span><el-button class="save-advice" :icon="savedId ? Check : DocumentAdd" :loading="saving" :disabled="!result?.save_token || generating || disabled || !!savedId || deleted" @click="saveCurrent">{{ deleted ? '历史已删除' : savedId ? '已保存' : '保存建议' }}</el-button></span></el-tooltip><el-tooltip content="查看已保存建议"><el-button :icon="Clock" :disabled="!savedId || saving" aria-label="查看已保存建议" @click="emit('history', savedId)" /></el-tooltip><el-tooltip content="复制建议"><el-button :icon="DocumentCopy" :disabled="!usable" aria-label="复制写作建议" @click="copy" /></el-tooltip><el-tooltip content="下载 Markdown"><el-button :icon="Download" :disabled="!usable" aria-label="下载写作建议" @click="download" /></el-tooltip></div></header>
    <p v-if="saveError" class="advice-save-error" role="alert">{{ saveError }}</p>
    <div v-if="error" class="advice-error" role="alert"><p>{{ error }}</p><span v-if="usable">以下保留上次生成的建议。</span><el-button v-if="!needsTopic" text :icon="Refresh" :disabled="disabled || generating || previewing" @click="open(evidenceToken)">重新生成</el-button></div>
    <el-skeleton v-if="generating" class="advice-loading" :rows="6" animated />
    <p v-else-if="stale" class="advice-stale" role="status">需求已修改，原写作建议已隐藏。</p>
    <template v-else-if="result">
      <el-button v-if="usable && !deleted && result.generation_id" :icon="ChatDotRound" :disabled="disabled" @click="emit('discuss', result)">询问这份建议</el-button>
      <WritingAdviceContent :key="result.generation_id || result.generated_at" :result="result" />
    </template>
    <AutomaticWritingReferences v-if="error && !usable && !previewStale && preview?.automatic_references" :references="preview.automatic_references" :fields="preview.fields" />
  </section>

  <el-dialog v-model="previewOpen" title="本次参考资料" width="min(680px, calc(100vw - 24px))">
    <p v-if="previewing" role="status">正在匹配参考论文…</p>
    <p v-else-if="previewError" role="alert">{{ previewError }}</p>
    <template v-else-if="preview && !previewStale">
      <template v-if="preview.reviewed_reference">
        <ReviewedWritingReference :reference="preview.reviewed_reference" />
        <ul><li v-for="(row, i) in preview.confirmed_conditions" :key="i">{{ row.text }}</li></ul>
      </template>
      <template v-else>
        <h4 v-if="preview.reference_structures?.length">参考论文目录</h4>
        <details v-for="paper in preview.reference_structures" :key="paper.title" class="preview-source">
          <summary>{{ paper.title }}{{ paper.truncated ? '（目录节选）' : '' }}</summary>
          <p v-for="(heading, i) in paper.headings" :key="i">{{ heading }}</p>
        </details>
        <h4 v-if="preview.sources.length">参考摘录</h4>
        <details v-for="source in preview.sources" :key="source.citation_id" class="preview-source">
          <summary>{{ source.title }} · {{ source.section }}</summary><p class="source-excerpt">{{ source.excerpt }}</p>
        </details>
        <p v-if="!preview.sources.length && !preview.reference_structures?.length">本次没有可用的参考资料。</p>
      </template>
    </template>
    <p v-if="previewStale" role="status">需求已修改，请按当前需求重新匹配。</p>
    <template #footer>
      <el-button @click="previewOpen = false">关闭</el-button>
      <el-button v-if="!previewing && (previewStale || previewError) && !needsTopic" :disabled="disabled" @click="open(evidenceToken, true)">重新匹配</el-button>
      <el-button v-else-if="legacyConfirm && preview && !previewStale" type="primary" :disabled="disabled || generating" @click="generate">生成结构建议</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, nextTick, onUnmounted, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { ChatDotRound, Check, Clock, DocumentAdd, DocumentCopy, Download, Refresh } from '@element-plus/icons-vue'
import { writingRequirementsService as writing, writingFieldsSignature as signature, type WritingAdvicePreview, type WritingAdviceResult, type WritingFields } from '@/api/writingRequirementsService'
import WritingAdviceContent from './WritingAdviceContent.vue'
import ReviewedWritingReference from './ReviewedWritingReference.vue'
import AutomaticWritingReferences from './AutomaticWritingReferences.vue'
import { downloadWritingAdvice, writingAdviceMarkdown } from '@/api/writingAdviceUi'

const props = defineProps<{ fields: WritingFields; disabled: boolean }>()
const emit = defineEmits<{ busy: [value: boolean]; history: [id: string]; discuss: [value: WritingAdviceResult] }>()
const preview = ref<WritingAdvicePreview | null>(null), previewOpen = ref(false), previewing = ref(false), previewError = ref(''), legacyConfirm = ref(false)
const needsTopic = ref(false)
const submitted = ref(''), snapshot = ref<WritingFields | null>(null), previewStale = computed(() => !!submitted.value && submitted.value !== signature(props.fields))
const result = ref<WritingAdviceResult | null>(null), resultSignature = ref(''), generating = ref(false), error = ref('')
const stale = computed(() => !!result.value && resultSignature.value !== signature(props.fields)), usable = computed(() => !!result.value && !stale.value && !generating.value)
const saving = ref(false), savedId = ref(''), deleted = ref(false), saveError = ref('')
const panel = ref<HTMLElement>()
let previewTicket = 0, generationTicket = 0
let evidenceToken: string | undefined
watch(() => generating.value || previewing.value || saving.value, value => emit('busy', value), { flush: 'sync' })
async function open(reviewToken?: string, inspectOnly = false) {
  if (props.disabled || generating.value || previewing.value || saving.value) return
  const fields = { ...props.fields }
  evidenceToken = reviewToken
  snapshot.value = fields; submitted.value = signature(fields)
  const ticket = ++previewTicket
  legacyConfirm.value = false; previewOpen.value = inspectOnly
  preview.value = null; previewError.value = ''; needsTopic.value = false; previewing.value = true
  if (!inspectOnly) error.value = ''
  try {
    const reply = await writing.advicePreview(fields, evidenceToken)
    if (ticket !== previewTicket || props.disabled) return
    if (previewStale.value) throw new Error('需求已修改，本次未生成建议。请按当前需求重新生成。')
    needsTopic.value = reply?.code === 'topic_detail'
    if (!reply?.success || !reply.data) throw new Error(reply?.message || '参考资料暂未准备好，请重试。')
    preview.value = reply.data
    if (!inspectOnly && reply.data.reviewed_reference) {
      legacyConfirm.value = true; previewOpen.value = true
    } else if (!inspectOnly) {
      await generate()
    }
  } catch (failure: any) {
    if (ticket === previewTicket) {
      previewError.value = failure.message || '参考资料暂未准备好，请重试。'
      if (!inspectOnly) error.value = previewError.value
    }
  }
  finally { if (ticket === previewTicket) previewing.value = false }
}
async function generate() {
  if (!preview.value || !snapshot.value || previewStale.value || props.disabled || generating.value || saving.value) return
  const ticket = ++generationTicket, fields = { ...snapshot.value }, token = preview.value.preview_token, acceptedSignature = submitted.value
  const reviewToken = evidenceToken
  previewOpen.value = false; generating.value = true; error.value = ''
  await nextTick(); panel.value?.scrollIntoView({ block: 'center' })
  try {
    const reply = await writing.adviceGenerate(fields, token, reviewToken)
    if (ticket !== generationTicket) return
    if (!reply?.success || !reply.data) throw new Error(reply?.message || '生成未确认完成，本次未自动重试。')
    result.value = reply.data; resultSignature.value = acceptedSignature; savedId.value = ''; deleted.value = false; saveError.value = ''
  } catch (failure: any) { if (ticket === generationTicket) error.value = failure.message || '生成未确认完成，本次未自动重试。' }
  finally { if (ticket === generationTicket) generating.value = false }
}
async function saveCurrent() {
  const current = result.value
  if (!current?.save_token || saving.value || generating.value || props.disabled || savedId.value || deleted.value) return
  if (stale.value) {
    try { await ElMessageBox.confirm(`当前需求已修改。本次保存的是“${current.fields?.title || current.fields?.direction || '原主题'}”生成时的需求与建议，不会保存当前编辑内容。`, '保存上一版建议', { confirmButtonText: '保存上一版', cancelButtonText: '返回', type: 'warning' }) }
    catch { return }
  }
  if (result.value !== current || generating.value || saving.value) return
  saving.value = true; saveError.value = ''
  try {
    const reply = await writing.saveAdvice(current.save_token)
    if (!reply?.success || !reply.data) {
      if (reply?.code === 'history_deleted') deleted.value = true
      throw new Error(reply?.message || '保存未确认完成，请刷新建议历史核对。')
    }
    savedId.value = reply.data.id; ElMessage.success('建议已保存到当前账号')
  } catch (failure: any) { saveError.value = failure.message || '保存未确认完成，请刷新建议历史核对。' }
  finally { saving.value = false }
}
function historyDeleted(id: string) { if (savedId.value === id || result.value?.generation_id === id) { savedId.value = ''; deleted.value = true } }
async function copy() { if (!result.value || !usable.value) return; try { await navigator.clipboard.writeText(writingAdviceMarkdown(result.value)); ElMessage.success('写作建议已复制') } catch { ElMessage.error('复制未完成，可下载建议文件') } }
function download() {
  if (result.value && usable.value) downloadWritingAdvice(result.value)
}
const guidancePhase = computed(() => generating.value ? '正在生成结构建议' : previewing.value ? '正在匹配参考资料'
  : !previewStale.value && (error.value || previewError.value) ? '本次未生成建议' : usable.value ? '结构建议已生成' : '')
defineExpose({ open, historyDeleted, guidancePhase })
onUnmounted(() => { previewTicket++; generationTicket++ })
</script>

<style scoped>
.writing-advice { border-top: 1px solid #e6ecef; margin-top: 28px; padding-top: 24px; min-width: 0; }.advice-heading, .chapter-heading { display: flex; justify-content: space-between; gap: 12px; align-items: flex-start; }.advice-heading h3 { font-size: 16px; margin: 0 0 8px; font-weight: 600; }.advice-heading > div > span { font-size: 11px; color: #8b979f; }.advice-tools { display: flex; gap: 6px; flex-shrink: 0; }.advice-tools .el-button { width: 32px; height: 32px; padding: 0; margin: 0; }.advice-summary, .consent-notice { font-size: 13px; line-height: 1.9; color: #556771; white-space: pre-wrap; overflow-wrap: anywhere; }.advice-section-title { font-size: 13px; font-weight: 600; margin: 26px 0 15px; }.outline-list, .suggestion-list, .question-list { padding-left: 20px; margin: 0; }.outline-list > li { padding: 16px 0; border-bottom: 1px solid #edf0f2; font-size: 12px; color: #637780; }.chapter-heading h4 { font-size: 13px; line-height: 1.8; margin: 0; font-weight: 500; color: #425965; overflow-wrap: anywhere; }.chapter-heading > span { color: #87998f; font-size: 10px; flex-shrink: 0; padding-top: 4px; }.outline-list ul { padding-left: 17px; margin: 10px 0 0; }.outline-list ul li, .question-list li { font-size: 12px; line-height: 1.9; margin: 5px 0; overflow-wrap: anywhere; }.suggestion-list > li { margin: 12px 0; }.suggestion-list p { font-size: 12px; line-height: 1.9; margin: 0; overflow-wrap: anywhere; }.suggestion-list > li > span { color: #87998f; font-size: 10px; }.advice-citations { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-top: 6px; }.advice-citations .el-button { font-size: 11px; margin: 0; padding: 4px 0; }.advice-citations code { font-size: 10px; color: #98a4ab; }.advice-sources { border-top: 1px solid #edf0f2; margin-top: 22px; }.advice-sources details, .preview-source { padding: 12px 0; border-bottom: 1px solid #edf0f2; }.advice-sources summary, .preview-source summary { font-size: 12px; color: #5f7b70; line-height: 1.8; cursor: pointer; overflow-wrap: anywhere; }.source-meta { font-size: 11px; color: #88969e; line-height: 1.8; overflow-wrap: anywhere; }.source-excerpt { white-space: pre-wrap; font-size: 12px; line-height: 1.9; color: #6b7b85; overflow-wrap: anywhere; }.advice-scope, .advice-stale { font-size: 12px; color: #927d54; line-height: 1.9; overflow-wrap: anywhere; }.advice-error { display: flex; flex-direction: column; align-items: flex-start; color: #a56264; font-size: 12px; line-height: 1.9; margin-top: 16px; }.advice-error p { margin: 0; overflow-wrap: anywhere; }.advice-error > span { color: #85969f; }.advice-error .el-button { font-size: 12px; }.advice-loading { margin-top: 25px; }.preview-fields { margin: 20px 0; }.preview-fields > div { display: grid; grid-template-columns: 86px minmax(0, 1fr); gap: 12px; padding: 9px 0; font-size: 12px; line-height: 1.8; }.preview-fields dt { color: #8a98a0; }.preview-fields dd { margin: 0; color: #586c77; white-space: pre-wrap; overflow-wrap: anywhere; }
@media (max-width: 600px) { .chapter-heading { flex-wrap: wrap; gap: 3px; }.chapter-heading > span { padding: 0; }.preview-fields > div { grid-template-columns: minmax(0, 1fr); gap: 3px; } }
:global(.advice-preview .el-dialog__footer) { display: flex; flex-wrap: wrap; gap: 8px; justify-content: flex-end; }
:global(.advice-preview .el-dialog__footer .el-button) { margin: 0; }
:global(.advice-preview .el-checkbox__label) { white-space: normal; line-height: 1.8; }
.advice-heading { flex-wrap: wrap; }.advice-heading > div:first-child { min-width: 0; }.advice-tools .save-advice { width: 106px; padding: 0 10px; }.advice-save-error { font-size: 12px; color: #a56264; line-height: 1.9; overflow-wrap: anywhere; }
.confirmed-conditions { padding-left: 20px; font-size: 14px; line-height: 1.65; overflow-wrap: anywhere; }
</style>

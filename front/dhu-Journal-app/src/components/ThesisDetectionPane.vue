<template>
  <section class="thesis-detector" aria-label="单篇论文检测">
    <div class="detector-heading"><div><h2>{{ supervisor ? '格式检测' : '论文检测' }}</h2><span class="muted">硕士学位论文 · Word 原稿</span></div>
      <div class="detector-navigation"><el-button v-if="!supervisor" text :icon="ArrowLeft" :disabled="busy" @click="emit('writing')">返回写作指导</el-button><el-button text :icon="Clock" :disabled="busy" @click="emit('history')">检测历史</el-button></div></div>
    <CheckRecoveryPanel v-if="recoveryRows.length || invalidRecovery || recoveryError" :rows="recoveryRows" :invalid="invalidRecovery" :storage-error="recoveryError" :status="error" :busy="busy" :active-request="pendingRequestId" @query="queryRequest" @forget="forgetRequest" @clear-invalid="clearInvalidRecovery" @reload="reloadRecovery" />
    <div v-if="writingContext && !supervisor" class="writing-context" aria-label="写作参考主题"><div><template v-if="writingContext.advice"><WritingOriginSummary :origin="writingContext.advice" :openable="false" /></template><template v-else><span>写作参考主题</span><strong>{{ writingContext.title || writingContext.direction || '未填写主题' }}</strong><small>{{ [writingContext.discipline, writingContext.direction].filter(Boolean).join(' · ') }}</small></template><small v-if="!selected">待选择 Word 原稿</small></div><el-tooltip content="清除写作参考主题"><el-button text :icon="Close" aria-label="清除写作参考主题" :disabled="selectionLocked" @click="emit('clearWriting')" /></el-tooltip></div>
    <div v-if="!supervisor" class="check-mode" role="tablist" aria-label="检测类型">
      <button role="tab" :aria-selected="kind === 'format'" :disabled="selectionLocked" :class="{ active: kind === 'format' }" @click="setKind('format')"><el-icon><DocumentChecked /></el-icon>格式检测</button>
      <button role="tab" :aria-selected="kind === 'terms'" :disabled="selectionLocked" :class="{ active: kind === 'terms' }" @click="setKind('terms')"><el-icon><Reading /></el-icon>术语检测</button>
    </div>
    <section class="detector-section">
      <div class="section-label"><h3><span>01</span>检测论文</h3><el-button text :icon="FolderOpened" :disabled="selectionLocked" @click="openExisting">选择已有论文</el-button></div>
      <div v-if="selected" class="selected-document"><div class="document-symbol"><el-icon><Document /></el-icon></div><div class="selected-copy"><strong>{{ selected.title || '未填写论文题目' }}</strong><span>{{ selected.file ? `DOCX · ${(selected.file.size / 1024).toFixed(1)} KB · 待上传` : `DOCX · 已保存的论文 · #${selected.id}` }}</span><small v-if="selected.originalName">{{ selected.originalName }}</small><small v-if="selected.createdAt">上传于 {{ savedPaperTime(selected.createdAt) }} · {{ selected.savedStatus }}</small></div><div class="selected-actions"><el-button text :icon="Upload" :disabled="selectionLocked" @click="fileInput?.click()">更换文件</el-button>
        <el-tooltip content="移除论文"><el-button text :icon="Close" aria-label="移除检测论文" :disabled="selectionLocked" @click="clearSelection" /></el-tooltip></div></div>
      <el-form v-if="selected?.file" class="upload-title" label-position="top" @submit.prevent><el-form-item label="论文题目" :error="selected.title.trim() ? '' : '请填写论文题目'"><el-input v-model="selected.title" maxlength="200" show-word-limit :disabled="selectionLocked" aria-label="上传论文题目" /></el-form-item></el-form>
      <div v-if="!selected" class="document-drop" :class="{ dragging }" @dragover.prevent="dragging = true" @dragleave.prevent="dragging = false" @drop.prevent="dropFile">
        <el-icon class="drop-icon"><UploadFilled /></el-icon><strong>选择或拖入论文</strong><span>DOCX · 最大 10 MB</span><el-button :icon="Upload" :disabled="selectionLocked" @click="fileInput?.click()">选择文件</el-button>
      </div>
      <input ref="fileInput" type="file" accept=".docx" :disabled="selectionLocked" hidden @change="chooseFile" />
      <el-checkbox v-if="writingContext?.advice && !supervisor" v-model="linkAdvice" class="writing-link-confirm" :disabled="selectionLocked || !selected" aria-label="将此建议关联到本次检测" @change="clearResult">将此建议关联到本次检测</el-checkbox>
    </section>
    <section v-if="kind === 'format'" class="detector-section">
      <div class="section-label"><h3><span>02</span>检测范围</h3><el-checkbox :model-value="modules.length === thesisModules.length" :indeterminate="modules.length > 0 && modules.length < thesisModules.length" :disabled="selectionLocked" @change="toggleAll">全部模块</el-checkbox></div>
      <el-checkbox-group v-model="modules" class="module-grid" :disabled="selectionLocked" aria-label="格式检测模块">
        <el-checkbox v-for="module in thesisModules" :key="module.id" :value="module.id" :aria-label="module.label" class="check-module">
          <span class="module-name">{{ module.label }}</span><span class="module-scope">{{ module.scope }}</span>
        </el-checkbox>
      </el-checkbox-group>
    </section>
    <section v-else class="detector-section term-scope"><div class="section-label"><h3><span>02</span>检测范围</h3></div><div class="term-columns"><div><el-icon><Reading /></el-icon><strong>候选术语</strong></div><div><el-icon><Search /></el-icon><strong>疑似新术语</strong></div><div><el-icon><Connection /></el-icon><strong>相似术语对</strong></div></div></section>
    <el-alert v-if="error && !recoveryRows.length" :title="error" type="error" :closable="false" class="detector-error" />
    <div class="check-action"><span class="muted">{{ kind === 'format' ? `已选 ${modules.length} 个模块` : '术语结果需结合原文核对' }}</span><el-button type="primary" :icon="VideoPlay" :loading="busy" :disabled="selectionLocked || !selected || !selected.title.trim() || (kind === 'format' && !modules.length) || agentFiles.busy" @click="runCheck">{{ busy ? stage === 'upload' ? '正在上传论文' : stage === 'query' ? '正在查询' : '正在检测' : kind === 'format' ? '开始格式检测' : '开始术语检测' }}</el-button></div>
    <div v-if="lastRun && !result" class="pending-check"><el-button text :icon="Clock" :disabled="busy" @click="emit('history', lastRun.id)">查看原检测轮次</el-button></div>
    <section v-if="result" ref="resultSection" class="detector-result" aria-label="本次检测结果">
      <div class="section-label"><h3>本次检测结果</h3><span class="result-state" :class="{ 'is-incomplete': result.incomplete }">{{ result.incomplete ? '部分项目未完成' : '已完成' }}</span></div>
      <div class="result-identity"><strong>{{ result.title }}</strong><span>{{ new Date(result.createdAt).toLocaleString('zh-CN') }}</span></div>
      <div v-if="result.kind === 'format'" class="result-summary-source">检测器汇总</div>
      <div class="result-numbers"><div><strong>{{ result.total ?? '--' }}</strong><span>{{ result.kind === 'format' ? '检查项' : '候选术语' }}</span></div><div><strong>{{ result.kind === 'format' ? result.passed ?? '--' : termResult?.new_terms?.length ?? 0 }}</strong><span>{{ result.kind === 'format' ? '通过' : '疑似新术语' }}</span></div><div><strong class="attention">{{ result.kind === 'format' ? result.failed ?? '--' : termResult?.similar_pairs?.length ?? 0 }}</strong><span>{{ result.kind === 'format' ? '未通过' : '相似术语对' }}</span></div></div>
      <el-alert v-for="warning in warnings" :key="warning" :title="warning" type="warning" :closable="false" />
      <div v-if="result.kind === 'terms' && termResult?.all_candidate_terms?.length" class="candidate-terms"><span v-for="term in termResult.all_candidate_terms.slice(0, 24)" :key="String(term)">{{ term }}</span></div>
      <div class="result-actions"><el-button v-if="result.reportUrl" :icon="Download" @click="openArtifact(result.reportUrl)">检测报告</el-button><el-button v-if="result.annotatedUrl" :icon="Document" @click="openArtifact(result.annotatedUrl)">批注文档</el-button><el-button :icon="Clock" @click="emit('history', result.id)">本轮历史详情</el-button><el-button :icon="ChatDotRound" :disabled="agentFiles.busy" @click="useInAgent">在论文助手中查看</el-button></div>
      <FormatCheckDetails v-if="result.kind === 'format' && formatDetails" :key="result.id" :model="formatDetails" />
    </section>
    <WordPaperPicker v-model="existingOpen" :current-id="selected?.id" :disabled="selectionLocked" @select="selectExisting" />
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, shallowRef, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { ArrowLeft, ChatDotRound, Clock, Close, Connection, Document, DocumentChecked, Download, FolderOpened, Reading, Search, Upload, UploadFilled, VideoPlay } from '@element-plus/icons-vue'
import { authService } from '@/api/authService'
import { paperFormatService } from '@/api/paperFormatService'
import { thesisModules, type ThesisCheckRecord } from '@/stores/degreeWorkspace'
import { useAgentFileStore } from '@/stores/agentFileStore'
import { normalizeFormatResult, type FormatResultDetails } from '@/api/formatResultUi'
import FormatCheckDetails from '@/components/FormatCheckDetails.vue'
import { paperCheckHistoryService, type PaperCheckRun, type SavedCheck } from '@/api/paperCheckHistoryService'
import { paperFileService, savedPaperTime, wordFileError, wordResultLabel, type SavedWordPaper } from '@/api/paperFileService'
import { recheckBlockReason, recheckModules, type WritingCheckContext } from '@/api/degreeWorkflowUi'
import WordPaperPicker from '@/components/WordPaperPicker.vue'
import WritingOriginSummary from '@/components/WritingOriginSummary.vue'
import { checkRecoveryState, clearInvalidCheckRecovery, forgetCheckRequest, rememberCheckRequest } from '@/features/degree/checkRecovery'
import { useCheckBookmarks } from '@/composables/useCheckBookmarks'
import CheckRecoveryPanel from '@/components/CheckRecoveryPanel.vue'

const props = defineProps<{ supervisor?: boolean; writingContext?: WritingCheckContext | null; active?: boolean }>()
const emit = defineEmits<{ history: [reference?: string]; busy: [value: boolean]; writing: []; clearWriting: []; restoreWriting: [context: WritingCheckContext | null] }>()
const agentFiles = useAgentFileStore()
const kind = ref<'format' | 'terms'>('format'), modules = ref(thesisModules.map(module => module.id))
const selected = ref<{ id?: number; title: string; file?: File; originalName?: string; createdAt?: string; savedStatus?: string } | null>(null)
const fileInput = ref<HTMLInputElement>(), dragging = ref(false), busy = ref(false), error = ref('')
const result = ref<ThesisCheckRecord | null>(null), termResult = ref<any>(null), warnings = ref<string[]>([])
const formatDetails = shallowRef<FormatResultDetails | null>(null), resultSection = ref<HTMLElement>()
const pendingRequestId = ref('')
const lastRun = shallowRef<PaperCheckRun | null>(null)
let autoRecoveryAttempted = false
const { recoveryOwner, bookmarks, invalidRecovery, recoveryError, sameAccount, reloadRecovery } = useCheckBookmarks(
  () => authService.getCurrentUserFromStorage()?.id,
  () => { pendingRequestId.value = ''; selected.value = null; clearResult(); busy.value = false; emit('busy', false) },
)
const recoveryRows = computed(() => pendingRequestId.value && !bookmarks.value.some(item => item.requestId === pendingRequestId.value)
  ? [...bookmarks.value, { schemaVersion: 1 as const, requestId: pendingRequestId.value, createdAt: '' }] : bookmarks.value)
const linkAdvice = ref(false)
watch(() => props.writingContext, () => { linkAdvice.value = false })
const stage = ref<'upload' | 'check' | 'query' | null>(null)
const selectionLocked = computed(() => busy.value || !!pendingRequestId.value || !!bookmarks.value.length || !!invalidRecovery.value || !!recoveryError.value)
watch(() => props.supervisor, value => { if (value) setKind('format') })
function clearResult() { result.value = null; formatDetails.value = null; termResult.value = null; warnings.value = []; lastRun.value = null }
function clearSelection() { if (!selectionLocked.value) { selected.value = null; linkAdvice.value = false; clearResult() } }
function setKind(value: 'format' | 'terms') { if (selectionLocked.value) return; kind.value = value; clearResult(); error.value = '' }
function toggleAll(value: unknown) { modules.value = value ? thesisModules.map(module => module.id) : [] }
function acceptFile(file?: File) {
  if (!file || selectionLocked.value) return
  const invalid = wordFileError(file)
  if (invalid) { ElMessage.warning(invalid); return }
  selected.value = { title: file.name.replace(/\.docx$/i, '').slice(0, 200), file, originalName: file.name }; linkAdvice.value = false; clearResult(); error.value = ''
}
function chooseFile(event: Event) { const target = event.target as HTMLInputElement; acceptFile(target.files?.[0]); target.value = '' }
function dropFile(event: DragEvent) { dragging.value = false; if (event.dataTransfer?.files.length !== 1) { ElMessage.warning('请一次选择一份 DOCX 论文'); return }; acceptFile(event.dataTransfer.files[0]) }
const existingOpen = ref(false)
async function openExisting() {
  if (!authService.isLoggedIn()) { ElMessage.warning('请先登录'); return }
  if (!selectionLocked.value) existingOpen.value = true
}
function selectExisting(row: SavedWordPaper) {
  if (selectionLocked.value || !row.available) return
  if (selected.value?.id !== row.id) { clearResult(); linkAdvice.value = false }
  selected.value = { id: row.id, title: row.title, createdAt: row.createdAt || undefined, savedStatus: wordResultLabel(row) }
  error.value = ''; existingOpen.value = false
}
async function confirmReplacement() {
  if (selectionLocked.value) { ElMessage.warning('原检测请求尚待确认，请先查询原请求或查看历史。'); return false }
  if (selected.value || result.value) {
    try {
      await ElMessageBox.confirm('将替换当前页面的论文选择和结果展示，已保存的检测轮次仍保留在历史中。', '准备新的检测',
        { confirmButtonText: '继续准备', cancelButtonText: '保留当前检测', type: 'warning', closeOnClickModal: false })
    } catch { return false }
  }
  return !selectionLocked.value
}
async function prepareNewCheck() {
  if (!await confirmReplacement()) return false
  selected.value = null; linkAdvice.value = false; clearResult(); error.value = ''; existingOpen.value = false
  kind.value = 'format'; modules.value = thesisModules.map(module => module.id)
  return true
}
async function prepareRecheck(row: PaperCheckRun) {
  const blocked = recheckBlockReason(row, props.supervisor)
  if (blocked) { ElMessage.warning(blocked); return false }
  if (selectionLocked.value) { ElMessage.warning('原检测请求尚待确认，请先查询原请求或查看历史。'); return false }
  let paper: SavedWordPaper
  busy.value = true; stage.value = 'query'; emit('busy', true)
  try {
    const response = await paperFileService.list({ q: `#${row.fileId}`, status: '', page: 1, page_size: 1, format_profile: 'master_thesis' })
    const found = response.data?.items.find(item => item.id === row.fileId)
    if (!response.success || !found || !found.available || found.fileType !== 'docx' || found.formatProfile !== 'master_thesis')
      throw new Error(found?.unavailableReason || response.message || '原论文不可用，请重新上传 Word 原稿。')
    paper = found
  } catch (failure: any) { ElMessage.warning(failure.message || '原件状态暂未确认，请稍后重试。'); return false }
  finally { busy.value = false; stage.value = null; emit('busy', false) }
  if (!await confirmReplacement()) return false
  clearResult(); linkAdvice.value = false; error.value = ''; existingOpen.value = false; kind.value = row.kind
  modules.value = recheckModules(row, thesisModules.map(module => module.id))
  selected.value = { id: paper.id, title: paper.title, createdAt: paper.createdAt || undefined, savedStatus: wordResultLabel(paper) }
  if (row.kind === 'format' && !modules.value.length) ElMessage.warning('原轮次未记录完整检测范围，请重新选择模块。')
  return true
}
defineExpose({ prepareNewCheck, prepareRecheck })
function openArtifact(url?: string) { if (url?.startsWith('/api/')) window.open(url, '_blank', 'noopener,noreferrer') }
async function useInAgent() {
  if (!result.value) return
  try { await agentFiles.select(result.value.fileId) } catch (failure: any) { ElMessage.error(failure.message || '论文选择失败') }
}
function showSaved(saved: SavedCheck) {
  const state = checkRecoveryState(saved, pendingRequestId.value)
  const row = saved.record, response = saved.result
  if (row) lastRun.value = row
  if (state === 'pending') {
    error.value = row?.status === 'uncertain' ? '原请求执行状态仍待核对，不会自动重跑；可查看原检测轮次或稍后查询。'
      : '检测请求已登记，尚未取得最终结果。请稍后查询原请求或查看检测历史。'
    return
  }
  releaseBookmark(pendingRequestId.value)
  if (!row) { error.value = saved.message || '原请求未执行检测，可在核对后准备新的检测。'; return }
  if (props.supervisor && row.kind === 'terms') { error.value = '原请求为术语检测，请切换学生视角或查看原检测轮次。'; return }
  if (row.status === 'failed' || !response?.success || !response.data) {
    error.value = response?.message || (row.status === 'uncertain' ? '本次执行状态待核对，未确认检测完成。请查看历史记录，不要重复提交。' : '本次检测未完成，可在历史中查看该轮记录。')
    return
  }
  const data = response.data
  if (row.kind === 'format') formatDetails.value = normalizeFormatResult(data, row.modules || [], thesisModules)
  warnings.value = formatDetails.value ? formatDetails.value.warnings : Array.isArray(data.warnings) ? data.warnings : []
  const record: ThesisCheckRecord = { id: row.id, fileId: row.fileId, title: row.title, kind: row.kind,
    createdAt: row.createdAt, modules: row.modules || [], total: row.total, passed: row.passed, failed: row.failed,
    reportUrl: row.reportUrl || undefined, annotatedUrl: row.annotatedUrl || undefined,
    incomplete: row.incomplete || formatDetails.value?.incomplete === true }
  if (row.kind === 'terms') termResult.value = data
  result.value = record; error.value = ''; agentFiles.filesChanged()
}
async function finishView() {
  if (!sameAccount()) return
  if (result.value) { await nextTick(); resultSection.value?.scrollIntoView({ block: 'start', behavior: 'auto' }) }
  busy.value = false; stage.value = null; emit('busy', false)
}
function releaseBookmark(id: string) {
  try { forgetCheckRequest(recoveryOwner, id); reloadRecovery() }
  catch { recoveryError.value = '原请求状态已取得，但本机恢复记录未能清除。请重新读取或核对后移除本机记录。' }
  if (pendingRequestId.value === id) pendingRequestId.value = ''
}
async function forgetRequest(id: string) {
  if (busy.value || !sameAccount()) return
  try { await ElMessageBox.confirm('仅移除这台浏览器的恢复提示，不会取消、删除或重跑服务器检测。原任务可能仍在执行，请先核对检测历史。', '移除本机恢复记录', { confirmButtonText: '仅移除本机记录', cancelButtonText: '继续核对', type: 'warning' }) }
  catch { return }
  if (busy.value || !sameAccount()) return
  releaseBookmark(id)
  if (!pendingRequestId.value) { error.value = ''; clearResult(); selected.value = null; emit('clearWriting') }
}
async function clearInvalidRecovery() {
  if (busy.value || !sameAccount()) return
  try { await ElMessageBox.confirm('仅清理当前账号在本机无法读取的恢复记录，不取消服务器任务。有效记录和检测历史会保留。', '清理无效恢复记录', { confirmButtonText: '清理无效记录', cancelButtonText: '返回', type: 'warning' }) }
  catch { return }
  if (!sameAccount()) return
  try { clearInvalidCheckRecovery(recoveryOwner); reloadRecovery() }
  catch { recoveryError.value = '无效恢复记录尚未清理，请先核对检测历史。' }
}
async function queryRequest(id = pendingRequestId.value) {
  if (busy.value || !id || !sameAccount()) return
  if (pendingRequestId.value !== id) { selected.value = null; modules.value = []; linkAdvice.value = false; emit('restoreWriting', null) }
  pendingRequestId.value = id; clearResult(); error.value = ''
  busy.value = true; stage.value = 'query'; emit('busy', true)
  try {
    const response = await paperCheckHistoryService.request(id)
    if (!sameAccount()) return
    if (!response.success || !response.data) { error.value = '暂未找到或无法读取当前账号的原请求，不能据此断定未执行。请稍后查询或核对检测历史。'; return }
    checkRecoveryState(response.data, id)
    const row = response.data.record
    if (row && !(props.supervisor && row.kind === 'terms')) {
      selected.value = { id: row.fileId, title: row.title }; kind.value = row.kind
      modules.value = recheckModules(row, thesisModules.map(module => module.id)); linkAdvice.value = false
      emit('restoreWriting', row.writingOrigin ? { ...row.writingOrigin.fields, advice: row.writingOrigin } : null)
    }
    showSaved(response.data)
  } catch (failure: any) { if (sameAccount()) error.value = failure.message || '查询失败，原请求是否完成尚未确认。可稍后查询或前往检测历史。' }
  finally { await finishView() }
}
async function runCheck() {
  if (!sameAccount()) return
  reloadRecovery()
  if (selectionLocked.value || !selected.value || !selected.value.title.trim() || agentFiles.busy || (kind.value === 'format' && !modules.value.length)) return
  if (!authService.isLoggedIn()) { ElMessage.warning('请先登录后检测'); return }
  autoRecoveryAttempted = true
  const adviceId = !props.supervisor && linkAdvice.value ? props.writingContext?.advice?.adviceId : undefined
  busy.value = true; emit('busy', true); error.value = ''; clearResult()
  try {
    if (selected.value.file) {
      stage.value = 'upload'
      const form = new FormData(); form.append('file', selected.value.file); form.append('title', selected.value.title)
      form.append('submit_date', new Date().toLocaleDateString('sv-SE')); form.append('format_profile', 'master_thesis')
      const saved = await paperFormatService.saveTempFile(form)
      if (!sameAccount()) return
      if (!saved.success || !saved.data) throw new Error(saved.message || '论文上传失败')
      selected.value = { id: saved.data.file_id, title: selected.value.title.trim(), originalName: selected.value.originalName }
      agentFiles.filesChanged()
    }
    const paper = selected.value
    if (!paper.id) throw new Error('论文编号不可用，请重新上传')
    stage.value = 'check'
    const requestId = crypto.randomUUID()
    try { rememberCheckRequest(recoveryOwner, requestId); reloadRecovery() }
    catch { recoveryError.value = '浏览器无法保存恢复记录，本轮未提交检测。请检查浏览器存储并核对检测历史。'; return }
    pendingRequestId.value = requestId
    const response = await paperCheckHistoryService.run({ request_id: pendingRequestId.value, file_id: paper.id,
      kind: kind.value, format_profile: 'master_thesis', modules: kind.value === 'format' ? [...modules.value] : [],
      ...(adviceId ? { writing_advice_id: adviceId } : {}) })
    if (!sameAccount()) return
    if (response.data?.accepted === false) { releaseBookmark(requestId); throw new Error(response.message || '检测请求未被接受') }
    if (response.data) showSaved(response.data)
    else error.value = response.message || '尚未确认检测结果，请查询原请求。'
  } catch (failure: any) { if (sameAccount()) error.value = pendingRequestId.value ? '未收到可靠结果，原请求可能仍在执行。请查询原请求或查看检测历史，不会自动重跑。' : failure.message || '检测请求失败' }
  finally { await finishView() }
}
reloadRecovery()
watch(() => props.active, active => {
  if (!active || autoRecoveryAttempted || busy.value || !sameAccount()) return
  autoRecoveryAttempted = true; reloadRecovery()
  if (!recoveryError.value && !invalidRecovery.value && bookmarks.value.length === 1) void queryRequest(bookmarks.value[0]!.requestId)
}, { immediate: true })
</script>

<style scoped>
.writing-link-confirm { margin-top: 20px; max-width: 100%; height: auto; }.writing-link-confirm :deep(.el-checkbox__label) { white-space: normal; line-height: 1.8; }.writing-context :deep(.writing-origin-summary) { border: 0; padding: 0; margin: 0; }
.thesis-detector { max-width: 1100px; color: #303c43; }
h2, h3, p { margin: 0; }
.detector-heading, .section-label, .check-action { display: flex; align-items: center; justify-content: space-between; gap: 14px; }
.detector-heading h2 { font-size: 21px; font-weight: 600; margin-bottom: 7px; }
.muted { color: #899199; font-size: 12px; }
.check-mode { display: flex; gap: 4px; margin-top: 26px; padding: 4px; width: fit-content; background: #f1f3f5; border-radius: 6px; }
.check-mode button { display: flex; align-items: center; gap: 8px; min-height: 36px; padding: 0 24px; font-size: 13px; border: 0; color: #6c747d; border-radius: 4px; }
.check-mode button.active { background: #fff; color: #7e3545; box-shadow: 0 1px 3px #17232c0c; }
.detector-section { padding: 24px 0; border-bottom: 1px solid #eceef0; }
.section-label { margin-bottom: 16px; min-height: 30px; }
.section-label h3 { font-size: 14px; font-weight: 600; display: flex; align-items: center; gap: 9px; }
.section-label h3 > span { font-size: 11px; color: #9aa2aa; font-variant-numeric: tabular-nums; font-weight: 400; }
.document-drop { display: flex; flex-direction: column; align-items: center; gap: 10px; padding: 26px 16px; border: 1px dashed #cbd2d8; background: #fafbfc; border-radius: 6px; }
.document-drop.dragging { border-color: #8b3547; background: #fbf2f4; }
.drop-icon { color: #8d9aa4; font-size: 30px; }
.document-drop strong { font-size: 14px; font-weight: 500; }.document-drop > span { font-size: 11px; color: #9aa2aa; }
.document-drop .el-button { margin-top: 3px; }
.selected-document { display: flex; gap: 14px; align-items: center; padding: 20px; border: 1px solid #dce4e5; border-radius: 6px; background: #f8fbfa; }
.document-symbol { display: grid; place-items: center; width: 42px; height: 48px; background: #e7f0ed; color: #4a7e70; font-size: 22px; border-radius: 5px; flex-shrink: 0; }
.selected-copy { display: flex; flex-direction: column; gap: 6px; min-width: 0; flex: 1; }.selected-copy strong { font-size: 14px; overflow-wrap: anywhere; }.selected-copy span { color: #8b959e; font-size: 11px; }
.module-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; }
.check-module { padding: 14px 13px; border: 1px solid #e4e8eb; border-radius: 5px; cursor: pointer; min-width: 0; background: #fff; margin: 0; height: auto; align-items: flex-start; }
.check-module.is-checked { border-color: #d7b6be; background: #fdf9fa; }.check-module :deep(.el-checkbox__label) { min-width: 0; white-space: normal; padding-left: 9px; }.check-module :deep(.el-checkbox__input) { margin-top: 2px; }.module-name { display: block; font-size: 13px; color: #414b53; line-height: 1.4; }.module-scope { display: block; color: #9b9398; font-size: 11px; line-height: 1.5; margin-top: 5px; overflow-wrap: anywhere; }
.thesis-detector :deep(.el-checkbox__input:not(.is-checked):not(.is-indeterminate):not(.is-disabled) .el-checkbox__inner) { background: #fff; border-color: #c8cfd6; }
.term-columns { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); border: 1px solid #e6e9ed; border-radius: 6px; }.term-columns > div { padding: 22px 14px; display: flex; align-items: center; gap: 12px; font-size: 13px; }.term-columns > div + div { border-left: 1px solid #e6e9ed; }.term-columns .el-icon { color: #6c8b84; font-size: 20px; }
.check-action { padding: 22px 0; }.detector-error { margin-top: 14px; }.detector-result { margin-top: 10px; padding: 22px 0; border-top: 1px solid #dfe5e8; }.result-state { color: #478875; font-size: 12px; }.result-numbers { display: grid; grid-template-columns: repeat(3, 1fr); padding: 6px 0 24px; }.result-numbers > div { display: flex; flex-direction: column; gap: 6px; }.result-numbers strong { font-size: 26px; font-weight: 500; }.result-numbers span { color: #88929b; font-size: 12px; }.result-numbers .attention { color: #ae6050; }.result-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 16px; }.result-actions .el-button { margin-left: 0; }.candidate-terms { display: flex; flex-wrap: wrap; gap: 6px; }.candidate-terms span { font-size: 12px; background: #f1f5f4; padding: 5px 9px; border-radius: 4px; }
.result-identity { display: flex; align-items: baseline; flex-wrap: wrap; gap: 8px 16px; margin: 0 0 20px; }.result-identity strong { font-size: 13px; font-weight: 500; overflow-wrap: anywhere; color: #65727d; }.result-identity span { font-size: 11px; color: #a0a9b1; }.detector-result { scroll-margin-top: 20px; }
.result-state.is-incomplete { color: #ad945b; }
.result-summary-source { font-size: 11px; color: #9aa4ac; margin-bottom: 10px; }
.pending-check { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; padding: 14px 0; color: #8a7550; font-size: 12px; }
.selected-copy small { font-size: 11px; color: #9ba5ad; line-height: 1.7; overflow-wrap: anywhere; }.selected-actions { display: flex; align-items: center; gap: 5px; flex-shrink: 0; }.selected-actions .el-button + .el-button { margin-left: 0; }.upload-title { margin-top: 20px; max-width: 650px; }.upload-title :deep(.el-form-item__label) { font-size: 12px; color: #788791; }.upload-title :deep(.el-form-item) { margin-bottom: 0; }
.detector-navigation { display: flex; gap: 10px; flex-wrap: wrap; justify-content: flex-end; }.detector-navigation .el-button { margin: 0; }.writing-context { display: flex; align-items: flex-start; gap: 12px; padding: 17px 0; margin-top: 18px; border-top: 1px solid #e6ecef; border-bottom: 1px solid #e6ecef; }.writing-context > div { min-width: 0; flex: 1; display: flex; flex-direction: column; gap: 7px; }.writing-context span { font-size: 11px; color: #8b9a94; }.writing-context strong { font-size: 13px; font-weight: 500; overflow-wrap: anywhere; }.writing-context small { font-size: 11px; color: #8b979f; overflow-wrap: anywhere; }.writing-context > .el-button { flex-shrink: 0; }
@media (max-width: 600px) { .detector-heading { flex-direction: column; align-items: stretch; gap: 12px; }.detector-navigation { justify-content: flex-start; } }
@media (max-width: 600px) { .selected-document { flex-wrap: wrap; padding: 16px; }.selected-actions { width: 100%; justify-content: flex-end; }.selected-copy { flex-basis: calc(100% - 65px); } }
@media (max-width: 1200px) { .module-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
@media (max-width: 600px) { .module-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }.detector-heading h2 { font-size: 18px; }.detector-heading { align-items: flex-start; }.check-module { padding: 10px; }.module-scope { padding-left: 0; }.term-columns { grid-template-columns: 1fr; }.term-columns > div + div { border-left: 0; border-top: 1px solid #e6e9ed; }.check-action { align-items: flex-start; }.check-action .muted { max-width: 45%; line-height: 1.6; } }
</style>

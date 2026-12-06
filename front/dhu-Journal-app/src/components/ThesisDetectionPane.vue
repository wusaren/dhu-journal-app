<template>
  <section class="thesis-detector" aria-label="单篇论文检测">
    <div class="detector-heading">
      <div class="detector-navigation"><el-button v-if="!supervisor" text :icon="ArrowLeft" :disabled="busy" @click="emit('writing')">返回写作指导</el-button><el-button text :icon="Clock" :disabled="busy" @click="emit('history')">检测历史</el-button></div></div>
    <details v-if="recoveryRows.length || invalidRecovery || recoveryError" class="workspace-recovery" :open="view === 'setup'">
      <summary v-show="view === 'results'">待核对的检测请求<span v-if="recoveryRows.length"> · {{ recoveryRows.length }} 项</span></summary>
      <CheckRecoveryPanel :rows="recoveryRows" :invalid="invalidRecovery" :storage-error="recoveryError" :status="error" :busy="busy" :active-request="pendingRequestId" @query="queryRequest" @forget="forgetRequest" @clear-invalid="clearInvalidRecovery" @reload="reloadRecovery" />
    </details>
    <el-alert v-if="error && !recoveryRows.length" :title="error" :type="results.length ? 'warning' : 'error'" :closable="false" class="detector-error" />
    <el-radio-group v-if="results.length" v-model="view" size="small" class="workspace-view" aria-label="论文检测视图">
      <el-radio-button value="setup">检测配置</el-radio-button><el-radio-button value="results">本轮结果</el-radio-button>
    </el-radio-group>
    <template v-if="view === 'setup' || !results.length">
    <div v-if="writingContext && !supervisor" class="writing-context" aria-label="写作参考主题"><div><template v-if="writingContext.advice"><WritingOriginSummary :origin="writingContext.advice" :openable="false" /></template><template v-else><span>写作参考主题</span><strong>{{ writingContext.title || writingContext.direction || '未填写主题' }}</strong><small>{{ [writingContext.discipline, writingContext.direction].filter(Boolean).join(' · ') }}</small></template><small v-if="!selected">待选择 Word 原稿</small></div><el-tooltip content="清除写作参考主题"><el-button text :icon="Close" aria-label="清除写作参考主题" :disabled="selectionLocked" @click="emit('clearWriting')" /></el-tooltip></div>
    <section class="detector-section">
      <div class="section-label"><h3><span>01</span>检测论文</h3></div>
      <div v-if="selected" class="selected-document">
        <div class="document-symbol"><el-icon><Document /></el-icon></div>
        <div class="selected-copy">
          <el-form v-if="selected.file" class="upload-title" @submit.prevent>
            <el-form-item label="论文题目" :error="selected.title.trim() ? '' : '请填写论文题目'">
              <el-input v-model="selected.title" maxlength="200" :disabled="selectionLocked" aria-label="上传论文题目" />
            </el-form-item>
          </el-form>
          <strong v-else>{{ selected.title }}</strong>
          <small v-if="selected.file">{{ selected.originalName }} · {{ (selected.file.size / 1024).toFixed(1) }} KB · 待上传</small>
          <small v-else>DOCX · #{{ selected.id }}<template v-if="selected.createdAt"> · {{ savedPaperTime(selected.createdAt) }}</template><template v-if="selected.savedStatus"> · {{ selected.savedStatus }}</template></small>
        </div>
        <div class="paper-source-actions">
          <el-button text :icon="Upload" :disabled="selectionLocked" @click="fileInput?.click()">更换文件</el-button>
          <el-button text :icon="FolderOpened" :disabled="selectionLocked" @click="openExisting">选择已有论文</el-button>
          <el-tooltip content="移除论文"><el-button text :icon="Close" aria-label="移除检测论文" :disabled="selectionLocked" @click="clearSelection" /></el-tooltip>
        </div>
      </div>
      <div v-else class="document-drop" :class="{ dragging }" @dragover.prevent="dragging = true" @dragleave.prevent="dragging = false" @drop.prevent="dropFile">
        <div class="document-symbol"><el-icon><Document /></el-icon></div>
        <div class="selected-copy"><strong>Word 原稿</strong><small>DOCX · 最大 10 MB</small></div>
        <div class="paper-source-actions">
          <el-button :icon="Upload" :disabled="selectionLocked" @click="fileInput?.click()">上传 Word</el-button>
          <el-button :icon="FolderOpened" :disabled="selectionLocked" @click="openExisting">选择已有论文</el-button>
        </div>
      </div>
      <input ref="fileInput" type="file" accept=".docx" :disabled="selectionLocked" hidden @change="chooseFile" />
      <el-checkbox v-if="writingContext?.advice && !supervisor" v-model="linkAdvice" class="writing-link-confirm" :disabled="selectionLocked || !selected" aria-label="将此建议关联到本次检测" @change="clearResult">将此建议关联到本次检测</el-checkbox>
    </section>
    <section class="detector-section">
      <div class="section-label"><h3><span>02</span>检测范围</h3><el-checkbox :model-value="kinds.length === paperCheckKinds.length" :indeterminate="kinds.length > 0 && kinds.length < paperCheckKinds.length" :disabled="selectionLocked" @change="toggleKinds">全选检测项目</el-checkbox></div>
      <el-checkbox-group v-model="kinds" class="module-grid check-modes" :disabled="selectionLocked" aria-label="单篇检测类型" @change="changeKind">
        <el-checkbox v-for="kind in paperCheckKinds" :key="kind" :value="kind" :aria-label="paperCheckLabels[kind]" class="check-module">
          <span class="module-name">{{ paperCheckLabels[kind] }}</span><span class="module-scope">{{ checkScopes[kind] }}</span>
        </el-checkbox>
      </el-checkbox-group>
      <div class="check-action">
        <div class="check-settings">
          <el-button v-if="kinds.includes('format')" text class="format-toggle"
            :icon="Setting" :disabled="selectionLocked" :aria-expanded="formatOptionsOpen" aria-haspopup="dialog" aria-controls="thesis-format-options" @click="formatOptionsOpen = true">格式配置 <span>· 已选 {{ modules.length }} 项</span></el-button>
          <div v-if="kinds.includes('numeric')" class="numeric-options"><span>数值语言</span><el-radio-group v-model="numericLanguage" size="small" :disabled="selectionLocked" aria-label="数值检测语言" @change="changeKind"><el-radio-button value="zh">中文</el-radio-button><el-radio-button value="en">英文</el-radio-button></el-radio-group></div>
        </div>
        <el-button type="primary" :icon="VideoPlay" :loading="busy" :disabled="selectionLocked || !selected || !selected.title.trim() || !canRun || agentFiles.busy" @click="runCheck">{{ busy ? stage === 'upload' ? '正在上传论文' : stage === 'query' ? '正在查询' : '正在检测' : actionLabel }}</el-button>
      </div>
    </section>
    </template>
    <el-dialog v-model="formatOptionsOpen" title="格式检测范围" width="min(540px, calc(100vw - 24px))" align-center append-to-body>
      <div id="thesis-format-options" class="format-scope-options">
        <el-checkbox :model-value="modules.length === thesisModules.length" :indeterminate="modules.length > 0 && modules.length < thesisModules.length" :disabled="selectionLocked" @change="toggleAll">全选检测范围</el-checkbox>
        <el-checkbox-group v-model="modules" class="format-module-options" :disabled="selectionLocked" aria-label="格式检测模块">
          <el-checkbox v-for="module in thesisModules" :key="module.id" :value="module.id" :aria-label="module.label" :title="module.scope">{{ module.label }}</el-checkbox>
        </el-checkbox-group>
      </div>
      <template #footer><el-button type="primary" @click="formatOptionsOpen = false">完成</el-button></template>
    </el-dialog>
    <div v-if="lastRun && !results.length" class="pending-check"><el-button text :icon="Clock" :disabled="busy" @click="emit('history', lastRun.id)">查看原检测轮次</el-button></div>
    <div v-if="view === 'results' && results.length" class="result-workspace">
    <el-radio-group v-if="results.length > 1" v-model="activeKind" size="small" class="result-tabs" aria-label="检测结果项目">
      <el-radio-button v-for="part in results" :key="part.record.id" :value="part.record.kind">{{ paperCheckLabels[part.record.kind] }}<span v-if="part.failure || part.record.incomplete" class="tab-attention"> · {{ part.record.status === 'running' || part.record.status === 'uncertain' ? '待确认' : part.failure ? '未完成' : '待核对' }}</span></el-radio-button>
    </el-radio-group>
    <section v-for="{ record: result, data, formatDetails, termResult, warnings, failure } in visibleResults" :key="result.id" class="detector-result" aria-label="本次检测结果">
      <FormatRunResult v-if="result.kind === 'format' && !failure" :record="result" :model="formatDetails">
        <template #actions>
          <el-button v-if="result.reportUrl" :icon="Download" @click="openArtifact(result.reportUrl)">检测报告</el-button>
          <el-button v-if="result.annotatedUrl" :icon="Document" @click="openArtifact(result.annotatedUrl)">批注文档</el-button>
          <el-button :icon="Clock" @click="emit('history', result.id)">本轮历史详情</el-button>
          <el-button :icon="ChatDotRound" :disabled="agentFiles.busy" @click="discuss(result)">询问本轮报告</el-button>
        </template>
      </FormatRunResult>
      <template v-else>
      <div class="section-label"><h3>{{ paperCheckLabels[result.kind] }}结果</h3><span class="result-state" :class="{ 'is-incomplete': result.incomplete || failure }">{{ result.status === 'uncertain' || result.status === 'running' ? '待确认' : failure ? '未能检查' : result.incomplete ? '待核对' : '已完成' }}</span></div>
      <div class="result-identity"><strong>{{ result.title }}</strong><span>{{ new Date(result.createdAt).toLocaleString('zh-CN') }}</span></div>
      <el-alert v-if="failure" :title="failure" type="warning" :closable="false" />
      <div v-if="!failure && result.kind === 'terms'" class="result-numbers"><div><strong>{{ result.total ?? '--' }}</strong><span>候选术语</span></div><div v-if="termResult?.language !== 'zh'"><strong>{{ termResult?.new_terms?.length ?? 0 }}</strong><span>疑似新术语</span></div><div><strong class="attention">{{ termResult?.similar_pairs?.length ?? 0 }}</strong><span>相似术语对</span></div></div>
      <el-alert v-for="warning in warnings" :key="warning" :title="warning" type="warning" :closable="false" />
      <div v-if="result.kind === 'terms' && termResult?.all_candidate_terms?.length" class="candidate-terms"><span v-for="term in termResult.all_candidate_terms.slice(0, 24)" :key="String(term)">{{ term }}</span></div>
      <PaperNumericResult v-if="data && result.kind === 'numeric'" :data="data as NumericData" />
      <PaperStructureResult v-if="data && result.kind === 'structure'" :data="data as StructureData" />
      <div class="result-actions">
        <el-button v-if="result.reportUrl" :icon="Download" @click="openArtifact(result.reportUrl)">{{ result.kind === 'structure' ? '结构复核报告' : '检测报告' }}</el-button><el-button v-if="result.annotatedUrl" :icon="Document" @click="openArtifact(result.annotatedUrl)">批注文档</el-button><el-button :icon="Clock" @click="emit('history', result.id)">本轮历史详情</el-button><el-button v-if="!failure && data" :icon="ChatDotRound" :disabled="agentFiles.busy" @click="discuss(result)">询问本轮报告</el-button>
      </div>
      </template>
    </section>
    </div>
    <WordPaperPicker v-model="existingOpen" :current-id="selected?.id" :disabled="selectionLocked" @select="selectExisting" />
  </section>
</template>

<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { ArrowLeft, ChatDotRound, Clock, Close, Document, Download, FolderOpened, Setting, Upload, VideoPlay } from '@element-plus/icons-vue'
import { authService } from '@/api/authService'
import { paperFormatService } from '@/api/paperFormatService'
import { thesisModules } from '@/stores/degreeWorkspace'
import { useAgentFileStore } from '@/stores/agentFileStore'
import { requestPageAssistant, savedReportHint, usePageAssistantSource } from '@/composables/usePageAssistant'
import { normalizeFormatResult, type FormatResultDetails } from '@/api/formatResultUi'
import FormatRunResult from '@/components/FormatRunResult.vue'
import { paperCheckHistoryService, paperCheckKinds, paperCheckLabels, type PaperCheckKind, type PaperCheckRun, type SavedCheck } from '@/api/paperCheckHistoryService'
import { paperFileService, savedPaperTime, wordFileError, wordResultLabel, type SavedWordPaper } from '@/api/paperFileService'
import { recheckBlockReason, recheckModules, type WritingCheckContext } from '@/api/degreeWorkflowUi'
import WordPaperPicker from '@/components/WordPaperPicker.vue'
import WritingOriginSummary from '@/components/WritingOriginSummary.vue'
import { checkRecoveryState, clearInvalidCheckRecovery, forgetCheckRequest, rememberCheckRequest } from '@/features/degree/checkRecovery'
import { useCheckBookmarks } from '@/composables/useCheckBookmarks'
import CheckRecoveryPanel from '@/components/CheckRecoveryPanel.vue'
import PaperNumericResult from '@/components/PaperNumericResult.vue'
import PaperStructureResult from '@/components/PaperStructureResult.vue'

type NumericData = InstanceType<typeof PaperNumericResult>['$props']['data']
type StructureData = InstanceType<typeof PaperStructureResult>['$props']['data']
const props = defineProps<{ supervisor?: boolean; writingContext?: WritingCheckContext | null; active?: boolean; numericEntry?: boolean }>()
const emit = defineEmits<{ history: [reference?: string]; busy: [value: boolean]; writing: []; clearWriting: []; restoreWriting: [context: WritingCheckContext | null] }>()
const agentFiles = useAgentFileStore()
const modules = ref(thesisModules.map(module => module.id)), kinds = ref<PaperCheckKind[]>([props.numericEntry ? 'numeric' : 'format'])
const numericLanguage = ref<'zh' | 'en'>('zh'), formatOptionsOpen = ref(false)
const checkScopes: Record<PaperCheckKind, string> = { format: '标题、公式、图表等', terms: '候选术语与相似词对',
  numeric: '摘要与结果章节的数值', structure: '标题、正文与章节顺序' }
const canRun = computed(() => kinds.value.length > 0 && (!kinds.value.includes('format') || modules.value.length > 0))
const actionLabel = computed(() => {
  const kind = kinds.value[0]
  return kinds.value.length > 1 ? '开始综合检测' : kind ? `开始${paperCheckLabels[kind]}` : '开始检测'
})
const selected = ref<{ id?: number; title: string; file?: File; originalName?: string; createdAt?: string; savedStatus?: string } | null>(null)
const fileInput = ref<HTMLInputElement>(), dragging = ref(false), busy = ref(false), error = ref('')
type DisplayedCheck = { record: PaperCheckRun; data?: Record<string, any>; failure?: string;
  termResult: { language?: string; new_terms?: unknown[]; similar_pairs?: unknown[]; all_candidate_terms?: string[] } | null;
  warnings: string[]; formatDetails: FormatResultDetails | null }
const results = shallowRef<DisplayedCheck[]>([])
const view = ref<'setup' | 'results'>('setup'), activeKind = ref<PaperCheckKind>()
const visibleResults = computed(() => results.value.filter(part => part.record.kind === activeKind.value))
const discussionId = ref('')
watch([view, activeKind, () => props.active], () => { discussionId.value = '' }, { flush: 'sync' })
const pendingRequestId = ref('')
const lastRun = shallowRef<PaperCheckRun | null>(null)
let autoRecoveryAttempted = false
const { recoveryOwner, bookmarks, invalidRecovery, recoveryError, sameAccount, reloadRecovery } = useCheckBookmarks(
  () => authService.getCurrentUserFromStorage()?.id,
  () => { pendingRequestId.value = ''; selected.value = null; clearResult(); busy.value = false; emit('busy', false) },
)
const stage = ref<'upload' | 'check' | 'query' | null>(null)
const recoveryRows = computed(() => {
  const id = pendingRequestId.value
  // Keep the bookmark for reloads, without presenting an in-flight submission as a recovery.
  if (busy.value && stage.value === 'check') return bookmarks.value.filter(item => item.requestId !== id)
  return id && !bookmarks.value.some(item => item.requestId === id)
    ? [...bookmarks.value, { schemaVersion: 1 as const, requestId: id, createdAt: '' }] : bookmarks.value
})
const linkAdvice = ref(false)
watch(() => props.writingContext, () => { linkAdvice.value = false })
const selectionLocked = computed(() => busy.value || !!pendingRequestId.value || !!bookmarks.value.length || !!invalidRecovery.value || !!recoveryError.value)
usePageAssistantSource(() => {
  if (!props.active || !sameAccount()) return null
  const paper = (selected.value?.title || selected.value?.originalName || '').trim()
  const selection = kinds.value.map(kind => paperCheckLabels[kind])
  if (kinds.value.includes('format')) selection.push('格式范围：' + (modules.value.length === thesisModules.length ? '全部模块' :
    thesisModules.filter(m => modules.value.includes(m.id)).map(m => m.label).join('、') || '未选择'))
  if (kinds.value.includes('numeric')) selection.push(numericLanguage.value === 'zh' ? '数值语言：中文' : '数值语言：英文')
  const part = view.value === 'results' ? visibleResults.value[0] : undefined
  if (part && !part.failure && part.record.id === discussionId.value) return savedReportHint('论文检测', part.record)
  const phase = busy.value ? stage.value === 'upload' ? '上传中' : stage.value === 'query' ? '查询原请求' : '检测中'
    : pendingRequestId.value || bookmarks.value.length || invalidRecovery.value || recoveryError.value ? '原请求待核对'
    : part ? paperCheckLabels[part.record.kind] + ' · ' + (part.failure ? '未完成' : part.record.incomplete || part.record.status === 'partial' ? '需核对' : '已返回结果')
    : error.value ? '请求未完成' : !selected.value ? '待选论文' : !selected.value.title.trim() ? '待填论文题目' : !canRun.value ? '待选检测范围' : results.value.length ? '已有本轮结果' : '待开始'
  const ready = phase === '待开始' && !!paper && !agentFiles.busy && !formatOptionsOpen.value && authService.isLoggedIn()
  const message = busy.value ? '请等待当前请求返回，无需重复提交。' : phase === '原请求待核对' ? '请先查询原请求，不要重复检测。'
    : part ? (part.failure || part.record.incomplete ? '请核对左侧结果中的提示。' : '可以在左侧查看本项明细，也可以在检测历史中找回本轮结果。')
    : phase === '已有本轮结果' ? '切换到“本轮结果”即可查看，无需再次提交。'
    : error.value ? '请先查看左侧的请求提示。' : !selected.value ? '请选择已有论文，或上传一份 Word 原稿。'
    : phase === '待填论文题目' ? '请在左侧填写论文题目，无需重新选择文件。'
    : !canRun.value ? '请在左侧补全检测范围。' : '尚未启动。按页面配置开始，将使用左侧这份论文。'
  return { snapshot: { area: '论文检测', phase, paper, selection,
    paper_state: selected.value?.file ? 'local_selected' : selected.value?.id ? 'saved' : 'none',
    start_available: ready }, message,
    command: ready ? { label: '按页面配置开始检测', run: runCheck } : undefined }
})
function clearResult() { results.value = []; lastRun.value = null; activeKind.value = undefined; view.value = 'setup' }
function clearSelection() { if (!selectionLocked.value) { selected.value = null; linkAdvice.value = false; clearResult() } }
function toggleAll(value: unknown) { modules.value = value ? thesisModules.map(module => module.id) : [] }
function changeKind() { clearResult(); error.value = '' }
function toggleKinds(value: unknown) { kinds.value = value ? [...paperCheckKinds] : []; changeKind() }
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
  if (selected.value || results.value.length) {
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
  kinds.value = ['format']; modules.value = thesisModules.map(module => module.id); numericLanguage.value = 'zh'; formatOptionsOpen.value = false
  return true
}
async function prepareRecheck(row: PaperCheckRun) {
  const blocked = recheckBlockReason(row)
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
  clearResult(); linkAdvice.value = false; error.value = ''; existingOpen.value = false; kinds.value = [row.kind]
  if (row.kind === 'numeric') numericLanguage.value = row.numericLanguage ?? 'zh'
  if (row.kind === 'format') modules.value = recheckModules(row, thesisModules.map(module => module.id))
  formatOptionsOpen.value = row.kind === 'format' && !modules.value.length
  selected.value = { id: paper.id, title: paper.title, createdAt: paper.createdAt || undefined, savedStatus: wordResultLabel(paper) }
  if (row.kind === 'format' && !modules.value.length) ElMessage.warning('原轮次未记录完整检测范围，请重新选择模块。')
  return true
}
defineExpose({ prepareNewCheck, prepareRecheck })
function openArtifact(url?: string | null) { if (url?.startsWith('/api/')) window.open(url, '_blank', 'noopener,noreferrer') }
function discuss(record: PaperCheckRun) {
  discussionId.value = record.id
  requestPageAssistant()
}
function showSaved(saved: SavedCheck) {
  const state = checkRecoveryState(saved, pendingRequestId.value)
  const row = saved.record
  if (row) lastRun.value = row
  if (state === 'settled') releaseBookmark(pendingRequestId.value)
  const parts = saved.checkKind === 'combined' ? saved.checks ?? [] : [saved]
  const showable = state === 'settled' || parts.some(({ record: part }) => part && !['running', 'uncertain'].includes(part.status))
  results.value = (showable ? parts : []).flatMap<DisplayedCheck>(({ record: part, result: response }) => {
    if (!part) return []
    if (part.status === 'running' || part.status === 'uncertain')
      return [{ record: part, failure: response?.message || '该检测尚未取得可确认的结果。', termResult: null, formatDetails: null, warnings: [] }]
    if (part.status === 'failed' || !response?.success || !response.data)
      return [{ record: part, failure: response?.message || '未完成，可在历史中查看。', termResult: null, formatDetails: null, warnings: [] }]
    const data = response.data
    const details = part.kind === 'format' ? normalizeFormatResult(data, part.modules || [], thesisModules) : null
    return [{ record: { ...part, incomplete: part.incomplete || details?.incomplete === true }, data,
      formatDetails: details, termResult: part.kind === 'terms' ? data : null,
      warnings: details?.warnings ?? [part.kind === 'terms' && data.warnings, data.runtime?.warnings].flatMap(values => Array.isArray(values)
        ? values.filter((item): item is string => typeof item === 'string') : []) }]
  })
  if (results.value.length) {
    activeKind.value = (results.value.find(item => !item.failure) ?? results.value[0])?.record.kind
    view.value = 'results'
  }
  if (results.value.some(item => !item.failure)) agentFiles.filesChanged()
  if (state === 'pending') {
    error.value = row?.status === 'uncertain' || saved.status === 'uncertain'
      ? showable ? '部分检测状态待确认，已取得的结果可先查看；系统不会自动重跑。' : '原请求执行状态待确认，不会自动重跑。'
      : '检测请求已登记，尚未取得全部结果。请稍后查询原请求。'
    return
  }
  if (!row) { error.value = saved.message || '原请求未执行检测，可在核对后准备新的检测。'; return }
  const missing = (saved.requestedKinds ?? (saved.checkKind === 'combined' ? ['format', 'terms'] as const : []))
    .filter(kind => !parts.some(part => part.record?.kind === kind))
  error.value = missing.length ? `未执行：${missing.map(kind => paperCheckLabels[kind]).join('、')}` : ''
}
function finishView() {
  if (!sameAccount()) return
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
  if (pendingRequestId.value !== id) { selected.value = null; linkAdvice.value = false; emit('restoreWriting', null) }
  pendingRequestId.value = id; clearResult(); error.value = ''
  busy.value = true; stage.value = 'query'; emit('busy', true)
  try {
    const response = await paperCheckHistoryService.request(id)
    if (!sameAccount()) return
    if (!response.success || !response.data) { error.value = '暂未找到或无法读取当前账号的原请求，不能据此断定未执行。请稍后查询或核对检测历史。'; return }
    checkRecoveryState(response.data, id)
    const row = response.data.record
    if (row) {
      selected.value = { id: row.fileId, title: row.title }
      kinds.value = response.data.requestedKinds ?? (response.data.checkKind === 'combined' ? ['format', 'terms'] : [row.kind])
      const recovered = response.data.checks?.map(item => item.record) ?? [row]
      const format = recovered.find(item => item?.kind === 'format')
      const numeric = recovered.find(item => item?.kind === 'numeric')
      if (format) modules.value = recheckModules(format, thesisModules.map(module => module.id))
      if (numeric) numericLanguage.value = numeric.numericLanguage ?? 'zh'
      linkAdvice.value = false
      emit('restoreWriting', row.writingOrigin ? { ...row.writingOrigin.fields, advice: row.writingOrigin } : null)
    }
    showSaved(response.data)
  } catch (failure: any) { if (sameAccount()) error.value = failure.message || '查询失败，原请求是否完成尚未确认。可稍后查询或前往检测历史。' }
  finally { finishView() }
}
async function runCheck() {
  if (!sameAccount()) return
  reloadRecovery()
  const scope = [...kinds.value]
  if (selectionLocked.value || !selected.value || !selected.value.title.trim() || agentFiles.busy || !canRun.value) return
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
      kind: scope.length > 1 ? 'selection' : scope[0]!, ...(scope.length > 1 ? { checks: scope } : {}),
      ...(scope.includes('numeric') ? { numeric_language: numericLanguage.value } : {}),
      format_profile: 'master_thesis', modules: scope.includes('format') ? [...modules.value] : [],
      ...(adviceId ? { writing_advice_id: adviceId } : {}) })
    if (!sameAccount()) return
    if (response.data?.accepted === false) { releaseBookmark(requestId); throw new Error(response.message || '检测请求未被接受') }
    if (response.data) showSaved(response.data)
    else error.value = response.message || '尚未确认检测结果，请查询原请求。'
  } catch (failure: any) { if (sameAccount()) error.value = pendingRequestId.value ? '未收到可靠结果，原请求可能仍在执行。请查询原请求或查看检测历史，不会自动重跑。' : failure.message || '检测请求失败' }
  finally { finishView() }
}
reloadRecovery()
watch(() => props.active, active => {
  if (!active || autoRecoveryAttempted || busy.value || !sameAccount()) return
  autoRecoveryAttempted = true; reloadRecovery()
  if (!recoveryError.value && !invalidRecovery.value && bookmarks.value.length === 1) void queryRequest(bookmarks.value[0]!.requestId)
}, { immediate: true })
</script>

<style scoped>
.writing-link-confirm { margin-top: 10px; max-width: 100%; height: auto; }.writing-link-confirm :deep(.el-checkbox__label) { white-space: normal; line-height: 1.8; }.writing-context :deep(.writing-origin-summary) { border: 0; padding: 0; margin: 0; }
.thesis-detector { min-width: 0; color: #303c43; container: thesis-detection / inline-size; }
h2, h3, p { margin: 0; }
.detector-heading, .section-label, .check-action { display: flex; align-items: center; justify-content: space-between; gap: 14px; }
.detector-heading { justify-content: flex-end; }
.muted { color: #65727c; font-size: 14px; }
.detector-section { padding: 12px 0; border-bottom: 1px solid #eceef0; }
.section-label { margin-bottom: 9px; min-height: 30px; }
.section-label h3 { font-size: 16px; font-weight: 600; display: flex; align-items: center; gap: 8px; }
.section-label h3 > span { font-size: 11px; color: #9aa2aa; font-variant-numeric: tabular-nums; font-weight: 400; }
.document-drop, .selected-document { display: flex; align-items: center; gap: 10px 12px; padding: 10px 12px; border-radius: 6px; }
.document-drop { border: 1px dashed #cbd2d8; background: #fafbfc; }
.document-drop.dragging { border-color: #8b3547; background: #fbf2f4; }
.selected-document { border: 1px solid #dce4e5; background: #f8fbfa; }
.document-symbol { display: grid; place-items: center; width: 36px; height: 40px; background: #e7f0ed; color: #4a7e70; font-size: 19px; border-radius: 5px; flex-shrink: 0; }
.document-drop .document-symbol { background: #eef1f3; color: #667784; }
.selected-copy { display: flex; flex-direction: column; gap: 3px; min-width: 0; flex: 1; }
.selected-copy strong { font-size: 14px; overflow-wrap: anywhere; }
.selected-copy small { font-size: 12px; color: #65727c; line-height: 1.5; overflow-wrap: anywhere; }
.paper-source-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; }
.paper-source-actions .el-button { margin: 0; }
.upload-title { max-width: 520px; }
.upload-title :deep(.el-form-item__label) { font-size: 13px; color: #52616a; }
.upload-title :deep(.el-form-item__content) { min-width: 0; }
.upload-title :deep(.el-form-item) { margin-bottom: 0; }
.upload-title :deep(.el-form-item.is-error) { margin-bottom: 14px; }
.module-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; }
.check-module { padding: 9px 10px; border: 1px solid #e4e8eb; border-radius: 5px; cursor: pointer; min-width: 0; background: #fff; margin: 0; height: auto; align-items: flex-start; }
.check-module.is-checked { border-color: #d7b6be; background: #fdf9fa; }.check-module :deep(.el-checkbox__label) { min-width: 0; white-space: normal; padding-left: 9px; }.check-module :deep(.el-checkbox__input) { margin-top: 2px; }.module-name { display: block; font-size: 15px; color: #414b53; line-height: 1.4; }.module-scope { display: block; color: #665f65; font-size: 13px; line-height: 1.5; margin-top: 3px; overflow-wrap: anywhere; }
.thesis-detector :deep(.el-checkbox__input:not(.is-checked):not(.is-indeterminate):not(.is-disabled) .el-checkbox__inner) { background: #fff; border-color: #c8cfd6; }
.sub-scope { margin: 8px 0; border-top: 1px solid #e6ecef; padding-top: 8px; }.sub-scope h4 { margin: 0; font-size: 14px; }
.check-action { flex-wrap: wrap; gap: 6px 12px; padding-top: 10px; }
.check-action > .el-button { margin-left: auto; }
.check-settings { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 14px; min-width: 0; }
.format-toggle { margin: 0; padding-inline: 6px; }
.format-toggle span { color: #65727c; }
.format-toggle :deep(i) { transition: transform 140ms ease; }
.format-toggle.is-open :deep(i) { transform: rotate(90deg); }
.numeric-options { display: flex; flex-wrap: wrap; gap: 4px 8px; align-items: center; color: #52616a; font-size: 13px; }
.detector-error { margin-top: 9px; }.detector-result { margin-top: 10px; padding: 22px 0; border-top: 1px solid #dfe5e8; }.result-state { color: #478875; font-size: 12px; }.result-numbers { display: grid; grid-template-columns: repeat(3, 1fr); padding: 6px 0 24px; }.result-numbers > div { display: flex; flex-direction: column; gap: 6px; }.result-numbers strong { font-size: 26px; font-weight: 500; }.result-numbers span { color: #88929b; font-size: 12px; }.result-numbers .attention { color: #ae6050; }.result-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 16px; }.result-actions .el-button { margin-left: 0; }.candidate-terms { display: flex; flex-wrap: wrap; gap: 6px; }.candidate-terms span { font-size: 12px; background: #f1f5f4; padding: 5px 9px; border-radius: 4px; }
.result-identity { display: flex; align-items: baseline; flex-wrap: wrap; gap: 8px 16px; margin: 0 0 20px; }.result-identity strong { font-size: 13px; font-weight: 500; overflow-wrap: anywhere; color: #65727d; }.result-identity span { font-size: 11px; color: #a0a9b1; }.detector-result { scroll-margin-top: 20px; }
.result-state.is-incomplete { color: #ad945b; }
.pending-check { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; padding: 14px 0; color: #8a7550; font-size: 12px; }
.detector-navigation { display: flex; gap: 10px; flex-wrap: wrap; justify-content: flex-end; }.detector-navigation .el-button { margin: 0; }.writing-context { display: flex; align-items: flex-start; gap: 12px; padding: 17px 0; margin-top: 18px; border-top: 1px solid #e6ecef; border-bottom: 1px solid #e6ecef; }.writing-context > div { min-width: 0; flex: 1; display: flex; flex-direction: column; gap: 7px; }.writing-context span { font-size: 11px; color: #8b9a94; }.writing-context strong { font-size: 13px; font-weight: 500; overflow-wrap: anywhere; }.writing-context small { font-size: 11px; color: #8b979f; overflow-wrap: anywhere; }.writing-context > .el-button { flex-shrink: 0; }
@media (max-width: 600px) { .detector-heading { flex-direction: column; align-items: stretch; gap: 12px; }.detector-navigation { justify-content: flex-start; } }
@container thesis-detection (max-width: 640px) { .module-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@container thesis-detection (max-width: 530px) {
  .selected-document, .document-drop { flex-wrap: wrap; }
  .selected-copy { flex-basis: calc(100% - 48px); }
  .paper-source-actions { width: 100%; }
}
@media (max-width: 600px) { .detector-heading h2 { font-size: 18px; }.detector-heading { align-items: flex-start; } }
.format-module-options { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 4px 12px; padding-top: 8px; }
.format-module-options .el-checkbox { margin: 0; min-width: 0; min-height: 34px; height: auto; }
.format-module-options :deep(.el-checkbox__label) { white-space: normal; overflow-wrap: anywhere; }
.workspace-recovery > summary { padding: 4px 0; color: #785a30; font-size: 13px; cursor: pointer; }
.workspace-view { margin: 8px 0; }
.result-tabs { gap: 4px; margin: 2px 0 8px; }
.result-tabs :deep(.el-radio-button__inner) { border: 1px solid var(--el-border-color); border-radius: 4px; box-shadow: none; }
.result-tabs :deep(.el-radio-button__original-radio:checked + .el-radio-button__inner) { border-color: var(--el-color-primary); box-shadow: none; }
.tab-attention { opacity: .82; font-size: 11px; }
.result-workspace .detector-result { margin-top: 0; padding: 8px 0 12px; }
.result-workspace .section-label { margin-bottom: 3px; }
.result-workspace .result-identity { margin-bottom: 5px; }
.result-workspace .result-numbers { padding: 3px 0 5px; }
.result-workspace .result-numbers > div { gap: 2px; }
.result-workspace .result-numbers strong { font-size: 22px; }
.result-workspace .result-actions { margin-top: 6px; gap: 6px; }
</style>

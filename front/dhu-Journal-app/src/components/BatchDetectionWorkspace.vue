<template>
  <el-config-provider :locale="zhCn">
    <div class="batch-workspace" :class="{ embedded }">
      <section v-if="detailOpen" aria-label="打开的批次结果">
        <div class="section-title"><el-button text :icon="ArrowLeft" @click="closeDetail">返回批次列表</el-button>
          <el-button v-if="detail?.can_discuss" :icon="ChatDotRound" @click="requestPageAssistant">询问本批次结果</el-button></div>
        <div v-loading="detailLoading" class="saved-result">
          <el-alert v-if="detailError" :title="detailError" type="error" :closable="false" />
          <BatchResultPanel v-if="detail" :key="detail.id" :job="detail">
            <template #actions><el-button v-if="isBatchActive(detail.status)" :icon="Refresh" @click="monitor(detail.id)">跟踪原批次进度</el-button><el-button :icon="Download" @click="exportExcel(detail.id)">导出 Excel</el-button><el-button :icon="FolderOpened" @click="openFolder(detail.id)">输出目录</el-button></template>
          </BatchResultPanel>
        </div>
      </section>
      <div v-show="!detailOpen">
      <header class="batch-heading" :class="{ 'batch-toolbar': embedded }"><h2 v-if="!embedded">{{ view === 'history' ? '批次检测历史' : '批量论文检测' }}</h2><el-button v-if="embedded" :icon="view === 'history' ? Plus : Clock" :disabled="mutating" @click="view === 'history' ? emit('newBatch') : emit('history')">{{ view === 'history' ? '新建批次' : '批次历史' }}</el-button></header>
      <el-alert v-if="!loggedIn" title="登录后可导入论文、启动检测和查看批次记录。" type="info" :closable="false" />

      <section v-show="view !== 'history'" class="batch-setup">
        <section class="batch-section batch-import">
          <div class="section-title"><h3><small>01</small>导入论文</h3><el-button v-if="files.length" text :icon="Close" :disabled="locked || submissionUncertain" @click="clearQueue">清空清单</el-button></div>
          <div class="batch-drop" :class="{ dragging }" @dragover.prevent="dragging = !locked" @dragleave.prevent="dragging = false" @drop.prevent="drop">
            <el-icon><FolderOpened /></el-icon><div class="drop-copy"><strong>{{ files.length ? '替换本次论文清单' : '选择本次检测的论文' }}</strong><span>DOCX · 单篇不超过 10 MB · 学号_学生_论文.docx</span></div>
            <div class="import-actions"><el-button :icon="Upload" :loading="uploading" :disabled="locked || submissionUncertain || !loggedIn" @click="fileInput?.click()">选择论文</el-button><el-button :icon="FolderAdd" :disabled="locked || submissionUncertain || !loggedIn" @click="folderInput?.click()">选择文件夹</el-button></div>
          </div>
          <input ref="fileInput" type="file" accept=".docx" multiple hidden @change="choose" /><input ref="folderInput" type="file" webkitdirectory multiple hidden @change="choose" />
          <el-collapse class="server-directory"><el-collapse-item title="服务器本机目录" name="directory"><div class="directory-row"><el-input v-model="directoryPath" placeholder="输入运行后端的电脑上的完整目录路径" aria-label="论文目录路径" :disabled="locked || submissionUncertain" clearable @keyup.enter="scan" /><el-button :icon="Search" :loading="scanning" :disabled="locked || submissionUncertain || !loggedIn" @click="scan">扫描目录</el-button></div></el-collapse-item></el-collapse>
          <el-alert v-if="importError" :title="importError" type="error" :closable="false" />
          <el-alert v-if="directoryChanged" title="目录路径已更改，请重新扫描后再开始检测。" type="warning" :closable="false" />
          <div v-if="files.length" class="queue-section">
            <div class="queue-toolbar"><span>待检测 <strong>{{ files.length }}</strong> 篇 <small>{{ queueSource === 'upload' ? '已上传' : '目录扫描' }}</small></span><el-input v-model="fileQuery" :prefix-icon="Search" placeholder="搜索学生或文件名" clearable aria-label="搜索待检测论文" /></div>
            <el-table :data="filePageRows" class="batch-queue" row-key="path" empty-text="没有匹配的待检测论文" max-height="300"><el-table-column label="论文与学生" min-width="150"><template #default="{ row }"><div class="queue-file"><el-icon><Document /></el-icon><div><strong>{{ row.filename }}</strong><small>{{ row.student_name || '姓名未记录' }} · {{ row.student_id || '学号未记录' }}</small></div></div></template></el-table-column><el-table-column v-if="queueSource === 'upload'" label="操作" width="68" fixed="right"><template #default="{ row }"><el-tooltip content="移出本次清单"><el-button text :icon="Close" aria-label="移出本次清单" :disabled="locked || queueSubmitted || submissionUncertain" @click="removeFile(row)" /></el-tooltip></template></el-table-column></el-table>
            <el-pagination v-if="filteredFiles.length > 10" v-model:current-page="filePage" :total="filteredFiles.length" :page-size="10" :pager-count="5" layout="prev, pager, next" class="batch-pagination queue-pagination" />
            <small v-if="queueSource === 'directory'" class="directory-note">开始时会核对文件清单；如有新增、删除或改名，请重新扫描。</small>
          </div>
          <el-collapse v-if="notices.length" class="import-notices"><el-collapse-item :title="`未加入清单 · ${notices.length} 个文件`" name="skipped"><el-table :data="notices"><el-table-column prop="filename" label="文件" min-width="220" /><el-table-column prop="reason" label="原因" min-width="200" /></el-table></el-collapse-item></el-collapse>
        </section>

        <section class="batch-section batch-config">
          <div class="section-title"><h3><small>02</small>检测范围</h3><el-checkbox :model-value="enabledKinds.length === scopeOptions.length" :indeterminate="enabledKinds.length > 0 && enabledKinds.length < scopeOptions.length" :disabled="configLocked" @change="toggleAll">全选检测项目</el-checkbox></div>
          <el-checkbox-group v-model="enabledKinds" class="batch-modules" :disabled="configLocked" aria-label="批量检测类型">
            <el-checkbox v-for="option in scopeOptions" :key="option.id" :value="option.id" :aria-label="option.label"><span>{{ option.label }}</span><small>{{ option.scope }}</small></el-checkbox>
          </el-checkbox-group>
          <el-button v-if="selectedModules.length" text :icon="Setting" :disabled="configLocked" @click="formatOpen = true">格式配置 · 已选 {{ selectedModules.length }} 项</el-button>
          <el-dialog v-model="formatOpen" title="格式检测范围" width="min(540px, calc(100vw - 24px))" append-to-body>
            <el-checkbox :model-value="selectedModules.length === modules.length" :indeterminate="selectedModules.length > 0 && selectedModules.length < modules.length" :disabled="configLocked" @change="selectedModules = $event ? modules.map(m => m.id) : []">全选格式模块</el-checkbox>
            <el-checkbox-group v-model="selectedModules" class="batch-modules" :disabled="configLocked" aria-label="批量格式模块"><el-checkbox v-for="m in modules" :key="m.id" :value="m.id">{{ m.label }}</el-checkbox></el-checkbox-group>
            <template #footer><el-button type="primary" @click="formatOpen = false">完成</el-button></template>
          </el-dialog>
          <div v-if="selectedModules.length" class="threshold-setting"><div><strong>格式审核阈值</strong><span>仅按格式通过率进行判定。</span></div><div class="threshold-input"><el-input-number v-model="threshold" :min="0" :max="100" :step="5" controls-position="right" aria-label="批次自动审核阈值" :disabled="locked || queueSubmitted || submissionUncertain" /><span>%</span></div></div>
          <div class="batch-commands">
            <el-alert v-if="submitError" :title="submitError" type="error" :closable="false" />
            <div class="batch-submit"><span>{{ files.length }} 篇论文<template v-if="selectedModules.length"> · 格式 {{ selectedModules.length }} 项</template><template v-if="includeTerms"> · 术语检测</template><template v-if="includeStructure"> · 结构合理性</template></span><el-button type="primary" :icon="VideoPlay" :loading="starting" :disabled="!canStart" @click="start">{{ queueSubmitted ? '本清单已提交' : '开始批量检测' }}</el-button></div>
            <div v-if="submissionUncertain" class="uncertain-request"><span>启动结果尚未确认，暂不重复提交。</span><el-button :icon="Clock" @click="checkHistory">核对批次历史</el-button></div>
          </div>
        </section>
      </section>

      <section v-if="activeBatchId" class="batch-progress" aria-label="当前批次进度">
        <div class="section-title"><h3>批次 #{{ activeBatchId }}</h3><div class="progress-actions"><span class="batch-state" :data-state="progress?.status">{{ progress ? batchState(progress.status) : '正在查询' }}</span><el-tooltip content="刷新原批次进度"><el-button text :icon="Refresh" :loading="progressLoading" aria-label="刷新原批次进度" @click="refreshProgress" /></el-tooltip></div></div>
        <el-alert v-if="progressError" :title="progressError" type="warning" :closable="false" />
        <el-progress :percentage="progressPercent" :stroke-width="7" :show-text="false" />
        <div class="progress-counts"><strong>{{ progress?.processed ?? '--' }} / {{ progress?.total_papers ?? '--' }} 篇</strong><span>检测执行成功 {{ progress?.passed ?? '--' }} · 执行失败 {{ progress?.failed ?? '--' }}</span></div>
        <p v-if="progress?.current_paper" class="current-paper">当前待处理：{{ progress.current_paper }}</p>
        <div class="progress-footer"><span>{{ activeModules ? `本次范围：${activeModules.map(id => id === 'terms' ? '术语检测' : id === 'structure' ? '结构合理性' : modules.find(module => module.id === id)?.label || id).join('、')}` : '原批次未记录检测范围' }}</span><div><el-button :icon="View" :loading="detailLoading" @click="openDetail(activeBatchId)">查看本批次结果</el-button><el-button v-if="progress && ['pending', 'running'].includes(progress.status)" :icon="VideoPause" :disabled="mutating || stopRequested" @click="stopBatch">停止后续检测</el-button></div></div>
        <el-alert v-if="stopRequested" title="已请求停止后续论文。正在执行的单篇检测可能仍需结束，已有结果不会回滚。" type="info" :closable="false" />
      </section>
      <section v-if="activeResult && view !== 'history'" class="active-results"><BatchResultPanel :key="activeResult.id" :job="activeResult"><template #actions><el-button :icon="Download" @click="exportExcel(activeResult.id)">导出批次 Excel</el-button><el-button :icon="FolderOpened" @click="openFolder(activeResult.id)">打开输出目录</el-button></template></BatchResultPanel></section>

      <section v-show="view !== 'batch'" class="batch-history" aria-label="批次检测历史">
        <div v-if="view === 'all'" class="section-title"><h3>批次检测历史</h3></div>
        <div class="history-toolbar"><el-input v-model="historyQuery" :prefix-icon="Search" placeholder="批次编号或源目录" clearable aria-label="搜索批次历史" /><el-select v-model="historyStatus" placeholder="全部状态" clearable aria-label="筛选批次状态"><el-option v-for="(label, value) in batchStateLabels" :key="value" :label="label" :value="value" /></el-select><el-tooltip content="刷新批次历史"><el-button :icon="Refresh" :loading="historyLoading" aria-label="刷新批次历史" @click="loadHistory" /></el-tooltip></div>
        <div class="history-caption">最近 50 个批次 · 当前筛选 {{ filteredJobs.length }} 个</div>
        <el-alert v-if="historyError" :title="historyError" type="error" :closable="false" />
        <el-table v-loading="historyLoading" :data="historyPageRows" class="batch-history-table" row-key="id">
          <el-table-column label="批次与来源" min-width="240"><template #default="{ row }"><div class="history-batch"><strong>批次 #{{ row.id }}</strong><small>{{ row.directory_path || '源目录未记录' }}</small></div></template></el-table-column>
          <el-table-column label="执行进度" min-width="160"><template #default="{ row }"><span>{{ row.processed }} / {{ row.total_papers }} 篇</span><small class="execution-counts">执行成功 {{ row.passed }} · 失败 {{ row.failed }}</small></template></el-table-column>
          <el-table-column label="状态" width="120"><template #default="{ row }"><span class="batch-state" :data-state="row.status">{{ batchState(row.status) }}</span></template></el-table-column>
          <el-table-column label="阈值" width="80"><template #default="{ row }">{{ formatRate(row.pass_threshold) }}</template></el-table-column>
          <el-table-column label="创建时间" width="155"><template #default="{ row }"><span class="history-time">{{ formatBatchTime(row.created_at) }}</span></template></el-table-column>
          <el-table-column label="操作" width="170" fixed="right"><template #default="{ row }"><div class="history-actions"><el-button link type="primary" @click="openDetail(row.id)">查看结果</el-button><el-dropdown trigger="click" @command="(command: string) => historyAction(command, row)"><el-button text :icon="MoreFilled" :aria-label="`批次 ${row.id} 更多操作`" /><template #dropdown><el-dropdown-menu><el-dropdown-item command="progress" :icon="Refresh">查询原批次进度</el-dropdown-item><el-dropdown-item command="export" :icon="Download">导出当前 Excel</el-dropdown-item><el-dropdown-item command="delete" divided :icon="Delete" :disabled="!['completed', 'failed'].includes(row.status) || mutating">删除批次</el-dropdown-item></el-dropdown-menu></template></el-dropdown></div></template></el-table-column>
          <template #empty><div class="empty-history"><el-icon><Files /></el-icon><strong>{{ historyError ? '历史记录加载失败' : loggedIn ? '没有匹配的批次记录' : '登录后查看批次记录' }}</strong><el-button v-if="historyError" text :icon="Refresh" @click="loadHistory">重试</el-button></div></template>
        </el-table>
        <el-pagination v-if="filteredJobs.length > 10" v-model:current-page="historyPage" :total="filteredJobs.length" :page-size="10" :pager-count="5" layout="prev, pager, next" class="batch-pagination history-pagination" />
      </section>
      </div>
    </div>
  </el-config-provider>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, shallowRef, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { ArrowLeft, ChatDotRound, Clock, Close, Delete, Document, Download, Files, FolderAdd, FolderOpened, MoreFilled, Plus, Refresh, Search, Setting, Upload, VideoPause, VideoPlay, View } from '@element-plus/icons-vue'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import { authService } from '@/api/authService'
import { operatorService, type BatchJob, type BatchJobDetail, type BatchProgress, type FileInfo } from '@/api/operatorService'
import { batchState, batchStateLabels, downloadBatchArtifact, finiteRate, formatBatchTime, formatRate, isBatchActive, prepareBatchFiles, type ImportNotice } from '@/api/batchUi'
import { thesisModules } from '@/stores/degreeWorkspace'
import BatchResultPanel from './BatchResultPanel.vue'
import { requestPageAssistant, usePageAssistantSource } from '@/composables/usePageAssistant'

const props = withDefaults(defineProps<{ embedded?: boolean; view?: 'batch' | 'history' | 'all' }>(), { view: 'all' })
const emit = defineEmits<{ busy: [value: boolean]; history: []; newBatch: [] }>()
const loggedIn = authService.isLoggedIn(), modules = thesisModules.filter(module => module.id !== 'Chinese_section')
const secretary = ['secretary', 'teaching_secretary', 'managing_editor'].includes(authService.getCurrentUserFromStorage()?.role || '')
const scopeOptions = [{id:'format', label:'格式检测', scope:'标题、公式、图表等'}, {id:'terms', label:'术语检测', scope:'候选术语与相似词对'}, {id:'structure', label:'结构合理性', scope:'章节组织、目录与正文'}]
const fileInput = ref<HTMLInputElement>(), folderInput = ref<HTMLInputElement>(), dragging = ref(false)
const files = ref<FileInfo[]>([]), queueSource = ref<'upload' | 'directory'>('upload'), queuePath = ref(''), directoryPath = ref('')
const notices = ref<ImportNotice[]>([]), importError = ref(''), fileQuery = ref(''), filePage = ref(1)
const selectedModules = ref<string[]>(modules.map(module => module.id)), threshold = ref<number | undefined>(85)
const includeTerms = ref(false), includeStructure = ref(false), formatOpen = ref(false)
const enabledKinds = computed<string[]>({
  get: () => [...(selectedModules.value.length ? ['format'] : []), ...(includeTerms.value ? ['terms'] : []), ...(includeStructure.value ? ['structure'] : [])],
  set: kinds => {
    if (!kinds.includes('format')) selectedModules.value = []
    else if (!selectedModules.value.length) selectedModules.value = modules.map(m => m.id)
    includeTerms.value = kinds.includes('terms'); includeStructure.value = kinds.includes('structure')
  },
})
const uploading = ref(false), scanning = ref(false), starting = ref(false), changing = ref(false)
const queueSubmitted = ref(false), submissionUncertain = ref(false), submitError = ref('')
const submittedId = ref<number | null>(null)
const mutating = computed(() => uploading.value || scanning.value || starting.value || changing.value)
const activeBatchId = ref<number | null>(null), progress = shallowRef<BatchProgress | null>(null), activeModules = ref<string[] | null>(null)
const progressLoading = ref(false), progressError = ref(''), stopRequested = ref(false), activeResult = shallowRef<BatchJobDetail | null>(null)
const locked = computed(() => mutating.value || !!(activeBatchId.value && !['completed', 'failed', 'cancelled'].includes(progress.value?.status || '')))
const configLocked = computed(() => locked.value || queueSubmitted.value || submissionUncertain.value)
const directoryChanged = computed(() => queueSource.value === 'directory' && files.value.length > 0 && directoryPath.value.trim() !== queuePath.value)
const canStart = computed(() => loggedIn && secretary && !locked.value && !directoryChanged.value && !!queuePath.value && !submissionUncertain.value && !queueSubmitted.value && files.value.length > 0
  && (enabledKinds.value.length > 0) && (!selectedModules.value.length || finiteRate(threshold.value)))
watch(mutating, value => emit('busy', value), { flush: 'sync' })
const detailOpen = ref(false), detailLoading = ref(false), detailError = ref(''), detail = shallowRef<BatchJobDetail | null>(null)
const requestedResultId = ref<number | null>(null)
usePageAssistantSource(() => {
  if (detailOpen.value && requestedResultId.value) {
    return { snapshot: { area: '批量检测', phase: '解读批次结果', selection: [`批次 #${requestedResultId.value}`], batch_result_id: requestedResultId.value },
      message: detailLoading.value ? '正在读取批次结果。' : detail.value?.can_discuss ? '使用本批次已保存的通过率和逐项明细，不会重新检测。' : '无法确认此批次属于当前账号。' }
  }
  if (props.view === 'history') return { snapshot: { area: '批量检测', phase: '批次历史', selection: [] },
    message: '可以打开已保存的批次，核对完成情况和每篇论文的结果。' }
  const phase = submissionUncertain.value ? '提交状态待确认' : starting.value ? '正在提交'
    : uploading.value || scanning.value ? '正在准备文件' : queueSubmitted.value ? '批次已提交'
    : directoryChanged.value ? '目录待重新扫描' : locked.value ? '等待原批次' : submitError.value ? '请求未完成' : '准备批次'
  return { snapshot: { area: '批量检测', phase, selection: [
    `清单 ${files.value.length} 篇`, `格式模块 ${selectedModules.value.length} 项`, includeTerms.value ? '含术语检测' : '不含术语检测', ...(includeStructure.value ? ['结构合理性'] : [])],
    start_available: canStart.value, batch_queue: {
      filenames: files.value.slice(0, 60).map(row => row.filename), total: files.value.length,
      formats: modules.filter(row => selectedModules.value.includes(row.id)).map(row => row.label),
      terms: includeTerms.value, structure: includeStructure.value, threshold: selectedModules.value.length && finiteRate(threshold.value) ? threshold.value! : null,
      submitted_id: queueSubmitted.value ? submittedId.value : null,
    } }, command: canStart.value ? { label: '按页面配置开始批量检测', run: start } : undefined,
    message: submissionUncertain.value ? '请先查询原批次，不要重复提交。' : queueSubmitted.value ? '提交不代表检测完成，请以批次进度为准。'
      : files.value.length ? '请核对清单和检测范围，再提交批次。' : '先选择论文文件，或导入论文所在的目录。' }
})
function toggleAll(value: unknown) { enabledKinds.value = value ? scopeOptions.map(module => module.id) : [] }
function clearQueue() { files.value = []; notices.value = []; fileQuery.value = ''; queuePath.value = ''; queueSubmitted.value = false; importError.value = ''; submitError.value = '' }
const filteredFiles = computed(() => files.value.filter(file => `${file.filename} ${file.student_id} ${file.student_name}`.toLocaleLowerCase().includes(fileQuery.value.trim().toLocaleLowerCase())))
const filePageRows = computed(() => filteredFiles.value.slice((filePage.value - 1) * 10, filePage.value * 10))
watch(fileQuery, () => { filePage.value = 1 })
function removeFile(file: FileInfo) { files.value = files.value.filter(row => row.path !== file.path); filePage.value = Math.min(filePage.value, Math.max(1, Math.ceil(filteredFiles.value.length / 10))) }
function choose(event: Event) { const input = event.target as HTMLInputElement; void importFiles(Array.from(input.files || [])); input.value = '' }
function drop(event: DragEvent) { dragging.value = false; void importFiles(Array.from(event.dataTransfer?.files || [])) }
async function importFiles(chosen: File[]) {
  if (!chosen.length || locked.value || submissionUncertain.value || !loggedIn) return
  const prepared = prepareBatchFiles(chosen)
  const previousNotices = notices.value
  notices.value = prepared.rejected; importError.value = ''
  if (!prepared.accepted.length) { importError.value = '没有可上传的 DOCX 论文，请查看未加入清单的原因。'; return }
  uploading.value = true
  try {
    const response = await operatorService.uploadFolder(prepared.accepted)
    if (!response.success || !response.data || !response.data.files.length) throw new Error(response.message || '未接收到符合命名要求的论文')
    const accepted = new Set(response.data.files.map(file => file.filename))
    notices.value = [...prepared.rejected, ...prepared.accepted.filter(file => !accepted.has(file.name)).map(file => ({ filename: file.name, reason: '服务端未接收，请核对“学号_学生_论文.docx”命名' }))]
    files.value = response.data.files; queueSource.value = 'upload'; queuePath.value = response.data.temp_dir
    filePage.value = 1; fileQuery.value = ''; queueSubmitted.value = false; submitError.value = ''
  } catch (failure: any) { notices.value = previousNotices; importError.value = failure.message || '上传失败，未替换原清单' }
  finally { uploading.value = false }
}
async function scan() {
  if (locked.value || submissionUncertain.value || !loggedIn || !directoryPath.value.trim()) return
  scanning.value = true; importError.value = ''
  const path = directoryPath.value.trim()
  try {
    const response = await operatorService.scanDirectory(path)
    if (!response.success || !response.files) throw new Error(response.message || '目录扫描失败')
    files.value = response.files; queueSource.value = 'directory'; queuePath.value = path; notices.value = []
    filePage.value = 1; fileQuery.value = ''; queueSubmitted.value = false; submitError.value = ''
    if (!files.value.length) importError.value = '此目录没有符合“学号_学生_论文.docx”命名的论文。'
  } catch (failure: any) { importError.value = failure.message || '扫描失败，未替换原清单' }
  finally { scanning.value = false }
}
async function start() {
  if (!alive || props.view === 'history' || !canStart.value) return
  starting.value = true; submitError.value = ''
  const scope = [...selectedModules.value]
  const terms = includeTerms.value, rate = scope.length ? threshold.value! : 85
  try {
    const response = queueSource.value === 'upload'
      ? await operatorService.startBatchCheckFromUpload([...files.value], queuePath.value, rate, scope, terms, includeStructure.value)
      : await operatorService.startBatchCheck(queuePath.value, rate, scope, terms, files.value.map(file => file.filename), includeStructure.value)
    if (!response.success) { submitError.value = response.message || '启动请求未被接受'; return }
    if (!response.data || !Number.isInteger(response.data.batch_id) || response.data.batch_id < 1) {
      submissionUncertain.value = true; submitError.value = '服务器未返回有效批次编号，请先核对历史，不要重复提交。'; return
    }
    queueSubmitted.value = true; submittedId.value = response.data.batch_id; activeModules.value = [...scope, ...(terms ? ['terms'] : []), ...(includeStructure.value ? ['structure'] : [])]
    await monitor(response.data.batch_id, true)
    void loadHistory()
  } catch (failure: any) {
    submissionUncertain.value = failure.response?.status !== 400
    submitError.value = submissionUncertain.value ? '未确认批次是否创建，请核对批次历史；不会自动重复启动。' : failure.message || '检测请求未被接受'
  } finally { starting.value = false }
}

const jobs = ref<BatchJob[]>([]), historyLoading = ref(false), historyError = ref(''), historyQuery = ref(''), historyStatus = ref(''), historyPage = ref(1)
const filteredJobs = computed(() => jobs.value.filter(job => (!historyStatus.value || job.status === historyStatus.value)
  && `${job.id} ${job.directory_path}`.toLocaleLowerCase().includes(historyQuery.value.trim().toLocaleLowerCase())))
const historyPageRows = computed(() => filteredJobs.value.slice((historyPage.value - 1) * 10, historyPage.value * 10))
watch([historyQuery, historyStatus], () => { historyPage.value = 1 })
let historyGeneration = 0, alive = true
async function loadHistory() {
  if (!loggedIn) return
  const generation = ++historyGeneration; historyLoading.value = true; historyError.value = ''
  try {
    const response = await operatorService.getBatchJobs(50)
    if (!alive || generation !== historyGeneration) return
    if (!response.success || !response.data?.jobs) throw new Error(response.message || '批次历史加载失败')
    jobs.value = response.data.jobs
    historyPage.value = Math.min(historyPage.value, Math.max(1, Math.ceil(filteredJobs.value.length / 10)))
  } catch (failure: any) { if (alive && generation === historyGeneration) historyError.value = failure.message || '历史服务暂不可用' }
  finally { if (alive && generation === historyGeneration) historyLoading.value = false }
}
function checkHistory() { void loadHistory(); if (props.embedded) emit('history') }
const progressPercent = computed(() => progress.value && finiteRate(progress.value.progress_percent) ? progress.value.progress_percent : 0)
let timer: ReturnType<typeof setTimeout> | undefined, progressGeneration = 0
function stopPolling() { if (timer) clearTimeout(timer); timer = undefined }
async function monitor(id: number, preserveScope = false) {
  stopPolling(); ++progressGeneration
  progressLoading.value = false
  activeBatchId.value = id; progress.value = null; activeResult.value = null; stopRequested.value = false
  if (!preserveScope) activeModules.value = null
  detailOpen.value = false
  await refreshProgress()
}
async function refreshProgress() {
  if (!activeBatchId.value || progressLoading.value) return
  const id = activeBatchId.value, generation = progressGeneration
  stopPolling(); progressLoading.value = true; progressError.value = ''
  try {
    const response = await operatorService.getBatchProgress(id)
    if (!alive || generation !== progressGeneration) return
    if (!response.success || !response.progress || response.progress.batch_id !== id) throw new Error(response.message || '未取得原批次进度')
    progress.value = response.progress
    if (isBatchActive(progress.value.status)) timer = setTimeout(() => void refreshProgress(), 2000)
    else {
      void loadHistory()
      const result = await operatorService.getBatchJobDetail(id)
      if (alive && generation === progressGeneration && result.success && result.data?.job) activeResult.value = result.data.job
    }
  } catch { if (alive && generation === progressGeneration) progressError.value = '进度暂未更新，批次可能仍在后台执行。可刷新原批次进度，不会重新启动检测。' }
  finally { if (alive && generation === progressGeneration) progressLoading.value = false }
}
async function stopBatch() {
  if (!activeBatchId.value || mutating.value) return
  try { await ElMessageBox.confirm('停止后续论文检测，已有结果保留。正在处理的单篇论文可能继续完成。', '停止批次', { confirmButtonText: '停止后续检测', cancelButtonText: '返回', type: 'warning' }) }
  catch { return }
  const id = activeBatchId.value; changing.value = true
  try { const response = await operatorService.cancelBatchJob(id); if (!response.success) throw new Error(response.message); stopRequested.value = true; await refreshProgress(); void loadHistory() }
  catch (failure: any) { ElMessage.error(failure.message || '停止请求未确认，请先刷新原批次进度') }
  finally { changing.value = false }
}
function closeDetail() { ++detailGeneration; detailOpen.value = false; detailLoading.value = false; detail.value = null; requestedResultId.value = null }
let detailGeneration = 0
async function openDetail(id: number) {
  const generation = ++detailGeneration
  requestedResultId.value = id
  detailOpen.value = true; detailLoading.value = true; detailError.value = ''; detail.value = null
  try {
    const response = await operatorService.getBatchJobDetail(id)
    if (!alive || generation !== detailGeneration) return
    if (!response.success || !response.data?.job) throw new Error(response.message || '批次详情暂不可用')
    detail.value = response.data.job
  } catch (failure: any) { if (alive && generation === detailGeneration) detailError.value = failure.message || '批次详情加载失败' }
  finally { if (alive && generation === detailGeneration) detailLoading.value = false }
}
async function exportExcel(id: number) {
  try { await downloadBatchArtifact(operatorService.getExcelDownloadUrl(id), `批次-${id}-检测汇总.xlsx`) }
  catch (failure: any) { ElMessage.error(failure.message || '导出失败') }
}
async function openFolder(id: number) {
  try { const response = await operatorService.openBatchFolder(id); if (!response.success) throw new Error(response.message) }
  catch (failure: any) { ElMessage.error(failure.message || '输出目录打开失败') }
}
async function historyAction(command: string, job: BatchJob) {
  if (command === 'progress') return monitor(job.id)
  if (command === 'export') return exportExcel(job.id)
  if (command !== 'delete' || !['completed', 'failed'].includes(job.status) || mutating.value) return
  try { await ElMessageBox.confirm(`删除批次 #${job.id} 的记录及输出报告，删除后无法恢复。`, '删除批次', { confirmButtonText: '删除', cancelButtonText: '返回', type: 'warning' }) }
  catch { return }
  changing.value = true
  try {
    const response = await operatorService.deleteBatchJob(job.id)
    if (!response.success) throw new Error(response.message)
    if (activeBatchId.value === job.id) { stopPolling(); ++progressGeneration; activeBatchId.value = null; activeResult.value = null }
    await loadHistory()
  } catch (failure: any) { ElMessage.error(failure.message || '删除失败') }
  finally { changing.value = false }
}
onMounted(loadHistory)
watch(() => props.view, value => { closeDetail(); if (value === 'history') void loadHistory() })
onUnmounted(() => { alive = false; stopPolling(); ++progressGeneration; ++detailGeneration; ++historyGeneration; emit('busy', false) })
</script>

<style scoped>
.batch-heading.batch-toolbar { justify-content:flex-end; }
.batch-workspace { padding: 26px 34px; color: #3a4953; min-width: 0; }.batch-workspace.embedded { padding: 0; }.batch-heading { display: flex; align-items: center; justify-content: space-between; gap: 16px; margin-bottom: 26px; }.batch-heading h2 { font-size: 21px; font-weight: 600; margin: 0 0 8px; }.batch-heading > div > span { color: #9ca4ab; font-size: 12px; }.batch-setup { max-width: 1180px; }.batch-section { border-bottom: 1px solid #e9edef; padding: 0 0 24px; margin-bottom: 24px; }.section-title { display: flex; justify-content: space-between; align-items: center; gap: 12px; min-height: 30px; margin-bottom: 17px; }.section-title h3 { display: flex; align-items: center; gap: 10px; margin: 0; font-size: 14px; font-weight: 600; }.section-title h3 small { font-size: 11px; color: #a1acb3; font-weight: 400; }
.batch-drop { display: flex; align-items: center; gap: 16px; padding: 24px; border: 1px dashed #cfd9dc; border-radius: 6px; background: #fafcfc; }.batch-drop.dragging { border-color: #629c8e; background: #f3f9f6; }.batch-drop > .el-icon { font-size: 30px; color: #83a098; }.drop-copy { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 9px; }.drop-copy strong { font-weight: 500; font-size: 14px; }.drop-copy span { font-size: 11px; color: #9aa6ad; line-height: 1.7; overflow-wrap: anywhere; }.import-actions { display: flex; flex-wrap: wrap; gap: 8px; }.import-actions .el-button + .el-button { margin-left: 0; }.server-directory { margin: 14px 0; border: 0; }.server-directory :deep(.el-collapse-item__header) { font-size: 12px; color: #83958d; border: 0; height: 34px; }.server-directory :deep(.el-collapse-item__wrap) { border: 0; }.server-directory :deep(.el-collapse-item__content) { padding: 12px 0 0; }.directory-row { display: flex; gap: 10px; }.directory-row .el-input { flex: 1; min-width: 0; }.directory-note { display: block; margin-top: 14px; font-size: 11px; color: #a3967c; line-height: 1.7; }
.queue-section { margin-top: 22px; }.queue-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 12px; }.queue-toolbar > span { font-size: 12px; white-space: nowrap; color: #84958f; }.queue-toolbar strong { font-weight: 500; color: #568a7d; }.queue-toolbar small { margin-left: 10px; font-size: 11px; color: #9da9b0; }.queue-toolbar > .el-input { max-width: 290px; }.queue-file { display: flex; align-items: center; gap: 10px; font-size: 12px; }.queue-file > .el-icon { color: #7b9b8e; flex-shrink: 0; }.queue-file > span { overflow-wrap: anywhere; }.import-notices { margin-top: 16px; border: 0; }.import-notices :deep(.el-collapse-item__header) { font-size: 12px; color: #ad925a; }
.batch-modules { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 10px; }.batch-modules > .el-checkbox { margin: 0; padding: 14px 12px; height: auto; min-width: 0; border: 1px solid #e3e9eb; border-radius: 5px; align-items: flex-start; }.batch-modules > .is-checked { border-color: #d7bfc5; background: #fdf9fa; }.batch-modules :deep(.el-checkbox__label) { white-space: normal; min-width: 0; }.batch-modules :deep(.el-checkbox__input) { margin-top: 2px; }.batch-modules span { display: block; font-size: 13px; color: #58656e; }.batch-modules small { display: block; font-size: 10px; color: #a49aa0; line-height: 1.7; margin-top: 5px; overflow-wrap: anywhere; }.threshold-setting { display: flex; align-items: center; gap: 18px; justify-content: space-between; margin-top: 24px; padding-top: 23px; border-top: 1px solid #edf0f2; }.threshold-setting > div:first-child { display: flex; flex-direction: column; gap: 7px; }.threshold-setting strong { font-size: 13px; font-weight: 500; }.threshold-setting > div > span { font-size: 11px; color: #9ca5ad; line-height: 1.7; }.threshold-input { display: flex; align-items: center; gap: 7px; flex-shrink: 0; }.threshold-input .el-input-number { width: 110px; }.batch-submit { display: flex; align-items: center; justify-content: space-between; gap: 15px; padding: 3px 0 24px; }.batch-submit > span { font-size: 12px; color: #969fa7; }.uncertain-request { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; font-size: 12px; color: #a2885a; }
.batch-progress { margin: 12px 0 28px; padding: 23px 0; border-top: 1px solid #dfe7e9; border-bottom: 1px solid #e8edef; }.progress-actions { display: flex; align-items: center; gap: 10px; }.batch-state { font-size: 12px; color: #5f8e80; }.batch-state[data-state=running], .batch-state[data-state=pending] { color: #6896ab; }.batch-state[data-state=failed] { color: #b46e62; }.batch-state[data-state=cancelled], .batch-state[data-state=uncertain] { color: #b19658; }.batch-progress > .el-alert { margin-bottom: 16px; }.progress-counts { display: flex; align-items: center; flex-wrap: wrap; gap: 9px; justify-content: space-between; margin-top: 15px; }.progress-counts strong { font-size: 13px; font-weight: 500; color: #73857e; }.progress-counts > span { font-size: 12px; color: #929fa7; }.current-paper { color: #9aa7ad; font-size: 12px; overflow-wrap: anywhere; margin: 12px 0 0; }.progress-footer { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 14px; margin-top: 20px; }.progress-footer > span { font-size: 11px; color: #a2a9b1; line-height: 1.8; }.progress-footer > div { display: flex; gap: 8px; flex-wrap: wrap; }.progress-footer .el-button { margin-left: 0; }.batch-progress > .el-alert:last-child { margin-top: 15px; margin-bottom: 0; }.active-results { padding: 0 0 28px; margin-bottom: 26px; border-bottom: 1px solid #e8edef; }.result-export { display: flex; gap: 10px; flex-wrap: wrap; margin-top: 22px; }.result-export .el-button { margin-left: 0; }
.history-toolbar { display: flex; align-items: center; gap: 10px; margin-bottom: 18px; }.history-toolbar > .el-input { max-width: 360px; }.history-toolbar > .el-select { width: 150px; }.history-caption { font-size: 11px; color: #9ba6ae; margin-bottom: 15px; }.batch-history > .el-alert { margin-bottom: 14px; }.history-batch strong { display: block; font-size: 13px; font-weight: 500; color: #50626e; }.history-batch small { display: block; font-size: 11px; color: #9da7ae; margin-top: 5px; overflow-wrap: anywhere; line-height: 1.7; }.execution-counts { display: block; color: #9da8b1; font-size: 11px; margin-top: 4px; }.history-time { font-size: 12px; color: #929fa8; }.history-actions { display: flex; align-items: center; gap: 12px; }.batch-pagination { margin-top: 18px; justify-content: flex-end; }.empty-history { padding: 55px 15px; display: flex; flex-direction: column; align-items: center; gap: 15px; line-height: 1.6; }.empty-history > .el-icon { color: #bac7cf; font-size: 32px; }.empty-history > strong { font-size: 13px; font-weight: 400; color: #93a1aa; }.detail-content { min-height: 140px; }.detail-footer { display: flex; justify-content: flex-end; gap: 8px; flex-wrap: wrap; }.detail-footer .el-button { margin-left: 0; }
@media (max-width: 1100px) { .batch-modules { grid-template-columns: repeat(3, minmax(0, 1fr)); }.batch-drop { flex-wrap: wrap; }.import-actions { width: 100%; padding-left: 46px; } }
.detail-content { max-height: calc(100dvh - 220px); overflow-y: auto; }
@media (max-width: 600px) { .batch-workspace { padding: 23px 18px; }.batch-heading h2 { font-size: 18px; }.batch-heading .el-button { font-size: 12px; padding: 8px 10px; }.batch-drop { padding: 20px 15px; gap: 12px; }.batch-drop > .el-icon { font-size: 26px; }.drop-copy strong { font-size: 13px; }.import-actions { padding-left: 0; }.batch-modules { grid-template-columns: repeat(2, minmax(0, 1fr)); }.batch-modules > .el-checkbox { padding: 12px 9px; }.batch-modules small { font-size: 10px; }.threshold-setting { flex-wrap: wrap; }.queue-toolbar { align-items: flex-start; flex-direction: column; }.queue-toolbar > .el-input { max-width: none; }.history-toolbar { flex-wrap: wrap; }.history-toolbar > .el-input { max-width: none; width: 100%; }.history-toolbar > .el-select { flex: 1; }.history-actions { gap: 6px; }.directory-row { flex-wrap: wrap; }.directory-row > .el-input { min-width: 100%; } }
.batch-workspace { container-type: inline-size; }
.batch-heading { margin-bottom: 14px; }
.batch-heading h2 { margin-bottom: 3px; }
.batch-heading > div > span { color: #61707a; }
.batch-section { min-width: 0; margin-bottom: 0; padding-bottom: 12px; border-bottom: 0; }
.batch-setup { display: grid; grid-template-columns: minmax(0, 1fr); gap: 10px 22px; }
.section-title { min-height: 28px; margin-bottom: 8px; }
.section-title h3 { font-size: 15px; }
.section-title h3 small { color: #63737d; }
.batch-drop { gap: 10px; padding: 12px; }
.batch-drop > .el-icon { font-size: 24px; flex-shrink: 0; }
.drop-copy { gap: 3px; }
.drop-copy span { color: #677781; }
.import-actions { width: auto; padding-left: 0; }
.server-directory { margin: 4px 0; }
.server-directory :deep(.el-collapse-item__header) { color: #536c65; }
.queue-section { margin-top: 8px; }
.queue-toolbar { gap: 8px; margin-bottom: 6px; }
.queue-file { align-items: flex-start; gap: 7px; }
.queue-file > .el-icon { margin-top: 3px; }
.queue-file > div { min-width: 0; overflow-wrap: anywhere; }
.queue-file strong { display: block; font-weight: 500; line-height: 1.5; }
.queue-file small { display: block; font-size: 11px; color: #61707a; line-height: 1.5; }
.import-notices { margin-top: 8px; }
.batch-modules { gap: 6px; grid-template-columns: repeat(auto-fit, minmax(min(120px, 100%), 1fr)); }
.batch-modules > .el-checkbox { min-height: 55px; padding: 7px 8px; }
.batch-modules small { color: #64707a; font-size: 11px; line-height: 1.4; margin-top: 2px; }
.threshold-setting { margin-top: 10px; padding-top: 8px; gap: 6px 12px; }
.threshold-setting > div:first-child { gap: 2px; }
.threshold-setting > div > span { color: #61707a; }
.batch-commands { margin-top: 10px; border-top: 1px solid #e7ebee; }
.batch-commands > .el-alert { margin-top: 8px; }
.batch-submit { flex-wrap: wrap; padding: 8px 0; }
.batch-submit > span { color: #586872; }
.batch-progress { margin: 10px 0 14px; padding: 9px 0 12px; border-top: 0; }
.progress-counts, .progress-footer { margin-top: 8px; }
.progress-footer > span { color: #61707a; }
.current-paper { margin-top: 6px; color: #61707a; }
.active-results { margin-bottom: 14px; padding-bottom: 14px; }
.history-toolbar { margin-bottom: 8px; }
.history-caption, .batch-pagination { margin-block: 8px; }
.empty-history { padding: 24px 12px; gap: 8px; }
@container (min-width: 840px) {
  .batch-setup { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }
  .batch-config { padding-left: 20px; border-left: 1px solid #e7ebee; }
}
@container (max-width: 520px) {
  .batch-drop { align-items: flex-start; flex-wrap: wrap; }
  .import-actions { width: 100%; }
  .queue-toolbar, .directory-row, .history-toolbar { flex-wrap: wrap; }
  .queue-toolbar > .el-input, .directory-row > .el-input { flex-basis: 100%; max-width: none; }
  .batch-submit .el-button { margin-left: auto; }
}
</style>

<template>
  <el-config-provider :locale="zhCn">
  <section class="check-history" :aria-label="student ? '学生检测历史' : '账号检测历史'">
    <header class="history-heading"><span class="history-total" aria-live="polite">{{ !loggedIn ? '登录后查看检测记录' : loading ? '正在读取记录…' : error ? '记录数暂不可用' : `共 ${total} 条检测记录` }}</span><div class="heading-actions"><el-tooltip content="刷新历史"><el-button :icon="Refresh" aria-label="刷新检测历史" :loading="loading" @click="load" /></el-tooltip><el-button v-if="!student" :icon="Plus" :disabled="actionBusy" @click="emit('newCheck')">新建检测</el-button></div></header>
    <section v-if="discussing && canDiscuss && detail?.record" class="discussion-report" aria-label="正在解读的报告">
      <header class="history-heading"><div><h3>{{ detail.record.title }}</h3><small>{{ paperCheckLabels[detail.record.kind] }} · 轮次 {{ detail.record.id.slice(0, 8) }}</small></div>
        <el-button @click="closeDetail">退出本轮解读</el-button></header>
      <PaperStructureResult v-if="detail.record.kind === 'structure'" :key="detail.record.id" :data="detail.result!.data as StructureData" />
      <FormatRunResult v-else-if="detail.record.kind === 'format'" :record="detail.record" :model="detailModel" />
      <PaperNumericResult v-else-if="detail.record.kind === 'numeric'" :data="detail.result!.data as NumericData" />
      <div v-else class="term-meta">候选术语 {{ detail.record.total ?? '未记录' }} 个 <template v-if="detail.result?.data?.language !== 'zh'">· 疑似新术语 {{ detail.result?.data?.new_terms?.length ?? '未记录' }} 个</template> · 相似术语对 {{ detail.result?.data?.similar_pairs?.length ?? '未记录' }} 组</div>
    </section>
    <div class="history-filters">
      <el-input v-model="query" :prefix-icon="Search" maxlength="200" placeholder="搜索论文题目" clearable aria-label="搜索检测历史" @keyup.enter="applyFilters" @clear="applyFilters" />
      <el-select v-model="kind" placeholder="全部检测" clearable aria-label="历史检测类型" @change="applyFilters"><el-option v-for="value in historyKinds" :key="value" :label="paperCheckLabels[value]" :value="value" /></el-select>
      <el-select v-model="source" placeholder="全部来源" clearable aria-label="历史检测来源" @change="applyFilters"><el-option label="页面检测" value="workspace" /><el-option label="论文助手" value="agent" /></el-select>
      <el-date-picker v-model="dates" type="daterange" value-format="YYYY-MM-DD" start-placeholder="开始日期" end-placeholder="结束日期" range-separator="至" aria-label="检测日期范围" @change="applyFilters" />
      <el-button :icon="Search" @click="applyFilters">查询</el-button>
    </div>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-table v-loading="loading" :data="items" class="history-table" row-key="id">
      <el-table-column label="论文与轮次" min-width="230"><template #default="{ row }"><div class="history-paper"><el-icon><Document /></el-icon><div><strong>{{ row.title }}</strong><small>#{{ row.fileId }} · {{ row.source === 'workspace' ? '页面检测' : '论文助手' }} · {{ row.id.slice(0, 8) }}</small></div></div></template></el-table-column>
      <el-table-column label="类型与范围" min-width="170"><template #default="{ row }"><span class="kind-label">{{ paperCheckLabels[row.kind as PaperCheckKind] }}</span><small class="scope-label">{{ scopeLabel(row) }}</small></template></el-table-column>
      <el-table-column label="检测时间" width="155"><template #default="{ row }"><span class="time-label">{{ formatTime(row.createdAt) }}</span></template></el-table-column>
      <el-table-column label="执行与结果" min-width="165"><template #default="{ row }"><span class="run-state" :data-state="row.status">{{ stateLabel(row.status) }}</span><small class="scope-label">{{ summary(row) }}</small></template></el-table-column>
      <el-table-column label="操作" width="120" fixed="right"><template #default="{ row }"><div class="row-actions"><el-button link type="primary" @click="view(row)">查看结果</el-button><el-button v-if="row.reportUrl" link :icon="Download" @click="download(row, false)">报告</el-button></div></template></el-table-column>
      <template #empty><div class="history-empty"><el-icon><Clock /></el-icon><strong>{{ error ? '记录加载失败，请重试' : loggedIn ? '没有匹配的检测记录' : '请先登录' }}</strong><el-button v-if="error" text :icon="Refresh" @click="load">重试</el-button><router-link v-else-if="loggedIn && !student" to="/master-paper-review">查看原论文列表</router-link></div></template>
    </el-table>
    <el-pagination v-if="total" v-model:current-page="page" :page-size="20" :total="total" layout="prev, pager, next" :pager-count="5" class="history-pagination" @current-change="load" />
    <el-collapse v-if="legacy.length" class="legacy-history"><el-collapse-item :title="`本机旧记录 · ${legacy.length} 条（未迁移）`" name="legacy"><el-table :data="legacy"><el-table-column prop="title" label="论文题目" min-width="200" /><el-table-column label="检测类型" width="105"><template #default="{ row }">{{ row.kind === 'format' ? '格式检测' : '术语检测' }}</template></el-table-column><el-table-column label="记录时间" width="155"><template #default="{ row }">{{ formatTime(row.createdAt) }}</template></el-table-column></el-table></el-collapse-item></el-collapse>
    <el-dialog :model-value="detailOpen && !discussing" title="检测轮次详情" width="min(1120px, calc(100vw - 24px))" align-center append-to-body class="history-result-dialog" :close-on-click-modal="!actionBusy" :close-on-press-escape="!actionBusy" :show-close="!actionBusy" @update:model-value="detailVisibility">
      <div v-loading="detailLoading" class="history-detail">
        <el-alert v-if="detailError" :title="detailError" type="error" :closable="false" />
        <el-button v-if="detailError && isCheckReference(selectedReference)" text :icon="Refresh" :disabled="detailLoading || actionBusy" @click="viewReference(selectedReference, true)">重新读取本轮</el-button>
        <template v-if="detail?.record">
          <FormatRunResult v-if="detail.record.kind === 'format' && detail.record.status !== 'running' && detail.result?.success" :record="detail.record" :model="detailModel">
            <template v-if="detail.record.reportUrl || detail.record.annotatedUrl || (detail.record.writingOrigin && !student)" #actions>
              <el-button v-if="detail.record.reportUrl" :icon="Download" @click="download(detail.record, false)">本轮检测报告</el-button>
              <el-button v-if="detail.record.annotatedUrl" :icon="Document" @click="download(detail.record, true)">本轮批注文档</el-button>
              <WritingOriginSummary v-if="detail.record.writingOrigin && !student" class="format-writing-origin" :origin="detail.record.writingOrigin" :openable="!supervisor" :disabled="actionBusy" @open="emit('writingAdvice', $event)" />
            </template>
          </FormatRunResult>
          <template v-else>
          <header class="snapshot-heading"><h3>{{ detail.record.title }}</h3><span class="run-state" :data-state="detail.record.status">{{ stateLabels[detail.record.status] }}</span></header>
          <div class="snapshot-meta"><span>{{ formatTime(detail.record.createdAt) }}</span><span>{{ paperCheckLabels[detail.record.kind] }} · {{ scopeLabel(detail.record) }}</span><span>轮次 {{ detail.record.id.slice(0, 8) }}</span></div>
          <WritingOriginSummary v-if="detail.record.writingOrigin && !student" :origin="detail.record.writingOrigin" :openable="!supervisor" :disabled="actionBusy" @open="emit('writingAdvice', $event)" />
          <el-alert v-if="detail.record.status === 'running'" title="该轮检测尚未取得最终结果。关闭详情后可刷新历史；查看记录不会重新启动检测。" type="info" :closable="false" />
          <el-alert v-else-if="!detail.result?.success" :title="detail.result?.message || '本轮执行结果尚待核对，未确认检测完成。'" type="warning" :closable="false" />
          <template v-else>
            <div v-if="detail.record.kind === 'terms'" class="snapshot-summary"><div><strong>{{ detail.record.total ?? '--' }}</strong><span>候选术语</span></div></div>
            <div v-if="detail.record.reportUrl || detail.record.annotatedUrl" class="snapshot-actions"><el-button v-if="detail.record.reportUrl" :icon="Download" @click="download(detail.record, false)">{{ detail.record.kind === 'structure' ? '本轮结构复核报告' : '本轮检测报告' }}</el-button><el-button v-if="detail.record.annotatedUrl" :icon="Document" @click="download(detail.record, true)">本轮批注文档</el-button></div>
            <template v-if="detail.record.kind === 'terms'"><div class="term-meta"><template v-if="detail.result.data?.language !== 'zh'">疑似新术语 {{ detail.result.data?.new_terms?.length ?? '--' }} 个 ·</template> 相似术语对 {{ detail.result.data?.similar_pairs?.length ?? '--' }} 组</div><div class="term-list"><span v-for="(term, index) in detail.result.data?.all_candidate_terms || []" :key="index">{{ term }}</span></div></template>
            <PaperNumericResult v-else-if="detail.record.kind === 'numeric' && detail.result.data" :data="detail.result.data as NumericData" />
            <PaperStructureResult v-else-if="detail.record.kind === 'structure' && detail.result.data" :key="detail.record.id" :data="detail.result.data as StructureData" />
          </template>
          </template>
        </template>
      </div>
      <template #footer><div class="history-detail-actions"><el-button :disabled="actionBusy" @click="closeDetail">关闭</el-button><el-button v-if="canDiscuss" :icon="ChatDotRound" :disabled="actionBusy" @click="discussing = true; requestPageAssistant()">询问本轮报告</el-button><el-tooltip v-if="detail?.record && !student" :content="recheckReason || '准备原论文和检测范围，不会自动启动检测'"><span><el-button :icon="Refresh" :loading="actionBusy" :disabled="!!recheckReason || actionBusy" @click="emit('recheck', detail.record)">准备复检</el-button></span></el-tooltip></div></template>
    </el-dialog>
  </section>
  </el-config-provider>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, shallowRef, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { ChatDotRound, Clock, Document, Download, Plus, Refresh, Search } from '@element-plus/icons-vue'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import { authService } from '@/api/authService'
import { paperCheckHistoryService, paperCheckKinds, paperCheckLabels, type PaperCheckKind, type PaperCheckRun, type SavedCheck } from '@/api/paperCheckHistoryService'
import { requestPageAssistant, savedReportHint, usePageAssistantSource } from '@/composables/usePageAssistant'
import { normalizeFormatResult, type FormatResultDetails } from '@/api/formatResultUi'
import { thesisModules, useDegreeWorkspace } from '@/stores/degreeWorkspace'
import FormatRunResult from './FormatRunResult.vue'
import WritingOriginSummary from './WritingOriginSummary.vue'
import PaperNumericResult from './PaperNumericResult.vue'
import PaperStructureResult from './PaperStructureResult.vue'
import { isCheckReference, recheckBlockReason } from '@/api/degreeWorkflowUi'
import { supervisionService, type StudentLookup } from '@/api/supervisionService'

const props = defineProps<{ supervisor?: boolean; reference?: unknown; actionBusy?: boolean; student?: StudentLookup }>()
type NumericData = InstanceType<typeof PaperNumericResult>['$props']['data']
type StructureData = InstanceType<typeof PaperStructureResult>['$props']['data']
const historyKinds = computed(() => props.student ? paperCheckKinds.slice(0, 2) : paperCheckKinds)
const emit = defineEmits<{ newCheck: []; openDetail: [reference: string]; closeDetail: []; recheck: [row: PaperCheckRun]; writingAdvice: [id: string] }>()
const loggedIn = authService.isLoggedIn(), workspace = useDegreeWorkspace()
const query = ref(''), kind = ref(''), source = ref(''), dates = ref<string[] | null>(null), page = ref(1)
const items = ref<PaperCheckRun[]>([]), total = ref(0), loading = ref(false), error = ref('')
const legacy = computed(() => props.student ? [] : workspace.history)
const stateLabels: Record<PaperCheckRun['status'], string> = { completed: '检测完成', partial: '待核对', running: '尚未取得结果', failed: '未能检查', uncertain: '执行状态待核对' }
const stateLabel = (value: PaperCheckRun['status']) => stateLabels[value] || '执行状态待核对'
const formatTime = (value: string) => new Date(value).toLocaleString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })
function scopeLabel(row: PaperCheckRun) {
  if (row.kind === 'terms') return '候选术语与相似词对'
  if (row.kind === 'numeric') return row.numericLanguage === 'en' ? '英文 · 摘要与结果章节' : '中文 · 摘要与结果章节'
  if (row.kind === 'structure') return '章节组织、正文与目录核对'
  if (!row.modules?.length) return '原轮次未记录检测范围'
  return row.modules.map(id => thesisModules.find(module => module.id === id)?.label || id).join('、')
}
function summary(row: PaperCheckRun) {
  if (!['completed', 'partial'].includes(row.status)) return '未确认完整检测结果'
  if (row.kind === 'numeric') return `已配对 ${row.total ?? '--'} · 不一致 ${row.failed ?? '--'}`
  if (row.kind === 'structure') return `记录 ${row.total ?? '--'} 项 · 待核对 ${row.failed ?? '--'} 项`
  return row.total == null ? '汇总未返回' : row.kind === 'terms' ? `${row.total} 个候选术语` : `${row.total} 项 · ${row.failed ?? '--'} 项未通过`
}
let generation = 0
async function load() {
  if (!loggedIn) return
  const request = ++generation
  loading.value = true; error.value = ''
  try {
    const queryParams = { q: query.value.trim(), kind: kind.value || '', source: source.value || '',
      from_date: dates.value?.[0], to_date: dates.value?.[1], page: page.value, page_size: 20, format_profile: 'master_thesis' }
    const response = props.student ? await supervisionService.history(props.student.id, queryParams) : await paperCheckHistoryService.list(queryParams)
    if (request !== generation) return
    if (!response.success || !response.data) throw new Error(response.message || '检测历史加载失败')
    items.value = response.data.items; total.value = response.data.total
  } catch (failure: any) { if (request === generation) { items.value = []; total.value = 0; error.value = failure.message || '服务器历史暂不可用，请重试' } }
  finally { if (request === generation) loading.value = false }
}
function applyFilters() { if (page.value !== 1) page.value = 1; void load() }
const detailOpen = ref(false), detailLoading = ref(false), detailError = ref(''), detail = shallowRef<SavedCheck | null>(null)
const detailModel = shallowRef<FormatResultDetails | null>(null)
const selectedReference = ref('')
const discussing = ref(false)
const canDiscuss = computed(() => !props.student && detailOpen.value && detail.value?.record?.id === selectedReference.value
  && ['completed', 'partial'].includes(detail.value.record.status) && !!detail.value.result?.success && !!detail.value.result?.data)
usePageAssistantSource(() => discussing.value && canDiscuss.value && detail.value?.record
  ? savedReportHint('检测历史', detail.value.record) : ({
  snapshot: { area: '检测历史', phase: detailOpen.value ? '查看历史轮次' : '浏览检测记录',
    selection: [paperCheckLabels[kind.value as PaperCheckKind] || '全部检测类型'] },
  message: detailOpen.value ? '这里展示的是原检测轮次；查看明细不会重新检测。' : '选择一条记录可以核对当时的检测范围和结果。'
}))
const recheckReason = computed(() => detail.value?.record ? recheckBlockReason(detail.value.record) : '尚未取得检测轮次。')
let detailGeneration = 0
function view(row: PaperCheckRun) { void viewReference(row.id, true); emit('openDetail', row.id) }
async function viewReference(reference: unknown, force = false) {
  if (!force && detailOpen.value && selectedReference.value === reference) return
  const request = ++detailGeneration
  discussing.value = false
  selectedReference.value = typeof reference === 'string' ? reference : 'invalid'
  detailOpen.value = true; detailLoading.value = true; detailError.value = ''; detail.value = null; detailModel.value = null
  if (!isCheckReference(reference)) { detailError.value = '检测轮次编号不正确，未读取其他轮次。'; detailLoading.value = false; return }
  try {
    const response = props.student ? await supervisionService.result(props.student.id, reference) : await paperCheckHistoryService.result(reference)
    if (request !== detailGeneration) return
    if (!response.success || !response.data?.record || response.data.record.id !== reference) throw new Error(response.message || '该检测轮次暂不可用，未替换为其他结果。')
    if (response.data.record.formatProfile !== 'master_thesis') throw new Error('该轮次不属于学位论文，请前往对应论文类型查看。')
    detail.value = response.data
    if (response.data.record.kind === 'format' && response.data.result?.success && response.data.result.data)
      detailModel.value = normalizeFormatResult(response.data.result.data, response.data.record.modules || [], thesisModules)
  } catch (failure: any) { if (request === detailGeneration) detailError.value = failure.message || '轮次结果加载失败' }
  finally { if (request === detailGeneration) detailLoading.value = false }
}
function closeDetail() {
  discussing.value = false
  const hadSelection = !!selectedReference.value
  detailGeneration++; detailOpen.value = false; selectedReference.value = ''; detail.value = null; detailModel.value = null; detailError.value = ''; detailLoading.value = false
  if (hadSelection && props.reference != null) emit('closeDetail')
}
function detailVisibility(value: boolean) { if (!value && !discussing.value) closeDetail() }
watch(() => props.reference, reference => {
  if (reference != null && reference !== '') void viewReference(reference)
  else if (detailOpen.value) closeDetail()
}, { immediate: true })
async function download(row: PaperCheckRun, annotation: boolean) {
  const url = annotation ? row.annotatedUrl : row.reportUrl
  const allowed = props.student
    ? isCheckReference(row.id) && url === `/api/supervision/students/${props.student.id}/runs/${row.id}/artifacts/${annotation ? 'annotation' : 'report'}`
    : row.kind === 'structure'
      ? !annotation && isCheckReference(row.id) && url === `/api/paper-checks/runs/${row.id}/report`
      : url?.startsWith('/api/agent/tasks/')
  if (!allowed || !url) return
  try {
    const response = await fetch(url, { credentials: 'include' })
    if (!response.ok) throw new Error(response.status === 404 ? '本轮报告文件已不可用，不会替换为其他轮次的报告。' : '报告下载失败，请确认登录状态后重试')
    const objectUrl = URL.createObjectURL(await response.blob()), link = document.createElement('a')
    link.href = objectUrl; link.download = `${row.title}-${row.id.slice(0, 8)}.${annotation ? 'docx' : 'txt'}`; link.click()
    setTimeout(() => URL.revokeObjectURL(objectUrl), 1000)
  } catch (failure: any) { ElMessage.error(failure.message || '报告下载失败') }
}
onMounted(load)
onUnmounted(() => { generation++; detailGeneration++ })
</script>

<style scoped>
.check-history { color: #34424b; min-width: 0; }
.discussion-report { padding-block: 12px 20px; margin-bottom: 18px; border-block: 1px solid #dbe4e2; }
.history-heading, .heading-actions, .snapshot-heading { display: flex; align-items: center; gap: 12px; justify-content: space-between; }
.history-heading { margin-bottom: 25px; }.history-heading h2 { margin: 0 0 7px; font-size: 21px; font-weight: 600; }.history-heading > div > span { color: #919ca5; font-size: 12px; }.heading-actions .el-button + .el-button { margin-left: 0; }
.history-filters { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }.history-filters > .el-input { width: 250px; }.history-filters > .el-select { width: 125px; }.history-filters :deep(.el-date-editor) { width: 270px; flex-grow: 0; }.history-total { margin: 18px 0 12px; color: #8f9ba4; font-size: 12px; }.history-table { width: 100%; }
.history-paper { display: flex; gap: 10px; align-items: center; }.history-paper > .el-icon { color: #72928a; flex-shrink: 0; }.history-paper strong { display: block; color: #44545f; font-size: 13px; font-weight: 500; overflow-wrap: anywhere; line-height: 1.6; }.history-paper small, .scope-label { display: block; font-size: 11px; color: #98a2aa; line-height: 1.7; margin-top: 5px; }.kind-label { font-size: 12px; color: #6e817c; }.time-label { color: #8c969e; font-size: 12px; }.run-state { font-size: 12px; color: #5b8979; }.run-state[data-state=partial], .run-state[data-state=uncertain] { color: #a68a51; }.run-state[data-state=running] { color: #658caa; }.run-state[data-state=failed] { color: #b36a62; }.row-actions { display: flex; flex-direction: column; align-items: flex-start; gap: 6px; }.row-actions .el-button + .el-button { margin-left: 0; }
.history-empty { padding: 55px 16px; display: flex; flex-direction: column; align-items: center; gap: 16px; line-height: 1.5; }.history-empty .el-icon { font-size: 30px; color: #bcc9ce; }.history-empty strong { font-size: 13px; font-weight: 400; color: #8c9aa4; }.history-empty a { font-size: 12px; color: #7c8f89; }.history-pagination { margin-top: 22px; justify-content: flex-end; }.legacy-history { margin-top: 28px; border-top-color: #e9edf0; }.legacy-history :deep(.el-collapse-item__header) { color: #9ba4ac; font-size: 12px; }.check-history > .el-alert { margin-top: 15px; }
.history-detail { min-height: 120px; color: #35454f; }.snapshot-heading h3 { margin: 0; font-size: 17px; font-weight: 600; overflow-wrap: anywhere; }.snapshot-heading .run-state { flex-shrink: 0; }.snapshot-meta { display: flex; flex-wrap: wrap; gap: 10px 22px; margin: 16px 0 22px; color: #98a2ab; font-size: 12px; }.snapshot-summary { display: grid; grid-template-columns: repeat(3, 1fr); margin: 26px 0; }.snapshot-summary > div { display: flex; flex-direction: column; gap: 6px; }.snapshot-summary strong { font-size: 25px; font-weight: 500; color: #536b67; }.snapshot-summary span { font-size: 12px; color: #96a1a9; }.snapshot-actions { display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 24px; }.snapshot-actions .el-button + .el-button { margin-left: 0; }.term-meta { font-size: 13px; color: #82938d; margin-bottom: 20px; }.term-list { display: flex; flex-wrap: wrap; gap: 8px; }.term-list span { font-size: 12px; padding: 5px 8px; border-radius: 4px; background: #f0f5f3; color: #627d73; }
.history-detail-actions { display: flex; justify-content: flex-end; gap: 10px; flex-wrap: wrap; }.history-detail-actions .el-button { margin: 0; }
.format-writing-origin { flex-basis: 100%; }
:global(.history-result-dialog.el-dialog) { --el-dialog-padding-primary: 16px; display: flex; flex-direction: column; max-height: calc(100dvh - 24px); margin-block: auto; }
:global(.history-result-dialog > .el-dialog__header) { flex: none; padding-bottom: 8px; border-bottom: 1px solid #e7ebee; }
:global(.history-result-dialog > .el-dialog__body) { min-height: 0; overflow-y: auto; overscroll-behavior: contain; padding-top: 10px; }
:global(.history-result-dialog > .el-dialog__footer) { flex: none; padding-top: 8px; }
@media (max-width: 600px) { .history-heading { align-items: flex-start; gap: 8px; }.history-heading h2 { font-size: 18px; }.heading-actions { gap: 5px; }.heading-actions .el-button { padding: 8px; font-size: 12px; }.history-filters > .el-input { width: 100%; }.history-filters > .el-select { flex: 1; min-width: 100px; }.history-filters :deep(.el-date-editor) { width: 100%; }.snapshot-heading { align-items: flex-start; flex-direction: column; }.snapshot-heading h3 { font-size: 15px; }.snapshot-summary strong { font-size: 22px; } }
</style>

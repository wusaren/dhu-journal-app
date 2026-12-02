<template>
  <el-drawer v-model="visible" title="核对历史" size="min(860px, 100vw)" append-to-body
    :close-on-click-modal="false" :close-on-press-escape="!deleting" :show-close="!deleting">
    <div class="evidence-history" :aria-busy="loading || deleting">
      <el-alert v-if="error" :title="error" type="error" :closable="false" />
      <template v-if="!selectedId">
        <form class="history-tools" @submit.prevent="search">
          <el-input v-model="query" maxlength="200" clearable :prefix-icon="Search" placeholder="搜索研究主题" aria-label="搜索核对历史" />
          <el-button native-type="submit" :icon="Search" :disabled="loading">搜索</el-button>
          <el-tooltip content="刷新核对历史"><el-button :icon="Refresh" aria-label="刷新核对历史" :disabled="loading" @click="loadList" /></el-tooltip>
        </form>
        <el-skeleton v-if="loading" :rows="5" animated />
        <el-empty v-else-if="!error && !items.length" :description="appliedQuery ? '没有符合搜索条件的记录' : '暂无核对历史'" />
        <ul v-else class="history-list" aria-label="已保存核对记录">
          <li v-for="item in items" :key="item.id">
            <div><strong>{{ item.subject || '未命名主题' }}</strong><small>{{ adviceTime(item.checked_at) }} · {{ item.condition_count }} 条条件 · {{ item.candidate_count }} 篇论文</small></div>
            <div class="history-actions">
              <el-tag :type="evidenceCandidateTags[item.status]" effect="plain" size="small">{{ item.candidate_count ? evidenceCandidateLabels[item.status] : '未找到' }}</el-tag>
              <el-button :icon="View" text :aria-label="`查看核对记录：${item.subject || '未命名主题'}`" @click="openRecord(item.id)">查看</el-button>
            </div>
          </li>
        </ul>
        <el-pagination v-if="!loading && total > pageSize" :current-page="page" :page-size="pageSize" :total="total" :pager-count="5"
          layout="prev, pager, next" class="history-pagination" @update:current-page="changePage" />
      </template>
      <template v-else>
        <div class="detail-toolbar">
          <el-button text :icon="ArrowLeft" :disabled="deleting" @click="loadList">返回列表</el-button>
          <div v-if="detail" class="history-actions">
            <el-button :icon="RefreshRight" :disabled="!canReuse || deleting" @click="emit('reuse', detail.id)">沿用条件重新核对</el-button>
            <el-tooltip content="下载核对记录"><el-button :icon="Download" aria-label="下载历史核对记录" :disabled="deleting" @click="download" /></el-tooltip>
            <el-tooltip content="删除核对记录"><el-button :icon="Delete" aria-label="删除核对记录" :loading="deleting" @click="remove" /></el-tooltip>
          </div>
        </div>
        <el-skeleton v-if="loading" :rows="5" animated />
        <el-button v-else-if="!detail && error" :icon="Refresh" @click="openRecord(selectedId)">重新读取</el-button>
        <template v-else-if="detail">
          <h2>{{ detail.subject || '未命名主题' }}</h2>
          <p class="history-times">核对于 {{ adviceTime(detail.checked_at) }} · 保存于 {{ adviceTime(detail.saved_at) }}</p>
          <p v-if="!canReuse" class="history-times">当前写作需求不可用，暂不能沿用条件。</p>
          <h3>已确认的核对条件</h3>
          <ol class="history-conditions"><li v-for="(row, i) in detail.conditions" :key="i">
            <strong>{{ evidenceModeLabels[row.mode] }} · {{ evidenceKindLabels[row.kind] }}</strong>
            <p>{{ row.text }}</p><small>核对词：{{ row.terms.join('、') }}</small>
          </li></ol>
          <WritingEvidenceResults :key="detail.id" :result="detail.result" :disabled="deleting" @source="showExcerpt" />
        </template>
      </template>
    </div>
  </el-drawer>
  <KnowledgeExcerpt v-model="excerptOpen" :citation-id="excerptId" :expected-sha256="excerptPaper?.sha256" :expected-resource-id="excerptPaper?.resource_id" />
</template>

<script setup lang="ts">
import { computed, onUnmounted, ref, shallowRef, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { ArrowLeft, Delete, Download, Refresh, RefreshRight, Search, View } from '@element-plus/icons-vue'
import { writingRequirementsService as service, type EvidenceCandidate, type SavedWritingEvidence, type WritingEvidenceHistoryItem } from '@/api/writingRequirementsService'
import { adviceTime, downloadWritingEvidence, evidenceCandidateLabels, evidenceCandidateTags, evidenceKindLabels, evidenceModeLabels } from '@/api/writingAdviceUi'
import KnowledgeExcerpt from './KnowledgeExcerpt.vue'
import WritingEvidenceResults from './WritingEvidenceResults.vue'

const props = defineProps<{ modelValue: boolean; initialId?: string; canReuse: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [value: boolean]; reuse: [id: string] }>()
const deleting = ref(false), loading = ref(false), error = ref('')
const visible = computed({ get: () => props.modelValue, set: value => { if (!deleting.value) emit('update:modelValue', value) } })
const selectedId = ref(''), detail = shallowRef<SavedWritingEvidence | null>(null)
const items = ref<WritingEvidenceHistoryItem[]>([]), total = ref(0), page = ref(1), query = ref(''), appliedQuery = ref('')
const excerptOpen = ref(false), excerptId = ref(''), excerptPaper = shallowRef<EvidenceCandidate | null>(null)
const pageSize = 10
let sequence = 0, alive = true

function resetExcerpt() { excerptOpen.value = false; excerptId.value = ''; excerptPaper.value = null }
function reset() {
  ++sequence; selectedId.value = ''; detail.value = null; items.value = []; total.value = 0; page.value = 1
  query.value = ''; appliedQuery.value = ''; error.value = ''; loading.value = false; resetExcerpt()
}
async function loadList() {
  if (deleting.value || !visible.value) return
  const current = ++sequence
  selectedId.value = ''; detail.value = null; error.value = ''; loading.value = true; resetExcerpt()
  try {
    const reply = await service.evidenceHistory({ q: appliedQuery.value, page: page.value, page_size: pageSize })
    if (current !== sequence) return
    if (!reply.success || !reply.data) throw new Error(reply.message || '核对历史暂未加载。')
    items.value = reply.data.items; total.value = reply.data.total; page.value = reply.data.page
  } catch (failure) {
    if (current === sequence) { items.value = []; error.value = failure instanceof Error ? failure.message : '核对历史暂未加载。' }
  } finally { if (current === sequence) loading.value = false }
}
function search() { appliedQuery.value = query.value.trim(); page.value = 1; void loadList() }
function changePage(value: number) { page.value = value; void loadList() }
async function openRecord(id: string) {
  if (!id || deleting.value || !visible.value) return
  const current = ++sequence
  selectedId.value = id; detail.value = null; error.value = ''; loading.value = true; resetExcerpt()
  try {
    const reply = await service.savedEvidence(id)
    if (current !== sequence) return
    if (!reply.success || reply.data?.id !== id || reply.data.schema_version !== 1) throw new Error(reply.message || '该核对记录暂不可用。')
    detail.value = reply.data
  } catch (failure) {
    if (current === sequence) error.value = failure instanceof Error ? failure.message : '该核对记录暂不可用。'
  } finally { if (current === sequence) loading.value = false }
}
async function remove() {
  const current = detail.value
  if (!current || deleting.value) return
  try { await ElMessageBox.confirm('删除这次核对记录？当前写作需求和已下载的文件不受影响。', '删除核对记录', { confirmButtonText: '删除', cancelButtonText: '取消', type: 'warning' }) }
  catch { return }
  if (!alive || !visible.value || current !== detail.value || deleting.value) return
  deleting.value = true; error.value = ''
  let removed = false
  try {
    const reply = await service.deleteEvidence(current.id)
    if (!alive) return
    if (!reply.success || reply.data?.id !== current.id || !reply.data.deleted) throw new Error(reply.message || '删除未确认完成。')
    removed = true; ElMessage.success('核对记录已删除')
  } catch (failure) {
    if (alive) error.value = failure instanceof Error ? failure.message : '删除未确认完成。'
  } finally { if (alive) deleting.value = false }
  if (removed && alive) await loadList()
}
function download() {
  const row = detail.value
  if (row) downloadWritingEvidence({ subject: row.subject, checkedAt: row.checked_at, conditions: row.conditions, result: row.result })
}
function showExcerpt(paper: EvidenceCandidate, id: string) {
  excerptPaper.value = paper; excerptId.value = id; excerptOpen.value = true
}
watch(() => [props.modelValue, props.initialId] as const, ([open, id]) => {
  reset()
  if (open) void (id ? openRecord(id) : loadList())
}, { immediate: true })
onUnmounted(() => { alive = false; reset() })
</script>

<style scoped>
.evidence-history { min-width: 0; font-size: 14px; }
.history-tools, .history-actions, .detail-toolbar { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.history-tools { margin-block: 10px 14px; }
.history-tools .el-input { flex: 1 1 170px; min-width: 0; }
.history-actions .el-button, .history-tools .el-button { margin: 0; }
.detail-toolbar { justify-content: space-between; margin-block: 8px 14px; }
.history-list, .history-conditions { margin: 0; }
.history-list { padding: 0; list-style: none; }
.history-list li { padding: 10px 0; border-bottom: 1px solid #e3eaed; display: flex; align-items: center; flex-wrap: wrap; justify-content: space-between; gap: 8px 12px; }
.history-list li > div:first-child { flex: 1 1 220px; min-width: 0; overflow-wrap: anywhere; }
.history-list small, .history-times, .history-conditions small { display: block; color: #556971; font-size: 13px; line-height: 1.6; }
.history-pagination { margin-top: 15px; justify-content: flex-end; }
.evidence-history h2 { font-size: 18px; line-height: 1.5; margin-block: 10px 4px; overflow-wrap: anywhere; }
.evidence-history h3 { font-size: 16px; margin-block: 12px 8px; }
.history-times { margin: 0 0 14px; }
.history-conditions { padding: 0 0 12px 24px; }
.history-conditions li { padding: 4px 0; overflow-wrap: anywhere; }
.history-conditions p { margin-block: 3px; }
</style>

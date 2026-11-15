<template>
  <el-drawer v-model="visible" title="写作建议历史" class="writing-advice-history" size="min(1040px, 100vw)" append-to-body :close-on-click-modal="!deleting" :close-on-press-escape="!deleting" :show-close="!deleting">
    <div class="advice-history-shell">
      <div class="history-toolbar"><el-button v-if="selectedId" text :icon="ArrowLeft" :disabled="deleting" @click="back">返回建议列表</el-button><span v-else class="history-count">当前账号 · {{ total }} 条记录</span><div class="history-tools"><el-tooltip content="刷新当前记录或列表"><el-button :icon="Refresh" :disabled="deleting" :loading="loading || detailLoading" aria-label="刷新建议历史" @click="selectedId ? openRecord(selectedId) : load()" /></el-tooltip><el-tooltip v-if="detail" content="复制历史建议"><el-button :icon="DocumentCopy" aria-label="复制历史建议" @click="copy" /></el-tooltip><el-tooltip v-if="detail" content="下载 Markdown"><el-button :icon="Download" aria-label="下载历史建议" @click="downloadWritingAdvice(detail.result)" /></el-tooltip><el-tooltip v-if="detail" content="删除这条历史"><el-button :icon="Delete" :loading="deleting" aria-label="删除当前历史建议" @click="remove(detail.id, detail.fields.title || detail.fields.direction)" /></el-tooltip></div></div>
      <el-alert v-if="operationError" :title="operationError" type="error" :closable="false" class="history-error" />
      <template v-if="!selectedId">
        <form class="history-filters" @submit.prevent="search"><el-input v-model="query" maxlength="200" clearable placeholder="搜索主题、专业或方向" aria-label="搜索写作建议历史" @clear="search" /><el-select v-model="stage" aria-label="历史写作阶段" @change="search"><el-option label="全部阶段" value="" /><el-option v-for="(label, id) in writingStageLabels" :key="id" :label="label" :value="id" /></el-select><el-button :icon="Search" native-type="submit" :disabled="deleting">查询</el-button></form>
        <el-alert v-if="listError" :title="listError" type="error" :closable="false" class="history-error" />
        <el-table v-loading="loading" :data="items" row-key="id" class="advice-history-table">
          <el-table-column label="研究主题" min-width="240"><template #default="{ row }"><button class="history-title" @click="openRecord(row.id)">{{ row.title }}</button><small class="history-meta">{{ [row.discipline, row.direction].filter(Boolean).join(' · ') || '未标注专业方向' }}</small><small class="history-meta">{{ row.summary }}</small></template></el-table-column>
          <el-table-column label="阶段" width="105"><template #default="{ row }"><span class="history-stage">{{ writingStageLabels[row.stage] || row.stage }}</span></template></el-table-column>
          <el-table-column label="保存时间" width="155"><template #default="{ row }"><span class="history-time">{{ adviceTime(row.saved_at) }}</span><small class="history-meta">{{ row.id.slice(0, 8) }}</small></template></el-table-column>
          <el-table-column label="操作" width="88" fixed="right"><template #default="{ row }"><div class="history-row-tools"><el-tooltip content="查看建议"><el-button :icon="View" :disabled="deleting" :aria-label="`查看建议 ${row.title}`" @click="openRecord(row.id)" /></el-tooltip><el-tooltip content="删除记录"><el-button :icon="Delete" :disabled="deleting" :aria-label="`删除建议 ${row.title}`" @click="remove(row.id, row.title)" /></el-tooltip></div></template></el-table-column>
          <template #empty><div class="history-empty"><el-icon><Clock /></el-icon><span>{{ listError ? '记录暂未加载' : '暂无已保存的匹配建议' }}</span><el-button v-if="listError" text :icon="Refresh" @click="load">重试</el-button></div></template>
        </el-table>
        <el-pagination v-if="total" :current-page="page" :page-size="10" :total="total" :pager-count="5" layout="prev, pager, next" class="history-pagination" @current-change="changePage" />
      </template>
      <template v-else>
        <el-skeleton v-if="detailLoading" :rows="7" animated />
        <el-alert v-else-if="detailError" :title="detailError" type="error" :closable="false" />
        <div v-else-if="detail" class="saved-advice-detail">
          <h2>{{ detail.fields.title || detail.fields.direction }}</h2><div class="history-dates"><span>生成 {{ adviceTime(detail.result.generated_at) }}</span><span>保存 {{ adviceTime(detail.saved_at) }}</span></div>
          <div class="history-use"><el-button :icon="ArrowRight" :disabled="deleting" @click="emit('useAdvice', detail)">用于论文检测</el-button></div>
          <details class="saved-requirements" open><summary>生成时需求</summary><dl><div><dt>专业</dt><dd>{{ detail.fields.discipline || '未填写' }}</dd></div><div><dt>研究方向</dt><dd>{{ detail.fields.direction || '未填写' }}</dd></div><div><dt>写作阶段</dt><dd>{{ writingStageLabels[detail.fields.stage] || detail.fields.stage }}</dd></div><div><dt>具体需求</dt><dd>{{ detail.fields.requirements || '未填写' }}</dd></div></dl></details>
          <el-tabs v-model="detailTab" class="saved-advice-tabs"><el-tab-pane label="写作建议" name="advice"><WritingAdviceContent :key="detail.id" :result="detail.result" historical /></el-tab-pane><el-tab-pane label="关联检测" name="checks"><WritingAdviceChecks v-if="detailTab === 'checks'" :key="detail.id" :advice-id="detail.id" @open="emit('checkHistory', $event)" /></el-tab-pane></el-tabs>
        </div>
      </template>
    </div>
  </el-drawer>
</template>

<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { ArrowLeft, ArrowRight, Clock, Delete, DocumentCopy, Download, Refresh, Search, View } from '@element-plus/icons-vue'
import { writingRequirementsService as writing, type SavedWritingAdvice, type WritingAdviceHistoryItem } from '@/api/writingRequirementsService'
import { adviceTime, downloadWritingAdvice, writingAdviceMarkdown, writingStageLabels } from '@/api/writingAdviceUi'
import WritingAdviceContent from './WritingAdviceContent.vue'
import WritingAdviceChecks from './WritingAdviceChecks.vue'
const props = defineProps<{ modelValue: boolean; initialId?: string }>()
const emit = defineEmits<{ 'update:modelValue': [value: boolean]; deleted: [id: string]; useAdvice: [advice: SavedWritingAdvice]; checkHistory: [reference: string] }>()
const visible = computed({ get: () => props.modelValue, set: value => { if (!deleting.value) emit('update:modelValue', value) } })
const items = ref<WritingAdviceHistoryItem[]>([]), total = ref(0), page = ref(1), query = ref(''), appliedQuery = ref(''), stage = ref('')
const loading = ref(false), listError = ref(''), selectedId = ref(''), detail = ref<SavedWritingAdvice | null>(null), detailLoading = ref(false), detailError = ref('')
const deleting = ref(false), operationError = ref('')
const detailTab = ref('advice')
let listTicket = 0, detailTicket = 0, alive = true
async function load() {
  const ticket = ++listTicket
  loading.value = true; listError.value = ''
  try {
    const reply = await writing.adviceHistory({ q: appliedQuery.value, stage: stage.value, page: page.value, page_size: 10 })
    if (ticket !== listTicket || !alive) return
    if (!reply?.success || !reply.data) throw new Error(reply?.message || '建议历史暂未加载。')
    items.value = reply.data.items; total.value = reply.data.total; page.value = reply.data.page
  } catch (failure: any) { if (ticket === listTicket && alive) { items.value = []; listError.value = failure.message || '建议历史暂未加载。' } }
  finally { if (ticket === listTicket && alive) loading.value = false }
}
function search() { appliedQuery.value = query.value.trim(); page.value = 1; void load() }
function changePage(value: number) { page.value = value; void load() }
async function openRecord(id: string) {
  if (deleting.value) return
  const ticket = ++detailTicket
  selectedId.value = id; detail.value = null; detailError.value = ''; operationError.value = ''; detailLoading.value = true; detailTab.value = 'advice'
  try {
    const reply = await writing.savedAdvice(id)
    if (ticket !== detailTicket || !alive) return
    if (!reply?.success || !reply.data || reply.data.id !== id || reply.data.schema_version !== 1) throw new Error(reply?.message || '该条建议历史暂不可用。')
    detail.value = reply.data
  } catch (failure: any) { if (ticket === detailTicket && alive) detailError.value = failure.message || '该条建议历史暂不可用。' }
  finally { if (ticket === detailTicket && alive) detailLoading.value = false }
}
function back() { if (!deleting.value) { detailTicket++; selectedId.value = ''; detail.value = null; detailError.value = ''; operationError.value = ''; void load() } }
async function remove(id: string, title: string) {
  if (deleting.value) return
  try { await ElMessageBox.confirm(`从建议历史删除“${title}”？当前草稿和检测记录不变；已关联检测保留的原始需求快照不会一并删除。`, '删除写作建议', { confirmButtonText: '删除', cancelButtonText: '返回', type: 'warning' }) }
  catch { return }
  if (!visible.value || deleting.value) return
  deleting.value = true; operationError.value = ''
  let removed = false
  try {
    const reply = await writing.deleteAdvice(id)
    if (!alive) return
    if (!reply?.success || !reply.data?.deleted) throw new Error(reply?.message || '删除未确认完成，请刷新历史核对。')
    removed = true; emit('deleted', id); ElMessage.success('已从建议历史删除')
    if (selectedId.value === id) { detailTicket++; selectedId.value = ''; detail.value = null }
  } catch (failure: any) { if (alive) operationError.value = failure.message || '删除未确认完成，请刷新历史核对。' }
  finally { if (alive) deleting.value = false }
  if (removed && alive) await load()
}
async function copy() { if (detail.value) { try { await navigator.clipboard.writeText(writingAdviceMarkdown(detail.value.result)); ElMessage.success('历史建议已复制') } catch { ElMessage.error('复制未完成，可下载建议文件') } } }
watch(() => [props.modelValue, props.initialId] as const, ([open, id]) => {
  if (!open) { listTicket++; detailTicket++; selectedId.value = ''; detail.value = null; loading.value = false; detailLoading.value = false; return }
  operationError.value = ''
  if (id) void openRecord(id)
  else { selectedId.value = ''; detail.value = null; void load() }
}, { immediate: true })
onUnmounted(() => { alive = false; listTicket++; detailTicket++ })
</script>

<style scoped>
.advice-history-shell { min-width: 0; }.history-toolbar { display: flex; justify-content: space-between; gap: 12px; align-items: center; margin-bottom: 22px; flex-wrap: wrap; }.history-count { font-size: 12px; color: #87979f; }.history-tools, .history-row-tools { display: flex; gap: 6px; }.history-tools .el-button { height: 32px; width: 32px; padding: 0; margin: 0; }.history-row-tools .el-button { width: 26px; height: 28px; padding: 0; margin: 0; }.history-filters { display: flex; gap: 10px; margin-bottom: 20px; flex-wrap: wrap; }.history-filters > .el-input { flex: 1; min-width: 180px; }.history-filters > .el-select { width: 160px; }.history-title { font-size: 13px; text-align: left; border: 0; padding: 0; background: none; color: #47616d; line-height: 1.8; overflow-wrap: anywhere; cursor: pointer; }.history-meta { display: block; margin-top: 5px; font-size: 11px; line-height: 1.8; color: #8b9aa3; overflow-wrap: anywhere; }.history-stage, .history-time { font-size: 12px; color: #73858e; }.history-empty { padding: 45px 10px; display: flex; flex-direction: column; gap: 14px; align-items: center; color: #97a4ad; font-size: 12px; }.history-empty .el-icon { font-size: 28px; }.history-error { margin-bottom: 16px; }.history-pagination { margin-top: 24px; justify-content: flex-end; }.saved-advice-detail h2 { margin: 0 0 12px; font-size: 19px; line-height: 1.8; overflow-wrap: anywhere; font-weight: 600; }.history-dates { display: flex; gap: 10px 22px; flex-wrap: wrap; color: #8b9aa3; font-size: 11px; margin-bottom: 20px; }.saved-requirements { padding: 18px 0; border-top: 1px solid #e6ecef; border-bottom: 1px solid #e6ecef; margin-bottom: 22px; }.saved-requirements summary { font-size: 13px; color: #5c7c70; cursor: pointer; }.saved-requirements dl { margin: 15px 0 0; }.saved-requirements dl > div { display: grid; grid-template-columns: 90px minmax(0, 1fr); gap: 12px; padding: 8px 0; font-size: 12px; line-height: 1.9; }.saved-requirements dt { color: #8a99a2; }.saved-requirements dd { margin: 0; color: #5e737d; white-space: pre-wrap; overflow-wrap: anywhere; }
@media (max-width: 600px) { .saved-requirements dl > div { grid-template-columns: minmax(0, 1fr); gap: 2px; }.history-filters > .el-input { flex-basis: 100%; }.history-filters > .el-select { flex: 1; }.saved-advice-detail h2 { font-size: 17px; } }
.history-use { display: flex; justify-content: flex-end; margin: 0 0 18px; }.saved-advice-tabs :deep(.el-tabs__item) { font-size: 13px; }
</style>

<template>
  <el-config-provider :locale="zhCn">
    <el-dialog :model-value="modelValue" :title="formatProfile === 'english_journal' ? '选择已有英文期刊论文' : '选择已有学位论文'" width="min(880px, calc(100vw - 24px))" top="7vh" append-to-body class="word-paper-picker" @update:model-value="emit('update:modelValue', $event)">
      <div class="picker-controls"><el-input v-model="query" :prefix-icon="Search" maxlength="200" placeholder="搜索论文题目或 #编号" clearable aria-label="搜索已有论文" @input="scheduleSearch" @clear="applyFilters" @keyup.enter="applyFilters" /><el-select v-model="status" placeholder="全部格式状态" clearable aria-label="筛选已有论文状态" @change="applyFilters"><el-option label="已有格式结果" value="completed" /><el-option label="暂无格式结果" value="pending" /><el-option label="格式执行失败" value="failed" /></el-select><el-tooltip content="刷新论文列表"><el-button :icon="Refresh" :loading="loading" aria-label="刷新已有论文列表" @click="load" /></el-tooltip></div>
      <div class="picker-count" aria-live="polite">共 {{ total }} 篇 · {{ formatProfile === 'english_journal' ? '英文期刊' : '学位论文' }}原稿</div>
      <el-alert v-if="error" :title="error" type="error" :closable="false" />
      <div v-loading="loading" class="picker-content">
        <el-table :data="items" row-key="id" class="word-picker-table" max-height="370">
          <el-table-column label="论文" min-width="235"><template #default="{ row }"><div class="picker-paper"><el-icon><Document /></el-icon><div><strong>{{ row.title }}</strong><small>{{ row.fileType.toUpperCase() }} · #{{ row.id }}<span v-if="row.byteSize != null"> · {{ sizeLabel(row.byteSize) }}</span></small><span v-if="!row.available" class="unavailable">{{ row.unavailableReason }}</span></div></div></template></el-table-column>
          <el-table-column label="上传时间" width="150"><template #default="{ row }"><span class="upload-time">{{ savedPaperTime(row.createdAt) }}</span></template></el-table-column>
          <el-table-column label="最近保存的格式结果" min-width="160"><template #default="{ row }"><span class="saved-status" :data-state="row.checkStatus">{{ wordResultLabel(row) }}</span><small v-if="row.checkStatus === 'completed'" class="result-counts">{{ row.totalChecks ?? '--' }} 项 · {{ row.failedChecks ?? '--' }} 项未通过</small></template></el-table-column>
          <el-table-column label="操作" width="90"><template #default="{ row }"><el-button link type="primary" :disabled="disabled || loading || !row.available" @click="select(row)">{{ row.id === currentId ? '选用当前' : '选择' }}</el-button></template></el-table-column>
          <template #empty><div class="picker-empty"><el-icon><FolderOpened /></el-icon><strong>{{ error ? '论文列表加载失败' : '没有匹配的论文' }}</strong><el-button v-if="error" text :icon="Refresh" @click="load">重试</el-button></div></template>
        </el-table>
        <div class="word-picker-mobile"><article v-for="paper in items" :key="paper.id"><strong>{{ paper.title }}</strong><small>{{ paper.fileType.toUpperCase() }} · #{{ paper.id }} · {{ savedPaperTime(paper.createdAt) }}</small><div class="mobile-result"><span class="saved-status" :data-state="paper.checkStatus">{{ wordResultLabel(paper) }}</span><span v-if="paper.checkStatus === 'completed'">{{ paper.failedChecks ?? '--' }} 项未通过</span></div><p v-if="!paper.available" class="unavailable">{{ paper.unavailableReason }}</p><el-button link type="primary" :disabled="disabled || loading || !paper.available" @click="select(paper)">{{ paper.id === currentId ? '选用当前' : '选择' }}</el-button></article><div v-if="!items.length" class="picker-empty"><strong>{{ error ? '论文列表加载失败' : '没有匹配的论文' }}</strong><el-button v-if="error" text :icon="Refresh" @click="load">重试</el-button></div></div>
      </div>
      <div class="picker-footer"><el-pagination v-if="total" :current-page="page" :page-size="10" :total="total" :pager-count="5" layout="prev, pager, next" @current-change="changePage" /><el-button @click="emit('update:modelValue', false)">取消</el-button></div>
    </el-dialog>
  </el-config-provider>
</template>

<script setup lang="ts">
import { onUnmounted, ref, watch } from 'vue'
import { Document, FolderOpened, Refresh, Search } from '@element-plus/icons-vue'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import { paperFileService, savedPaperTime, wordResultLabel, type SavedWordPaper } from '@/api/paperFileService'

const props = withDefaults(defineProps<{ modelValue: boolean; currentId?: number; disabled?: boolean; formatProfile?: 'master_thesis' | 'english_journal' }>(), { formatProfile: 'master_thesis' })
const emit = defineEmits<{ 'update:modelValue': [value: boolean]; select: [paper: SavedWordPaper] }>()
const items = ref<SavedWordPaper[]>([]), total = ref(0), page = ref(1), query = ref(''), status = ref(''), loading = ref(false), error = ref('')
let generation = 0, timer: ReturnType<typeof setTimeout> | undefined
const sizeLabel = (bytes: number) => bytes >= 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)} MB` : `${(bytes / 1024).toFixed(1)} KB`
function clearTimer() { if (timer) clearTimeout(timer); timer = undefined }
async function load() {
  if (!props.modelValue) return
  clearTimer()
  const request = ++generation; loading.value = true; error.value = ''
  try {
    const response = await paperFileService.list({ q: query.value.trim(), status: status.value || '', page: page.value, page_size: 10, format_profile: props.formatProfile })
    if (request !== generation || !props.modelValue) return
    if (!response.success || !response.data) throw new Error(response.message || '论文列表暂不可用')
    items.value = response.data.items; total.value = response.data.total
  } catch (failure: any) { if (request === generation && props.modelValue) { items.value = []; total.value = 0; error.value = failure.message || '论文列表加载失败，请重试' } }
  finally { if (request === generation) loading.value = false }
}
function applyFilters() { page.value = 1; void load() }
function scheduleSearch() { clearTimer(); ++generation; loading.value = true; timer = setTimeout(applyFilters, 250) }
function changePage(value: number) { if (value !== page.value) { page.value = value; void load() } }
function select(paper: SavedWordPaper) { if (!props.disabled && !loading.value && paper.available) { emit('select', paper); emit('update:modelValue', false) } }
watch(() => props.modelValue, open => {
  clearTimer(); ++generation; loading.value = false
  if (open) { query.value = ''; status.value = ''; page.value = 1; items.value = []; total.value = 0; void load() }
})
watch(() => props.formatProfile, () => { if (props.modelValue) applyFilters() })
onUnmounted(() => { clearTimer(); ++generation })
</script>

<style scoped>
.picker-controls { display: flex; gap: 10px; }.picker-controls > .el-input { flex: 1; min-width: 0; }.picker-controls > .el-select { width: 165px; }.picker-count { margin: 18px 0 12px; color: #93a1aa; font-size: 12px; }.picker-content { min-height: 140px; max-height: calc(100dvh - 300px); overflow: auto; container-type: inline-size; }.picker-paper { display: flex; gap: 11px; align-items: center; }.picker-paper > .el-icon { color: #80a194; flex-shrink: 0; }.picker-paper strong { display: block; color: #586b77; font-size: 13px; font-weight: 500; line-height: 1.7; overflow-wrap: anywhere; }.picker-paper small, .result-counts { display: block; color: #9aa6ad; font-size: 11px; line-height: 1.7; margin-top: 5px; }.upload-time { color: #9aa6ad; font-size: 12px; }.saved-status { font-size: 12px; color: #9ca8af; }.saved-status[data-state=completed] { color: #618f80; }.saved-status[data-state=failed] { color: #b27165; }.unavailable { display: block; font-size: 11px; line-height: 1.7; color: #ae8c58; margin-top: 6px; }.picker-footer { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px; margin-top: 20px; }.picker-footer > .el-button { margin-left: auto; }.picker-empty { display: flex; flex-direction: column; align-items: center; gap: 14px; line-height: 1.7; padding: 45px 12px; color: #9aa9b0; }.picker-empty > .el-icon { font-size: 28px; }.picker-empty strong { font-size: 13px; font-weight: 400; }.word-picker-mobile { display: none; }.word-picker-mobile article { padding: 17px 0; border-bottom: 1px solid #e9edef; }.word-picker-mobile article > strong { display: block; font-size: 13px; font-weight: 500; line-height: 1.7; overflow-wrap: anywhere; color: #5b6c76; }.word-picker-mobile small { display: block; margin-top: 6px; color: #9aa6ae; font-size: 11px; }.mobile-result { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; margin: 12px 0; }.mobile-result > span:last-child { font-size: 12px; color: #9a8b75; }.word-picker-mobile .el-button { margin-top: 4px; }
@container (max-width: 600px) { .word-picker-table { display: none; }.word-picker-mobile { display: block; } }
@media (max-width: 600px) { .picker-controls { flex-wrap: wrap; }.picker-controls > .el-input { flex-basis: 100%; }.picker-controls > .el-select { flex: 1; }.picker-content { max-height: calc(100dvh - 345px); } }
</style>

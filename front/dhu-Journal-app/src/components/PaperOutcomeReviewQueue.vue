<template>
  <el-drawer v-model="visible" title="成果形式审核" size="min(820px, 100vw)" append-to-body
    :before-close="close" :close-on-click-modal="false" :close-on-press-escape="!busy" :show-close="!busy">
    <section class="review-queue" :aria-busy="loading || busy">
      <div v-if="error" class="queue-error" role="alert"><el-alert :title="error" type="error" :closable="false" /><el-button :icon="Refresh" @click="load">重试</el-button></div>
      <template v-if="selected && selectedResource">
        <div class="queue-toolbar">
          <el-button text :icon="ArrowLeft" :disabled="busy" @click="choose(null)">返回审核清单</el-button>
          <el-button v-if="nextPaper && !loading && !error" :icon="ArrowRight" :disabled="busy" @click="choose(nextPaper)">下一篇待审核</el-button>
        </div>
        <h2>{{ selected.title }}</h2>
        <p class="queue-meta">{{ selected.author }}</p>
        <KnowledgePaperProfile :key="selected.id" :resource="selectedResource" :editable="false" can-review-outcome auto-review
          @busy="setBusy" @dirty="setDirty" @changed="refreshAfterReview" />
      </template>
      <template v-else>
        <div class="queue-toolbar">
          <el-radio-group v-model="filter" aria-label="成果形式审核状态" size="small" class="queue-filters">
            <el-radio-button value="pending">待审核 {{ pending.length }}</el-radio-button>
            <el-radio-button value="confirmed">已确认 {{ confirmed.length }}</el-radio-button>
            <el-radio-button value="all">全部 {{ items.length }}</el-radio-button>
          </el-radio-group>
          <el-tooltip content="刷新审核清单"><el-button :icon="Refresh" aria-label="刷新审核清单" :loading="loading" @click="load" /></el-tooltip>
        </div>
        <el-skeleton v-if="loading" :rows="6" animated />
        <el-empty v-else-if="!error && !shown.length" :description="filter === 'pending' ? '没有待审核的论文' : '这里暂无论文'" />
        <ul v-else-if="!error" class="queue-list" aria-label="归档论文审核清单">
          <li v-for="row in shown" :key="row.id">
            <div><strong>{{ row.title }}</strong><small>{{ row.author }}<template v-if="row.status === 'confirmed'"> · {{ researchOutcomeLabels[row.outcome_type] }}</template></small></div>
            <div class="queue-row-actions"><el-tag effect="plain" size="small" :type="row.status === 'confirmed' ? 'success' : 'info'">{{ labels[row.status] }}</el-tag>
              <el-tag v-if="row.has_suggestion" effect="plain" size="small" type="warning">有试标</el-tag>
              <el-button v-if="row.reference_pdf" text :icon="EditPen" :aria-label="`审核${row.title}`" @click="choose(row)">审核</el-button>
            </div>
          </li>
        </ul>
      </template>
    </section>
  </el-drawer>
</template>

<script setup lang="ts">
import { computed, onUnmounted, ref, shallowRef, watch } from 'vue'
import { ElMessageBox } from 'element-plus'
import { ArrowLeft, ArrowRight, EditPen, Refresh } from '@element-plus/icons-vue'
import { paperReferenceService, type PaperOutcomeReviewItem } from '@/api/paperReferenceService'
import { researchOutcomeLabels } from '@/api/writingRequirementsService'
import KnowledgePaperProfile from './KnowledgePaperProfile.vue'

const props = defineProps<{ modelValue: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [value: boolean]; busy: [value: boolean]; dirty: [value: boolean]; changed: [] }>()
const visible = computed({ get: () => props.modelValue, set: value => emit('update:modelValue', value) })
const items = shallowRef<PaperOutcomeReviewItem[]>([]), selected = shallowRef<PaperOutcomeReviewItem | null>(null)
const filter = ref<'pending' | 'confirmed' | 'all'>('pending')
const loading = ref(false), busy = ref(false), dirty = ref(false), error = ref('')
const labels = { unreviewed: '待审核', confirmed: '已确认', cleared: '已撤销', catalog_only: '仅目录' }
const pending = computed(() => items.value.filter(row => row.status === 'unreviewed' || row.status === 'cleared'))
const confirmed = computed(() => items.value.filter(row => row.status === 'confirmed'))
const shown = computed(() => filter.value === 'pending' ? pending.value : filter.value === 'confirmed' ? confirmed.value : items.value)
const selectedResource = computed(() => selected.value?.reference_pdf ? {
  id: selected.value.id, sha256: selected.value.sha256, reference_pdf: selected.value.reference_pdf,
} : null)
const nextPaper = computed(() => {
  const index = items.value.findIndex(row => row.id === selected.value?.id)
  const eligible = new Set(pending.value.map(row => row.id))
  return [...items.value.slice(index + 1), ...items.value.slice(0, Math.max(index, 0))].find(row => eligible.has(row.id)) ?? null
})
let sequence = 0
function setBusy(value: boolean) { busy.value = value; emit('busy', value) }
function setDirty(value: boolean) { dirty.value = value; emit('dirty', value) }
async function load() {
  if (!visible.value) return
  const current = ++sequence
  loading.value = true; error.value = ''
  try {
    const reply = await paperReferenceService.outcomeQueue()
    if (current !== sequence) return
    if (!reply.success || !Array.isArray(reply.data)) throw new Error(reply.message || '审核清单暂未加载。')
    items.value = reply.data
  } catch (failure) {
    if (current === sequence) error.value = failure instanceof Error ? failure.message : '审核清单暂未加载。'
  } finally { if (current === sequence) loading.value = false }
}
async function canLeave() {
  if (busy.value) return false
  if (!dirty.value) return true
  try {
    await ElMessageBox.confirm('当前试标或修改尚未确认，离开不会发布这些修改。', '未确认的修改', { confirmButtonText: '放弃修改', cancelButtonText: '继续审核', type: 'warning' })
    return !busy.value
  } catch { return false }
}
async function choose(row: PaperOutcomeReviewItem | null) {
  if (!await canLeave() || !visible.value) return
  setDirty(false); selected.value = row
}
async function close(done: () => void) { if (await canLeave()) done() }
function refreshAfterReview() { emit('changed'); void load() }
function reset() { ++sequence; selected.value = null; items.value = []; filter.value = 'pending'; loading.value = false; error.value = ''; setBusy(false); setDirty(false) }
watch(() => props.modelValue, open => { if (open) void load(); else reset() })
onUnmounted(reset)
</script>

<style scoped>
.review-queue { min-width: 0; overflow-wrap: anywhere; font-size: 15px; line-height: 1.55; }
.review-queue h2 { margin: 12px 0 3px; font-size: 20px; }
.queue-meta, .queue-list small { color: #526571; margin: 0; }
.queue-toolbar, .queue-row-actions, .queue-error { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.queue-toolbar { justify-content: space-between; }
.queue-filters { row-gap: 5px; }
.queue-list { margin: 7px 0 0; padding: 0; list-style: none; }
.queue-list li { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 6px 12px; border-bottom: 1px solid #e3eaed; padding: 10px 0; }
.queue-list li > div:first-child { flex: 1 1 180px; min-width: 0; }
.queue-list small { display: block; font-size: 13px; }
.review-queue .el-button { margin: 0; }
</style>

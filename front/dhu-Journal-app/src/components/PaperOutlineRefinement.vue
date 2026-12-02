<template>
  <section class="refine-panel" aria-label="用原文细化提纲" :aria-busy="loading || generating">
    <div class="refine-toolbar">
      <el-button v-if="!opened" :icon="Reading" @click="load">预览细化证据</el-button>
      <template v-else>
        <h4>细化证据预览</h4>
        <el-button :icon="Close" text :disabled="generating" @click="closePreview">关闭预览</el-button>
      </template>
    </div>
    <template v-if="opened">
      <el-skeleton v-if="loading" :rows="3" animated />
      <el-alert v-if="error" :title="error" type="warning" :closable="false" />
      <template v-if="preview">
        <p class="refine-note"><strong>本次主题：</strong>{{ preview.subject }}</p>
        <p class="refine-note" v-if="preview.status === 'unconfigured'">未配置本地生成服务，以下内容仅供预览。</p>
        <p class="refine-note" v-else-if="preview.status === 'no_body'">没有可用于细化的正文，保留原提纲。</p>
        <p class="refine-note" v-else-if="preview.status === 'no_evidence'">所选正文没有足以细化提纲的证据，保留原提纲。</p>
        <p class="refine-note" v-else>本地模型从下列正文中选择写法依据，原句由系统取回。</p>
        <section v-if="metricEvidence" class="metric-evidence" aria-label="指标证据">
          <div class="metric-evidence-heading"><strong>指标证据</strong><el-tag size="small" :type="metricEvidence.type" effect="plain">{{ metricEvidence.label }}</el-tag></div>
          <p class="refine-note">{{ metricEvidence.note }}</p>
          <el-button v-if="metricEvidence.source" text :icon="View" @click="showMetricSource">核对指标原文</el-button>
        </section>
        <ul class="refine-preview-list">
          <li v-for="row in preview.sources" :key="row.citation_id">
            <details v-if="row.state === 'usable'"><summary>{{ row.title }} · {{ row.location }}</summary>
              <pre>{{ row.excerpt }}</pre><small v-if="row.excerpt_truncated">仅使用所列片段</small>
            </details>
            <template v-else><strong>{{ row.title }}</strong><span class="refine-note"> · {{ row.state === 'heading_only' ? '正文不足，仅参考标题' : '仅作写法对照，不参与细化' }}</span></template>
          </li>
        </ul>
      </template>
      <div class="refine-commands">
        <el-button v-if="error || result" :icon="Refresh" :disabled="generating || loading" @click="load">重新预览</el-button>
        <el-button v-if="preview?.status === 'ready' && token" :icon="Check" type="primary" :loading="generating" @click="generate">确认并细化</el-button>
      </div>
    </template>
    <div v-if="result" class="refine-result">
      <div class="refine-toolbar"><h4>本地模型细化建议</h4><span v-if="adopted.length" role="status">已纳入提纲 {{ adopted.length }} 条</span></div>
      <p v-if="notice" class="refine-note" role="status">{{ notice }}</p>
      <p v-if="!result.refinements.length" class="refine-note">没有足够依据给出细化建议，保留原提纲。</p>
      <ul v-else class="refine-results-list">
        <li v-for="item in result.refinements" :key="outlineSuggestionKey(item)">
          <div class="refine-toolbar"><strong>{{ chapterTitle(item.chapter) }}</strong>
            <el-tag v-if="item.review_kind" size="small" effect="plain" type="info">仅供参考</el-tag>
            <el-checkbox v-else :aria-label="`纳入提纲：${item.text}`" :model-value="selectedKeys.has(outlineSuggestionKey(item))"
              @change="toggleSuggestion(item)">纳入提纲</el-checkbox>
          </div>
          <p>{{ item.text }}</p>
          <blockquote><small>所选原文</small><p>{{ item.quote }}</p></blockquote>
          <el-button text :icon="View" @click="emit('source', item.citation_id)">核对原文</el-button>
        </li>
      </ul>
      <p v-if="result.refinements.length && result.unresolved_chapters.length" class="refine-note">未细化：{{ result.unresolved_chapters.map(chapterTitle).join('、') }}。沿用原提纲。</p>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onUnmounted, ref, shallowRef, watch } from 'vue'
import { Check, Close, Reading, Refresh, View } from '@element-plus/icons-vue'
import { paperReferenceService as service, type OutlineRefinement, type OutlineRefinementPreview, type OutlineSuggestion, type PaperWritingOutline } from '@/api/paperReferenceService'
import { outlineSuggestionKey, suggestionsForOutline } from '@/api/writingAdviceUi'

const props = defineProps<{ outline: PaperWritingOutline; adopted: OutlineSuggestion[] }>()
const emit = defineEmits<{ source: [id: string]; 'update:adopted': [items: OutlineSuggestion[]] }>()
const opened = ref(false), loading = ref(false), generating = ref(false), error = ref(''), token = ref(''), notice = ref('')
const preview = shallowRef<OutlineRefinementPreview | null>(null), result = shallowRef<OutlineRefinement | null>(null)
const selectedKeys = computed(() => new Set(props.adopted.map(outlineSuggestionKey)))
const metricEvidence = computed(() => {
  const data = preview.value, evidence = data?.metric_evidence
  if (!data || !evidence) return null
  const source = evidence.citation_ids?.find(id => data.sources.some(row => row.citation_id === id && row.kind === 'evaluation' && row.state === 'usable'))
  if (evidence.status === 'calculation') return { type: 'success' as const, label: '找到计算依据', note: '所选正文包含可核对的计算关系。', source }
  if (evidence.status === 'definition_only') return { type: 'warning' as const, label: '仅有指标定义', source,
    note: evidence.calculation_requested ? '可参考指标含义，但不会据此生成计算建议。' : '可参考指标含义；所选正文没有可核对的计算关系。' }
  if (evidence.status === 'review_pending') {
    const approved = result.value?.refinements.find(item => item.review_kind === 'metric_meaning')
    if (approved) return { type: 'warning' as const, label: '仅说明指标含义', note: '不作为计算依据。', source: approved.citation_id }
    if (result.value) return { type: 'info' as const, label: '未核验到指标含义', note: '所选正文未能支持指标含义。', source: undefined }
    return { type: 'info' as const, label: '待核验指标含义', note: '找到相关正文，确认后核验是否解释了这项指标。', source }
  }
  if (evidence.status === 'not_found') return { type: 'info' as const, label: '未找到可核对依据', note: '所选正文不足以支持指标定义或计算。', source: undefined }
  return null
})
let sequence = 0

function closePreview() {
  ++sequence; opened.value = false; loading.value = false; generating.value = false
  preview.value = null; error.value = ''; token.value = ''
}
function reset() { closePreview(); result.value = null; notice.value = '' }
function showMetricSource() { const id = metricEvidence.value?.source; if (id) emit('source', id) }
function chapterTitle(kind: string) { return props.outline.chapters.find(row => row.kind === kind)?.title ?? kind }
function toggleSuggestion(item: OutlineSuggestion) {
  const key = outlineSuggestionKey(item)
  if (selectedKeys.value.has(key)) emit('update:adopted', props.adopted.filter(row => outlineSuggestionKey(row) !== key))
  else {
    const { chapter, text, citation_id } = item
    emit('update:adopted', suggestionsForOutline(props.outline, [...props.adopted, { chapter, text, citation_id }]))
  }
}
function sameContext(row: Pick<PaperWritingOutline, 'paper' | 'subject' | 'outcome_type'>, outline: PaperWritingOutline) {
  return row.paper.resource_id === outline.paper.resource_id && row.paper.sha256 === outline.paper.sha256
    && row.subject === outline.subject && row.outcome_type === outline.outcome_type
}
async function load() {
  if (loading.value || generating.value) return
  const ticket = ++sequence, outline = props.outline
  opened.value = true; loading.value = true; error.value = ''; token.value = ''; preview.value = null
  try {
    const reply = await service.refinementPreview(outline)
    if (ticket !== sequence) return
    const data = reply.data
    if (!reply.success || !data) throw new Error(reply.message || '证据预览未完成。')
    if (!sameContext(data, outline) || data.sources.length !== outline.sources.length
      || !outline.sources.every(row => data.sources.some(item => item.citation_id === row.citation_id))) throw new Error('证据预览与本次提纲不一致。')
    preview.value = data
    token.value = data.preview_token || ''
  } catch (failure) { if (ticket === sequence) error.value = failure instanceof Error ? failure.message : '证据预览未完成。' }
  finally { if (ticket === sequence) loading.value = false }
}
async function generate() {
  const accepted = preview.value, receipt = token.value, outline = props.outline
  if (!accepted || accepted.status !== 'ready' || !receipt || generating.value) return
  const ticket = ++sequence
  generating.value = true; error.value = ''
  try {
    const reply = await service.refineOutline(outline, receipt)
    if (ticket !== sequence) return
    const data = reply.data
    if (!reply.success || !data) throw new Error(reply.message || '细化未完成；原提纲仍保留。')
    if (!sameContext(data, outline) || data.method !== 'local_model_refinement' || suggestionsForOutline(outline, data.refinements).length !== data.refinements.length
      || data.refinements.some(item => !accepted.sources.some(row =>
      row.citation_id === item.citation_id && row.kind === item.chapter && row.state === 'usable' && item.quote && row.excerpt.includes(item.quote)))) {
      throw new Error('细化结果与本次证据不一致；原提纲仍保留。')
    }
    if (result.value?.refinements.length && !data.refinements.length) {
      notice.value = '这次未生成新建议，已保留上一次的建议。'
      return
    }
    const available = new Set(data.refinements.map(outlineSuggestionKey))
    notice.value = props.adopted.some(row => !available.has(outlineSuggestionKey(row))) ? '已更新建议；先前选用的建议仍保留在对应章节。' : ''
    result.value = data
  } catch (failure) { if (ticket === sequence) error.value = failure instanceof Error ? failure.message : '细化未完成；原提纲仍保留。' }
  finally { if (ticket === sequence) { generating.value = false; token.value = '' } }
}
watch(() => props.outline, reset)
onUnmounted(() => ++sequence)
</script>

<style scoped>
.refine-panel { min-width: 0; margin-top: 10px; padding-block: 9px; border-block: 1px solid #e3eaed; overflow-wrap: anywhere; }
.refine-toolbar, .refine-commands { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 5px 10px; }
.refine-toolbar h4, .refine-result h4 { margin: 0; font-size: 15px; }
.refine-note, blockquote small { color: #526770; }
.refine-note { margin: 6px 0; }
.refine-preview-list, .refine-results-list { list-style: none; padding: 0; margin: 6px 0; }
.refine-preview-list > li, .refine-results-list > li { padding: 6px 0; border-bottom: 1px solid #edf1f3; }
.refine-preview-list summary { cursor: pointer; color: #38584e; }
.refine-preview-list pre { white-space: pre-wrap; overflow-wrap: anywhere; max-height: 220px; overflow-y: auto; margin: 6px 0; font: inherit; }
.refine-commands .el-button { margin: 0; }
.metric-evidence { margin: 9px 0; padding-inline-start: 10px; border-inline-start: 2px solid #d2e1dd; }
.metric-evidence-heading { display: flex; align-items: center; flex-wrap: wrap; gap: 4px 8px; }
.metric-evidence > .el-button { margin: 0; padding-inline: 0; }
.refine-result { margin-top: 12px; }
.refine-result p { margin: 4px 0; }
blockquote { border-inline-start: 2px solid #d9e6e7; margin: 5px 0; padding-inline-start: 8px; white-space: pre-wrap; }
</style>

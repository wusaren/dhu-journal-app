<template>
  <section class="paper-profile" aria-label="参考论文画像" :aria-busy="busy">
    <header><h3>{{ resource.reference_pdf ? 'PDF 正文片段' : '正文与研究画像' }}</h3><el-button :icon="Refresh" :disabled="busy" aria-label="刷新论文资料" @click="load" /></header>
    <p v-if="error" role="alert" class="profile-error">{{ error }}</p>
    <template v-if="data?.status === 'not_indexed'">
      <p>正文未解析</p><el-button v-if="editable" :icon="Reading" :loading="busy" @click="parse">解析正文</el-button>
    </template>
    <template v-if="data?.status === 'ready'">
      <div class="profile-meta"><span>正文 {{ data.characters?.toLocaleString() }} 字 · {{ data.chunks.length }} 段</span><span v-if="!resource.reference_pdf">画像修订 {{ data.revision }}</span><span>{{ data.vector_status === 'ready' ? '语义索引已建立' : '仅本地全文检索' }}</span></div>
      <section v-if="resource.reference_pdf" class="outcome-review" aria-label="成果形式审核">
        <header class="outcome-heading">
          <div><h4>成果形式</h4><el-tag :type="outcomeConfirmed ? 'success' : 'info'" effect="plain">{{ publishedOutcome }}</el-tag></div>
          <el-button v-if="canReviewOutcome && !reviewing" :icon="EditPen" :disabled="busy" @click="beginOutcomeReview">{{ outcomeConfirmed ? '修改标注' : '审核成果形式' }}</el-button>
        </header>
        <div v-if="!reviewing && outcomeConfirmed && data.outcome_review?.reviewed_at" class="profile-meta">已确认 · {{ new Date(data.outcome_review.reviewed_at).toLocaleString('zh-CN') }}</div>
        <el-form v-if="reviewing" label-position="top" :disabled="busy" @submit.prevent="saveOutcome">
          <div v-if="data.outcome_suggestion" class="outcome-suggestion">
            <span>试标建议 · {{ researchOutcomeLabels[data.outcome_suggestion.outcome_type] }}</span>
            <p>{{ data.outcome_suggestion.rationale }}</p>
            <template v-if="!suggestionApplied"><details v-for="chunk in suggestedEvidence" :key="chunk.citation_id">
              <summary>{{ chunk.section }}</summary><p>{{ chunk.text }}</p>
            </details></template>
            <el-button text :icon="suggestionApplied ? Check : Plus" :disabled="busy || suggestionApplied" @click="useSuggestedOutcome">{{ suggestionApplied ? '已填入，待确认' : '填入试标' }}</el-button>
          </div>
          <el-form-item label="选择成果形式">
            <el-radio-group v-model="profile.outcome_type" aria-label="选择成果形式">
              <el-radio-button v-for="choice in outcomeChoices" :key="choice" :value="choice">{{ researchOutcomeLabels[choice] }}</el-radio-button>
            </el-radio-group>
          </el-form-item>
          <el-form-item label="原文依据">
            <el-select v-model="profile.evidence_ids" multiple filterable :multiple-limit="4" :max-collapse-tags="2" collapse-tags collapse-tags-tooltip placeholder="选择原文片段" aria-label="审核原文依据">
              <el-option v-for="chunk in reviewableChunks" :key="chunk.citation_id" :value="chunk.citation_id" :label="chunk.section" />
            </el-select>
          </el-form-item>
          <div class="outcome-actions">
            <el-button type="primary" :icon="Check" :loading="busy" :disabled="!dirty || profile.outcome_type === 'unspecified' || !selectedEvidence.length" native-type="submit">确认标注</el-button>
            <el-button :disabled="busy" @click="cancelOutcomeReview">取消本次编辑</el-button>
            <el-button v-if="outcomeConfirmed" text type="danger" :icon="RefreshLeft" :disabled="busy" @click="clearOutcome">撤销已确认标注</el-button>
            <span v-if="dirty" class="profile-meta">修改未确认</span>
          </div>
        </el-form>
        <div v-if="selectedEvidence.length" class="outcome-evidence">
          <h4>{{ reviewing ? '已选依据' : '确认依据' }}</h4>
          <details v-for="chunk in selectedEvidence" :key="chunk.citation_id">
            <summary>{{ chunk.section }}</summary>
            <p>{{ chunk.text }}</p>
          </details>
        </div>
      </section>
      <el-form v-if="!resource.reference_pdf" label-position="top" :disabled="busy || !editable" @submit.prevent="save">
        <el-form-item label="专业"><el-input v-model="profile.discipline" maxlength="100" aria-label="参考论文专业" /></el-form-item>
        <el-form-item label="研究问题"><el-input v-model="profile.research_question" type="textarea" :rows="2" maxlength="500" aria-label="参考论文研究问题" /></el-form-item>
        <el-form-item label="主要方法 / 验证方式"><el-input v-model="profile.methods" type="textarea" :rows="2" maxlength="500" aria-label="参考论文主要方法" /></el-form-item>
        <el-form-item label="成果形式（人工确认）"><el-select v-model="profile.outcome_type" aria-label="参考论文成果形式"><el-option v-for="(label, value) in researchOutcomeLabels" :key="value" :label="label" :value="value" /></el-select></el-form-item>
        <el-form-item label="标注依据（最多四段原文）"><el-select v-model="profile.evidence_ids" multiple filterable :multiple-limit="4" collapse-tags collapse-tags-tooltip aria-label="论文画像原文依据"><el-option v-for="chunk in data.chunks" :key="chunk.citation_id" :value="chunk.citation_id" :label="chunk.section" /></el-select></el-form-item>
        <el-button v-if="editable" type="primary" :icon="Check" :disabled="!dirty" native-type="submit">保存画像</el-button>
      </el-form>
      <section class="profile-sections" aria-label="论文原文片段">
        <header class="fragment-heading"><h4>原文片段</h4><span role="status">{{ filteredChunks.length }} 段</span></header>
        <el-radio-group v-if="reviewing" v-model="chunkView" class="fragment-modes" size="small" aria-label="审核片段范围">
          <el-radio-button value="priority">摘要、贡献与验证</el-radio-button><el-radio-button value="all">全部可选原文</el-radio-button>
        </el-radio-group>
        <el-input v-model="chunkQuery" :prefix-icon="Search" clearable maxlength="100" placeholder="搜索章节、位置或正文关键词" aria-label="搜索论文原文片段" />
        <p v-if="!pageChunks.length" class="fragment-empty">没有匹配的原文片段</p>
        <details v-for="chunk in pageChunks" :key="chunk.citation_id">
          <summary>{{ chunk.section }}<span v-if="profile.evidence_ids.includes(chunk.citation_id)"> · 已选依据</span></summary>
          <p>{{ chunk.text }}</p>
          <el-button v-if="editable || (reviewing && canReviewOutcome && isReviewableChunk(chunk))" text :icon="profile.evidence_ids.includes(chunk.citation_id) ? Close : Plus" :disabled="busy || (!profile.evidence_ids.includes(chunk.citation_id) && profile.evidence_ids.length >= 4)" @click="toggleEvidence(chunk.citation_id)">
            {{ profile.evidence_ids.includes(chunk.citation_id) ? '移除依据' : '选为依据' }}
          </el-button>
        </details>
        <el-pagination v-if="filteredChunks.length > 6" v-model:current-page="page" :page-size="6" :total="filteredChunks.length" small layout="prev, pager, next" :pager-count="5" />
      </section>
      <div v-if="editable" class="profile-embedding"><el-button :icon="Connection" :disabled="busy || dirty" @click="previewEmbedding">{{ data.vector_status === 'ready' ? '重新建立语义索引' : '建立语义索引' }}</el-button><span v-if="dirty">请先保存画像</span></div>
    </template>
    <el-dialog v-model="previewOpen" title="确认语义索引内容" width="min(700px, calc(100vw - 24px))" append-to-body :close-on-click-modal="false" :close-on-press-escape="!busy" :show-close="!busy">
      <template v-if="embeddingPreview"><p class="embedding-notice">将向已配置的模型服务发送下列 {{ embeddingPreview.segments.length }} 段文本，共 {{ embeddingPreview.characters.toLocaleString() }} 字，可能产生费用。不会发送论文原文件。</p><div class="embedding-segments"><details v-for="chunk in embeddingPreview.segments" :key="chunk.citation_id"><summary>{{ chunk.section }}</summary><p>{{ chunk.text }}</p></details></div><el-checkbox v-model="consent" :disabled="busy" class="embedding-consent">同意仅发送所列内容建立语义索引</el-checkbox></template>
      <template #footer><el-button :disabled="busy" @click="previewOpen = false">返回</el-button><el-button type="primary" :icon="Connection" :loading="busy" :disabled="!embeddingPreview || !consent || busy" @click="embed">确认建立</el-button></template>
    </el-dialog>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Check, Close, Connection, EditPen, Plus, Reading, Refresh, RefreshLeft, Search } from '@element-plus/icons-vue'
import { paperReferenceService as service, type PaperChunk, type PaperProfile, type PaperReference, type EmbeddingPreview } from '@/api/paperReferenceService'
import { researchOutcomeLabels, type ResearchOutcome } from '@/api/writingRequirementsService'
import type { KnowledgeResource } from '@/api/knowledgeService'
const props = defineProps<{ resource: Pick<KnowledgeResource, 'id' | 'sha256' | 'reference_pdf'>; editable: boolean; canReviewOutcome?: boolean; autoReview?: boolean }>()
const emit = defineEmits<{ busy: [value: boolean]; dirty: [value: boolean]; changed: [] }>()
const data = ref<PaperReference | null>(null), busy = ref(false), error = ref(''), page = ref(1), chunkQuery = ref('')
const profile = ref<PaperProfile>({ discipline: '', research_question: '', methods: '', outcome_type: 'unspecified', evidence_ids: [] })
const baseline = ref(''), dirty = computed(() => !!data.value?.profile && JSON.stringify(profile.value) !== baseline.value)
const reviewing = ref(false)
const chunkView = ref<'priority' | 'all'>('all')
const outcomeChoices = ['application', 'algorithm', 'hybrid'] as const
const outcomeConfirmed = computed(() => data.value?.outcome_review?.status === 'confirmed')
const publishedOutcome = computed(() => {
  if (outcomeConfirmed.value && data.value?.profile) return researchOutcomeLabels[data.value.profile.outcome_type]
  return data.value?.outcome_review?.status === 'cleared' ? '已撤销标注' : '尚未确认'
})
const nonEvidenceSections = new Set(['章节标题索引', '目录', '目次', '图目录', '表目录', '图表清单', '插图清单', '附表清单', '参考文献', 'tableofcontents', 'references'])
const isReviewableChunk = (chunk: PaperChunk) => / · 第\d+页第\d+行/.test(chunk.section)
  && !nonEvidenceSections.has((chunk.section.split(' · ', 1)[0] || '').replace(/\s/g, '').toLowerCase())
const reviewableChunks = computed(() => (data.value?.chunks || []).filter(isReviewableChunk))
const selectedEvidence = computed(() => {
  const ids = new Set(profile.value.evidence_ids)
  return reviewableChunks.value.filter(chunk => ids.has(chunk.citation_id))
})
const suggestedEvidence = computed(() => {
  const ids = new Set(data.value?.outcome_suggestion?.evidence_ids ?? [])
  return reviewableChunks.value.filter(chunk => ids.has(chunk.citation_id))
})
const suggestionApplied = computed(() => {
  const suggestion = data.value?.outcome_suggestion
  const ids = profile.value.evidence_ids
  return !!suggestion && profile.value.outcome_type === suggestion.outcome_type
    && ids.length === suggestion.evidence_ids.length && suggestion.evidence_ids.every(id => ids.includes(id))
})
const normalize = (value: string) => value.normalize('NFKC').toLowerCase().replace(/\s+/g, ' ').trim()
function priorityEvidence(chunk: PaperChunk) {
  const heading = chunk.section.split(' · ', 1)[0] || ''
  return /摘\s*要|结\s*[论语]|总结|贡献|研究内容|研究成果|实验|性能评[估价]|应用验证|(?:abstract|contributions?|conclusions?|experiments?|evaluation)\b/i.test(heading)
    || /本文(?:的)?主要(?:贡献|研究内容|工作)|本(?:文|研究)的创新点|(?:main|primary) contributions?/i.test(chunk.text)
}
const filteredChunks = computed(() => {
  const query = normalize(chunkQuery.value), source = reviewing.value ? reviewableChunks.value : data.value?.chunks || []
  const chunks = reviewing.value && chunkView.value === 'priority' ? source.filter(priorityEvidence) : source
  return query ? chunks.filter(chunk => normalize(chunk.section + ' ' + chunk.text).includes(query)) : chunks
})
const pageChunks = computed(() => filteredChunks.value.slice((page.value - 1) * 6, page.value * 6))
watch([chunkQuery, chunkView, reviewing], () => { page.value = 1 }, { flush: 'sync' })
function toggleEvidence(id: string) {
  const chunk = data.value?.chunks.find(row => row.citation_id === id)
  if (busy.value || !chunk || !(props.editable || (reviewing.value && props.canReviewOutcome && isReviewableChunk(chunk)))) return
  const ids = profile.value.evidence_ids
  if (ids.includes(id)) profile.value.evidence_ids = ids.filter(key => key !== id)
  else if (ids.length < 4) profile.value.evidence_ids = [...ids, id]
}
const embeddingPreview = ref<EmbeddingPreview | null>(null), previewOpen = ref(false), consent = ref(false)
watch(busy, value => emit('busy', value), { flush: 'sync' }); watch(dirty, value => emit('dirty', value), { flush: 'sync' })
function receive(value: PaperReference) { data.value = value; if (value.profile) { profile.value = JSON.parse(JSON.stringify(value.profile)); baseline.value = JSON.stringify(profile.value) } }
async function run<T>(action: () => Promise<{ success: boolean; data?: T; message?: string }>, done: (value: T) => void) {
  if (busy.value) return
  busy.value = true; error.value = ''
  try { const reply = await action(); if (!reply?.success || !reply.data) throw new Error(reply?.message || '处理结果尚未确认，请刷新核对。'); done(reply.data) }
  catch (failure: any) { error.value = failure.message || '处理未完成，请刷新核对。'; ElMessage.error(error.value) }
  finally { busy.value = false }
}
async function load() {
  if (dirty.value) { try { await ElMessageBox.confirm('重新读取将替换未保存的画像标注。', '重新读取画像', { confirmButtonText: '重新读取', cancelButtonText: '返回' }) } catch { return } }
  const expected = props.resource.reference_pdf?.sha256 ?? props.resource.sha256
  await run(() => service.get(props.resource.id, expected), value => {
    if (value.resource_id !== props.resource.id || value.sha256 !== expected) throw new Error('原文版本已变化，请刷新清单后重新打开。')
    receive(value)
    if (props.autoReview && value.status === 'ready') beginOutcomeReview()
  })
}
async function parse() { await run(() => service.parse(props.resource.id, props.resource.sha256), value => { receive(value); emit('changed') }) }
async function save() { if (!data.value || !dirty.value) return; await run(() => service.save(props.resource.id, data.value!.sha256, data.value!.revision, profile.value), value => { receive(value); embeddingPreview.value = null; emit('changed'); ElMessage.success('画像已保存；原语义索引已失效') }) }
function useSuggestedOutcome() {
  const suggestion = data.value?.outcome_suggestion
  if (!reviewing.value || !props.canReviewOutcome || busy.value || !suggestion) return
  profile.value = { ...profile.value, outcome_type: suggestion.outcome_type, evidence_ids: [...suggestion.evidence_ids] }
}
function beginOutcomeReview() {
  if (!props.canReviewOutcome || !data.value?.profile) return
  chunkQuery.value = ''
  chunkView.value = reviewableChunks.value.some(priorityEvidence) ? 'priority' : 'all'
  reviewing.value = true
}
function cancelOutcomeReview() {
  if (busy.value || !data.value) return
  receive(data.value)
  reviewing.value = false
}
async function commitOutcome(kind: ResearchOutcome, ids: string[]) {
  const current = data.value
  if (!props.canReviewOutcome || !current || !reviewing.value) return
  await run(() => service.reviewOutcome(current.resource_id, current.sha256, current.revision, kind, ids), value => {
    receive(value); reviewing.value = false; emit('changed')
    ElMessage.success(kind === 'unspecified' ? '已撤销标注' : '成果形式已确认')
  })
}
async function saveOutcome() {
  if (!dirty.value || profile.value.outcome_type === 'unspecified' || !selectedEvidence.value.length) return
  await commitOutcome(profile.value.outcome_type, profile.value.evidence_ids)
}
async function clearOutcome() {
  if (!outcomeConfirmed.value || busy.value) return
  try {
    await ElMessageBox.confirm('撤销后，原标签不再用于推荐。论文和试标建议（如有）仍会保留。', '撤销已确认标注', { confirmButtonText: '撤销', cancelButtonText: '取消', type: 'warning' })
  } catch { return }
  await commitOutcome('unspecified', [])
}
async function previewEmbedding() { consent.value = false; await run(() => service.preview(props.resource.id), value => { embeddingPreview.value = value; previewOpen.value = true }) }
async function embed() { if (!consent.value || !embeddingPreview.value) return; await run(() => service.embed(props.resource.id, embeddingPreview.value!.preview_token), value => { receive(value); previewOpen.value = false; emit('changed'); ElMessage.success('语义索引已建立') }) }
watch(() => props.resource.id, () => { data.value = null; baseline.value = ''; page.value = 1; chunkQuery.value = ''; reviewing.value = false; void load() }, { immediate: true })
</script>

<style scoped>
.paper-profile { min-width: 0; border-top: 1px solid #e3e8ec; margin-top: 14px; padding-top: 12px; }
.paper-profile header { display: flex; justify-content: space-between; gap: 8px; align-items: center; }
.paper-profile h3 { font-size: 18px; margin: 0; }.paper-profile h4 { font-size: 16px; margin: 0; }
.profile-meta { display: flex; flex-wrap: wrap; gap: 4px 12px; font-size: 13px; color: #546670; margin: 10px 0; }
.paper-profile :deep(.el-form-item) { margin-bottom: 12px; }
.paper-profile :deep(.el-form-item__label) { font-size: 15px; margin-bottom: 4px; }
.paper-profile :deep(.el-select) { width: 100%; }
.profile-error { color: #a34449; font-size: 14px; line-height: 1.6; overflow-wrap: anywhere; }
.outcome-review { border-top: 1px solid #e5ebed; border-bottom: 1px solid #e5ebed; padding: 10px 0; margin-bottom: 12px; }
.outcome-heading, .outcome-heading > div, .outcome-actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.outcome-heading > div { min-width: 0; }
.outcome-actions > .el-button + .el-button { margin-left: 0; }
.outcome-review :deep(.el-radio-group) { row-gap: 6px; }
.outcome-suggestion { margin: 10px 0; border-left: 3px solid #a2aeb8; padding: 6px 10px; background: #f5f7fa; font-size: 14px; color: #465762; }
.outcome-suggestion p { margin: 5px 0 0; line-height: 1.55; overflow-wrap: anywhere; }
.outcome-evidence { margin-top: 10px; }
.outcome-evidence details:last-child { border-bottom: 0; }
.fragment-heading { margin-bottom: 8px; }.fragment-heading > span, .fragment-empty { font-size: 13px; color: #546670; }
.fragment-modes { margin-bottom: 8px; row-gap: 5px; }
details { padding: 9px 0; border-bottom: 1px solid #e8ecee; font-size: 15px; }
summary { cursor: pointer; line-height: 1.6; color: #38584e; overflow-wrap: anywhere; }
details p { white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.65; margin: 6px 0; }
.profile-sections { margin-top: 14px; }.profile-sections :deep(.el-pagination) { margin: 8px 0; }
.profile-embedding { border-top: 1px solid #e5ebed; padding-top: 10px; margin-top: 10px; display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.profile-embedding span { font-size: 13px; color: #795e35; }.embedding-segments { max-height: 45vh; overflow: auto; }
.embedding-notice { font-size: 15px; line-height: 1.65; overflow-wrap: anywhere; }
.embedding-consent { height: auto; margin-top: 12px; }.embedding-consent :deep(.el-checkbox__label) { white-space: normal; line-height: 1.65; }
</style>

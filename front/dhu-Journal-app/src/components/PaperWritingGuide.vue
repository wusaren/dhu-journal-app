<template>
  <el-drawer v-model="visible" :title="resumeMode ? '提纲草稿' : (title || '论文写法参考')" size="min(680px, 100vw)" append-to-body>
    <div class="writing-guide" :aria-busy="loading">
      <el-skeleton v-if="loading" :rows="6" animated />
      <div v-else-if="error" class="guide-error" role="alert"><el-alert :title="error" type="warning" :closable="false" /><el-button :icon="Refresh" @click="load">重试</el-button></div>
      <div v-else-if="resumeMode && !guide" class="guide-band">
        <el-alert v-if="unavailable" title="参考论文或章节已变化、或原文暂不可访问，未恢复旧提纲。请重新核对参考论文。" type="warning" :closable="false" />
        <el-empty v-else description="当前账号还没有保存提纲草稿。" />
        <el-button v-if="draftMeta?.saved_at" :icon="Delete" :loading="draftBusy" @click="removeDraft">删除提纲草稿</el-button>
        <p v-if="draftError" class="guide-note" role="alert">{{ draftError }}</p>
      </div>
      <template v-else-if="guide">
        <header class="guide-heading"><h2>{{ guide.title }}</h2><slot name="actions" /></header>
        <el-empty v-if="guide.status === 'catalog_only'" description="仅收录书目信息，暂无可核对的正文，不能据此给出写法参考。" />
        <template v-else>
          <section v-if="guide.outcome && !readOnly" class="guide-band">
            <h3>参考判断</h3>
            <dl class="guide-facts">
              <div v-if="activeTarget?.evidence_status"><dt>内容核对</dt><dd><el-tag :type="evidenceCandidateTags[activeTarget.evidence_status]" effect="plain">{{ evidenceCandidateLabels[activeTarget.evidence_status] }}</el-tag></dd></div>
              <div v-if="guide.outcome.requested !== 'unspecified'"><dt>你的预期成果</dt><dd>{{ researchOutcomeLabels[guide.outcome.requested] }}</dd></div>
              <div><dt>参考论文成果</dt><dd>{{ guide.outcome.paper === 'unspecified' ? '尚未确认' : researchOutcomeLabels[guide.outcome.paper] }}</dd></div>
              <div v-if="guide.outcome.match !== 'unknown'"><dt>成果形式对照</dt><dd><el-tag :type="guide.outcome.match === 'same' ? 'success' : 'warning'" effect="plain">{{ matchLabels[guide.outcome.match] }}</el-tag></dd></div>
            </dl>
            <div v-if="guide.outcome.sources.length" class="guide-sources"><span>成果标注依据</span><el-button v-for="source in guide.outcome.sources" :key="source.citation_id" text :icon="View" @click="showExcerpt(source.citation_id)">{{ source.section }}</el-button></div>
          </section>
          <section v-if="canOutline && !resumeMode" class="guide-band" :aria-busy="recommendationBusy">
            <h3>推荐章节</h3>
            <div class="guide-recommendation-query">
              <el-input v-model="sectionFocus" aria-label="章节关注点" placeholder="章节关注点（可选）" maxlength="200" clearable @keyup.enter="loadRecommendations" />
              <el-button :icon="Search" :loading="recommendationBusy" @click="loadRecommendations">查找章节</el-button>
            </div>
            <p v-if="recommendationError" class="guide-note" role="alert">{{ recommendationError }}</p>
            <template v-else-if="currentRecommendation">
              <ul v-if="recommendedSections.length" class="guide-sections">
                <li v-for="row in recommendedSections" :key="row.citation_id">
                  <div><strong>{{ row.title }}</strong><small>{{ row.location }} · {{ basisLabels[row.basis] }}</small></div>
                  <el-button text :icon="View" :aria-label="`查看推荐章节「${row.title}」原文`" @click="showExcerpt(row.citation_id)">查看原文</el-button>
                </li>
              </ul>
              <p v-else class="guide-note" role="status">未找到符合当前关注点的推荐章节。</p>
              <el-button v-if="recommendedSections.length" :icon="Check" :disabled="!newRecommendations.length || outlineBusy || draftBusy" @click="applyRecommendations">选用推荐章节</el-button>
            </template>
          </section>
          <PaperReadingContents v-if="readOnly" :guide="guide" @source="showExcerpt" />
          <section v-else class="guide-band">
            <h3>原论文章节</h3>
            <template v-if="sectionGroups.length">
              <div v-for="group in sectionGroups" :key="group.kind" class="guide-section-group">
                <h4>{{ sectionLabels[group.kind] }}</h4>
                <ul :id="`${sectionListId}-${group.kind}`" class="guide-sections">
                  <li v-for="row in group.visibleRows" :key="row.citation_id">
                    <el-checkbox v-if="canOutline" :model-value="selected.includes(row.citation_id)" :aria-label="`选用「${row.title}」`"
                      :disabled="draftBusy || outlineBusy || (selected.length >= 4 && !selected.includes(row.citation_id))" @change="toggleSection(row.citation_id)" />
                    <div><strong>{{ row.title }}</strong><small>{{ row.location }}</small></div>
                    <el-button text :icon="View" :aria-label="`查看「${row.title}」原文`" @click="showExcerpt(row.citation_id)">查看原文</el-button>
                  </li>
                </ul>
                <el-button v-if="group.remaining > 0 || group.expanded" class="guide-section-toggle" text size="small"
                  :icon="group.expanded ? ArrowUp : ArrowDown" :aria-expanded="group.expanded" :aria-controls="`${sectionListId}-${group.kind}`"
                  :aria-label="`${group.expanded ? '收起' : '展开'}${sectionLabels[group.kind]}其他章节`" @click="toggleGroup(group.kind)">
                  {{ group.expanded ? '收起其他章节' : `展开其他 ${group.remaining} 节` }}
                </el-button>
              </div>
            </template>
            <p v-else class="guide-note">未找到可定位到原文的相关章节标题。</p>
          </section>
          <section v-if="usage && !readOnly" class="guide-band"><h3>借鉴建议</h3><p class="guide-note">{{ usage }}</p></section>
          <div v-if="canOutline" class="guide-band">
            <div class="outline-actions"><span>已选 {{ selected.length }}/4 个章节</span><el-button :icon="List" type="primary" :loading="outlineBusy" :disabled="!selected.length || draftBusy" @click="makeOutline">整理本地提纲</el-button></div>
            <el-alert v-if="outlineError" :title="outlineError" type="warning" :closable="false" />
          </div>
          <div v-if="outline" ref="outlineAnchor">
            <div class="outline-draft-actions">
              <el-button :icon="Check" :loading="draftBusy" :disabled="draftSaved" @click="saveDraft">保存提纲草稿</el-button>
              <el-tooltip v-if="draftMeta?.saved_at && (resumeMode || savedKey)" content="删除已保存草稿"><el-button :icon="Delete" :disabled="draftBusy" aria-label="删除提纲草稿" @click="removeDraft" /></el-tooltip>
              <span role="status" class="guide-note">{{ draftSaved ? '已保存至当前账号' : savedKey ? '有未保存更改' : '未保存草稿' }}</span>
            </div>
            <p v-if="excludedSuggestions" class="guide-note" role="status">{{ excludedSuggestions }} 条旧建议未通过证据复核，未纳入提纲。原草稿未修改。</p>
            <p v-if="draftError" class="guide-note" role="alert">{{ draftError }}</p>
            <PaperOutlineResult v-model:adopted="adopted" :outline="outline" @source="showExcerpt" />
          </div>
        </template>
      </template>
    </div>
  </el-drawer>
  <KnowledgeExcerpt v-model="excerptOpen" :citation-id="citationId" :expected-sha256="guide?.sha256" :expected-resource-id="guide?.resource_id" />
</template>

<script setup lang="ts">
import { computed, nextTick, onUnmounted, ref, shallowRef, useId, watch } from 'vue'
import { ElMessageBox } from 'element-plus'
import { ArrowDown, ArrowUp, Check, Delete, List, Refresh, Search, View } from '@element-plus/icons-vue'
import { paperReferenceService as service, type OutlineDraftMeta, type OutlineSuggestion, type PaperWritingGuide, type PaperWritingOutline, type SectionRecommendationBasis, type WritingGuideTarget } from '@/api/paperReferenceService'
import { evidenceCandidateLabels, evidenceCandidateTags, outlineSuggestionKey } from '@/api/writingAdviceUi'
import { researchOutcomeLabels } from '@/api/writingRequirementsService'
import KnowledgeExcerpt from './KnowledgeExcerpt.vue'
import PaperOutlineResult from './PaperOutlineResult.vue'
import PaperReadingContents from './PaperReadingContents.vue'

const props = defineProps<{ modelValue: boolean; target: WritingGuideTarget | null; title?: string; readOnly?: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [value: boolean] }>()
const visible = computed({ get: () => props.modelValue, set: value => emit('update:modelValue', value) })
const guide = shallowRef<PaperWritingGuide | null>(null), loading = ref(false), error = ref('')
const excerptOpen = ref(false), citationId = ref('')
const selected = ref<string[]>([]), outline = shallowRef<PaperWritingOutline | null>(null), outlineAnchor = ref<HTMLElement>()
const outlineBusy = ref(false), outlineError = ref('')
const activeTarget = shallowRef<WritingGuideTarget | null>(null), resumeMode = ref(false), unavailable = ref(false)
const adopted = shallowRef<OutlineSuggestion[]>([]), draftMeta = shallowRef<OutlineDraftMeta | null>(null)
const draftBusy = ref(false), draftError = ref(''), savedKey = ref('')
const excludedSuggestions = ref(0)
const canOutline = computed(() => !props.readOnly && !!activeTarget.value?.outline_subject?.trim() && activeTarget.value.evidence_status !== 'no_match' && !!guide.value?.sections.length)
const sectionFocus = ref(''), recommendationBusy = ref(false), recommendationError = ref('')
const basisLabels: Record<SectionRecommendationBasis, string> = { topic: '正文主题相关', gap_evidence: '说明既有做法的具体限制',
  gap_review: '含局限论述，待核验', metric_calculation: '含可核对的计算依据', metric_definition: '说明指标含义',
  metric_review: '含指标说明，待核验', workflow: '含处理步骤与数据流' }
const currentRecommendation = computed(() => {
  const result = guide.value?.recommendation
  return result?.subject === activeTarget.value?.outline_subject?.trim() && result?.focus === sectionFocus.value.trim() ? result : undefined
})
const recommendedSections = computed(() => (currentRecommendation.value?.items ?? []).flatMap(item => {
  const row = guide.value?.sections.find(section => section.citation_id === item.citation_id)
  return row && Object.prototype.hasOwnProperty.call(basisLabels, item.basis) ? [{ ...row, basis: item.basis }] : []
}))
const newRecommendations = computed(() => recommendedSections.value.filter(row => !selected.value.includes(row.citation_id))
  .slice(0, Math.max(0, 4 - selected.value.length)).map(row => row.citation_id))
const draftKey = (data: PaperWritingOutline, items: OutlineSuggestion[]) => JSON.stringify([data, items.map(outlineSuggestionKey).sort()])
const draftSaved = computed(() => !!outline.value && !excludedSuggestions.value && savedKey.value === draftKey(outline.value, adopted.value))
const matchLabels = { same: '形式一致', partial: '部分重合', different: '形式不同' }
const sectionLabels = { method: '研究方法', implementation: '系统与实现', evaluation: '实验与评价', background: '问题与背景' }
type GuideSource = PaperWritingGuide['sections'][number]
type SectionKind = GuideSource['kind']
const sectionListId = useId()
const expandedKinds = ref<Partial<Record<SectionKind, boolean>>>({})
const sectionGroups = computed(() => {
  const grouped = new Map<SectionKind, GuideSource[]>()
  for (const row of guide.value?.sections ?? []) {
    if (!grouped.has(row.kind)) grouped.set(row.kind, [])
    grouped.get(row.kind)?.push(row)
  }
  return Array.from(grouped, ([kind, rows]) => {
    const collapsed = rows.filter((row, index) => index < 2 || selected.value.includes(row.citation_id))
    const expanded = !!expandedKinds.value[kind]
    return { kind, expanded, remaining: rows.length - collapsed.length, visibleRows: expanded ? rows : collapsed }
  })
})
function toggleGroup(kind: SectionKind) { expandedKinds.value[kind] = !expandedKinds.value[kind] }
const usage = computed(() => {
  const row = guide.value, target = activeTarget.value
  if (!row?.outcome || !row.sections.length || !target) return ''
  if (target.evidence_status === 'no_match') return '这篇论文未达到当前核对条件。上方章节仅供了解写作安排，不作为本题的研究依据。'
  if (row.outcome.match === 'different') return '成果形式不同。可对照问题如何提出、验证如何组织；不要把系统实现当作算法创新依据，也不要把算法验证当作应用落地依据。'
  if (row.outcome.match === 'partial') {
    const common = row.outcome.paper === 'hybrid' ? row.outcome.requested : row.outcome.paper
    const focus = common === 'algorithm' ? '算法方法和实验验证' : '需求分析、系统实现和应用验证'
    return `成果形式部分重合，可优先对照${focus}的写法，其余部分不能替代你自己的研究与验证。`
  }
  if (row.outcome.match === 'same') return target.evidence_status === 'borrow'
    ? '成果形式一致，但部分研究条件未获原文支持。仅参考有原文依据的部分及其章节安排。'
    : '可对照作者如何交代研究问题、展开工作并组织验证，不照搬标题或结论。'
  return ''
})
let sequence = 0
let outlineSequence = 0
function resetOutline() {
  ++outlineSequence; selected.value = []; outline.value = null; adopted.value = []; outlineBusy.value = false; outlineError.value = ''
}
function toggleSection(id: string) {
  if (!canOutline.value || outlineBusy.value || draftBusy.value || !guide.value?.sections.some(row => row.citation_id === id)) return
  if (selected.value.includes(id)) selected.value = selected.value.filter(key => key !== id)
  else if (selected.value.length < 4) selected.value = [...selected.value, id]
  outline.value = null; adopted.value = []; outlineError.value = ''
}
function applyRecommendations() {
  if (!canOutline.value || outlineBusy.value || draftBusy.value || !newRecommendations.value.length) return
  selected.value = [...selected.value, ...newRecommendations.value]
  outline.value = null; adopted.value = []; outlineError.value = ''
}
async function loadRecommendations() {
  const target = activeTarget.value, subject = target?.outline_subject?.trim(), focus = sectionFocus.value.trim()
  if (!target || !subject || !canOutline.value || recommendationBusy.value) return
  const ticket = sequence
  recommendationBusy.value = true; recommendationError.value = ''
  try {
    const result = checked(await service.recommendSections(target, subject, focus), '章节推荐暂不可用，仍可手动选择。')
    const current = guide.value
    if (ticket !== sequence || !current) return
    if (result.resource_id !== target.resource_id || result.sha256 !== target.sha256 || result.outcome?.requested !== (target.outcome_type || 'unspecified')
      || result.recommendation?.subject !== subject || result.recommendation.focus !== focus) throw new Error('章节推荐与当前写作主题不一致。')
    const ids = result.recommendation.items.map(item => item.citation_id)
    if (ids.length > 3 || new Set(ids).size !== ids.length || ids.some(id => !current.sections.some(row => row.citation_id === id))) {
      throw new Error('推荐章节与当前论文版本不一致。')
    }
    guide.value = { ...current, recommendation: result.recommendation }
  } catch (failure) {
    if (ticket === sequence) recommendationError.value = failure instanceof Error ? failure.message : '章节推荐暂不可用，仍可手动选择。'
  } finally { if (ticket === sequence) recommendationBusy.value = false }
}
async function makeOutline() {
  const target = activeTarget.value, subject = target?.outline_subject?.trim(), ids = [...selected.value]
  if (!canOutline.value || !target || !subject || !ids.length || outlineBusy.value || draftBusy.value) return
  const ticket = ++outlineSequence
  outlineBusy.value = true; outlineError.value = ''
  try {
    const reply = await service.writingOutline(target, subject, ids)
    if (ticket !== outlineSequence) return
    if (!reply.success || !reply.data) throw new Error(reply.message || '本地提纲未整理完成。')
    const data = reply.data
    const used = [...data.chapters.flatMap(chapter => chapter.citation_ids), ...data.unassigned_ids]
    if (data.method !== 'local_template' || data.subject !== subject || data.outcome_type !== (target.outcome_type || 'unspecified')
      || data.paper.resource_id !== target.resource_id || data.paper.sha256 !== target.sha256
      || data.sources.length !== ids.length || used.length !== ids.length
      || ids.some(id => !used.includes(id) || !data.sources.some(row => row.citation_id === id))) {
      throw new Error('提纲与当前主题、论文版本或所选章节不一致。')
    }
    if (JSON.stringify(outline.value) !== JSON.stringify(data)) { outline.value = data; adopted.value = [] }
    await nextTick()
    if (ticket === outlineSequence) outlineAnchor.value?.scrollIntoView({ block: 'nearest' })
  } catch (failure) {
    if (ticket === outlineSequence) outlineError.value = failure instanceof Error ? failure.message : '本地提纲未整理完成。'
  } finally { if (ticket === outlineSequence) outlineBusy.value = false }
}
async function load() {
  const ticket = ++sequence
  resetOutline()
  activeTarget.value = null; guide.value = null; error.value = ''; loading.value = false; excerptOpen.value = false; citationId.value = ''
  draftMeta.value = null; savedKey.value = ''; draftError.value = ''; draftBusy.value = false; unavailable.value = false
  excludedSuggestions.value = 0
  sectionFocus.value = ''; recommendationBusy.value = false; recommendationError.value = ''
  expandedKinds.value = {}
  if (!visible.value) { resumeMode.value = false; return }
  loading.value = true
  try {
    const resumed = resumeMode.value ? checked(await service.outlineDraft()) : null
    if (ticket !== sequence) return
    if (resumed) { draftMeta.value = resumed; unavailable.value = resumed.unavailable }
    const restored = resumed?.draft
    const target: WritingGuideTarget | null = restored ? { resource_id: restored.outline.paper.resource_id, sha256: restored.outline.paper.sha256,
      outline_subject: restored.outline.subject, outcome_type: restored.outline.outcome_type } : resumed ? null : props.target
    if (!target) return
    const data = checked(await service.writingGuide(target), '论文写法参考暂未加载。')
    if (ticket !== sequence) return
    if (data.resource_id !== target.resource_id || data.sha256 !== target.sha256) throw new Error('论文或版本与当前选择不一致，请刷新后重试。')
    if (data.outcome && data.outcome.requested !== (target.outcome_type || 'unspecified')) throw new Error('成果形式与本次选择不一致，请重试。')
    activeTarget.value = target; guide.value = data
    if (restored) {
      const ids = restored.outline.sources.map(row => row.citation_id)
      if (restored.schema_version !== 1 || data.status !== 'ready' || ids.some(id => !data.sections.some(row => row.citation_id === id))) {
        guide.value = null; unavailable.value = true; return
      }
      selected.value = ids; outline.value = restored.outline; adopted.value = restored.adopted
      savedKey.value = draftKey(restored.outline, restored.adopted)
      excludedSuggestions.value = resumed?.excluded_suggestions || 0
      await nextTick()
      if (ticket === sequence) outlineAnchor.value?.scrollIntoView({ block: 'start' })
    } else if (canOutline.value && !resumeMode.value) {
      sectionFocus.value = target.section_focus?.trim() || ''
      void loadRecommendations()
    }
  } catch (failure) {
    if (ticket === sequence) error.value = failure instanceof Error ? failure.message : '论文写法参考暂未加载。'
  } finally { if (ticket === sequence) loading.value = false }
}
function checked<T>(reply: { success: boolean; data?: T; message?: string }, fallback = '提纲草稿暂不可用。'): T {
  if (!reply.success || !reply.data) throw new Error(reply.message || fallback)
  return reply.data
}
function openDraft() { if (!visible.value) { resumeMode.value = true; visible.value = true } }
defineExpose({ openDraft })
async function confirmDraft(message: string, label: string) {
  try { await ElMessageBox.confirm(message, '提纲草稿', { confirmButtonText: label, cancelButtonText: '取消', type: 'warning' }); return true }
  catch { return false }
}
async function editDraft(operation: (ticket: number) => Promise<void>) {
  if (draftBusy.value || outlineBusy.value) return
  const ticket = sequence
  draftBusy.value = true; draftError.value = ''
  try { await operation(ticket) }
  catch (failure) { if (ticket === sequence) draftError.value = failure instanceof Error ? failure.message : '提纲草稿操作未完成。' }
  finally { if (ticket === sequence) draftBusy.value = false }
}
async function saveDraft() {
  const data = outline.value, items = adopted.value
  if (!data || draftSaved.value) return
  await editDraft(async ticket => {
    const meta = draftMeta.value ?? checked(await service.outlineDraftMeta())
    if (ticket !== sequence) return
    if (meta.saved_at && !savedKey.value && !await confirmDraft('当前账号只保留一份提纲草稿。保存这份提纲会替换原草稿。', '替换草稿')) return
    if (ticket !== sequence) return
    const saved = checked(await service.saveOutlineDraft(meta.revision, data, items))
    if (ticket === sequence) { draftMeta.value = saved; savedKey.value = draftKey(data, items); excludedSuggestions.value = 0 }
  })
}
async function removeDraft() {
  const meta = draftMeta.value
  if (!meta?.saved_at) return
  await editDraft(async ticket => {
    if (!await confirmDraft('只删除当前账号已保存的提纲草稿，不影响写作需求和已下载文件。', '删除草稿') || ticket !== sequence) return
    const deleted = checked(await service.deleteOutlineDraft(meta.revision))
    if (ticket === sequence) { draftMeta.value = deleted; savedKey.value = ''; unavailable.value = false; excludedSuggestions.value = 0 }
  })
}
function showExcerpt(id: string) { citationId.value = id; excerptOpen.value = true }
watch(() => [props.modelValue, props.target] as const, load, { immediate: true })
onUnmounted(() => { ++sequence; ++outlineSequence })
</script>

<style scoped>
.writing-guide { min-width: 0; line-height: 1.65; font-size: 14px; overflow-wrap: anywhere; }
.guide-heading h2 { margin: 0 0 10px; font-size: 20px; line-height: 1.5; }
.guide-band { padding-block: 11px; border-top: 1px solid #e3eaed; }
.guide-band h3 { font-size: 16px; margin: 0 0 7px; }
.guide-facts { margin: 0; }
.guide-facts > div { display: grid; grid-template-columns: minmax(90px, 120px) minmax(0, 1fr); align-items: start; gap: 6px 12px; padding: 3px 0; }
.guide-facts dt, .guide-note, .guide-sections small { color: #526770; }
.guide-facts dd, .guide-note { margin: 0; }
.guide-sources, .guide-error { display: flex; align-items: flex-start; flex-wrap: wrap; gap: 6px 10px; margin-top: 7px; }
.guide-sources .el-button { margin: 0; min-width: 0; max-width: 100%; height: auto; white-space: normal; text-align: left; line-height: 1.5; }
.guide-sections { padding: 0; margin: 0; list-style: none; }
.guide-section-group + .guide-section-group { margin-top: 9px; }
.guide-section-group h4 { margin: 0; color: #435b64; font-size: 14px; }
.guide-section-toggle { margin-top: 2px; }
.guide-sections li { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; border-bottom: 1px solid #edf1f3; padding: 7px 0; gap: 4px 10px; }
.guide-sections li > div { flex: 1 1 185px; min-width: 0; }
.guide-sections small { display: block; font-size: 13px; }
.guide-sections .el-button { margin: 0; }
.guide-sections .el-checkbox { margin: 0; flex: 0 0 20px; }
.guide-recommendation-query { display: flex; flex-wrap: wrap; gap: 6px 8px; align-items: center; margin-bottom: 5px; }
.guide-recommendation-query .el-input { flex: 1 1 150px; min-width: 0; }
.guide-recommendation-query .el-button { margin: 0; }
.outline-actions { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 6px 12px; }
.outline-actions + .el-alert { margin-top: 9px; }
.outline-draft-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 8px; margin-block: 3px 9px; }
.outline-draft-actions .el-button { margin: 0; }
.guide-band > .el-alert + .el-button { margin-top: 8px; }
</style>

<template>
  <div class="advice-content">
    <AutomaticWritingReferences v-if="result.automatic_references" :references="result.automatic_references" :fields="result.fields" :used-paper-ids="usedPaperIds" />
    <ReviewedWritingReference v-if="result.reviewed_reference" :reference="result.reviewed_reference" />
    <p v-if="result.fields?.outcome_type" class="source-meta">成果形式：{{ researchOutcomeLabels[result.fields.outcome_type] }}</p>
    <p v-if="result.sources.some(source => source.content_kind === 'paper_reference')" class="source-meta">本次包含参考论文片段，论文中的写法不等同于学校强制规范。</p>
    <p v-if="!result.reviewed_reference && !result.sources.length" class="advice-scope">没有向模型提供可引用的资料片段，本次建议为通用写作建议。</p>
    <p v-else-if="!hasCitations" class="advice-scope">本次未选取原文依据，建议需结合实际资料核对。</p>
    <p v-if="!separated" class="advice-scope">旧版建议按段关联引用，未作逐字摘录校验。</p>
    <section v-if="separated && evidence.length && !result.reviewed_reference" class="evidence-section" aria-label="原文依据">
      <h4 class="advice-section-title">原文摘录</h4>
      <p class="source-meta">摘录文字与本次资料片段一致；模型建议的含义仍需核对。</p>
      <ol class="evidence-list"><li v-for="(item, index) in evidence" :key="item.id"><div class="evidence-title"><strong>摘录 {{ index + 1 }} · {{ sourceLabel(item.citation_id) === '论文片段' ? '参考论文' : '学校资料' }}</strong><el-button text :icon="View" @click="showSource(item.citation_id)">查看原片段</el-button></div><blockquote>{{ item.quote }}</blockquote><p class="source-meta">{{ sourceFor(item.citation_id)?.title }} · {{ sourceFor(item.citation_id)?.section }}</p></li></ol>
    </section>
    <h4 class="advice-section-title">建议章节</h4>
    <section v-if="result.work_placements" class="work-map" aria-label="已完成工作的章节安排">
      <strong>已完成工作的章节安排</strong>
      <dl><div v-for="row in result.work_placements.mapped" :key="row.work">
        <dt>{{ row.work }}</dt><dd>{{ row.path.join('.') }} {{ placementTitle(result, row.path) }}</dd>
      </div></dl>
      <p v-for="item in result.work_placements.needs_review" :key="item" class="source-meta">需核对位置：{{ item }}</p>
    </section>
    <p v-if="separated" class="source-meta">关联摘录仅作参考线索，不代表原文证实整条建议。</p>
    <ol class="outline-list" :class="{ 'numbered-outline': result.advice.schema_version === 3 }">
      <li v-for="(chapter, index) in result.advice.outline" :key="index">
        <div class="chapter-heading">
          <h4>{{ chapter.children ? `${index + 1} ` : '' }}{{ chapter.title }}</h4>
          <span>{{ outlineCompletionLabel(result, index) || (separated ? '模型建议' : chapter.citation_ids.length ? '参考原文' : '通用组织建议') }}</span>
        </div>
        <ol v-if="chapter.children" class="outline-sections">
          <li v-for="(section, j) in chapter.children" :key="section.title">
            <strong>{{ index + 1 }}.{{ j + 1 }} {{ section.title }}</strong>
            <ol>
              <li v-for="(heading, k) in section.children" :key="heading.title">{{ index + 1 }}.{{ j + 1 }}.{{ k + 1 }} {{ heading.title }}</li>
            </ol>
          </li>
        </ol>
        <ul><li v-for="(point, i) in chapter.points" :key="i">{{ point }}</li></ul>
        <div v-if="separated && chapter.evidence_ids?.length" class="advice-citations"><span>参考线索</span><el-button v-for="id in chapter.evidence_ids" :key="id" text :icon="View" @click="showEvidence(id)">摘录 {{ evidenceNumber(id) }}</el-button></div>
        <div v-if="chapter.citation_ids.length" class="advice-citations"><el-button v-for="id in chapter.citation_ids" :key="id" text :icon="View" @click="showSource(id)">{{ sourceLabel(id) }} {{ sourceNumber(id) }}</el-button></div>
      </li>
    </ol>
    <template v-if="result.advice.suggestions.length"><h4 class="advice-section-title">写作要点</h4><ul class="suggestion-list"><li v-for="(suggestion, index) in result.advice.suggestions" :key="index"><p>{{ suggestion.text }}</p><span>{{ separated ? '模型建议' : suggestion.citation_ids.length ? '参考原文' : '通用建议' }}</span><div v-if="separated && suggestion.evidence_ids?.length" class="advice-citations"><span>参考线索</span><el-button v-for="id in suggestion.evidence_ids" :key="id" text :icon="View" @click="showEvidence(id)">摘录 {{ evidenceNumber(id) }}</el-button></div><div v-if="suggestion.citation_ids.length" class="advice-citations"><el-button v-for="id in suggestion.citation_ids" :key="id" text :icon="View" @click="showSource(id)">{{ sourceLabel(id) }} {{ sourceNumber(id) }}</el-button></div></li></ul></template>
    <template v-if="result.advice.questions.length"><h4 class="advice-section-title">待明确的问题</h4><ul class="question-list"><li v-for="question in result.advice.questions" :key="question">{{ question }}</li></ul></template>
    <div v-if="result.sources.length" class="advice-sources"><h4 class="advice-section-title">{{ hasCitations ? '本次参考资料' : '本次提供的资料' }}</h4><details v-for="(source, index) in result.sources" :key="source.citation_id"><summary>{{ index + 1 }}. {{ source.title }} · {{ source.section }}</summary><p class="source-meta">{{ sourceLabel(source.citation_id) }} · {{ source.source }}<template v-if="source.version"> · {{ source.version }}</template> · {{ source.scope }}</p><p class="source-excerpt">{{ source.excerpt }}</p><span v-if="source.excerpt_truncated" class="source-meta">{{ historical ? '保存时为截取片段' : '当前为截取片段' }}</span><div class="advice-citations"><code>[{{ source.citation_id }}]</code><el-button text :icon="View" @click="showSource(source.citation_id)">{{ historical ? '查看引用快照' : '查看完整原文' }}</el-button></div></details></div>
  </div>
  <el-dialog v-model="evidenceOpen" :title="historical ? '保存时的原文摘录' : '本次原文摘录'" class="advice-source-snapshot" width="min(680px, calc(100vw - 24px))" append-to-body>
    <template v-if="selectedEvidence"><p class="source-meta">仅表示该文字出现在所列资料片段中，不证明模型建议的含义。</p><pre>{{ selectedEvidence.quote }}</pre><p class="source-meta">{{ sourceFor(selectedEvidence.citation_id)?.title }} · {{ sourceFor(selectedEvidence.citation_id)?.section }}</p></template>
    <template #footer><el-button @click="evidenceOpen = false">关闭</el-button><el-button :icon="View" @click="openEvidenceSource">查看原片段</el-button></template>
  </el-dialog>
  <el-dialog v-model="snapshotOpen" :title="selectedSource?.content_kind === 'paper_reference' ? '保存时的论文片段' : '保存时的条款片段'" class="advice-source-snapshot" width="min(680px, calc(100vw - 24px))" append-to-body>
    <template v-if="selectedSource"><h3>{{ selectedSource.title }}</h3><p>{{ selectedSource.section }}</p><p class="source-meta">{{ selectedSource.source }} · {{ selectedSource.version }}</p><pre>{{ selectedSource.excerpt }}</pre><p v-if="selectedSource.excerpt_truncated" class="source-meta">保存时为截取片段，未展示的内容不包含在本次快照中。</p><code class="snapshot-hash">SHA-256：{{ selectedSource.sha256 }}</code></template>
    <template #footer><el-button @click="snapshotOpen = false">关闭</el-button><el-button :icon="View" @click="openOriginal">查询完整原文</el-button></template>
  </el-dialog>
  <KnowledgeExcerpt v-model="excerptOpen" :citation-id="excerptId" :expected-sha256="selectedSource?.sha256" />
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { View } from '@element-plus/icons-vue'
import { researchOutcomeLabels, type WritingAdviceResult } from '@/api/writingRequirementsService'
import { adviceHasCitations, outlineCompletionLabel, placementTitle } from '@/api/writingAdviceUi'
import KnowledgeExcerpt from './KnowledgeExcerpt.vue'
import ReviewedWritingReference from './ReviewedWritingReference.vue'
import AutomaticWritingReferences from './AutomaticWritingReferences.vue'
const props = defineProps<{ result: WritingAdviceResult; historical?: boolean }>()
const hasCitations = computed(() => adviceHasCitations(props.result))
const separated = computed(() => props.result.advice.schema_version != null)
const evidence = computed(() => props.result.advice.evidence || [])
const usedPaperIds = computed(() => {
  const advice = props.result.advice
  const links = new Set([...advice.outline, ...advice.suggestions].flatMap(row => row.evidence_ids || []))
  const citations = new Set(evidence.value.filter(row => links.has(row.id)).map(row => row.citation_id))
  return props.result.sources.filter(source => source.content_kind === 'paper_reference' && citations.has(source.citation_id)).map(source => source.resource_id)
})
const evidenceId = ref(''), evidenceOpen = ref(false)
const selectedEvidence = computed(() => evidence.value.find(row => row.id === evidenceId.value))
function evidenceNumber(id: string) { return evidence.value.findIndex(row => row.id === id) + 1 }
function showEvidence(id: string) { evidenceId.value = id; evidenceOpen.value = true }
function sourceFor(id: string) { return props.result.sources.find(row => row.citation_id === id) }
function openEvidenceSource() { if (selectedEvidence.value) { evidenceOpen.value = false; showSource(selectedEvidence.value.citation_id) } }
const selectedId = ref(''), snapshotOpen = ref(false), excerptOpen = ref(false), excerptId = ref('')
const selectedSource = computed(() => props.result.sources.find(source => source.citation_id === selectedId.value))
function sourceNumber(id: string) { return props.result.sources.findIndex(source => source.citation_id === id) + 1 }
function sourceLabel(id: string) { return props.result.sources.find(source => source.citation_id === id)?.content_kind === 'paper_reference' ? '论文片段' : '条款' }
function showSource(id: string) { selectedId.value = id; if (props.historical) snapshotOpen.value = true; else openOriginal() }
function openOriginal() { if (selectedSource.value) { excerptId.value = selectedSource.value.citation_id; excerptOpen.value = true } }
</script>

<style scoped>
.evidence-list { padding: 0; list-style: none; }.evidence-list > li { border-bottom: 1px solid #e5ebed; padding: 12px 0; }.evidence-title { display: flex; gap: 10px; justify-content: space-between; align-items: center; flex-wrap: wrap; }.evidence-title strong { font-size: 12px; font-weight: 500; color: #486b60; }.evidence-title .el-button { font-size: 11px; }.evidence-list blockquote { margin: 12px 0; padding-left: 12px; border-left: 2px solid #ceded7; white-space: pre-wrap; overflow-wrap: anywhere; font-size: 12px; line-height: 1.9; }.advice-citations > span { font-size: 11px; color: #81928a; }
.advice-content { min-width: 0; }.advice-summary { font-size: 13px; line-height: 1.9; color: #556771; white-space: pre-wrap; overflow-wrap: anywhere; }.advice-section-title { font-size: 13px; font-weight: 600; margin: 26px 0 15px; }.outline-list, .suggestion-list, .question-list { padding-left: 20px; margin: 0; }.outline-list > li { padding: 16px 0; border-bottom: 1px solid #edf0f2; font-size: 12px; color: #637780; }.chapter-heading { display: flex; justify-content: space-between; gap: 12px; align-items: flex-start; }.chapter-heading h4 { font-size: 13px; line-height: 1.8; margin: 0; font-weight: 500; color: #425965; overflow-wrap: anywhere; }.chapter-heading > span { color: #87998f; font-size: 10px; flex-shrink: 0; padding-top: 4px; }.outline-list ul { padding-left: 17px; margin: 10px 0 0; }.outline-list ul li, .question-list li { font-size: 12px; line-height: 1.9; margin: 5px 0; overflow-wrap: anywhere; }.suggestion-list > li { margin: 12px 0; }.suggestion-list p { font-size: 12px; line-height: 1.9; margin: 0; overflow-wrap: anywhere; }.suggestion-list > li > span { color: #87998f; font-size: 10px; }.advice-citations { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-top: 6px; }.advice-citations .el-button { font-size: 11px; margin: 0; padding: 4px 0; }.advice-citations code { font-size: 10px; color: #98a4ab; }.advice-sources { border-top: 1px solid #edf0f2; margin-top: 22px; }.advice-sources details { padding: 12px 0; border-bottom: 1px solid #edf0f2; }.advice-sources summary { font-size: 12px; color: #5f7b70; line-height: 1.8; cursor: pointer; overflow-wrap: anywhere; }.source-meta { font-size: 11px; color: #88969e; line-height: 1.8; overflow-wrap: anywhere; }.source-excerpt { white-space: pre-wrap; font-size: 12px; line-height: 1.9; color: #6b7b85; overflow-wrap: anywhere; }.advice-scope { font-size: 12px; color: #927d54; line-height: 1.9; overflow-wrap: anywhere; }.advice-source-snapshot h3 { font-size: 16px; overflow-wrap: anywhere; }.advice-source-snapshot pre { white-space: pre-wrap; overflow-wrap: anywhere; font-family: inherit; font-size: 13px; line-height: 1.9; }.snapshot-hash { display: block; font-size: 11px; overflow-wrap: anywhere; color: #899aa2; }
@media (max-width: 600px) { .chapter-heading { flex-wrap: wrap; gap: 3px; }.chapter-heading > span { padding: 0; } }
.advice-summary, .evidence-list blockquote, .outline-list ul li, .question-list li, .suggestion-list p, .source-excerpt { font-size: 15px; line-height: 1.65; }
.advice-section-title { font-size: 16px; margin: 16px 0 8px; }
.chapter-heading h4, .advice-sources summary, .evidence-title strong { font-size: 15px; }
.source-meta, .advice-scope, .advice-citations > span { font-size: 13px; }
.outline-list > li { padding-block: 9px; }.outline-list ul { margin-top: 4px; }
.numbered-outline { list-style: none; padding: 0; }
.work-map { margin: 8px 0; padding-block: 8px; border-block: 1px solid #dde6e4; font-size: 14px; }
.work-map dl { margin: 4px 0; }
.work-map dl > div { display: grid; grid-template-columns: minmax(80px, 1fr) 2fr; gap: 12px; padding-block: 3px; overflow-wrap: anywhere; }
.work-map dd { margin: 0; color: #405b56; }
.outline-sections, .outline-sections ol { list-style: none; padding-left: 14px; margin: 4px 0 8px; font-size: 14px; line-height: 1.7; overflow-wrap: anywhere; }
.outline-sections strong { color: #425965; }
.evidence-list > li { padding-block: 8px; }.evidence-list blockquote { margin-block: 6px; }
</style>

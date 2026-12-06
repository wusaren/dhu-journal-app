<template>
  <div ref="content" class="advice-content">
    <AutomaticWritingReferences v-if="result.automatic_references" :references="result.automatic_references" :fields="result.fields" />
    <ReviewedWritingReference v-if="result.reviewed_reference" :reference="result.reviewed_reference" :fields="result.fields" structure />
    <p v-if="!result.reviewed_reference && !result.sources.length" class="advice-scope">{{ result.reference_structures?.length ? '本次参考了论文目录，无可引用的正文摘录。' : '本次无可引用的论文片段，以下为通用结构建议。' }}</p>
    <p v-else-if="!hasCitations" class="advice-scope">本次未选取原文依据，建议需结合实际资料核对。</p>
    <p v-if="!separated" class="advice-scope">旧版建议按段关联引用，未作逐字摘录校验。</p>
    <h4 class="advice-section-title">建议章节</h4>
    <section v-if="result.work_placements" class="work-map" aria-label="研究内容的章节安排">
      <strong>研究内容的章节安排</strong>
      <dl><div v-for="row in result.work_placements.mapped" :key="row.work">
        <dt>{{ row.work }}</dt><dd>{{ row.path.join('.') }} {{ placementTitle(result, row.path) }}</dd>
      </div></dl>
      <p v-for="item in result.work_placements.needs_review" :key="item" class="source-meta">需核对位置：{{ item }}</p>
    </section>
    <ol class="outline-list" :class="{ 'numbered-outline': result.advice.schema_version === 3 }">
      <li v-for="(chapter, index) in result.advice.outline" :key="index">
        <div class="chapter-heading">
          <h4 :data-advice-chapter="index + 1" tabindex="-1">{{ chapter.children ? `${index + 1} ` : '' }}{{ chapter.title }}</h4>
          <span v-if="outlineCompletionLabel(result, index)">{{ outlineCompletionLabel(result, index) }}</span>
          <span v-else-if="!separated">{{ chapter.citation_ids.length ? '参考原文' : '通用组织建议' }}</span>
        </div>
        <ol v-if="chapter.children" class="outline-sections">
          <li v-for="(section, j) in chapter.children" :key="section.title">
            <strong>{{ index + 1 }}.{{ j + 1 }} {{ section.title }}</strong>
            <ol v-if="section.children.length">
              <li v-for="(heading, k) in section.children" :key="heading.title">{{ index + 1 }}.{{ j + 1 }}.{{ k + 1 }} {{ heading.title }}</li>
            </ol>
          </li>
        </ol>
        <ul><li v-for="(point, i) in chapter.points" :key="i">{{ point }}</li></ul>
        <div v-if="chapterPassages[index]?.length" class="advice-citations">
          <el-button text :icon="View" @click="showChapter(index)">查看引用原文</el-button>
        </div>
      </li>
    </ol>
    <section v-if="scaleRows.length" aria-label="篇幅与参考文献">
      <h4 class="advice-section-title">篇幅与参考文献</h4>
      <div v-for="row in scaleRows" :key="row.label" class="scale-row">
        <strong v-if="scaleRows.length > 1">{{ row.label }}</strong>
        <p>{{ row.example }}</p>
      </div>
    </section>
    <template v-if="result.advice.suggestions.length"><h4 class="advice-section-title">写作要点</h4><ul class="suggestion-list"><li v-for="(suggestion, index) in result.advice.suggestions" :key="index"><p>{{ suggestion.text }}</p></li></ul></template>
  </div>
  <el-dialog v-model="evidenceOpen" :title="historical ? '保存时的原文摘录' : '本次原文摘录'" class="advice-source-snapshot" width="min(680px, calc(100vw - 24px))" append-to-body>
    <p v-if="result.advice.outline[selectedChapter]" class="passage-chapter">第{{ selectedChapter + 1 }}章 · {{ result.advice.outline[selectedChapter]?.title }}</p>
    <p v-if="!separated" class="source-meta">旧版建议保存的是关联片段，不是逐字摘录。</p>
    <article v-for="row in chapterPassages[selectedChapter]" :key="row.id" class="chapter-passage">
      <strong>{{ row.source.title }}</strong><p class="source-meta">{{ row.source.section }}</p>
      <pre>{{ row.text }}</pre><el-button text :icon="View" @click="openEvidenceSource(row.source.citation_id)">查看原片段</el-button>
    </article>
    <template #footer><el-button @click="evidenceOpen = false">关闭</el-button></template>
  </el-dialog>
  <el-dialog v-model="snapshotOpen" :title="selectedSource?.content_kind === 'paper_reference' ? '保存时的论文片段' : '保存时的条款片段'" class="advice-source-snapshot" width="min(680px, calc(100vw - 24px))" append-to-body>
    <template v-if="selectedSource"><h3>{{ selectedSource.title }}</h3><p>{{ selectedSource.section }}</p><p class="source-meta">{{ selectedSource.source }} · {{ selectedSource.version }}</p><pre>{{ selectedSource.excerpt }}</pre><p v-if="selectedSource.excerpt_truncated" class="source-meta">保存时为截取片段，未展示的内容不包含在本次快照中。</p><code class="snapshot-hash">SHA-256：{{ selectedSource.sha256 }}</code></template>
    <template #footer><el-button @click="snapshotOpen = false">关闭</el-button><el-button :icon="View" @click="openOriginal">查询完整原文</el-button></template>
  </el-dialog>
  <KnowledgeExcerpt v-model="excerptOpen" :citation-id="excerptId" :expected-sha256="selectedSource?.sha256" :expected-resource-id="selectedSource?.resource_id" />
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { View } from '@element-plus/icons-vue'
import type { WritingAdviceResult } from '@/api/writingRequirementsService'
import { adviceHasCitations, cohortScaleLines, linkedWritingPassages, outlineCompletionLabel, placementTitle } from '@/api/writingAdviceUi'
import KnowledgeExcerpt from './KnowledgeExcerpt.vue'
import ReviewedWritingReference from './ReviewedWritingReference.vue'
import AutomaticWritingReferences from './AutomaticWritingReferences.vue'
const props = defineProps<{ result: WritingAdviceResult; historical?: boolean }>()
const hasCitations = computed(() => adviceHasCitations(props.result))
const separated = computed(() => props.result.advice.schema_version != null)
const scaleRows = computed(() => cohortScaleLines(props.result))
const chapterPassages = computed(() => props.result.advice.outline.map(chapter => linkedWritingPassages(props.result, chapter)))
const selectedChapter = ref(-1), evidenceOpen = ref(false)
const content = ref<HTMLElement>()
function navigateChapter(version: string, number: number) {
  if (props.result.generation_id !== version || !Number.isInteger(number) || !props.result.advice.outline[number - 1]) return false
  const heading = content.value?.querySelector<HTMLElement>(`[data-advice-chapter="${number}"]`)
  if (!heading) return false
  heading.focus({ preventScroll: true })
  heading.scrollIntoView({ block: 'center', behavior: 'instant' })
  if (chapterPassages.value[number - 1]?.length) showChapter(number - 1)
  return true
}
defineExpose({ navigateChapter })
function showChapter(index: number) { selectedChapter.value = index; evidenceOpen.value = true }
function openEvidenceSource(id: string) { evidenceOpen.value = false; showSource(id) }
const selectedId = ref(''), snapshotOpen = ref(false), excerptOpen = ref(false), excerptId = ref('')
const selectedSource = computed(() => props.result.sources.find(source => source.citation_id === selectedId.value))
function showSource(id: string) { selectedId.value = id; if (props.historical) snapshotOpen.value = true; else openOriginal() }
function openOriginal() { if (selectedSource.value) { excerptId.value = selectedSource.value.citation_id; excerptOpen.value = true } }
</script>

<style scoped>
.chapter-heading h4:focus { outline: 2px solid #97606c; outline-offset: 3px; }
.passage-chapter { margin: 0 0 14px; font-weight: 600; }
.chapter-passage + .chapter-passage { border-top: 1px solid #e5ebed; margin-top: 14px; padding-top: 14px; }
.evidence-list { padding: 0; list-style: none; }.evidence-list > li { border-bottom: 1px solid #e5ebed; padding: 12px 0; }.evidence-title { display: flex; gap: 10px; justify-content: space-between; align-items: center; flex-wrap: wrap; }.evidence-title strong { font-size: 12px; font-weight: 500; color: #486b60; }.evidence-title .el-button { font-size: 11px; }.evidence-list blockquote { margin: 12px 0; padding-left: 12px; border-left: 2px solid #ceded7; white-space: pre-wrap; overflow-wrap: anywhere; font-size: 12px; line-height: 1.9; }.advice-citations > span { font-size: 11px; color: #81928a; }
.advice-content { min-width: 0; }.advice-summary { font-size: 13px; line-height: 1.9; color: #556771; white-space: pre-wrap; overflow-wrap: anywhere; }.advice-section-title { font-size: 13px; font-weight: 600; margin: 26px 0 15px; }.outline-list, .suggestion-list, .question-list { padding-left: 20px; margin: 0; }.outline-list > li { padding: 16px 0; border-bottom: 1px solid #edf0f2; font-size: 12px; color: #637780; }.chapter-heading { display: flex; justify-content: space-between; gap: 12px; align-items: flex-start; }.chapter-heading h4 { font-size: 13px; line-height: 1.8; margin: 0; font-weight: 500; color: #425965; overflow-wrap: anywhere; }.chapter-heading > span { color: #87998f; font-size: 10px; flex-shrink: 0; padding-top: 4px; }.outline-list ul { padding-left: 17px; margin: 10px 0 0; }.outline-list ul li, .question-list li { font-size: 12px; line-height: 1.9; margin: 5px 0; overflow-wrap: anywhere; }.suggestion-list > li { margin: 12px 0; }.suggestion-list p { font-size: 12px; line-height: 1.9; margin: 0; overflow-wrap: anywhere; }.suggestion-list > li > span { color: #87998f; font-size: 10px; }.advice-citations { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-top: 6px; }.advice-citations .el-button { font-size: 11px; margin: 0; padding: 4px 0; }.advice-citations code { font-size: 10px; color: #98a4ab; }.advice-sources { border-top: 1px solid #edf0f2; margin-top: 22px; }.advice-sources details { padding: 12px 0; border-bottom: 1px solid #edf0f2; }.advice-sources summary { font-size: 12px; color: #5f7b70; line-height: 1.8; cursor: pointer; overflow-wrap: anywhere; }.source-meta { font-size: 11px; color: #88969e; line-height: 1.8; overflow-wrap: anywhere; }.source-excerpt { white-space: pre-wrap; font-size: 12px; line-height: 1.9; color: #6b7b85; overflow-wrap: anywhere; }.advice-scope { font-size: 12px; color: #927d54; line-height: 1.9; overflow-wrap: anywhere; }.advice-source-snapshot h3 { font-size: 16px; overflow-wrap: anywhere; }.advice-source-snapshot pre { white-space: pre-wrap; overflow-wrap: anywhere; font-family: inherit; font-size: 13px; line-height: 1.9; }.snapshot-hash { display: block; font-size: 11px; overflow-wrap: anywhere; color: #899aa2; }
@media (max-width: 600px) { .chapter-heading { flex-wrap: wrap; gap: 3px; }.chapter-heading > span { padding: 0; } }
.advice-summary, .evidence-list blockquote, .outline-list ul li, .question-list li, .suggestion-list p, .source-excerpt { font-size: 15px; line-height: 1.65; }
.advice-section-title { font-size: 16px; margin: 16px 0 8px; }
.chapter-heading h4 { font-size: 16px; font-weight: 700; color: #303d46; }
.advice-sources summary, .evidence-title strong { font-size: 15px; }
.source-meta, .advice-scope, .advice-citations > span { font-size: 13px; }
.outline-list > li { padding-block: 9px; }.outline-list ul { margin-top: 4px; }
.numbered-outline { list-style: none; padding: 0; }
.work-map { margin: 8px 0; padding-block: 8px; border-block: 1px solid #dde6e4; font-size: 14px; }
.work-map dl { margin: 4px 0; }
.work-map dl > div { display: grid; grid-template-columns: minmax(80px, 1fr) 2fr; gap: 12px; padding-block: 3px; overflow-wrap: anywhere; }
.work-map dd { margin: 0; color: #405b56; }
.scale-row { font-size: 15px; line-height: 1.65; }
.scale-row p { margin: 3px 0; }
.outline-sections, .outline-sections ol { list-style: none; padding-left: 14px; margin: 4px 0 8px; font-size: 14px; line-height: 1.7; overflow-wrap: anywhere; }
.outline-sections strong { color: #425965; font-weight: 500; }
.evidence-list > li { padding-block: 8px; }.evidence-list blockquote { margin-block: 6px; }
.advice-citations .el-button { max-width: 100%; height: auto; white-space: normal; text-align: left; }
.advice-citations .el-button :deep(span) { min-width: 0; overflow-wrap: anywhere; }
</style>

<template>
  <div class="advice-content">
    <p class="advice-summary">{{ result.advice.summary }}</p>
    <p v-if="!result.sources.length" class="advice-scope">未检索到可引用规范，本次为通用写作建议。</p>
    <p v-else-if="!hasCitations" class="advice-scope">本次建议未引用规范条款，内容为通用写作建议。</p>
    <h4 class="advice-section-title">建议章节</h4>
    <ol class="outline-list"><li v-for="(chapter, index) in result.advice.outline" :key="index"><div class="chapter-heading"><h4>{{ chapter.title }}</h4><span>{{ chapter.citation_ids.length ? '参考条款' : '通用组织建议' }}</span></div><ul><li v-for="(point, i) in chapter.points" :key="i">{{ point }}</li></ul><div v-if="chapter.citation_ids.length" class="advice-citations"><el-button v-for="id in chapter.citation_ids" :key="id" text :icon="View" @click="showSource(id)">条款 {{ sourceNumber(id) }}</el-button></div></li></ol>
    <template v-if="result.advice.suggestions.length"><h4 class="advice-section-title">写作要点</h4><ul class="suggestion-list"><li v-for="(suggestion, index) in result.advice.suggestions" :key="index"><p>{{ suggestion.text }}</p><span>{{ suggestion.citation_ids.length ? '参考条款' : '通用建议' }}</span><div v-if="suggestion.citation_ids.length" class="advice-citations"><el-button v-for="id in suggestion.citation_ids" :key="id" text :icon="View" @click="showSource(id)">条款 {{ sourceNumber(id) }}</el-button></div></li></ul></template>
    <template v-if="result.advice.questions.length"><h4 class="advice-section-title">待明确的问题</h4><ul class="question-list"><li v-for="question in result.advice.questions" :key="question">{{ question }}</li></ul></template>
    <div v-if="result.sources.length" class="advice-sources"><h4 class="advice-section-title">{{ hasCitations ? '本次参考条款' : '本次提供的资料' }}</h4><details v-for="(source, index) in result.sources" :key="source.citation_id"><summary>{{ index + 1 }}. {{ source.title }} · {{ source.section }}</summary><p class="source-meta">{{ source.source }}<template v-if="source.version"> · {{ source.version }}</template></p><p class="source-excerpt">{{ source.excerpt }}</p><span v-if="source.excerpt_truncated" class="source-meta">{{ historical ? '保存时为截取片段' : '当前为截取片段' }}</span><div class="advice-citations"><code>[{{ source.citation_id }}]</code><el-button text :icon="View" @click="showSource(source.citation_id)">{{ historical ? '查看条款快照' : '查看完整条款' }}</el-button></div></details></div>
  </div>
  <el-dialog v-model="snapshotOpen" title="保存时的条款片段" class="advice-source-snapshot" width="min(680px, calc(100vw - 24px))" append-to-body>
    <template v-if="selectedSource"><h3>{{ selectedSource.title }}</h3><p>{{ selectedSource.section }}</p><p class="source-meta">{{ selectedSource.source }} · {{ selectedSource.version }}</p><pre>{{ selectedSource.excerpt }}</pre><p v-if="selectedSource.excerpt_truncated" class="source-meta">保存时为截取片段，未展示的内容不包含在本次快照中。</p><code class="snapshot-hash">SHA-256：{{ selectedSource.sha256 }}</code></template>
    <template #footer><el-button @click="snapshotOpen = false">关闭</el-button><el-button :icon="View" @click="openOriginal">查询完整原文</el-button></template>
  </el-dialog>
  <KnowledgeExcerpt v-model="excerptOpen" :citation-id="excerptId" :expected-sha256="selectedSource?.sha256" />
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { View } from '@element-plus/icons-vue'
import type { WritingAdviceResult } from '@/api/writingRequirementsService'
import { adviceHasCitations } from '@/api/writingAdviceUi'
import KnowledgeExcerpt from './KnowledgeExcerpt.vue'
const props = defineProps<{ result: WritingAdviceResult; historical?: boolean }>()
const hasCitations = computed(() => adviceHasCitations(props.result))
const selectedId = ref(''), snapshotOpen = ref(false), excerptOpen = ref(false), excerptId = ref('')
const selectedSource = computed(() => props.result.sources.find(source => source.citation_id === selectedId.value))
function sourceNumber(id: string) { return props.result.sources.findIndex(source => source.citation_id === id) + 1 }
function showSource(id: string) { selectedId.value = id; if (props.historical) snapshotOpen.value = true; else openOriginal() }
function openOriginal() { if (selectedSource.value) { excerptId.value = selectedSource.value.citation_id; excerptOpen.value = true } }
</script>

<style scoped>
.advice-content { min-width: 0; }.advice-summary { font-size: 13px; line-height: 1.9; color: #556771; white-space: pre-wrap; overflow-wrap: anywhere; }.advice-section-title { font-size: 13px; font-weight: 600; margin: 26px 0 15px; }.outline-list, .suggestion-list, .question-list { padding-left: 20px; margin: 0; }.outline-list > li { padding: 16px 0; border-bottom: 1px solid #edf0f2; font-size: 12px; color: #637780; }.chapter-heading { display: flex; justify-content: space-between; gap: 12px; align-items: flex-start; }.chapter-heading h4 { font-size: 13px; line-height: 1.8; margin: 0; font-weight: 500; color: #425965; overflow-wrap: anywhere; }.chapter-heading > span { color: #87998f; font-size: 10px; flex-shrink: 0; padding-top: 4px; }.outline-list ul { padding-left: 17px; margin: 10px 0 0; }.outline-list ul li, .question-list li { font-size: 12px; line-height: 1.9; margin: 5px 0; overflow-wrap: anywhere; }.suggestion-list > li { margin: 12px 0; }.suggestion-list p { font-size: 12px; line-height: 1.9; margin: 0; overflow-wrap: anywhere; }.suggestion-list > li > span { color: #87998f; font-size: 10px; }.advice-citations { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-top: 6px; }.advice-citations .el-button { font-size: 11px; margin: 0; padding: 4px 0; }.advice-citations code { font-size: 10px; color: #98a4ab; }.advice-sources { border-top: 1px solid #edf0f2; margin-top: 22px; }.advice-sources details { padding: 12px 0; border-bottom: 1px solid #edf0f2; }.advice-sources summary { font-size: 12px; color: #5f7b70; line-height: 1.8; cursor: pointer; overflow-wrap: anywhere; }.source-meta { font-size: 11px; color: #88969e; line-height: 1.8; overflow-wrap: anywhere; }.source-excerpt { white-space: pre-wrap; font-size: 12px; line-height: 1.9; color: #6b7b85; overflow-wrap: anywhere; }.advice-scope { font-size: 12px; color: #927d54; line-height: 1.9; overflow-wrap: anywhere; }.advice-source-snapshot h3 { font-size: 16px; overflow-wrap: anywhere; }.advice-source-snapshot pre { white-space: pre-wrap; overflow-wrap: anywhere; font-family: inherit; font-size: 13px; line-height: 1.9; }.snapshot-hash { display: block; font-size: 11px; overflow-wrap: anywhere; color: #899aa2; }
@media (max-width: 600px) { .chapter-heading { flex-wrap: wrap; gap: 3px; }.chapter-heading > span { padding: 0; } }
</style>

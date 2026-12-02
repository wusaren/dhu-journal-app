<template>
  <section class="writing-matches" aria-label="写作参考资料匹配">
    <header class="match-heading"><div><h3>参考资料匹配</h3><span>{{ semanticConsent ? '智能匹配 + 本地检索' : '本地关键词检索' }}</span></div><el-button :icon="Search" :loading="loading" :disabled="disabled || !hasInput" @click="run()">匹配参考资料</el-button></header>
    <div v-if="stale" class="match-status" role="status">{{ hasInput ? '需求或匹配方式已修改，请重新匹配。' : '需求已清空，原匹配结果已隐藏。' }}</div>
    <div v-else-if="error" class="match-error" role="alert"><span>{{ error }}</span><el-button text :icon="Refresh" :disabled="disabled" @click="run()">重试</el-button></div>
    <div v-else-if="loading" class="match-loading" role="status" aria-label="正在匹配参考资料"><el-skeleton :rows="4" animated /></div>
    <template v-else-if="data">
      <div v-if="data.status === 'needs_details'" class="match-empty">请补充更具体的主题、专业或写作需求。</div>
      <div v-else-if="data.status === 'no_match'" class="match-empty">{{ data.available_sources ? '暂未找到与当前需求相关的资料。' : '当前账号暂无可用于匹配的模板、规范或论文目录。' }}</div>
      <div v-else class="matched-groups">
        <div v-for="group in groups" :key="group.id" class="match-group">
          <header class="group-heading"><h4>{{ group.name }}</h4><span>{{ data.groups[group.id].total }} 份</span></header>
          <p v-if="group.id === 'papers' && data.paper_match_mode === 'discipline' && data.groups.papers.total" class="group-context">尚未指定研究主题，当前结果主要按专业匹配。</p>
          <ol v-if="data.groups[group.id].items.length" class="match-list"><li v-for="item in data.groups[group.id].items" :key="item.resource.id">
            <div class="matched-title"><el-icon><Document /></el-icon><strong>{{ item.resource.title }}</strong><small>{{ basisLabel(item) }}</small></div>
            <div class="matched-meta"><span>{{ item.resource.paper?.author ? `作者：${item.resource.paper.author}` : item.resource.kind_name }}</span><span v-if="item.resource.paper?.selection_year">{{ item.resource.paper.selection_year }} 年度</span><span v-if="item.resource.paper?.discipline">{{ item.resource.paper.discipline }}</span><span>{{ item.resource.file_type }}</span></div>
            <div class="matched-source">{{ item.resource.source }}<template v-if="item.resource.version"> · {{ item.resource.version }}</template></div>
            <ul v-if="item.reasons.length" class="reason-list"><li v-for="(reason, i) in reasonsFor(item).slice(0, 2)" :key="i"><span>{{ reason.input_label }} → {{ reason.source_label }}</span><p>{{ reason.text }}{{ reason.text_truncated ? '…' : '' }}</p><div v-if="reason.matched_terms.length" class="matched-terms"><small>命中词</small><span v-for="term in reason.matched_terms" :key="term">{{ term }}</span></div></li></ul>
            <details v-if="reasonsFor(item).length > 2" class="more-reasons"><summary>其余 {{ reasonsFor(item).length - 2 }} 条目录依据</summary><ul class="reason-list"><li v-for="(reason, i) in reasonsFor(item).slice(2)" :key="i"><span>{{ reason.input_label }} → {{ reason.source_label }}</span><p>{{ reason.text }}{{ reason.text_truncated ? '…' : '' }}</p><div v-if="reason.matched_terms.length" class="matched-terms"><small>命中词</small><span v-for="term in reason.matched_terms" :key="term">{{ term }}</span></div></li></ul></details>
            <div v-for="excerpt in item.excerpts" :key="excerpt.citation_id" class="matched-excerpt"><div class="excerpt-basis">{{ excerpt.input_labels?.join('、') || '检索关键词' }} → {{ excerpt.content_kind === 'paper_reference' ? '参考论文原文' : '条款原文' }}</div><strong>{{ excerpt.section }}</strong><p>{{ excerpt.excerpt.slice(0, 240) }}{{ excerpt.excerpt.length > 240 ? '…' : '' }}</p><div><code>[{{ excerpt.citation_id }}]</code><el-button text :icon="View" @click="showExcerpt(excerpt)">{{ excerpt.content_kind === 'paper_reference' ? '查看论文片段' : '查看条款' }}</el-button></div></div>
            <div v-if="item.resource.file_type === 'CAJ'" class="catalog-only">仅匹配目录信息，未解析 CAJ 正文</div>
            <div class="matched-actions"><el-button text :icon="View" @click="emit('previewResource', item.resource)">查看详情</el-button><el-tooltip content="在新标签页查看知识库资料"><el-button tag="a" text :href="catalogLink(item)" target="_blank" rel="noopener noreferrer" :icon="TopRight">查看资料</el-button></el-tooltip><el-button tag="a" text :href="knowledgeService.downloadUrl(item.resource.id, item.resource.sha256)" target="_blank" rel="noopener noreferrer" :icon="Download">下载原件</el-button></div>
          </li></ol>
          <p v-else class="group-empty">{{ group.id === 'papers' && data.paper_match_mode === 'topic' ? '当前收录论文中暂无该研究主题或方向的匹配项。' : '暂无有明确依据的匹配资料' }}</p>
          <div v-if="data.groups[group.id].total > data.groups[group.id].page_size" class="match-pagination"><span>第 {{ data.groups[group.id].page }} 页</span><el-pagination :current-page="data.groups[group.id].page" :page-size="data.groups[group.id].page_size" :total="data.groups[group.id].total" :disabled="loading || disabled" layout="prev, next" small @current-change="changePage(group.id, $event)" /></div>
        </div>
      </div>
      <p v-if="data.clause_query_limited" class="match-status">需求较长，条款检索使用了部分关键词；目录匹配仍使用完整的主题、专业、方向和需求文本。</p>
    </template>
    <KnowledgeExcerpt v-model="excerptOpen" :citation-id="excerptId" :expected-sha256="excerptSha" :expected-resource-id="excerptResource" />
  </section>
</template>

<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { Document, Download, Refresh, Search, TopRight, View } from '@element-plus/icons-vue'
import { writingRequirementsService, writingFieldsSignature as signature, type WritingFields, type WritingMatch, type WritingMatchResult } from '@/api/writingRequirementsService'
import { knowledgeService, type KnowledgeExcerpt as Excerpt, type KnowledgeResource } from '@/api/knowledgeService'
import { knowledgeQuery } from '@/api/knowledgeCatalogUi'
import KnowledgeExcerpt from './KnowledgeExcerpt.vue'

const props = defineProps<{ fields: WritingFields; disabled: boolean; semanticConsent?: boolean }>(), router = useRouter()
const emit = defineEmits<{ previewResource: [resource: KnowledgeResource]; busy: [value: boolean] }>()
type Group = 'papers' | 'standards'
const groups = [{ id: 'standards' as const, name: '模板与规范' }, { id: 'papers' as const, name: '相关论文' }]
const hasInput = computed(() => !!(props.fields.title.trim() || props.fields.discipline.trim() || props.fields.direction.trim() || props.fields.requirements.trim()))
const data = ref<WritingMatchResult | null>(null), loading = ref(false), error = ref(''), submitted = ref('')
const matchSignature = () => JSON.stringify([signature(props.fields), !!props.semanticConsent])
const stale = computed(() => !!submitted.value && submitted.value !== matchSignature())
const pages = ref({ papers: 1, standards: 1 }), excerptOpen = ref(false), excerptId = ref('')
const excerptSha = ref(''), excerptResource = ref('')
watch(stale, value => { if (value) excerptOpen.value = false })
watch(loading, value => emit('busy', value), { flush: 'sync' })
let sequence = 0
async function run(nextPages = { papers: 1, standards: 1 }) {
  if (loading.value || props.disabled || !hasInput.value) return
  const current = ++sequence, fields = { ...props.fields }, semantic = !!props.semanticConsent
  submitted.value = matchSignature(); loading.value = true; error.value = ''; data.value = null
  pages.value = { ...nextPages }
  try {
    const response = await writingRequirementsService.matches(fields, pages.value, semantic)
    if (current !== sequence) return
    if (!response?.success || !response.data) throw new Error(response?.message || '资料暂未匹配成功，请重试。')
    data.value = response.data
    pages.value = { papers: response.data.groups.papers.page, standards: response.data.groups.standards.page }
  } catch (failure: any) { if (current === sequence) error.value = failure.message || '资料暂未匹配成功，请重试。' }
  finally { if (current === sequence) loading.value = false }
}
function changePage(group: Group, page: number) { if (!stale.value) void run({ ...pages.value, [group]: page }) }
function catalogLink(item: WritingMatch) {
  return router.resolve({ path: '/knowledge', query: knowledgeQuery({ category: item.resource.category, kind: item.resource.kind, q: item.resource.title, year: '', file_type: '', page: 1, fromWriting: true }) }).href
}
function showExcerpt(excerpt: Excerpt) { excerptId.value = excerpt.citation_id; excerptSha.value = excerpt.sha256; excerptResource.value = excerpt.resource_id; excerptOpen.value = true }
function basisLabel(item: WritingMatch) {
  if (item.match_basis === 'fulltext') return '正文匹配'
  if (item.excerpts.length) return '条款匹配'
  return ({ topic: '主题相关', discipline: '同专业目录', requirements: '需求关键词', metadata: '目录匹配', clause: '条款匹配', fulltext: '正文匹配' } as const)[item.match_basis || 'metadata']
}
function reasonsFor(item: WritingMatch) {
  const grouped = new Map<string, { reason: WritingMatch['reasons'][number]; labels: Set<string>; terms: Set<string> }>()
  for (const reason of item.reasons) {
    const key = JSON.stringify([reason.source_field, reason.text])
    const current = grouped.get(key)
    if (current) { current.labels.add(reason.input_label); for (const term of reason.matched_terms || []) current.terms.add(term) }
    else grouped.set(key, { reason, labels: new Set([reason.input_label]), terms: new Set(reason.matched_terms || []) })
  }
  return [...grouped.values()].map(({ reason, labels, terms }) => ({ ...reason, input_label: [...labels].join('、'), matched_terms: [...terms] }))
}
onUnmounted(() => { sequence++ })
</script>

<style scoped>
.matched-terms { display: flex; align-items: center; flex-wrap: wrap; gap: 5px; margin-top: 8px; }.matched-terms small { color: #8f9ca3; font-size: 10px; margin-right: 3px; }.matched-terms > span { color: #56756a; background: #eef5f1; border: 1px solid #e1eae5; padding: 2px 5px; border-radius: 3px; font-size: 10px; line-height: 1.5; max-width: 100%; overflow-wrap: anywhere; }
.writing-matches { border-top: 1px solid #e6ecef; margin-top: 30px; padding-top: 24px; min-width: 0; }.match-heading, .group-heading { display: flex; justify-content: space-between; align-items: center; gap: 12px; }.match-heading h3 { margin: 0 0 7px; font-size: 16px; font-weight: 600; }.match-heading > div > span { color: #88979f; font-size: 11px; }.match-heading > .el-button { flex-shrink: 0; }.match-status, .match-error, .match-empty { margin: 18px 0 0; font-size: 12px; line-height: 1.9; overflow-wrap: anywhere; }.match-status { color: #9a8051; }.match-empty { color: #8999a3; }.match-error { display: flex; flex-direction: column; align-items: flex-start; gap: 8px; color: #ab6567; }.match-loading { padding-top: 24px; }
.match-group { margin-top: 26px; }.group-heading { border-bottom: 1px solid #e6ecef; padding-bottom: 13px; }.group-heading h4 { font-size: 14px; font-weight: 500; margin: 0; }.group-heading > span { font-size: 12px; color: #85949d; }.match-list { margin: 0; padding: 0; list-style: none; }.match-list > li { padding: 20px 0; border-bottom: 1px solid #edf0f2; }.matched-title { display: flex; gap: 8px; align-items: flex-start; }.matched-title > .el-icon { color: #71968b; margin-top: 3px; flex-shrink: 0; }.matched-title > strong { font-size: 13px; font-weight: 500; line-height: 1.8; overflow-wrap: anywhere; flex: 1; min-width: 0; }.matched-title > small { font-size: 10px; color: #84948b; flex-shrink: 0; margin-top: 4px; }.matched-meta { display: flex; flex-wrap: wrap; gap: 8px 14px; font-size: 11px; color: #8898a1; margin: 8px 0; }.matched-source { font-size: 11px; color: #8c989e; overflow-wrap: anywhere; line-height: 1.8; }
.reason-list { padding-left: 16px; margin: 14px 0 0; color: #83948d; }.reason-list li { margin-bottom: 9px; }.reason-list span { font-size: 11px; }.reason-list p { margin: 4px 0 0; color: #647780; font-size: 12px; line-height: 1.8; overflow-wrap: anywhere; }.more-reasons { margin-top: 10px; font-size: 11px; color: #7c8f96; }.more-reasons summary { cursor: pointer; }.matched-excerpt { margin-top: 15px; padding-left: 12px; border-left: 2px solid #dbe8e2; }.matched-excerpt > strong { font-size: 12px; font-weight: 500; color: #607a70; }.matched-excerpt p { margin: 7px 0; font-size: 12px; line-height: 1.9; color: #71818b; white-space: pre-wrap; overflow-wrap: anywhere; }.matched-excerpt > div { display: flex; justify-content: space-between; align-items: center; gap: 10px; }.matched-excerpt code { font-size: 10px; color: #96a3a9; overflow-wrap: anywhere; }.matched-excerpt .el-button { font-size: 11px; }.catalog-only { margin-top: 12px; font-size: 11px; color: #9b8d71; }.matched-actions { display: flex; flex-wrap: wrap; gap: 16px; margin-top: 10px; }.matched-actions .el-button { padding: 4px 0; margin: 0; height: 27px; font-size: 12px; }.group-empty { margin: 18px 0; font-size: 12px; color: #95a1aa; }.match-pagination { display: flex; justify-content: space-between; align-items: center; font-size: 11px; color: #8c9ba3; margin-top: 14px; }
.matched-excerpt > .excerpt-basis { display: block; margin-bottom: 7px; font-size: 11px; color: #84978d; }
.group-context { margin: 13px 0 0; font-size: 11px; line-height: 1.8; color: #87969e; }
@media (max-width: 600px) { .match-heading { align-items: flex-start; flex-wrap: wrap; }.matched-title { flex-wrap: wrap; }.matched-title > strong { flex-basis: calc(100% - 30px); }.matched-title > small { margin-left: 24px; } }
</style>

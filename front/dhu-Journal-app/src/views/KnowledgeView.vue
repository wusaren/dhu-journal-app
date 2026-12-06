<template>
  <section class="knowledge-view">
    <div v-show="!paperPreview">
    <header class="knowledge-header">
      <div><h2>知识库</h2><div class="catalog-status"><span>已收录 {{ totalResources }} 份资料</span><span>规范索引：{{ indexedResources }} 份</span><span v-if="indexedPapers">论文正文：{{ indexedPapers }} 份</span></div></div>
      <div class="header-actions"><el-button v-if="catalogState.fromWriting" :icon="ArrowLeft" :disabled="mutating" @click="returnToWriting">返回写作指导</el-button><el-button v-if="canManage" type="primary" :icon="Plus" :disabled="mutating" @click="openUpload">添加资料</el-button></div>
    </header>
    <section v-if="indexedResources" class="clause-search" aria-label="规范条款检索">
      <form @submit.prevent="searchClauses"><el-input v-model="clauseQuery" :prefix-icon="Search" clearable maxlength="200" placeholder="检索摘要、正文字体、参考文献等条款" aria-label="规范条款关键词" /><el-tooltip content="检索条款"><el-button :icon="Search" :loading="clauseLoading" native-type="submit" aria-label="检索条款" /></el-tooltip></form>
      <el-alert v-if="clauseError" :title="clauseError" type="error" :closable="false" />
      <ol v-if="clauseResult?.matches.length" class="clause-results"><li v-for="match in clauseResult.matches" :key="match.citation_id"><div class="clause-title"><strong>{{ match.section }}</strong><el-button text :icon="View" @click="showExcerpt(match.citation_id)">查看条款</el-button></div><p>{{ match.excerpt }}</p><div class="clause-source">{{ match.title }} · {{ match.version }} <code>[{{ match.citation_id }}]</code></div></li></ol>
      <p v-else-if="clauseResult" class="clause-empty">{{ clauseResult.status === 'needs_specific_query' ? '请补充更具体的规范关键词' : clauseResult.status === 'not_indexed' ? '尚未建立资料索引' : '未检索到相关条款，不能据此判断合规性' }}</p>
    </section>
    <el-tabs v-model="category" class="knowledge-tabs" :before-leave="() => !mutating" @tab-change="resetAndLoad">
      <el-tab-pane v-for="group in categories" :key="group.id" :name="group.id">
        <template #label><span class="category-label">{{ group.name }}<span class="category-count">{{ counts[group.id] || 0 }}</span></span></template>
      </el-tab-pane>
    </el-tabs>
    <form class="catalog-toolbar" @submit.prevent="search">
      <el-input v-model="query" :disabled="mutating" :prefix-icon="Search" clearable maxlength="200" placeholder="搜索题目、作者、来源" aria-label="搜索知识库" @clear="search" />
      <el-select v-model="kind" :disabled="mutating" placeholder="全部类型" clearable aria-label="资料类型" @change="search">
        <el-option v-for="item in currentKinds" :key="item.id" :label="item.name" :value="item.id" />
      </el-select>
      <el-tooltip content="搜索" :show-after="300"><el-button :icon="Search" :disabled="mutating" native-type="submit" aria-label="搜索资料" /></el-tooltip>
      <el-tooltip content="刷新" :show-after="300"><el-button :icon="Refresh" :disabled="mutating" :loading="loading" aria-label="刷新资料" @click="load" /></el-tooltip>
    </form>
    <div v-if="isPapers" class="paper-catalog-filters" aria-label="优秀论文筛选"><el-select v-model="year" :disabled="mutating" placeholder="全部年度" aria-label="知识库论文评选年度" @change="search"><el-option label="全部年度" value="" /><el-option v-for="value in paperFilters.years" :key="value" :label="`${value} 年度`" :value="String(value)" /></el-select><el-select v-model="fileType" :disabled="mutating" placeholder="全部格式" aria-label="知识库论文文件类型" @change="search"><el-option label="全部格式" value="" /><el-option v-for="value in paperFilters.file_types" :key="value" :label="value" :value="value" /></el-select><el-button v-if="hasPaperFilters" text :icon="RefreshLeft" :disabled="mutating" @click="clearPaperFilters">清除筛选</el-button></div>
    <el-alert v-if="error" :title="error" type="error" :closable="false" class="catalog-error" />
    <el-table v-loading="loading" :data="resources" class="resource-table" row-key="id" empty-text="暂无资料">
      <el-table-column label="资料名称" min-width="220">
        <template #default="{ row }"><div class="resource-title"><el-icon><Document /></el-icon><button @click="preview(row)">{{ row.title }}</button></div><div v-if="row.index_status !== 'local_fulltext' && row.paper?.provenance !== 'local_cohort'" class="resource-description">{{ row.description || row.filename }}</div><div class="resource-meta"><span>{{ row.kind_name }}</span><span>{{ resourceStatus(row) }}</span><span v-if="row.catalog_match === 'semantic'">语义匹配</span></div></template>
      </el-table-column>
      <el-table-column label="来源 / 版本" min-width="145">
        <template #default="{ row }"><div class="source-name">{{ row.source }}</div><div class="resource-description">{{ row.version || '未标注版本' }}</div></template>
      </el-table-column>
      <el-table-column label="文件" width="110"><template #default="{ row }"><div>{{ row.reference_pdf && row.file_type === 'CAJ' ? 'CAJ / PDF' : row.file_type }}</div><div v-if="row.file_type !== '题录'" class="resource-description">{{ row.reference_pdf ? `${row.reference_pdf.page_count} 页` : fileSize(row.size) }}</div></template></el-table-column>
      <el-table-column label="操作" width="118" align="right">
        <template #default="{ row }"><div class="resource-actions">
          <PaperOriginalActions v-if="row.reference_pdf || row.file_type === 'PDF'" icons-only :resource="row" :resource-id="row.id" :title="row.title" />
          <template v-else>
            <el-tooltip :content="row.file_type === '题录' ? '查看题录' : '预览资料'" :show-after="300"><el-button text circle :icon="View" :aria-label="`查看${row.title}`" @click="preview(row)" /></el-tooltip>
            <el-tooltip v-if="knowledgeOriginalUrl(row)" content="下载原件" :show-after="300"><el-button text circle :icon="Download" :aria-label="`下载${row.title}`" @click="download(row)" /></el-tooltip>
          </template>
          <el-tooltip v-if="row.can_remove && canManage" content="移出目录" :show-after="300"><el-button text circle :icon="Delete" :loading="removingId === row.id" :disabled="mutating" :aria-label="`移除${row.title}`" @click="remove(row)" /></el-tooltip>
        </div></template>
      </el-table-column>
      <template #empty><div class="catalog-empty"><el-icon><Collection /></el-icon><strong>{{ error ? '资料暂未加载' : catalogState.q || kind || year || fileType ? '没有匹配的资料' : category === 'terms' ? '暂无专业术语资料' : '暂无已收录资料' }}</strong><el-button v-if="error" text :icon="Refresh" @click="load">重试</el-button><template v-else><span v-if="!catalogState.q && !kind">待补充正式资料</span><el-button v-if="canManage" text :icon="Plus" @click="openUpload">添加资料</el-button></template></div></template>
    </el-table>
    <div v-if="!error" class="catalog-pagination"><span>{{ total }} 份资料</span><el-pagination v-model:current-page="page" :page-size="20" :total="total" :disabled="loading || mutating" :pager-count="5" layout="prev, pager, next" small @current-change="changePage" /></div>

    </div>
    <KnowledgeUploadDialog v-model="uploadOpen" :category="category" :kind="kind || ''" :categories="categories" @busy="uploadBusy = $event" @dirty="uploadDirty = $event" @created="uploaded" @review="reviewUpload" />

    <KnowledgePreviewFrame v-model="previewOpen" :title="detail?.resource.title || previewResource?.title || '资料详情'" :paper="paperPreview" :before-close="closePaperPreview" @ask="requestPageAssistant" @closed="closePreview">
      <div v-loading="previewLoading" class="knowledge-preview">
        <div v-if="previewError" class="preview-error" role="alert"><span>{{ previewError }}</span><el-button :icon="Refresh" @click="loadPreview">重试</el-button></div>
        <template v-if="detail"><dl class="preview-metadata"><div><dt>资料类型</dt><dd>{{ detail.resource.kind_name }}</dd></div><div><dt>来源</dt><dd>{{ detail.resource.source }}</dd></div><div><dt>版本</dt><dd>{{ detail.resource.version || '未标注' }}</dd></div><div><dt>性质</dt><dd>{{ detail.resource.index_status === 'local_fulltext' ? '学校资料' : detail.resource.validation }}</dd></div><div><dt>可见范围</dt><dd>{{ detail.resource.shared ? '已登录用户' : '仅上传者' }}</dd></div><div><dt>更新时间</dt><dd>{{ new Date(detail.resource.created_at).toLocaleString('zh-CN') }}</dd></div></dl>
          <p v-if="detail.resource.description && detail.resource.index_status !== 'local_fulltext' && detail.resource.paper?.provenance !== 'local_cohort'" class="preview-description">{{ detail.resource.description }}</p>
          <div class="preview-heading"><h3>{{ detail.kind === 'paper' ? '论文信息' : '资料内容' }}</h3><div v-if="detail.resource.file_type !== '题录'" class="preview-paper-actions"><el-button v-if="detail.resource.paper" :icon="Reading" size="small" :disabled="paperBusy" @click="showGuide(detail.resource)">写法参考</el-button><PaperOriginalActions icons-only v-if="detail.resource.reference_pdf || detail.resource.file_type === 'PDF'" :resource="detail.resource" :resource-id="detail.resource.id" :title="detail.resource.title" /><el-tooltip v-if="(!detail.resource.reference_pdf && detail.resource.file_type !== 'PDF' || detail.resource.file_type === 'CAJ') && knowledgeOriginalUrl(detail.resource)" :content="'下载 ' + detail.resource.file_type"><el-button text circle :icon="Download" :aria-label="'下载 ' + detail.resource.file_type + '：' + detail.resource.title" @click="download(detail.resource)" /></el-tooltip></div></div>
          <form v-if="detail.pagination" class="content-toolbar" @submit.prevent="searchPreview"><el-input v-model="previewQuery" clearable placeholder="词项关键词" aria-label="资源内容关键词" maxlength="100" @clear="searchPreview" /><el-button :icon="Search" native-type="submit" :loading="previewLoading" aria-label="搜索资源内容" /></form>
          <section v-if="detail.kind === 'paper' && detail.resource.paper" class="paper-details" aria-label="论文书目信息">
            <dl class="preview-metadata">
              <div v-if="detail.resource.paper.author || detail.resource.paper.authors?.length"><dt>作者</dt><dd>{{ detail.resource.paper.authors?.join('、') || detail.resource.paper.author }}</dd></div>
              <div v-if="detail.resource.paper.discipline"><dt>研究领域</dt><dd>{{ detail.resource.paper.discipline }}</dd></div>
              <template v-if="detail.resource.paper.venue">
                <div><dt>发表来源 / 年份</dt><dd>{{ detail.resource.paper.venue }} · {{ detail.resource.paper.year }}</dd></div>
                <div><dt>开放许可</dt><dd><a :href="safeSourceUrl(detail.resource.paper.license_url)" target="_blank" rel="noopener noreferrer">{{ detail.resource.paper.license }}</a></dd></div>
              </template>
              <template v-else>
                <div><dt>学校 / 学位</dt><dd>{{ detail.resource.paper.school }} · {{ detail.resource.paper.degree }}</dd></div>
                <template v-if="detail.resource.paper.provenance === 'public_local_thesis'">
                  <div><dt>论文年份</dt><dd>{{ detail.resource.paper.year }}</dd></div>
                  <div><dt>收录状态</dt><dd>{{ detail.resource.paper.selection_status }}</dd></div>
                </template>
                <template v-else-if="detail.resource.paper.provenance === 'local_cohort'">
                  <div><dt>年级</dt><dd>{{ detail.resource.version }}</dd></div>
                  <div v-if="outcomeLabel(detail.resource)"><dt>论文分类</dt><dd>{{ outcomeLabel(detail.resource) }}</dd></div>
                </template>
                <template v-else>
                  <div><dt>评选年度</dt><dd>{{ detail.resource.paper.selection_year }} 年度</dd></div>
                  <div><dt>名单状态</dt><dd>{{ detail.resource.paper.selection_status }}</dd></div>
                  <div><dt>公示日期</dt><dd>{{ detail.resource.paper.notice_date }}</dd></div>
                </template>
              </template>
            </dl>
            <div v-if="selectionUrl" class="paper-reference"><span>{{ detail.resource.paper.venue ? '原文来源' : '收录依据' }}</span><a :href="selectionUrl" target="_blank" rel="noopener noreferrer">{{ detail.resource.paper.selection_title || '查看出版页面' }}<el-icon><Link /></el-icon></a></div>
            <dl class="paper-availability"><div><dt>原件</dt><dd>{{ detail.resource.file_type === '题录' ? '仅收录题录，无本地原文' : `${detail.resource.file_type} · 已归档` }}</dd></div><div v-if="detail.resource.reference_pdf"><dt>PDF 正文</dt><dd>{{ detail.resource.reference_pdf.page_count }} 页</dd></div><div v-else-if="detail.resource.file_type === 'CAJ'"><dt>在线正文</dt><dd>暂不支持 CAJ 预览</dd></div><div><dt>全文索引</dt><dd>{{ detail.resource.reference_pdf ? '已建立本地索引' : '未建立' }}</dd></div><div v-if="detail.resource.reference_pdf?.model_excerpts === false"><dt>使用范围</dt><dd>库内查看摘录，不作为发送给模型的资料</dd></div></dl>
          </section>
          <pre v-else-if="detail.kind === 'text'" class="document-text">{{ detail.text || '文件中未读取到可预览的文本。' }}</pre>
          <div v-else-if="detail.kind === 'table'" class="preview-table"><table><tbody><tr v-for="(row, index) in detail.rows" :key="index"><td v-for="(cell, column) in row" :key="column">{{ cell }}</td></tr></tbody></table></div>
          <el-empty v-else description="此格式暂不提供内容预览" />
          <div v-if="detail.pagination" class="content-pagination"><span>{{ detail.pagination.total ? `共 ${detail.pagination.total.toLocaleString()} 条` : '没有匹配的词项' }}</span><el-pagination v-model:current-page="previewPage" :page-size="detail.pagination.limit" :total="detail.pagination.total" :pager-count="5" layout="prev, pager, next" small @current-change="loadPreview" /></div>
          <p v-if="detail.truncated" class="truncation-note">仅展示部分内容，完整内容以原件为准。</p>
          <KnowledgePaperProfile v-if="detail.resource.kind === 'excellent_paper' && (detail.resource.reference_pdf || !detail.resource.paper && ['DOCX', 'PDF', 'TXT', 'MD'].includes(detail.resource.file_type.toUpperCase()))" :key="detail.resource.id" :resource="detail.resource" :editable="canManage && detail.resource.can_remove" @busy="paperBusy = $event" @dirty="paperDirty = $event" @changed="load" />
        </template>
      </div>
    </KnowledgePreviewFrame>
    <KnowledgeExcerpt v-model="excerptOpen" :citation-id="excerptId" />
    <PaperWritingGuide v-model="guideOpen" :target="guideTarget"><template #actions><el-button :icon="ChatDotRound" @click="guideOpen = false; requestPageAssistant()">询问这篇论文</el-button></template></PaperWritingGuide>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, shallowRef, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { ArrowLeft, ChatDotRound, Collection, Delete, Document, Download, Link, Plus, Reading, Refresh, RefreshLeft, Search, View } from '@element-plus/icons-vue'
import { knowledgeOriginalUrl, knowledgeService } from '@/api/knowledgeService'
import PaperOriginalActions from '@/components/PaperOriginalActions.vue'
import type { KnowledgeCategory, KnowledgePreview, KnowledgeResource, KnowledgeSearchResult } from '@/api/knowledgeService'
import KnowledgeExcerpt from '@/components/KnowledgeExcerpt.vue'
import KnowledgePreviewFrame from '@/components/KnowledgePreviewFrame.vue'
import KnowledgeUploadDialog from '@/components/KnowledgeUploadDialog.vue'
import KnowledgePaperProfile from '@/components/KnowledgePaperProfile.vue'
import PaperWritingGuide from '@/components/PaperWritingGuide.vue'
import type { WritingGuideTarget } from '@/api/paperReferenceService'
import { knowledgeQuery, readKnowledgeQuery, safeSourceUrl, type KnowledgeCatalogState } from '@/api/knowledgeCatalogUi'
import { researchOutcomeLabels } from '@/api/writingRequirementsService'
import { requestPageAssistant, usePageAssistantSource } from '@/composables/usePageAssistant'

const categories = ref<KnowledgeCategory[]>([
  { id: 'templates', name: '模板与参考论文', kinds: [] }, { id: 'terms', name: '专业术语库', kinds: [] },
  { id: 'standards', name: '论文专业规范', kinds: [] },
])
const route = useRoute(), router = useRouter(), catalogState = ref(readKnowledgeQuery(route.query))
const category = ref(catalogState.value.category), kind = ref(catalogState.value.kind), query = ref(catalogState.value.q), page = ref(catalogState.value.page)
const year = ref(catalogState.value.year), fileType = ref(catalogState.value.file_type)
const isPapers = computed(() => category.value === 'templates' && kind.value === 'excellent_paper')
const hasPaperFilters = computed(() => !!(catalogState.value.q || catalogState.value.year || catalogState.value.file_type))
const paperFilters = ref<{ years: number[]; file_types: string[] }>({ years: [], file_types: [] })
const resources = ref<KnowledgeResource[]>([]), counts = ref<Record<string, number>>({})
const total = ref(0), canManage = ref(false), loading = ref(false), error = ref('')
const indexedResources = ref(0), clauseQuery = ref(''), clauseLoading = ref(false), clauseError = ref('')
const indexedPapers = ref(0)
const clauseResult = ref<KnowledgeSearchResult | null>(null), excerptOpen = ref(false), excerptId = ref('')
const guideOpen = ref(false), guideTarget = shallowRef<WritingGuideTarget | null>(null)
function showGuide(row: KnowledgeResource) {
  guideTarget.value = { resource_id: row.id, sha256: row.reference_pdf?.sha256 ?? row.sha256 }
  guideOpen.value = true
}
const showExcerpt = (id: string) => { excerptId.value = id; excerptOpen.value = true }
const searchClauses = async () => {
  if (!clauseQuery.value.trim() || clauseLoading.value) return
  clauseLoading.value = true; clauseError.value = ''; clauseResult.value = null
  try { clauseResult.value = (await knowledgeService.search(clauseQuery.value.trim())).data }
  catch (failure: any) { clauseError.value = failure.message || '条款检索失败' }
  finally { clauseLoading.value = false }
}
const totalResources = computed(() => Object.values(counts.value).reduce((sum, amount) => sum + amount, 0))
const currentKinds = computed(() => categories.value.find(group => group.id === category.value)?.kinds || [])
let requestNumber = 0
const load = async () => {
  const number = ++requestNumber
  const state = { ...catalogState.value }
  loading.value = true; error.value = ''
  try {
    const response = await knowledgeService.list({ category: state.category, kind: state.kind, q: state.q, year: state.year, file_type: state.file_type, offset: (state.page - 1) * 20, limit: 20 })
    if (number !== requestNumber) return
    if (!response?.success || !response.data || !Array.isArray(response.data.items)) throw new Error(response?.message || '资料目录加载失败')
    resources.value = response.data.items; total.value = response.data.total; counts.value = response.data.counts
    categories.value = response.data.categories; canManage.value = response.data.can_manage
    indexedResources.value = response.data.indexed_resources || 0
    indexedPapers.value = response.data.indexed_reference_papers || 0
    paperFilters.value = response.data.paper_filters || { years: [], file_types: [] }
    if (state.page > 1 && (state.page - 1) * 20 >= total.value) void navigate({ ...state, page: Math.max(1, Math.ceil(total.value / 20)) }, true)
  } catch (failure: any) { if (number === requestNumber) { resources.value = []; total.value = 0; error.value = failure.message || '资料目录加载失败' } }
  finally { if (number === requestNumber) loading.value = false }
}
async function navigate(state: KnowledgeCatalogState, replace = false) {
  const target = { path: '/knowledge', query: knowledgeQuery(state) }
  if (router.resolve(target).fullPath === route.fullPath) { await load(); return }
  await (replace ? router.replace(target) : router.push(target))
}
const search = () => {
  if (!isPapers.value) { year.value = ''; fileType.value = '' }
  void navigate({ category: category.value, kind: kind.value || '', q: query.value.trim(), year: year.value, file_type: fileType.value, page: 1, fromWriting: catalogState.value.fromWriting })
}
const resetAndLoad = (value: unknown) => { if (value === catalogState.value.category) return; kind.value = ''; query.value = ''; year.value = ''; fileType.value = ''; search() }
const clearPaperFilters = () => { query.value = ''; year.value = ''; fileType.value = ''; search() }
const changePage = (value: number) => { if (value !== catalogState.value.page) void navigate({ ...catalogState.value, page: value }) }
const returnToWriting = () => { void router.push({ path: '/degree-papers', query: { role: 'student', view: 'writing' } }) }
const fileSize = (size: number) => size < 1024 ? `${size} B` : size < 1024 * 1024 ? `${(size / 1024).toFixed(1)} KB` : `${(size / 1024 / 1024).toFixed(1)} MB`
const outcomeLabel = (row: KnowledgeResource) => {
  const kind = row.reference_pdf && row.paper_profile?.outcome_type
  if (kind && kind !== 'unspecified') return '成果形式：' + researchOutcomeLabels[kind]
  return row.paper?.provenance === 'local_cohort' && row.paper.outcome_hint ? '名单分类：' + row.paper.outcome_hint : ''
}
const resourceStatus = (row: KnowledgeResource) => {
  if (row.index_status === 'paper_fulltext') return row.vector_status === 'ready' ? '正文与语义索引已建立' : '已解析正文'
  if (row.content_index === 'local_table') return `${(row.entry_count || 0).toLocaleString()} 条`
  if (row.file_type === '题录') return '仅题录 · 未收录正文'
  if (row.content_index === 'catalog_only') return '原件已收录 · 未索引'
  if (row.index_status === 'local_fulltext') return '已索引'
  return row.builtin ? '项目配置' : row.shared ? '已共享 · 未索引' : '仅本人 · 未索引'
}
const download = (row: KnowledgeResource) => {
  const url = knowledgeOriginalUrl(row)
  if (url) window.open(url, '_blank', 'noopener,noreferrer')
}

const uploadOpen = ref(false), uploadBusy = ref(false), uploadDirty = ref(false), removingId = ref('')
const paperBusy = ref(false), paperDirty = ref(false)
const mutating = computed(() => uploadBusy.value || !!removingId.value || paperBusy.value)
const openUpload = () => { if (canManage.value && !mutating.value) uploadOpen.value = true }
const locateUpload = (row: Pick<KnowledgeResource, 'category' | 'kind' | 'title'>) => navigate({ ...catalogState.value, category: row.category, kind: row.kind, q: row.title, year: '', file_type: '', page: 1 })
const uploaded = async (row: KnowledgeResource) => { uploadOpen.value = false; uploadDirty.value = false; await locateUpload(row); await preview(row) }
const reviewUpload = async (row: Pick<KnowledgeResource, 'category' | 'kind' | 'title'>) => { uploadOpen.value = false; uploadDirty.value = false; await locateUpload(row) }
const allowNavigation = async () => {
  if (mutating.value) { ElMessage.warning('资料操作尚未完成，请等待结果。'); return false }
  if (paperDirty.value) { try { await ElMessageBox.confirm('论文资料修改尚未保存，确定离开？', '未保存修改', { confirmButtonText: '离开', cancelButtonText: '继续编辑' }); paperDirty.value = false } catch { return false } }
  if (!uploadOpen.value || !uploadDirty.value) return
  try { await ElMessageBox.confirm('离开将关闭资料窗口，请先确认上传状态和未保存内容。', '离开资料窗口', { confirmButtonText: '关闭并离开', cancelButtonText: '继续填写', type: 'warning' }); uploadOpen.value = false; uploadDirty.value = false }
  catch { return false }
}
onBeforeRouteLeave(allowNavigation)
onBeforeRouteUpdate(allowNavigation)
const warnBeforeUnload = (event: BeforeUnloadEvent) => { if (mutating.value || paperDirty.value || uploadOpen.value && uploadDirty.value) { event.preventDefault(); event.returnValue = '' } }
onMounted(() => window.addEventListener('beforeunload', warnBeforeUnload))
const previewOpen = ref(false), previewLoading = ref(false), previewError = ref(''), detail = ref<KnowledgePreview | null>(null)
const previewResource = shallowRef<KnowledgeResource | null>(null)
const paperPreview = computed(() => previewOpen.value && previewResource.value?.kind === 'excellent_paper')
usePageAssistantSource(() => {
  const paper = detail.value?.resource || previewResource.value
  if (paperPreview.value && paper) return {
    snapshot: { area: '知识库', phase: '解读参考论文', selection: [], paper: paper.title,
      knowledge_paper: { resource_id: paper.id, sha256: paper.reference_pdf?.sha256 ?? paper.sha256 } },
    message: '回答只引用当前论文的目录和已定位原文。'
  }
  const group = categories.value.find(item => item.id === category.value)?.name || '资料目录'
  const type = currentKinds.value.find(item => item.id === kind.value)?.name
  const phase = guideOpen.value ? '查看论文结构' : previewOpen.value ? '查看资料详情' : '浏览资料'
  return { snapshot: { area: '知识库', phase, selection: type ? [group, type] : [group] },
    message: category.value === 'terms' ? '可在术语资料中检索词项；词项出现过不等于它是标准术语。'
      : category.value === 'standards' ? '核对具体要求时，可以打开对应的规范条款。' : '可查看参考论文的目录，比较章节安排。' }
})
const previewQuery = ref(''), previewPage = ref(1)
const previewPageSize = 10
let previewNumber = 0
const selectionUrl = computed(() => safeSourceUrl(detail.value?.resource.paper?.source_url || detail.value?.resource.paper?.selection_url))
const preview = async (row: KnowledgeResource) => {
  if (mutating.value) return
  if (paperDirty.value && await allowNavigation() === false) return
  previewResource.value = row; previewQuery.value = ''; previewPage.value = 1
  detail.value = null; previewOpen.value = true
  await loadPreview()
}
const loadPreview = async () => {
  const current = previewResource.value
  if (!current) return
  const number = ++previewNumber
  previewError.value = ''; previewLoading.value = true
  try {
    const response = await knowledgeService.preview(current.id, { q: previewQuery.value.trim(), offset: (previewPage.value - 1) * previewPageSize, limit: previewPageSize })
    if (number !== previewNumber) return
    if (!response?.success || !response.data || response.data.resource?.id !== current.id) throw new Error('资料预览失败，请重试。')
    detail.value = response.data
  }
  catch (failure: any) { if (number === previewNumber) { detail.value = null; previewError.value = failure.message || '资料预览失败' } }
  finally { if (number === previewNumber) previewLoading.value = false }
}
const searchPreview = () => { previewPage.value = 1; void loadPreview() }
const closePreview = () => { if (previewOpen.value) return; previewNumber++; previewResource.value = null; detail.value = null; previewError.value = ''; previewLoading.value = false; guideOpen.value = false; guideTarget.value = null }
const closePaperPreview = async (done: () => void) => { if (mutating.value) return; if (paperDirty.value && await allowNavigation() === false) return; paperDirty.value = false; done() }
const remove = async (row: KnowledgeResource) => {
  if (mutating.value || !canManage.value || !row.can_remove) return
  removingId.value = row.id
  try {
    await ElMessageBox.confirm(`将“${row.title}”移出资料目录？原文件仍保留，不会被物理删除。`, '移除资料', { confirmButtonText: '移除', cancelButtonText: '取消', type: 'warning' })
  } catch { removingId.value = ''; return }
  try {
    const response = await knowledgeService.remove(row.id)
    if (!response) throw new Error('移除结果尚未确认，请刷新目录核对。')
    if (!response.success) { ElMessage.error(response.message || '资料未移除。'); removingId.value = ''; await load(); return }
    if (detail.value?.resource.id === row.id) { previewOpen.value = false; closePreview() }
    removingId.value = ''; await load(); ElMessage.success('已移出目录，原文件保留')
  } catch { ElMessage.error('移除结果尚未确认，请刷新目录核对，不会自动重试。') }
  finally { removingId.value = '' }
}
watch(() => route.query, params => {
  if (route.path !== '/knowledge') return
  if (previewOpen.value) { previewOpen.value = false; closePreview() }
  const state = readKnowledgeQuery(params); catalogState.value = state
  category.value = state.category; kind.value = state.kind; query.value = state.q; page.value = state.page
  year.value = state.year; fileType.value = state.file_type
  void load()
}, { immediate: true })
onUnmounted(() => { requestNumber++; previewNumber++; window.removeEventListener('beforeunload', warnBeforeUnload) })
</script>

<style scoped>
.knowledge-view { padding: 16px 20px; min-width: 0; color: #303133; container-type: inline-size; }
.clause-search { padding-bottom: 10px; margin-bottom: 8px; border-bottom: 1px solid #ebeef5; }
.clause-search form { display: flex; gap: 8px; max-width: 720px; }
.clause-empty { font-size: 12px; color: #909399; margin: 9px 0 0; line-height: 1.7; }
.clause-results { list-style: none; padding: 0; margin: 14px 0 0; }
.clause-results li { padding: 12px 0; border-top: 1px solid #ebeef5; }
.clause-title { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.clause-title strong { font-size: 14px; font-weight: 500; overflow-wrap: anywhere; }
.clause-title .el-button { flex-shrink: 0; }
.clause-results p { font-size: 15px; line-height: 1.6; white-space: pre-wrap; margin: 4px 0 8px; max-height: 112px; overflow: auto; }
.clause-source { color: #64717e; font-size: 13px; line-height: 1.6; overflow-wrap: anywhere; }
.clause-source code { font-size: 11px; }
.knowledge-header { display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; margin-bottom: 12px; }
.knowledge-header h2 { font-size: 24px; margin: 0 0 4px; font-weight: 600; }
.catalog-status { display: flex; gap: 5px 14px; flex-wrap: wrap; color: #606b76; font-size: 14px; }
.header-actions { display: flex; align-items: center; justify-content: flex-end; flex-wrap: wrap; gap: 8px; }.header-actions .el-button + .el-button { margin-left: 0; }
.knowledge-tabs :deep(.el-tabs__item) { font-size: 15px; }
.knowledge-tabs :deep(.el-tabs__header) { margin-bottom: 8px; }
.category-label { display: flex; align-items: center; gap: 7px; white-space: nowrap; }
.category-count { color: #8c929b; font-size: 12px; font-weight: 400; }
.catalog-toolbar { display: flex; gap: 8px; margin: 4px 0 10px; }
.catalog-toolbar .el-input { max-width: 320px; min-width: 100px; }
.catalog-toolbar .el-select { width: 160px; min-width: 100px; }
.catalog-toolbar > .el-button + .el-button { margin-left: 0; }
.paper-catalog-filters { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin: 0 0 10px; }.paper-catalog-filters .el-select { width: 150px; min-width: 110px; flex: 0 1 150px; }
.resource-title { display: flex; align-items: flex-start; gap: 7px; font-weight: 500; }
.resource-title .el-icon { flex: 0 0 16px; margin-top: 5px; color: #89919b; }
.resource-title button { background: none; border: 0; padding: 0; color: #303133; text-align: left; font: inherit; cursor: pointer; overflow-wrap: anywhere; line-height: 1.7; }
.resource-title button:hover { color: #9c0e0e; }
.resource-description { color: #626e79; font-size: 13px; line-height: 1.55; overflow-wrap: anywhere; margin-top: 2px; }
.resource-meta { display: flex; flex-wrap: wrap; gap: 4px 9px; color: #606b76; font-size: 13px; margin-top: 4px; }
.resource-table { font-size: 15px; }
.resource-table :deep(td.el-table__cell) { padding: 8px 0; vertical-align: top; }
.resource-actions { display: flex; justify-content: flex-end; align-items: center; flex-wrap: wrap; }
.resource-actions .el-button + .el-button { margin-left: 0; }
.source-name { overflow-wrap: anywhere; }
.catalog-pagination { display: flex; justify-content: space-between; align-items: center; margin-top: 10px; font-size: 13px; color: #626e79; }
.catalog-empty { min-height: 128px; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 6px; font-size: 14px; color: #626e79; line-height: 1.5; }
.catalog-empty > .el-icon { font-size: 28px; color: #bdc3cb; margin-bottom: 4px; }
.catalog-empty strong { color: #626b77; font-weight: 500; }
.catalog-error { margin-bottom: 12px; }
.form-pair { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.upload-form .el-select { width: 100%; }
.upload-limit { color: #9299a3; font-size: 12px; line-height: 1.6; }
.knowledge-preview { min-height: 200px; }
.preview-error { display: flex; align-items: flex-start; flex-direction: column; gap: 14px; font-size: 13px; color: #a05c61; line-height: 1.8; }
.content-toolbar { display: flex; gap: 8px; margin: 14px 0; }
.content-toolbar .el-input { min-width: 0; }
.content-pagination { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px; margin-top: 16px; color: #8a9099; font-size: 12px; }
.preview-metadata { display: grid; grid-template-columns: 1fr 1fr; gap: 9px 14px; margin: 0; }
.preview-metadata div { min-width: 0; }
.preview-metadata dt { font-size: 13px; color: #626e79; margin-bottom: 3px; }
.preview-metadata dd { font-size: 15px; margin: 0; overflow-wrap: anywhere; }
.preview-description { font-size: 14px; color: #626e79; line-height: 1.6; }
.preview-heading { display: flex; justify-content: space-between; align-items: center; border-top: 1px solid #ebeef2; padding-top: 10px; margin-top: 12px; }
.preview-heading h3 { margin: 0; font-size: 15px; }
.preview-paper-actions { display: flex; flex-wrap: wrap; gap: 6px; justify-content: flex-end; }
.preview-paper-actions .el-button { margin: 0; }
.paper-details { padding-top: 12px; }
.paper-reference { display: grid; gap: 7px; margin: 22px 0; font-size: 13px; line-height: 1.7; }
.paper-reference > span { color: #9299a3; font-size: 12px; }
.paper-reference a { color: #9c0e0e; text-decoration: none; overflow-wrap: anywhere; }
.paper-reference a:hover { text-decoration: underline; }
.paper-reference .el-icon { margin-left: 5px; vertical-align: middle; }
.paper-availability { padding: 12px 0; border-top: 1px solid #ebeef2; margin: 0; font-size: 12px; }
.paper-availability > div { display: grid; grid-template-columns: 70px minmax(0, 1fr); gap: 12px; padding: 7px 0; }
.paper-availability dt { color: #9299a3; }
.paper-availability dd { margin: 0; overflow-wrap: anywhere; color: #626b77; }
.document-text { padding: 12px; margin-top: 10px; background: #f6f7f9; white-space: pre-wrap; overflow-wrap: anywhere; font-size: 15px; line-height: 1.65; color: #454f5d; }
.preview-table { overflow: auto; margin-top: 14px; }
.preview-table table { border-collapse: collapse; font-size: 12px; min-width: 100%; }
.preview-table td { border: 1px solid #e5e8ed; padding: 8px; max-width: 220px; overflow-wrap: anywhere; }
.preview-table tr:first-child { background: #f6f7f9; font-weight: 600; }
.truncation-note { color: #9299a3; font-size: 12px; }
@media (max-width: 700px) {
  .knowledge-view { padding: 12px; }
  .knowledge-header { gap: 10px; }
  .catalog-status { gap: 6px 10px; }
  .catalog-toolbar { flex-wrap: wrap; }
  .catalog-toolbar .el-input { max-width: none; flex: 1 0 100%; }
  .catalog-toolbar .el-select { flex: 1; }
  .form-pair, .preview-metadata { grid-template-columns: 1fr; gap: 0; }
  .preview-metadata { gap: 8px; }
}
@container (max-width: 640px) { .knowledge-header { flex-wrap: wrap; }.header-actions { justify-content: flex-start; }.catalog-toolbar { flex-wrap: wrap; }.catalog-toolbar .el-input { max-width: none; flex: 1 0 100%; }.catalog-toolbar .el-select { flex: 1; }.catalog-pagination { flex-wrap: wrap; gap: 10px; } }
</style>

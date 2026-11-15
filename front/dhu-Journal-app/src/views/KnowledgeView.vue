<template>
  <section class="knowledge-view">
    <header class="knowledge-header">
      <div><h2>知识库</h2><div class="catalog-status"><span>已收录 {{ totalResources }} 份资料</span><span>全文索引：{{ indexedResources }} 份</span></div></div>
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
        <template #default="{ row }"><div class="resource-title"><el-icon><Document /></el-icon><button @click="preview(row)">{{ row.title }}</button></div><div v-if="row.index_status !== 'local_fulltext'" class="resource-description">{{ row.description || row.filename }}</div><div class="resource-meta"><span>{{ row.kind_name }}</span><span>{{ resourceStatus(row) }}</span></div></template>
      </el-table-column>
      <el-table-column label="来源 / 版本" min-width="145">
        <template #default="{ row }"><div class="source-name">{{ row.source }}</div><div class="resource-description">{{ row.version || '未标注版本' }}</div></template>
      </el-table-column>
      <el-table-column label="文件" width="90"><template #default="{ row }"><div>{{ row.file_type }}</div><div class="resource-description">{{ fileSize(row.size) }}</div></template></el-table-column>
      <el-table-column label="操作" width="108" align="right">
        <template #default="{ row }"><div class="resource-actions">
          <el-tooltip content="查看资料" :show-after="300"><el-button text circle :icon="View" :aria-label="`查看${row.title}`" @click="preview(row)" /></el-tooltip>
          <el-tooltip content="下载原件" :show-after="300"><el-button text circle :icon="Download" :aria-label="`下载${row.title}`" @click="download(row)" /></el-tooltip>
          <el-tooltip v-if="row.can_remove && canManage" content="移出目录" :show-after="300"><el-button text circle :icon="Delete" :loading="removingId === row.id" :disabled="mutating" :aria-label="`移除${row.title}`" @click="remove(row)" /></el-tooltip>
        </div></template>
      </el-table-column>
      <template #empty><div class="catalog-empty"><el-icon><Collection /></el-icon><strong>{{ error ? '资料暂未加载' : catalogState.q || kind || year || fileType ? '没有匹配的资料' : category === 'terms' ? '暂无专业术语资料' : '暂无已收录资料' }}</strong><el-button v-if="error" text :icon="Refresh" @click="load">重试</el-button><template v-else><span v-if="!catalogState.q && !kind">待补充正式资料</span><el-button v-if="canManage" text :icon="Plus" @click="openUpload">添加资料</el-button></template></div></template>
    </el-table>
    <div v-if="!error" class="catalog-pagination"><span>{{ total }} 份资料</span><el-pagination v-model:current-page="page" :page-size="20" :total="total" :disabled="loading || mutating" :pager-count="5" layout="prev, pager, next" small @current-change="changePage" /></div>

    <KnowledgeUploadDialog v-model="uploadOpen" :category="category" :kind="kind || ''" :categories="categories" @busy="uploadBusy = $event" @dirty="uploadDirty = $event" @created="uploaded" @review="reviewUpload" />

    <el-drawer v-model="previewOpen" :title="detail?.resource.title || '资料详情'" size="min(740px, 100vw)" append-to-body @closed="closePreview">
      <div v-loading="previewLoading" class="knowledge-preview">
        <div v-if="previewError" class="preview-error" role="alert"><span>{{ previewError }}</span><el-button :icon="Refresh" @click="loadPreview">重试</el-button></div>
        <template v-if="detail"><dl class="preview-metadata"><div><dt>资料类型</dt><dd>{{ detail.resource.kind_name }}</dd></div><div><dt>来源</dt><dd>{{ detail.resource.source }}</dd></div><div><dt>版本</dt><dd>{{ detail.resource.version || '未标注' }}</dd></div><div><dt>性质</dt><dd>{{ detail.resource.index_status === 'local_fulltext' ? '学校资料' : detail.resource.validation }}</dd></div><div><dt>可见范围</dt><dd>{{ detail.resource.shared ? '已登录用户' : '仅上传者' }}</dd></div><div><dt>更新时间</dt><dd>{{ new Date(detail.resource.created_at).toLocaleString('zh-CN') }}</dd></div></dl>
          <p v-if="detail.resource.description && detail.resource.index_status !== 'local_fulltext'" class="preview-description">{{ detail.resource.description }}</p>
          <div class="preview-heading"><h3>{{ detail.kind === 'paper' ? '论文信息' : '资料内容' }}</h3><el-button :icon="Download" size="small" @click="download(detail.resource)">下载原件</el-button></div>
          <form v-if="detail.pagination" class="content-toolbar" @submit.prevent="searchPreview"><el-input v-model="previewQuery" clearable placeholder="词项关键词" aria-label="资源内容关键词" maxlength="100" @clear="searchPreview" /><el-button :icon="Search" native-type="submit" :loading="previewLoading" aria-label="搜索资源内容" /></form>
          <section v-if="detail.kind === 'paper' && detail.resource.paper" class="paper-details" aria-label="论文书目信息">
            <dl class="preview-metadata"><div><dt>作者</dt><dd>{{ detail.resource.paper.author }}</dd></div><div><dt>学校 / 学位</dt><dd>{{ detail.resource.paper.school }} · {{ detail.resource.paper.degree }}</dd></div><div><dt>专业</dt><dd>{{ detail.resource.paper.discipline }}</dd></div><div><dt>评选年度</dt><dd>{{ detail.resource.paper.selection_year }} 年度</dd></div><div><dt>名单状态</dt><dd>{{ detail.resource.paper.selection_status }}</dd></div><div><dt>公示日期</dt><dd>{{ detail.resource.paper.notice_date }}</dd></div></dl>
            <div v-if="selectionUrl" class="paper-reference"><span>收录依据</span><a :href="selectionUrl" target="_blank" rel="noopener noreferrer">{{ detail.resource.paper.selection_title }}<el-icon><Link /></el-icon></a></div>
            <dl class="paper-availability"><div><dt>原件</dt><dd>{{ detail.resource.paper.file_format }} · 已归档</dd></div><div><dt>在线正文</dt><dd>暂不支持 CAJ 预览</dd></div><div><dt>全文索引</dt><dd>未建立</dd></div></dl>
          </section>
          <pre v-else-if="detail.kind === 'text'" class="document-text">{{ detail.text || '文件中未读取到可预览的文本。' }}</pre>
          <div v-else-if="detail.kind === 'table'" class="preview-table"><table><tbody><tr v-for="(row, index) in detail.rows" :key="index"><td v-for="(cell, column) in row" :key="column">{{ cell }}</td></tr></tbody></table></div>
          <el-empty v-else description="此格式暂不提供内容预览"><el-button :icon="Download" @click="download(detail.resource)">下载原件</el-button></el-empty>
          <div v-if="detail.pagination" class="content-pagination"><span>{{ detail.pagination.total ? `共 ${detail.pagination.total.toLocaleString()} 条` : '没有匹配的词项' }}</span><el-pagination v-model:current-page="previewPage" :page-size="detail.pagination.limit" :total="detail.pagination.total" :pager-count="5" layout="prev, pager, next" small @current-change="loadPreview" /></div>
          <p v-if="detail.truncated" class="truncation-note">仅展示部分内容，完整内容以原件为准。</p>
        </template>
      </div>
    </el-drawer>
    <KnowledgeExcerpt v-model="excerptOpen" :citation-id="excerptId" />
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { ArrowLeft, Collection, Delete, Document, Download, Link, Plus, Refresh, RefreshLeft, Search, View } from '@element-plus/icons-vue'
import { knowledgeService } from '@/api/knowledgeService'
import type { KnowledgeCategory, KnowledgePreview, KnowledgeResource, KnowledgeSearchResult } from '@/api/knowledgeService'
import KnowledgeExcerpt from '@/components/KnowledgeExcerpt.vue'
import KnowledgeUploadDialog from '@/components/KnowledgeUploadDialog.vue'
import { knowledgeQuery, readKnowledgeQuery, safeSourceUrl, type KnowledgeCatalogState } from '@/api/knowledgeCatalogUi'

const categories = ref<KnowledgeCategory[]>([
  { id: 'templates', name: '模板与优秀论文', kinds: [] }, { id: 'terms', name: '专业术语库', kinds: [] },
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
const clauseResult = ref<KnowledgeSearchResult | null>(null), excerptOpen = ref(false), excerptId = ref('')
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
const resourceStatus = (row: KnowledgeResource) => {
  if (row.content_index === 'local_table') return `${(row.entry_count || 0).toLocaleString()} 条`
  if (row.content_index === 'catalog_only') return '原件已收录 · 未索引'
  if (row.index_status === 'local_fulltext') return '已索引'
  return row.builtin ? '项目配置' : row.shared ? '已共享 · 未索引' : '仅本人 · 未索引'
}
const download = (row: KnowledgeResource) => { window.open(knowledgeService.downloadUrl(row.id), '_blank', 'noopener') }

const uploadOpen = ref(false), uploadBusy = ref(false), uploadDirty = ref(false), removingId = ref('')
const mutating = computed(() => uploadBusy.value || !!removingId.value)
const openUpload = () => { if (canManage.value && !mutating.value) uploadOpen.value = true }
const locateUpload = (row: Pick<KnowledgeResource, 'category' | 'kind' | 'title'>) => navigate({ ...catalogState.value, category: row.category, kind: row.kind, q: row.title, year: '', file_type: '', page: 1 })
const uploaded = async (row: KnowledgeResource) => { uploadOpen.value = false; uploadDirty.value = false; await locateUpload(row); await preview(row) }
const reviewUpload = async (row: Pick<KnowledgeResource, 'category' | 'kind' | 'title'>) => { uploadOpen.value = false; uploadDirty.value = false; await locateUpload(row) }
const allowNavigation = async () => {
  if (mutating.value) { ElMessage.warning('资料操作尚未完成，请等待结果。'); return false }
  if (!uploadOpen.value || !uploadDirty.value) return
  try { await ElMessageBox.confirm('离开将关闭资料窗口，请先确认上传状态和未保存内容。', '离开资料窗口', { confirmButtonText: '关闭并离开', cancelButtonText: '继续填写', type: 'warning' }); uploadOpen.value = false; uploadDirty.value = false }
  catch { return false }
}
onBeforeRouteLeave(allowNavigation)
onBeforeRouteUpdate(allowNavigation)
const warnBeforeUnload = (event: BeforeUnloadEvent) => { if (mutating.value || uploadOpen.value && uploadDirty.value) { event.preventDefault(); event.returnValue = '' } }
onMounted(() => window.addEventListener('beforeunload', warnBeforeUnload))
const previewOpen = ref(false), previewLoading = ref(false), previewError = ref(''), detail = ref<KnowledgePreview | null>(null)
const previewQuery = ref(''), previewPage = ref(1)
const previewPageSize = 10
let previewResource: KnowledgeResource | null = null
let previewNumber = 0
const selectionUrl = computed(() => safeSourceUrl(detail.value?.resource.paper?.selection_url))
const preview = async (row: KnowledgeResource) => {
  previewResource = row; previewQuery.value = ''; previewPage.value = 1
  detail.value = null; previewOpen.value = true
  await loadPreview()
}
const loadPreview = async () => {
  if (!previewResource) return
  const number = ++previewNumber
  previewError.value = ''; previewLoading.value = true
  try {
    const response = await knowledgeService.preview(previewResource.id, { q: previewQuery.value.trim(), offset: (previewPage.value - 1) * previewPageSize, limit: previewPageSize })
    if (number !== previewNumber) return
    if (!response?.success || !response.data || response.data.resource?.id !== previewResource?.id) throw new Error('资料预览失败，请重试。')
    detail.value = response.data
  }
  catch (failure: any) { if (number === previewNumber) { detail.value = null; previewError.value = failure.message || '资料预览失败' } }
  finally { if (number === previewNumber) previewLoading.value = false }
}
const searchPreview = () => { previewPage.value = 1; void loadPreview() }
const closePreview = () => { previewNumber++; previewResource = null; detail.value = null; previewError.value = ''; previewLoading.value = false }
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
  const state = readKnowledgeQuery(params); catalogState.value = state
  category.value = state.category; kind.value = state.kind; query.value = state.q; page.value = state.page
  year.value = state.year; fileType.value = state.file_type
  void load()
}, { immediate: true })
onUnmounted(() => { requestNumber++; previewNumber++; window.removeEventListener('beforeunload', warnBeforeUnload) })
</script>

<style scoped>
.knowledge-view { padding: 24px; min-width: 0; color: #303133; container-type: inline-size; }
.clause-search { padding-bottom: 18px; margin-bottom: 16px; border-bottom: 1px solid #ebeef5; }
.clause-search form { display: flex; gap: 8px; max-width: 720px; }
.clause-empty { font-size: 12px; color: #909399; margin: 9px 0 0; line-height: 1.7; }
.clause-results { list-style: none; padding: 0; margin: 14px 0 0; }
.clause-results li { padding: 12px 0; border-top: 1px solid #ebeef5; }
.clause-title { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.clause-title strong { font-size: 14px; font-weight: 500; overflow-wrap: anywhere; }
.clause-title .el-button { flex-shrink: 0; }
.clause-results p { font-size: 13px; line-height: 1.8; white-space: pre-wrap; margin: 4px 0 8px; max-height: 112px; overflow: auto; }
.clause-source { color: #909399; font-size: 12px; line-height: 1.7; overflow-wrap: anywhere; }
.clause-source code { font-size: 11px; }
.knowledge-header { display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; margin-bottom: 20px; }
.knowledge-header h2 { font-size: 21px; margin: 0 0 10px; font-weight: 600; }
.catalog-status { display: flex; gap: 8px 18px; flex-wrap: wrap; color: #7b8189; font-size: 12px; }
.header-actions { display: flex; align-items: center; justify-content: flex-end; flex-wrap: wrap; gap: 8px; }.header-actions .el-button + .el-button { margin-left: 0; }
.knowledge-tabs :deep(.el-tabs__item) { font-size: 14px; }
.category-label { display: flex; align-items: center; gap: 7px; white-space: nowrap; }
.category-count { color: #8c929b; font-size: 12px; font-weight: 400; }
.catalog-toolbar { display: flex; gap: 8px; margin: 6px 0 18px; }
.catalog-toolbar .el-input { max-width: 320px; min-width: 100px; }
.catalog-toolbar .el-select { width: 160px; min-width: 100px; }
.catalog-toolbar > .el-button + .el-button { margin-left: 0; }
.paper-catalog-filters { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin: -6px 0 18px; }.paper-catalog-filters .el-select { width: 150px; min-width: 110px; flex: 0 1 150px; }
.resource-title { display: flex; align-items: flex-start; gap: 7px; font-weight: 500; }
.resource-title .el-icon { flex: 0 0 16px; margin-top: 5px; color: #89919b; }
.resource-title button { background: none; border: 0; padding: 0; color: #303133; text-align: left; font: inherit; cursor: pointer; overflow-wrap: anywhere; line-height: 1.7; }
.resource-title button:hover { color: #9c0e0e; }
.resource-description { color: #8a9099; font-size: 12px; line-height: 1.7; overflow-wrap: anywhere; margin-top: 3px; }
.resource-meta { display: flex; flex-wrap: wrap; gap: 10px; color: #787f89; font-size: 11px; margin-top: 5px; }
.resource-table :deep(td.el-table__cell) { padding: 14px 0; vertical-align: top; }
.resource-actions { display: flex; justify-content: flex-end; }
.resource-actions .el-button + .el-button { margin-left: 0; }
.source-name { overflow-wrap: anywhere; }
.catalog-pagination { display: flex; justify-content: space-between; align-items: center; margin-top: 18px; font-size: 12px; color: #8a9099; }
.catalog-empty { min-height: 220px; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px; font-size: 13px; color: #9299a3; line-height: 1.5; }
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
.preview-metadata { display: grid; grid-template-columns: 1fr 1fr; gap: 14px 20px; margin: 0; }
.preview-metadata div { min-width: 0; }
.preview-metadata dt { font-size: 12px; color: #9299a3; margin-bottom: 5px; }
.preview-metadata dd { font-size: 13px; margin: 0; overflow-wrap: anywhere; }
.preview-description { font-size: 13px; color: #737c89; line-height: 1.7; }
.preview-heading { display: flex; justify-content: space-between; align-items: center; border-top: 1px solid #ebeef2; padding-top: 18px; margin-top: 22px; }
.preview-heading h3 { margin: 0; font-size: 15px; }
.paper-details { padding-top: 20px; }
.paper-reference { display: grid; gap: 7px; margin: 22px 0; font-size: 13px; line-height: 1.7; }
.paper-reference > span { color: #9299a3; font-size: 12px; }
.paper-reference a { color: #9c0e0e; text-decoration: none; overflow-wrap: anywhere; }
.paper-reference a:hover { text-decoration: underline; }
.paper-reference .el-icon { margin-left: 5px; vertical-align: middle; }
.paper-availability { padding: 12px 0; border-top: 1px solid #ebeef2; margin: 0; font-size: 12px; }
.paper-availability > div { display: grid; grid-template-columns: 70px minmax(0, 1fr); gap: 12px; padding: 7px 0; }
.paper-availability dt { color: #9299a3; }
.paper-availability dd { margin: 0; overflow-wrap: anywhere; color: #626b77; }
.document-text { padding: 16px; margin-top: 14px; background: #f6f7f9; white-space: pre-wrap; overflow-wrap: anywhere; font-size: 12px; line-height: 1.85; color: #454f5d; }
.preview-table { overflow: auto; margin-top: 14px; }
.preview-table table { border-collapse: collapse; font-size: 12px; min-width: 100%; }
.preview-table td { border: 1px solid #e5e8ed; padding: 8px; max-width: 220px; overflow-wrap: anywhere; }
.preview-table tr:first-child { background: #f6f7f9; font-weight: 600; }
.truncation-note { color: #9299a3; font-size: 12px; }
@media (max-width: 700px) {
  .knowledge-view { padding: 16px 12px; }
  .knowledge-header { gap: 10px; }
  .catalog-status { gap: 6px 10px; }
  .catalog-toolbar { flex-wrap: wrap; }
  .catalog-toolbar .el-input { max-width: none; flex: 1 0 100%; }
  .catalog-toolbar .el-select { flex: 1; }
  .form-pair, .preview-metadata { grid-template-columns: 1fr; gap: 0; }
  .preview-metadata { gap: 14px; }
}
@container (max-width: 640px) { .knowledge-header { flex-wrap: wrap; }.header-actions { justify-content: flex-start; }.catalog-toolbar { flex-wrap: wrap; }.catalog-toolbar .el-input { max-width: none; flex: 1 0 100%; }.catalog-toolbar .el-select { flex: 1; }.catalog-pagination { flex-wrap: wrap; gap: 10px; } }
</style>

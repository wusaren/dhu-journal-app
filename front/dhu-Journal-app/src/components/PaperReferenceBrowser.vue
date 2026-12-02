<template>
  <aside class="writing-references" aria-label="论文参考">
    <header class="reference-heading"><el-icon><Reading /></el-icon><h3>论文参考</h3><span v-if="loaded" class="reference-count">{{ total }}</span></header>
    <div class="reference-meta">知识库收录 <el-tag size="small" effect="plain" type="info">非个性化推荐</el-tag></div>
    <form v-if="loggedIn" class="reference-filters" @submit.prevent="search">
      <el-input v-model="query" maxlength="200" clearable placeholder="题名、作者或专业" aria-label="搜索优秀论文" @clear="search"><template #append><el-tooltip content="搜索论文"><el-button :icon="Search" native-type="submit" aria-label="搜索论文" /></el-tooltip></template></el-input>
      <div class="filter-pair"><el-select v-model="year" placeholder="全部年度" aria-label="论文评选年度" @change="search"><el-option label="全部年度" value="" /><el-option v-for="value in filters.years" :key="value" :label="`${value} 年度`" :value="String(value)" /></el-select><el-select v-model="fileType" placeholder="全部格式" aria-label="论文文件类型" @change="search"><el-option label="全部格式" value="" /><el-option v-for="value in filters.file_types" :key="value" :label="value" :value="value" /></el-select></div>
    </form>
    <div v-if="loading" class="reference-loading" role="status" aria-label="正在加载论文"><el-skeleton :rows="5" animated /></div>
    <div v-else-if="error" class="reference-empty" role="alert"><el-icon><Collection /></el-icon><strong>资料暂未加载</strong><span>{{ error }}</span><el-button text :icon="Refresh" @click="load">重试</el-button></div>
    <ol v-else-if="papers.length" class="reference-list"><li v-for="paper in papers" :key="paper.id"><div class="paper-marker"><el-icon><Document /></el-icon><small>{{ paper.file_type }}</small></div><div class="reference-copy"><button class="paper-title" @click="open(paper)">{{ paper.title }}</button><span>{{ paper.paper?.author || paper.kind_name }}<template v-if="paper.paper?.degree"> · {{ paper.paper.degree }}</template><template v-if="paper.paper?.selection_year"> · {{ paper.paper.selection_year }}</template></span><small>{{ paper.paper?.discipline || paper.source }}<template v-if="paper.catalog_match === 'semantic'"> · 语义匹配</template></small><div class="paper-actions"><el-button text :icon="View" @click="open(paper)">查看详情</el-button><el-tooltip v-if="knowledgeOriginalUrl(paper)" content="下载论文原件"><el-button tag="a" text :href="knowledgeOriginalUrl(paper)" :icon="Download" :aria-label="`下载${paper.title}`" /></el-tooltip></div></div></li></ol>
    <div v-else class="reference-empty"><el-icon><Reading /></el-icon><strong>{{ !loggedIn ? '登录后查看收录论文' : hasFilters ? '没有匹配的论文' : '暂无已收录的优秀论文' }}</strong><el-button v-if="hasFilters" text :icon="RefreshLeft" @click="reset">清除筛选</el-button></div>
    <div v-if="!error && loaded && total > pageSize" class="reference-pagination"><span>共 {{ total }} 篇 · 第 {{ page }} 页</span><el-pagination v-model:current-page="page" :page-size="pageSize" :total="total" :disabled="loading" :pager-count="5" layout="prev, next" small @current-change="load" /></div>
    <router-link class="all-references" :to="knowledgeLink">查看知识库<el-icon><ArrowRight /></el-icon></router-link>

    <el-drawer v-model="detailOpen" :title="selected?.kind === 'excellent_paper' ? '论文资料详情' : '参考资料详情'" class="paper-reference-detail" size="min(720px, 100vw)" append-to-body>
      <div v-if="detailLoading" role="status" aria-label="正在加载论文详情"><el-skeleton :rows="7" animated /></div>
      <div v-else-if="detailError" class="detail-error" role="alert"><span>{{ detailError }}</span><el-button :icon="Refresh" @click="loadDetail">重试</el-button></div>
      <template v-else-if="detail">
        <h2 class="detail-title">{{ detail.resource.title }}</h2>
        <div class="detail-tags"><el-tag type="info" effect="plain">{{ detail.resource.file_type }}</el-tag><span>{{ detail.resource.paper?.selection_status || detail.resource.validation || '收录资料' }}</span></div>
        <dl class="paper-metadata">
          <template v-if="detail.resource.paper">
            <div><dt>作者</dt><dd>{{ detail.resource.paper.authors?.join('、') || detail.resource.paper.author }}</dd></div>
            <div><dt>研究领域</dt><dd>{{ detail.resource.paper.discipline }}</dd></div>
            <div v-if="detail.resource.paper.venue"><dt>发表年份 / 许可</dt><dd>{{ detail.resource.paper.year }} · <a :href="safeSourceUrl(detail.resource.paper.license_url)" target="_blank" rel="noopener noreferrer">{{ detail.resource.paper.license }}</a></dd></div>
            <div v-else><dt>学校 / 学位</dt><dd>{{ detail.resource.paper.school }} · {{ detail.resource.paper.degree }}</dd></div>
          </template>
          <div><dt>来源</dt><dd>{{ detail.resource.source || '未标注' }}</dd></div>
          <div><dt>可见范围</dt><dd>{{ detail.resource.shared ? '已登录用户' : '仅上传者' }}</dd></div>
          <div v-if="noticeUrl" class="wide"><dt>原文来源</dt><dd><a :href="noticeUrl" target="_blank" rel="noopener noreferrer">{{ detail.resource.paper?.selection_title || '查看出版页面' }}<el-icon><TopRight /></el-icon></a></dd></div>
          <div class="wide"><dt>文件校验值</dt><dd class="resource-hash">SHA-256 · {{ detail.resource.sha256 }}</dd></div>
        </dl>
        <section class="paper-content"><h3>资料内容</h3><p v-if="detail.kind === 'text' && detail.text" class="paper-text">{{ detail.text }}</p><div v-else-if="detail.kind === 'table'" class="paper-table"><table><tbody><tr v-for="(row, i) in detail.rows" :key="i"><td v-for="(cell, j) in row" :key="j">{{ cell }}</td></tr></tbody></table></div><div v-else class="paper-unavailable"><el-icon><Document /></el-icon><strong>{{ detail.resource.file_type === 'CAJ' ? 'CAJ 正文暂不可在线预览' : '正文暂不可在线预览' }}</strong><span>{{ detail.kind === 'paper' ? '当前展示论文目录信息' : '已保留原文件' }}</span></div><div v-if="detail.truncated" class="excerpt-status">当前为部分内容，完整内容请查看原件。</div></section>
      </template>
      <template #footer><div class="detail-footer"><el-button @click="detailOpen = false">关闭</el-button><el-button v-if="detail && knowledgeOriginalUrl(detail.resource)" tag="a" type="primary" :icon="Download" :href="knowledgeOriginalUrl(detail.resource)">下载原件</el-button></div></template>
    </el-drawer>
  </aside>
</template>

<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { ArrowRight, Collection, Document, Download, Reading, Refresh, RefreshLeft, Search, TopRight, View } from '@element-plus/icons-vue'
import { knowledgeOriginalUrl, knowledgeService, type KnowledgePreview, type KnowledgeResource } from '@/api/knowledgeService'
import { knowledgeQuery, safeSourceUrl } from '@/api/knowledgeCatalogUi'

const props = defineProps<{ active: boolean; loggedIn: boolean }>()
const query = ref(''), appliedQuery = ref(''), year = ref(''), fileType = ref(''), page = ref(1), pageSize = 4
const papers = ref<KnowledgeResource[]>([]), total = ref(0), loading = ref(false), error = ref(''), loaded = ref(false)
const filters = ref<{ years: number[]; file_types: string[] }>({ years: [], file_types: [] })
const hasFilters = computed(() => !!(appliedQuery.value || year.value || fileType.value))
const knowledgeLink = computed(() => ({ path: '/knowledge', query: knowledgeQuery({ category: 'templates', kind: 'excellent_paper', q: appliedQuery.value, year: year.value, file_type: fileType.value, page: 1, fromWriting: true }) }))
let requestNumber = 0, detailNumber = 0
watch(() => props.active, value => { if (value && !loaded.value && !loading.value) void load() }, { immediate: true })
async function load() {
  if (!props.loggedIn) return
  const ticket = ++requestNumber
  loading.value = true; error.value = ''
  try {
    const response = await knowledgeService.list({ category: 'templates', kind: 'excellent_paper', q: appliedQuery.value, year: year.value, file_type: fileType.value, offset: (page.value - 1) * pageSize, limit: pageSize })
    if (ticket !== requestNumber) return
    if (!response?.success || !response.data || !Array.isArray(response.data.items)) throw new Error(response?.message || '资料暂未加载')
    papers.value = response.data.items; total.value = response.data.total
    filters.value = response.data.paper_filters || { years: [], file_types: [] }; loaded.value = true
    if (page.value > 1 && (page.value - 1) * pageSize >= total.value) { page.value = Math.max(1, Math.ceil(total.value / pageSize)); void load() }
  } catch (failure: any) { if (ticket === requestNumber) error.value = failure.message || '资料暂未加载' }
  finally { if (ticket === requestNumber) loading.value = false }
}
function search() { appliedQuery.value = query.value.trim(); page.value = 1; void load() }
function reset() { query.value = ''; appliedQuery.value = ''; year.value = ''; fileType.value = ''; page.value = 1; void load() }
const detailOpen = ref(false), detailLoading = ref(false), detailError = ref(''), detail = ref<KnowledgePreview | null>(null)
const selected = ref<KnowledgeResource | null>(null)
const noticeUrl = computed(() => safeSourceUrl(detail.value?.resource.paper?.source_url || detail.value?.resource.paper?.selection_url))
function open(paper: KnowledgeResource) { if (!props.loggedIn) return; selected.value = { ...paper }; detailOpen.value = true; detail.value = null; void loadDetail() }
async function loadDetail() {
  if (!selected.value || !detailOpen.value) return
  const ticket = ++detailNumber, id = selected.value.id, expected = selected.value.sha256
  detail.value = null
  detailLoading.value = true; detailError.value = ''
  try {
    if (!/^[a-f0-9]{64}$/.test(expected || '')) throw new Error('资料版本信息缺失，请重新匹配或刷新目录。')
    const response = await knowledgeService.preview(id, { expected_sha256: expected })
    if (ticket !== detailNumber) return
    if (!response?.success) throw new Error(response?.message || '资料详情暂未加载，请重试。')
    if (!response.data || response.data.resource?.id !== id || response.data.resource.sha256 !== expected) throw new Error('资料版本或编号与本次选择不一致，请重新匹配或刷新目录。')
    detail.value = response.data
  } catch (failure: any) { if (ticket === detailNumber) detailError.value = failure.message || '资料详情暂未加载，请重试。' }
  finally { if (ticket === detailNumber) detailLoading.value = false }
}
function closeDetail() { detailNumber++; selected.value = null; detail.value = null; detailError.value = ''; detailLoading.value = false }
watch(detailOpen, value => { if (!value) closeDetail() })
defineExpose({ open })
onUnmounted(() => { requestNumber++; detailNumber++ })
</script>

<style scoped>
.resource-hash { font-family: monospace; font-size: 11px !important; color: #8a969e !important; }
.writing-references { min-width: 0; border-left: 1px solid #e8ecef; padding-left: 30px; }
.reference-heading { display: flex; align-items: center; gap: 8px; margin-top: 5px; }.reference-heading h3 { margin: 0; font-size: 14px; font-weight: 600; }.reference-heading > .el-icon { color: #5b867c; font-size: 18px; }.reference-count { margin-left: auto; font-size: 12px; color: #849099; }
.reference-meta { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; margin: 13px 0 18px; color: #89949c; font-size: 11px; }.reference-meta :deep(.el-tag) { font-size: 10px; height: 20px; border-color: #e3e7eb; color: #86919a; }
.reference-filters { display: grid; gap: 10px; }.filter-pair { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 8px; }.reference-filters :deep(.el-select) { min-width: 0; }.reference-filters :deep(.el-input-group__append) { padding: 0 12px; }.reference-filters :deep(.el-input__inner), .reference-filters :deep(.el-select__selected-item) { font-size: 12px; }
.reference-list { list-style: none; margin: 0; padding: 0; }.reference-list li { display: flex; gap: 12px; padding: 19px 0; border-bottom: 1px solid #edf0f2; }.paper-marker { width: 34px; height: 44px; display: flex; flex: 0 0 34px; align-items: center; justify-content: center; gap: 3px; flex-direction: column; border: 1px solid #dce4e1; border-radius: 4px; background: #f4f8f6; color: #6f9386; }.paper-marker .el-icon { font-size: 17px; }.paper-marker small { font-size: 8px; }.reference-copy { display: flex; flex-direction: column; gap: 7px; min-width: 0; flex: 1; }.paper-title { border: 0; background: transparent; padding: 0; text-align: left; width: 100%; font-size: 12px; color: #465963; line-height: 1.8; font-weight: 500; overflow-wrap: anywhere; border-radius: 0; white-space: normal; cursor: pointer; }.paper-title:hover { color: #843447; }.paper-title:focus-visible { outline: 2px solid #a26270; outline-offset: 3px; }.reference-copy > span, .reference-copy > small { color: #8c979f; font-size: 11px; overflow-wrap: anywhere; }.paper-actions { display: flex; gap: 6px; justify-content: space-between; align-items: center; }.paper-actions .el-button { padding: 4px 0; height: 24px; font-size: 11px; }.paper-actions .el-button + .el-button { margin: 0; }
.reference-empty { display: flex; flex-direction: column; align-items: center; gap: 13px; padding: 38px 8px; color: #8f9ca5; text-align: center; }.reference-empty .el-icon { font-size: 28px; color: #bdc8ce; }.reference-empty strong { font-size: 12px; font-weight: 400; }.reference-empty > span { font-size: 11px; line-height: 1.8; overflow-wrap: anywhere; }.reference-loading { padding: 25px 0; }.reference-pagination { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-top: 12px; font-size: 11px; color: #86939b; }.reference-pagination :deep(.el-pagination) { flex-shrink: 0; }
.all-references { display: flex; justify-content: space-between; align-items: center; font-size: 12px; padding: 20px 0; color: #7b878f; }.recommendation-state { display: flex; gap: 12px; align-items: center; border-top: 1px solid #e9ecef; padding-top: 23px; color: #b2a3a9; }.recommendation-state > .el-icon { font-size: 20px; }.recommendation-state > div { display: flex; flex-direction: column; gap: 7px; }.recommendation-state strong { font-size: 12px; font-weight: 500; color: #85909a; }.recommendation-state span { font-size: 11px; color: #9ca7ae; }
.detail-title { font-size: 20px; line-height: 1.6; font-weight: 600; margin: 0 0 16px; overflow-wrap: anywhere; }.detail-tags { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 25px; font-size: 12px; color: #7d8d96; }.paper-metadata { margin: 0; display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 20px; }.paper-metadata .wide { grid-column: 1 / -1; }.paper-metadata > div { min-width: 0; }.paper-metadata dt { font-size: 12px; color: #8c989f; margin-bottom: 7px; }.paper-metadata dd { margin: 0; font-size: 13px; line-height: 1.8; overflow-wrap: anywhere; color: #465862; }.paper-metadata a { color: #855065; }.paper-metadata a .el-icon { vertical-align: middle; margin-left: 5px; }
.paper-content { border-top: 1px solid #e8ecef; padding-top: 20px; margin-top: 26px; }.paper-content h3 { font-size: 14px; margin: 0 0 18px; font-weight: 500; }.paper-text { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.9; font-size: 13px; color: #53636c; }.paper-unavailable { display: flex; align-items: center; flex-direction: column; gap: 12px; padding: 35px 8px; color: #8c9aa4; }.paper-unavailable .el-icon { font-size: 30px; color: #b6c3cb; }.paper-unavailable strong { font-size: 13px; font-weight: 400; text-align: center; }.paper-unavailable span { font-size: 12px; }.paper-table { overflow-x: auto; }.paper-table table { border-collapse: collapse; font-size: 12px; width: 100%; }.paper-table td { border: 1px solid #e7ecef; padding: 10px; overflow-wrap: anywhere; min-width: 100px; }.excerpt-status { font-size: 12px; color: #9a7e53; margin-top: 14px; }.detail-error { display: flex; align-items: flex-start; flex-direction: column; gap: 16px; font-size: 13px; line-height: 1.8; color: #a05c61; }.detail-footer { display: flex; justify-content: flex-end; gap: 12px; flex-wrap: wrap; }
@media (max-width: 1150px) { .writing-references { padding-left: 22px; } }
@media (max-width: 900px) { .writing-references { border-left: 0; border-top: 1px solid #e5e9ec; margin-top: 32px; padding: 25px 0 0; }.reference-list { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 0 24px; } }
@media (max-width: 600px) { .reference-list { grid-template-columns: minmax(0, 1fr); }.paper-metadata { grid-template-columns: minmax(0, 1fr); gap: 18px; }.detail-title { font-size: 18px; } }
@container (max-width: 760px) { .writing-references { border-left: 0; border-top: 1px solid #e5e9ec; margin-top: 32px; padding: 25px 0 0; }.reference-list { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 0 24px; } }
@container (max-width: 550px) { .reference-list { grid-template-columns: minmax(0, 1fr); } }
.reference-heading h3 { font-size: 16px; }
.reference-count, .reference-meta { font-size: 13px; color: #5f6b74; }
.reference-meta { margin: 8px 0 10px; }
.reference-list li { padding-block: 12px; }
.reference-copy { gap: 5px; }
.paper-title { font-size: 15px; line-height: 1.5; }
.reference-copy > span, .reference-copy > small, .paper-actions .el-button { font-size: 13px; color: #596873; }
.all-references { padding-block: 12px; font-size: 14px; }
</style>

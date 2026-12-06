<template>
  <section class="batch-results" :class="{ 'mixed-checks': hasFormat && (hasTerms || hasStructure) }" aria-label="批次论文检测结果">
    <div class="result-heading"><div><h3>批次 #{{ job.id }} · 论文检测结果</h3><span>创建于 {{ formatBatchTime(job.created_at) }} · {{ hasFormat ? `格式阈值 ${formatRate(job.pass_threshold)}` : [hasTerms && '术语检测', hasStructure && '结构合理性'].filter(Boolean).join('、') }}</span></div><div class="batch-result-actions"><span class="batch-state" :data-state="job.status">{{ batchState(job.status) }}</span><slot name="actions" /></div></div>
    <div class="batch-statistics">
      <div><strong>{{ job.papers.length }}</strong><span>论文记录</span></div><div v-if="hasFormat"><strong class="success">{{ counts.thresholdPassed }}</strong><span>格式达标</span></div><div v-if="hasFormat"><strong class="revision">{{ counts.needsRevision }}</strong><span>格式低于阈值</span></div><div v-if="hasTerms"><strong class="success">{{ termCompleted }}</strong><span>术语已完成</span></div><div><strong class="danger">{{ counts.executionFailed }}</strong><span>失败或部分未完成</span></div><div><strong>{{ counts.pending }}</strong><span>待检测 / 待核对</span></div>
    </div>
    <el-alert v-if="job.papers.length !== job.total_papers" :title="`批次声明 ${job.total_papers} 篇，当前取得 ${job.papers.length} 条论文记录。`" type="warning" :closable="false" />
    <el-alert v-if="counts.unknownRate" :title="finiteRate(job.pass_threshold) ? `${counts.unknownRate} 篇检测完成但未返回有效通过率，未计入达到或低于阈值的数量。` : '批次阈值无效，未计算达到或低于阈值的数量。'" type="warning" :closable="false" />
    <div class="result-toolbar"><el-input v-model="query" :prefix-icon="Search" placeholder="姓名、学号或文件名" clearable aria-label="搜索批次论文" /><el-select v-model="filter" aria-label="筛选批次论文结果"><el-option label="全部论文" value="all" /><el-option v-if="hasFormat" label="格式达到阈值" value="passed" /><el-option v-if="hasFormat" label="格式低于阈值" value="revision" /><el-option label="失败或部分未完成" value="failed" /><el-option label="待检测 / 待核对" value="unknown" /></el-select><span>{{ filtered.length }} 篇</span></div>
    <el-table :data="pageRows" row-key="id" class="batch-paper-table" empty-text="没有匹配的论文">
      <el-table-column label="学生与论文" min-width="200"><template #default="{ row }"><div class="paper-identity"><el-icon><Document /></el-icon><div><strong>{{ row.original_filename }}</strong><small>{{ row.student_name || '姓名未记录' }} · {{ row.student_id || '学号未记录' }}</small></div></div></template></el-table-column>
      <el-table-column label="检测执行" width="105"><template #default="{ row }"><span class="paper-state" :data-state="row.check_status">{{ paperState(row.check_status) }}</span></template></el-table-column>
      <el-table-column v-if="hasFormat" label="格式通过率" width="105"><template #default="{ row }"><span :class="['rate', thresholdState(row, job.pass_threshold)]">{{ formatRate(row.pass_rate) }}</span></template></el-table-column>
      <el-table-column v-if="hasTerms" label="术语结果" min-width="175"><template #default="{ row }"><BatchTermSummary :result="row.term_check" /></template></el-table-column>
      <el-table-column v-if="hasStructure" label="结构合理性" min-width="125"><template #default="{ row }"><el-button v-if="row.structure_check" link :loading="loadingPaper === row.id" :disabled="!job.can_discuss || !['partial','completed'].includes(row.structure_check.status)" @click="openStructure(row)">{{ row.structure_check.status === 'pending' ? '结构待检测' : row.structure_check.status === 'failed' ? '结构检查失败' : '查看结构报告' }}</el-button></template></el-table-column>
      <el-table-column label="审核与说明" min-width="160"><template #default="{ row }"><span class="review-state" :data-state="row.review_status">{{ reviewState(row.review_status) }}</span><span v-if="row.error_message" class="paper-error">{{ row.error_message }}</span></template></el-table-column>
      <el-table-column label="文件" width="170"><template #default="{ row }"><div class="paper-actions"><el-button link :icon="Document" :disabled="!row.original_path || !!downloadKey" @click="download(row, 'original')">原文</el-button><el-button link :icon="Download" :disabled="!row.report_path || !!downloadKey" @click="download(row, 'report')">报告</el-button><el-button link :icon="EditPen" :disabled="!row.annotated_path || !!downloadKey" @click="download(row, 'annotated')">批注</el-button></div></template></el-table-column>
    </el-table>
    <div class="mobile-paper-list"><article v-for="paper in pageRows" :key="paper.id"><strong>{{ paper.original_filename }}</strong><small>{{ paper.student_name || '姓名未记录' }} · {{ paper.student_id || '学号未记录' }}</small><div class="mobile-paper-outcome"><span class="paper-state" :data-state="paper.check_status">{{ paperState(paper.check_status) }}</span><span v-if="hasFormat" :class="['rate', thresholdState(paper, job.pass_threshold)]">{{ formatRate(paper.pass_rate) }}</span><span class="review-state" :data-state="paper.review_status">{{ reviewState(paper.review_status) }}</span></div><BatchTermSummary v-if="hasTerms" :result="paper.term_check" /><el-button v-if="paper.structure_check" link :loading="loadingPaper === paper.id" :disabled="!job.can_discuss || !['partial','completed'].includes(paper.structure_check.status)" @click="openStructure(paper)">{{ paper.structure_check.status === 'pending' ? '结构待检测' : paper.structure_check.status === 'failed' ? '结构检查失败' : '查看结构报告' }}</el-button><p v-if="paper.error_message" class="paper-error">{{ paper.error_message }}</p><div class="paper-actions"><el-button link :icon="Document" :disabled="!paper.original_path || !!downloadKey" @click="download(paper, 'original')">原文</el-button><el-button link :icon="Download" :disabled="!paper.report_path || !!downloadKey" @click="download(paper, 'report')">报告</el-button><el-button link :icon="EditPen" :disabled="!paper.annotated_path || !!downloadKey" @click="download(paper, 'annotated')">批注</el-button></div></article><el-empty v-if="!pageRows.length" description="没有匹配的论文" :image-size="55" /></div>
    <el-pagination v-if="filtered.length > 10" v-model:current-page="page" :total="filtered.length" :page-size="10" :pager-count="5" layout="prev, pager, next" class="result-pagination" />
    <el-dialog v-model="structureOpen" :title="reportTitle" width="min(900px, 96vw)" append-to-body destroy-on-close>
      <PaperStructureResult v-if="reportData" :data="reportData" />
    </el-dialog>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Document, Download, EditPen, Search } from '@element-plus/icons-vue'
import PaperStructureResult from './PaperStructureResult.vue'
import { operatorService, type BatchJobDetail, type PaperCheckResult } from '@/api/operatorService'
import { batchPaperFailed, batchResultCounts, batchState, downloadBatchArtifact, finiteRate, formatBatchTime, formatRate, paperState, reviewState, thresholdState } from '@/api/batchUi'
import BatchTermSummary from './BatchTermSummary.vue'

const props = defineProps<{ job: BatchJobDetail }>()
const query = ref(''), filter = ref('all'), page = ref(1), downloadKey = ref('')
const counts = computed(() => batchResultCounts(props.job))
const hasFormat = computed(() => props.job.papers.some(paper => paper.review_status !== 'not_applicable'))
const hasTerms = computed(() => props.job.papers.some(paper => paper.term_check))
const hasStructure = computed(() => props.job.papers.some(p => p.structure_check))
type StructureData = InstanceType<typeof PaperStructureResult>['$props']['data']
const structureOpen = ref(false), reportData = ref<StructureData>(), reportTitle = ref('结构合理性报告'), loadingPaper = ref<number>()
async function openStructure(paper: PaperCheckResult) {
  const batchId = props.job.id
  loadingPaper.value = paper.id
  try {
    const res = await operatorService.getPaperDetail(paper.id)
    if (loadingPaper.value !== paper.id || batchId !== props.job.id) return
    const result = res.paper?.details_json?.structure_check
    if (!res.success || res.paper?.id !== paper.id || res.paper?.batch_job_id !== batchId || !result?.data) throw Error(result?.message || '本轮结构报告不可用')
    reportTitle.value = paper.original_filename + ' · 结构合理性'
    reportData.value = result.data as StructureData; structureOpen.value = true
  } catch (error: any) { ElMessage.error(error.message || '未能读取结构报告') }
  finally { if (loadingPaper.value === paper.id) loadingPaper.value = undefined }
}
const termCompleted = computed(() => props.job.papers.filter(paper => paper.term_check?.status === 'completed').length)
const filtered = computed(() => props.job.papers.filter(paper => {
  const text = `${paper.original_filename} ${paper.student_id} ${paper.student_name}`.toLocaleLowerCase()
  if (!text.includes(query.value.trim().toLocaleLowerCase())) return false
  if (filter.value === 'all') return true
  if (filter.value === 'failed') return batchPaperFailed(paper)
  if (filter.value === 'unknown') return !batchPaperFailed(paper) && paper.term_check?.status !== 'completed' && paper.structure_check?.status !== 'completed' && thresholdState(paper, props.job.pass_threshold) === 'unknown'
  return thresholdState(paper, props.job.pass_threshold) === filter.value
}))
const pageRows = computed(() => filtered.value.slice((page.value - 1) * 10, page.value * 10))
watch([query, filter, () => props.job.id], () => { page.value = 1 })
async function download(paper: PaperCheckResult, kind: 'original' | 'report' | 'annotated') {
  if (downloadKey.value) return
  downloadKey.value = `${paper.id}-${kind}`
  try {
    await downloadBatchArtifact(`/api/operator/batch/papers/${paper.id}/open-${kind}`,
      kind === 'original' ? paper.original_filename : `${paper.student_id}_${paper.student_name}_${kind === 'report' ? '检查报告.txt' : '批注文档.docx'}`)
  } catch (failure: any) { ElMessage.error(failure.message || '下载失败') }
  finally { downloadKey.value = '' }
}
</script>

<style scoped>
.batch-results { color: #3e4e57; min-width: 0; container-type: inline-size; }.result-heading { display: flex; align-items: flex-start; justify-content: space-between; gap: 15px; }.result-heading h3 { margin: 0 0 8px; font-size: 16px; font-weight: 600; }.result-heading > div > span { font-size: 12px; color: #9aa3aa; }.batch-state { font-size: 12px; white-space: nowrap; color: #658978; }.batch-state[data-state=running] { color: #688eaa; }.batch-state[data-state=failed] { color: #b36c62; }.batch-state[data-state=cancelled], .batch-state[data-state=uncertain] { color: #ad945c; }
.batch-statistics { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 14px; padding: 26px 0; }.batch-statistics > div { display: flex; flex-direction: column; gap: 8px; }.batch-statistics strong { font-size: 25px; font-weight: 500; color: #6f7d88; }.batch-statistics span { font-size: 11px; color: #9aabb0; line-height: 1.5; }.batch-statistics .success { color: #4f8d7e; }.batch-statistics .revision { color: #b39a62; }.batch-statistics .danger { color: #b67368; }.batch-results > .el-alert { margin-bottom: 14px; }
.result-toolbar { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; margin: 8px 0 18px; }.result-toolbar > .el-input { max-width: 320px; }.result-toolbar > .el-select { width: 165px; }.result-toolbar > span { margin-left: auto; font-size: 12px; color: #9aa5ac; }.paper-identity { display: flex; gap: 10px; align-items: center; }.paper-identity > .el-icon { color: #7b9c91; flex-shrink: 0; }.paper-identity strong { display: block; font-size: 12px; font-weight: 500; color: #586873; line-height: 1.7; overflow-wrap: anywhere; }.paper-identity small { display: block; color: #99a3ab; font-size: 11px; line-height: 1.7; margin-top: 4px; }.paper-state, .review-state, .rate { font-size: 12px; color: #9ca5ad; }.paper-state[data-state=completed], .review-state[data-state=reviewed], .rate.passed { color: #608d7c; }.paper-state[data-state=failed] { color: #b06f66; }.review-state[data-state=needs_revision], .rate.revision { color: #a88b54; }.paper-error { display: block; font-size: 11px; line-height: 1.7; margin-top: 5px; color: #b87d71; overflow-wrap: anywhere; }.paper-actions { display: flex; gap: 10px; }.paper-actions .el-button { margin: 0; font-size: 12px; }.result-pagination { justify-content: flex-end; margin-top: 20px; }
@media (max-width: 600px) { .batch-statistics { grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 22px 14px; }.batch-statistics strong { font-size: 23px; }.result-heading { flex-direction: column; }.result-toolbar > .el-input { max-width: none; width: 100%; }.result-toolbar > .el-select { flex: 1; }.result-heading h3 { font-size: 15px; } }
.mobile-paper-list { display: none; }.mobile-paper-list article { padding: 18px 0; border-bottom: 1px solid #e8edf0; }.mobile-paper-list article > strong { display: block; font-size: 12px; line-height: 1.8; font-weight: 500; overflow-wrap: anywhere; color: #5a6c77; }.mobile-paper-list article > small { display: block; font-size: 11px; margin-top: 6px; color: #9ca6af; }.mobile-paper-outcome { display: flex; flex-wrap: wrap; gap: 16px; margin: 14px 0; }.mobile-paper-list .paper-error { margin-bottom: 14px; }.mobile-paper-list .paper-actions { gap: 22px; }
.result-heading { flex-wrap: wrap; gap: 8px 12px; }
.result-heading h3 { margin-bottom: 3px; }
.result-heading > div > span { color: #61707a; }
.batch-result-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 8px; }
.batch-result-actions :deep(.el-button) { margin: 0; }
.batch-statistics { grid-template-columns: repeat(auto-fit, minmax(min(105px, 100%), 1fr)); gap: 8px 12px; padding: 10px 0; border-bottom: 1px solid #e8edef; }
.batch-statistics > div { gap: 2px; }
.batch-statistics strong { font-size: 22px; line-height: 1.2; color: #445762; }
.batch-statistics span, .result-toolbar > span { color: #61707a; font-size: 12px; }
.result-toolbar { gap: 8px; margin: 10px 0; }
.result-pagination { margin-top: 10px; }
.mobile-paper-list article { padding: 10px 0; }
.mobile-paper-outcome { gap: 8px 12px; margin: 6px 0; }
@container (max-width: 920px) { .mixed-checks .batch-paper-table { display: none; }.mixed-checks .mobile-paper-list { display: block; } }
@container (max-width: 740px) { .batch-paper-table { display: none; }.mobile-paper-list { display: block; } }
</style>

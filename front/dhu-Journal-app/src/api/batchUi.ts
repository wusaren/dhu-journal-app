import type { BatchJobDetail, PaperCheckResult } from './operatorService'

export const batchStateLabels: Record<string, string> = {
  pending: '等待检测', running: '检测中', cancelling: '正在停止', completed: '检测结束',
  failed: '批次执行失败', cancelled: '已停止', uncertain: '执行状态待核对',
}
export const batchState = (value: string) => batchStateLabels[value] || '状态待核对'
export const isBatchActive = (value: string) => ['pending', 'running', 'cancelling'].includes(value)
export const paperState = (value: string) => ({ pending: '待检测', running: '检测中', completed: '检测完成', failed: '执行失败', partial: '部分未完成' } as Record<string, string>)[value] || '待核对'
export const reviewState = (value: string) => ({ pending: '待审核', reviewed: '已通过', needs_revision: '需修改', not_applicable: '不适用' } as Record<string, string>)[value] || '待核对'
export const batchPaperFailed = (paper: PaperCheckResult) => ['failed', 'partial'].includes(paper.check_status)
export function finiteRate(value: unknown): value is number { return typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= 100 }
export const formatRate = (value: unknown) => finiteRate(value) ? `${value.toFixed(1)}%` : '--'
export const formatBatchTime = (value: string | null) => {
  if (!value || Number.isNaN(new Date(value).getTime())) return '--'
  return new Date(value).toLocaleString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })
}
export function thresholdState(paper: PaperCheckResult, threshold: number) {
  if (!['completed', 'partial'].includes(paper.check_status) || !finiteRate(paper.pass_rate) || !finiteRate(threshold)) return 'unknown'
  return paper.pass_rate >= threshold ? 'passed' : 'revision'
}
export function batchResultCounts(job: BatchJobDetail) {
  return job.papers.reduce((counts, paper) => {
    const state = thresholdState(paper, job.pass_threshold)
    if (state === 'passed') counts.thresholdPassed++
    else if (state === 'revision') counts.needsRevision++
    if (batchPaperFailed(paper)) counts.executionFailed++
    else if (paper.check_status === 'completed' && state === 'unknown' && paper.review_status !== 'not_applicable') counts.unknownRate++
    else if (paper.check_status !== 'completed') counts.pending++
    return counts
  }, { thresholdPassed: 0, needsRevision: 0, executionFailed: 0, pending: 0, unknownRate: 0 })
}
export interface ImportNotice { filename: string; reason: string }
export function prepareBatchFiles(files: readonly File[]) {
  const names = new Map<string, number>()
  files.forEach(file => names.set(file.name.toLowerCase(), (names.get(file.name.toLowerCase()) || 0) + 1))
  const accepted: File[] = [], rejected: ImportNotice[] = []
  for (const file of files) {
    const reason = !/\.docx$/i.test(file.name) ? '仅接收 DOCX 文件'
      : file.name.startsWith('~$') ? 'Word 临时文件'
      : file.size === 0 ? '空文件'
      : file.size > 10 * 1024 * 1024 ? '超过单篇 10 MB 限制'
      : (names.get(file.name.toLowerCase()) || 0) > 1 ? '存在同名文件，请先重命名' : ''
    if (reason) rejected.push({ filename: file.name, reason })
    else accepted.push(file)
  }
  return { accepted, rejected }
}
export async function downloadBatchArtifact(url: string, filename: string) {
  if (!/^\/api\/operator\/batch\/(?:export-excel\/\d+|papers\/\d+\/open-(?:original|report|annotated))$/.test(url)) throw new Error('下载地址不正确')
  const response = await fetch(url, { credentials: 'include' })
  if (!response.ok) throw new Error(response.status === 404 ? '该批次文件已不可用，不会替换成其他报告。' : '文件下载失败，请检查登录状态后重试')
  const objectUrl = URL.createObjectURL(await response.blob()), link = document.createElement('a')
  link.href = objectUrl; link.download = filename; link.click()
  setTimeout(() => URL.revokeObjectURL(objectUrl), 1000)
}

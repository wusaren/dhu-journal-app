import type { PaperCheckRun } from '../../api/paperCheckHistoryService'

export type StudentRunSummary = Pick<PaperCheckRun, 'id' | 'title' | 'kind' | 'status' | 'incomplete' | 'createdAt' | 'total' | 'passed' | 'failed'>
export interface StudentCheckSummary {
  runCount: number
  formatRunCount: number
  termRunCount: number
  latestRun: StudentRunSummary | null
  latestFormatRun: StudentRunSummary | null
}

const labels: Record<PaperCheckRun['status'], string> = {
  completed: '检测完成', partial: '部分项目未完成', running: '尚未取得结果',
  failed: '检测执行失败', uncertain: '执行状态待核对',
}
const validCount = (value: number | null) => value != null && Number.isSafeInteger(value) && value >= 0

export function latestFormatOverview(summary?: StudentCheckSummary) {
  if (!summary) return { state: '概览暂不可用', detail: '' }
  const run = summary.latestFormatRun
  if (!run) return { state: '暂无格式检测', detail: '' }
  if (run.kind !== 'format') return { state: '格式记录待核对', detail: '' }
  const state = labels[run.status] || '执行状态待核对'
  if (!['completed', 'partial'].includes(run.status)) return { state, detail: '尚未确认最终检测结果' }
  const detail = validCount(run.total) && validCount(run.failed)
    ? `${run.total} 项检查 · ${run.failed} 项未通过` : '检查汇总未完整返回'
  return { state, detail }
}

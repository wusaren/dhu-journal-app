import type { PaperCheckRun, WritingAdviceOrigin } from './paperCheckHistoryService'
import type { SavedWritingAdvice, WritingFields } from './writingRequirementsService'

export const paperCheckKinds = ['format', 'terms', 'numeric', 'structure'] as const
export type PaperCheckKind = typeof paperCheckKinds[number]

export type WritingCheckContext = Pick<WritingFields, 'title' | 'discipline' | 'direction' | 'outcome_type'> & { advice?: WritingAdviceOrigin }

export function savedAdviceCheckContext(advice: SavedWritingAdvice): WritingCheckContext {
  return { ...advice.fields, advice: { schemaVersion: 1, adviceId: advice.id, fields: { ...advice.fields },
    generatedAt: advice.result.generated_at, savedAt: advice.saved_at } }
}

export function writingCheckSnapshot(fields: WritingFields): WritingCheckContext | null {
  const result = { title: fields.title.trim().slice(0, 200), discipline: fields.discipline.trim().slice(0, 100),
    direction: fields.direction.trim().slice(0, 150),
    ...(fields.outcome_type ? { outcome_type: fields.outcome_type } : {}) }
  return result.title || result.discipline || result.direction ? result : null
}

export function isCheckReference(value: unknown): value is string {
  if (typeof value !== 'string') return false
  const match = /^[a-f0-9]{32}-([1-9][0-9]*)-(format|terms|numeric|structure)$/.exec(value)
  return !!match && Number.isSafeInteger(Number(match[1])) && Number(match[1]) <= 2147483647
}

export function recheckBlockReason(row: PaperCheckRun): string {
  if (!isCheckReference(row.id) || !Number.isInteger(row.fileId) || row.fileId < 1 || !row.id.endsWith(`-${row.fileId}-${row.kind}`)) return '检测轮次或论文编号不正确。'
  if (row.formatProfile !== 'master_thesis') return '请在对应论文类型的页面准备复检。'
  if (!['completed', 'partial', 'failed'].includes(row.status)) return '原轮次尚未取得可靠的最终状态，请先核对原请求。'
  return ''
}

export function recheckModules(row: PaperCheckRun, allowed: string[]): string[] {
  if (row.kind !== 'format' || !Array.isArray(row.modules) || !row.modules.length
    || row.modules.some(id => !allowed.includes(id)) || new Set(row.modules).size !== row.modules.length) return []
  return [...row.modules]
}

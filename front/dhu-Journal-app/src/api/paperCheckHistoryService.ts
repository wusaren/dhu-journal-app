import apiClient from './axios'
import type { PaperCheckKind } from './degreeWorkflowUi'
import type { WritingFields } from './writingRequirementsService'
export { paperCheckKinds, type PaperCheckKind } from './degreeWorkflowUi'

export interface WritingAdviceOrigin {
  schemaVersion: 1; adviceId: string; fields: WritingFields; generatedAt: string; savedAt: string
}
export const paperCheckLabels: Record<PaperCheckKind, string> = {
  format: '格式检测', terms: '术语检测', numeric: '数值一致性', structure: '结构合理性',
}

export interface PaperCheckRun {
  id: string; serverRunId: string; fileId: number; title: string; kind: PaperCheckKind
  numericLanguage?: 'zh' | 'en'
  modules: string[] | null; formatProfile: string; source: 'workspace' | 'agent'
  status: 'completed' | 'partial' | 'failed' | 'running' | 'uncertain'
  incomplete: boolean; hasResult: boolean; createdAt: string; completedAt: string | null
  total: number | null; passed: number | null; failed: number | null
  reportUrl: string | null; annotatedUrl: string | null
  writingOrigin?: WritingAdviceOrigin | null
}
export interface SavedCheckPart {
  record: PaperCheckRun | null
  result: { success: boolean; data?: Record<string, any>; message?: string; status?: string } | null
}
export interface SavedCheck extends SavedCheckPart {
  checkKind?: 'combined'
  checks?: SavedCheckPart[]
  requestedKinds?: PaperCheckKind[]
  status?: string; accepted?: boolean; message?: string
  requestId?: string
}
export interface CheckEnvelope<T> { success: boolean; data?: T; message?: string; replayed?: boolean }
export interface HistoryQuery {
  q?: string; kind?: string; source?: string; from_date?: string; to_date?: string
  page: number; page_size: number; format_profile?: string
  writing_advice_id?: string
}
// Known validation failures are not ambiguous transport failures. Never retry a POST automatically.
const statusConfig = { validateStatus: (status: number) => (status >= 200 && status < 300) || [400, 404, 409, 422].includes(status) }
export const paperCheckHistoryService = {
  list(query: HistoryQuery) {
    return apiClient.get('/paper-checks/runs', { params: query }) as unknown as Promise<CheckEnvelope<{ items: PaperCheckRun[]; total: number; page: number; pageSize: number }>>
  },
  result(reference: string) {
    return apiClient.get(`/paper-checks/runs/${encodeURIComponent(reference)}`, statusConfig) as unknown as Promise<CheckEnvelope<SavedCheck>>
  },
  request(requestId: string) {
    return apiClient.get(`/paper-checks/requests/${encodeURIComponent(requestId)}`, statusConfig) as unknown as Promise<CheckEnvelope<SavedCheck>>
  },
  run(input: { request_id: string; file_id: number; kind: PaperCheckKind | 'combined' | 'selection'; checks?: PaperCheckKind[];
    numeric_language?: 'zh' | 'en'; format_profile: string; modules: string[]; writing_advice_id?: string }) {
    const includesStructure = input.kind === 'structure' || (input.kind === 'selection' && input.checks?.includes('structure'))
    return apiClient.post('/paper-checks/runs', includesStructure ? { ...input, semantic_review: true } : input, {
      timeout: input.kind === 'numeric' || input.checks?.includes('numeric') ? 350000 : 100000,
      validateStatus: status => statusConfig.validateStatus(status) || [403, 413, 503].includes(status)
    }) as unknown as Promise<CheckEnvelope<SavedCheck>>
  },
}

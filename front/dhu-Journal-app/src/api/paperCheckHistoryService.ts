import apiClient from './axios'
import type { WritingFields } from './writingRequirementsService'

export interface WritingAdviceOrigin {
  schemaVersion: 1; adviceId: string; fields: WritingFields; generatedAt: string; savedAt: string
}

export interface PaperCheckRun {
  id: string; serverRunId: string; fileId: number; title: string; kind: 'format' | 'terms'
  modules: string[] | null; formatProfile: string; source: 'workspace' | 'agent'
  status: 'completed' | 'partial' | 'failed' | 'running' | 'uncertain'
  incomplete: boolean; hasResult: boolean; createdAt: string; completedAt: string | null
  total: number | null; passed: number | null; failed: number | null
  reportUrl: string | null; annotatedUrl: string | null
  writingOrigin?: WritingAdviceOrigin | null
}
export interface SavedCheck {
  record: PaperCheckRun | null
  result: { success: boolean; data?: Record<string, any>; message?: string; status?: string } | null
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
  run(input: { request_id: string; file_id: number; kind: 'format' | 'terms'; format_profile: string; modules: string[]; writing_advice_id?: string }) {
    return apiClient.post('/paper-checks/runs', input, { validateStatus: status => statusConfig.validateStatus(status) || [403, 413, 503].includes(status) }) as unknown as Promise<CheckEnvelope<SavedCheck>>
  },
}

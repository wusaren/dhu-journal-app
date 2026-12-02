import apiClient from './axios'
import type { CheckEnvelope, HistoryQuery, PaperCheckRun, SavedCheck } from './paperCheckHistoryService'
import type { StudentCheckSummary } from '../features/degree/supervisionOverview'

export interface AdvisorState {
  accountId: number
  advisor: { id: number | null; username: string; available: boolean } | null
  revision: number
  updatedAt: string | null
}
export interface StudentLookup { id: number; username: string; summary: StudentCheckSummary }
interface Page<T> { items: T[]; total: number; page: number; pageSize: number }
const statusConfig = { validateStatus: (status: number) => status >= 200 && status < 300 || [400, 403, 404, 409, 413, 503].includes(status) }
const studentPath = (id: number) => `/supervision/students/${id}/runs`

export const supervisionService = {
  advisor() {
    return apiClient.get('/supervision/advisor', statusConfig) as unknown as Promise<CheckEnvelope<AdvisorState>>
  },
  link(accountId: number, username: string, revision: number) {
    return apiClient.put('/supervision/advisor', { account_id: accountId, advisor_username: username, revision, consent: true }, statusConfig) as unknown as Promise<CheckEnvelope<AdvisorState>>
  },
  unlink(accountId: number, revision: number) {
    return apiClient.delete('/supervision/advisor', { ...statusConfig, data: { account_id: accountId, revision } }) as unknown as Promise<CheckEnvelope<AdvisorState>>
  },
  lookupStudent(username: string) {
    return apiClient.post('/supervision/student-lookup', { username }, statusConfig) as unknown as Promise<CheckEnvelope<StudentLookup>>
  },
  history(studentId: number, query: HistoryQuery) {
    return apiClient.get(studentPath(studentId), { ...statusConfig, params: query }) as unknown as Promise<CheckEnvelope<Page<PaperCheckRun>>>
  },
  result(studentId: number, reference: string) {
    return apiClient.get(`${studentPath(studentId)}/${encodeURIComponent(reference)}`, statusConfig) as unknown as Promise<CheckEnvelope<SavedCheck>>
  },
}

import api from './axios'
import type { KnowledgeExcerpt, KnowledgeResource } from './knowledgeService'

export interface WritingFields {
  title: string; discipline: string; direction: string; stage: string; requirements: string
}
export interface WritingAttachment {
  id: string; filename: string; suffix: string; byteSize: number; sha256: string; textLength: number
}
export interface SavedWritingDraft {
  revision: number; fields: WritingFields; attachment: WritingAttachment | null; updatedAt: string | null; cleanupWarning?: string
}
interface Reply<T> { success: boolean; data?: T; code?: string; message?: string }
export interface WritingMatch {
  resource: KnowledgeResource
  match_basis?: 'topic' | 'discipline' | 'requirements' | 'metadata' | 'clause'
  reasons: { input_field: string; input_label: string; source_field: string; source_label: string; text: string; text_truncated: boolean; matched_terms: string[]; exact_phrase: boolean }[]
  excerpts: (KnowledgeExcerpt & { input_labels?: string[] })[]
}
export interface WritingMatchGroup { items: WritingMatch[]; total: number; page: number; page_size: number }
export interface WritingMatchResult {
  status: 'matched' | 'no_match' | 'needs_details'; method: string; model_used: boolean; embedding_used: boolean
  detector_linked: boolean; requirements_saved: boolean; clause_query_limited: boolean; available_sources: number
  paper_match_mode?: 'topic' | 'discipline' | 'requirements' | 'none'
  groups: { papers: WritingMatchGroup; standards: WritingMatchGroup }
}
export interface WritingAdviceSource extends KnowledgeExcerpt {
  excerpt_truncated: boolean; content_kind: string; version_status: string
}
export interface WritingAdvicePreview {
  preview_token: string; fields: WritingFields; sources: WritingAdviceSource[]; expires_in: number
  model_used: false; attachment_included: false
}
export interface WritingAdvice {
  summary: string
  outline: { title: string; points: string[]; citation_ids: string[] }[]
  suggestions: { text: string; citation_ids: string[] }[]
  questions: string[]
}
export interface WritingAdviceResult {
  advice: WritingAdvice; sources: WritingAdviceSource[]; generated_at: string; model_used: true
  executed_by: string; detector_linked: false; requirements_saved: false; attachment_included: false
  fields?: WritingFields; generation_id?: string; save_token?: string
}
export interface WritingAdviceHistoryItem {
  id: string; title: string; discipline: string; direction: string; stage: string
  generated_at: string; saved_at: string; source_count: number; summary: string
}
export interface SavedWritingAdvice {
  id: string; schema_version: number; fields: WritingFields; result: WritingAdviceResult; saved_at: string
}
const root = '/writing-requirements/draft'
const options = { validateStatus: (status: number) => status >= 200 && status < 300 || [400, 404, 409, 413].includes(status) }
const adviceOptions = { timeout: 70000, validateStatus: (status: number) => status >= 200 && status < 300 || [400, 409, 413, 422, 429, 500, 502, 503, 504].includes(status) }
const historyOptions = { timeout: 20000, validateStatus: (status: number) => status >= 200 && status < 300 || [400, 404, 409, 410, 413, 500].includes(status) }
const historyRoot = '/writing-requirements/advice/history'
export const emptyWritingFields = (): WritingFields => ({ title: '', discipline: '', direction: '', stage: 'proposal', requirements: '' })
export const writingRequirementsService = {
  get: () => api.get(root, options) as unknown as Promise<Reply<SavedWritingDraft>>,
  save: (revision: number, fields: WritingFields) => api.put(root, { revision, fields }, options) as unknown as Promise<Reply<SavedWritingDraft>>,
  clear: (revision: number) => api.delete(root, { ...options, data: { revision } }) as unknown as Promise<Reply<SavedWritingDraft>>,
  removeAttachment: (revision: number) => api.delete(root + '/attachment', { ...options, data: { revision } }) as unknown as Promise<Reply<SavedWritingDraft>>,
  upload: (revision: number, file: File) => {
    const body = new FormData(); body.append('revision', String(revision)); body.append('file', file)
    return api.post(root + '/attachment', body, { ...options, headers: { 'Content-Type': 'multipart/form-data' }, timeout: 120000 }) as unknown as Promise<Reply<SavedWritingDraft>>
  },
  text: () => api.get(root + '/attachment/text', options) as unknown as Promise<Reply<{ id: string; text: string }>>,
  matches: (fields: WritingFields, pages: { papers: number; standards: number }) => api.post('/writing-requirements/matches', { fields, pages, page_size: 4 }, options) as unknown as Promise<Reply<WritingMatchResult>>,
  advicePreview: (fields: WritingFields) => api.post('/writing-requirements/advice/preview', { fields }, adviceOptions) as unknown as Promise<Reply<WritingAdvicePreview>>,
  adviceGenerate: (fields: WritingFields, preview_token: string) => api.post('/writing-requirements/advice/generate', { fields, preview_token, consent: true }, adviceOptions) as unknown as Promise<Reply<WritingAdviceResult>>,
  saveAdvice: (save_token: string) => api.post(historyRoot, { save_token }, historyOptions) as unknown as Promise<Reply<SavedWritingAdvice>>,
  adviceHistory: (params: { q: string; stage: string; page: number; page_size: number }) => api.get(historyRoot, { ...historyOptions, params }) as unknown as Promise<Reply<{ items: WritingAdviceHistoryItem[]; total: number; page: number; page_size: number }>>,
  savedAdvice: (id: string) => api.get(historyRoot + '/' + encodeURIComponent(id), historyOptions) as unknown as Promise<Reply<SavedWritingAdvice>>,
  deleteAdvice: (id: string) => api.delete(historyRoot + '/' + encodeURIComponent(id), historyOptions) as unknown as Promise<Reply<{ id: string; deleted: boolean }>>,
  downloadUrl: '/api' + root + '/attachment/download',
}

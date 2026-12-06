import api from './axios'
import type { KnowledgeExcerpt, KnowledgeResource } from './knowledgeService'

export interface WritingFields {
  title: string; discipline: string; direction: string; requirements: string
  completed_work?: string
  outcome_type?: ResearchOutcome
}
export type ResearchOutcome = 'unspecified' | 'application' | 'algorithm' | 'hybrid'
export const researchOutcomeLabels: Record<ResearchOutcome, string> = { unspecified: '尚未确定', application: '应用为主', algorithm: '算法研究为主', hybrid: '算法与应用结合' }
export const writingFieldsSignature = (fields: WritingFields) => JSON.stringify([fields.title, fields.discipline, fields.direction, fields.requirements, fields.outcome_type || 'unspecified', fields.completed_work || ''])
export interface WritingAttachment {
  id: string; filename: string; suffix: string; byteSize: number; sha256: string; textLength: number
}
export interface SavedWritingDraft {
  revision: number; fields: WritingFields; attachment: WritingAttachment | null; updatedAt: string | null; cleanupWarning?: string
}
interface Reply<T> { success: boolean; data?: T; code?: string; message?: string }
export type EvidenceConditionKind = 'object' | 'method' | 'validation' | 'other'
export type EvidenceConditionMode = 'required' | 'preferred' | 'excluded'
export interface EvidenceCondition {
  text: string; kind: EvidenceConditionKind; mode: EvidenceConditionMode; terms: string[]
}
export interface EvidenceConditionPreview {
  conditions: (EvidenceCondition & { source?: 'title' | 'direction' | 'requirements' })[]
  reused_from?: { id: string; subject: string; checked_at: string }
  limited: boolean; preview_token: string
}
export interface EvidenceTermSuggestion {
  term: string; resource_id: string; title: string; sha256: string; citation_id: string; section: string
}
export interface EvidenceTermSuggestions {
  status: 'available' | 'none' | 'unavailable'; suggestions: EvidenceTermSuggestion[]
}
export type EvidenceResultStatus = 'direct' | 'borrow' | 'no_match'
export type EvidenceDecisionReason = 'linked_required' | 'excluded_term' | 'topic_unverified' | 'required_unverified'
  | 'no_required_core' | 'core_not_co_located' | 'required_not_linked'
export interface EvidenceConditionCheck {
  condition: string; mode: EvidenceConditionMode; status: 'supported' | 'background_only' | 'not_verified' | 'excluded_match'
  section?: string; citation_id?: string; matched_term?: string
}
export interface ReviewedWritingReference {
  resource_id: string; title: string; sha256: string; status: 'direct' | 'borrow'; reason: EvidenceDecisionReason; checks: EvidenceConditionCheck[]
  work_sections?: { aspect: string; title: string; location: string; citation_id: string }[]
}
export interface AutomaticWritingReferences {
  status: 'direct' | 'borrow' | 'no_match' | 'unavailable'; papers: ReviewedWritingReference[]
}
export interface EvidenceCandidate {
  resource_id: string; title: string; sha256: string; status: EvidenceResultStatus; reason?: EvidenceDecisionReason
  checks: EvidenceConditionCheck[]; unlinked_required: boolean; recall_source: 'lexical' | 'semantic' | 'hybrid'; advice_token?: string
}
export interface WritingEvidenceResult {
  status: EvidenceResultStatus; recall_terms_limited: boolean
  retrieval_mode: 'local_hybrid' | 'local_lexical'; fallback_reason?: string | null
  candidates: EvidenceCandidate[]
  checked_at?: string; save_token?: string
}
export interface SavedWritingEvidence {
  id: string; schema_version: number; subject: string; checked_at: string; saved_at: string
  conditions: EvidenceCondition[]; result: WritingEvidenceResult
}
export interface WritingEvidenceHistoryItem {
  id: string; subject: string; checked_at: string; saved_at: string
  status: EvidenceResultStatus; condition_count: number; candidate_count: number
}
export interface WritingMatch {
  resource: KnowledgeResource
  match_basis?: 'topic' | 'discipline' | 'requirements' | 'metadata' | 'clause' | 'fulltext'
  outcome_match?: 'unspecified' | 'compatible' | 'different'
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
  reference_structures?: { title: string; headings: string[]; notes: string[]; truncated: boolean }[]
  preview_token: string; fields: WritingFields; sources: WritingAdviceSource[]; expires_in: number
  model_used: false; embedding_used?: boolean; attachment_included: false
  retrieval_mode?: 'local' | 'hybrid' | 'reviewed' | 'research'; retrieval_reason?: string
  reviewed_reference?: ReviewedWritingReference
  automatic_references?: AutomaticWritingReferences
  confirmed_conditions?: { text: string; mode: EvidenceConditionMode }[]
}
export interface WritingEvidence { id: string; citation_id: string; quote: string }
export interface WritingAdvice {
  schema_version?: 2 | 3
  evidence?: WritingEvidence[]
  summary: string
  outline: { title: string; points: string[]; citation_ids: string[]; evidence_ids?: string[];
    children?: { title: string; children: { title: string }[] }[] }[]
  suggestions: { text: string; citation_ids: string[]; evidence_ids?: string[] }[]
  questions: string[]
}
export interface WritingAdviceResult {
  chapter_layout?: { algorithm: number[]; platform: number[]; mode: '同章' | '分章' | '待核对' }
  reference_structures?: { title: string; headings: string[]; notes: string[]; truncated: boolean }[]
  cohort_scale?: { version: 1; samples_per_type: number; groups: { outcome: 'application' | 'algorithm' | 'hybrid'
    pages: [number, number]; references: [number, number]; example: { pages: number; total: number; zh: number; en: number } }[] }
  advice: WritingAdvice; sources: WritingAdviceSource[]; generated_at: string; model_used: true
  executed_by: string; detector_linked: false; requirements_saved: false; attachment_included: false
  reviewed_reference?: ReviewedWritingReference
  automatic_references?: AutomaticWritingReferences
  outline_completion?: 'closing_added' | 'closing_moved'
  work_placements?: { mapped: { work: string; path: number[] }[]; needs_review: string[] }
  fields?: WritingFields; generation_id?: string; save_token?: string
}
export interface WritingAdviceHistoryItem {
  id: string; title: string; discipline: string; direction: string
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
const evidenceHistoryRoot = '/writing-requirements/evidence/history'
export const emptyWritingFields = (): WritingFields => ({ title: '', discipline: '', direction: '', requirements: '' })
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
  matches: (fields: WritingFields, pages: { papers: number; standards: number }, semanticConsent = false) => api.post('/writing-requirements/matches', { fields, pages, page_size: 4, ...(semanticConsent ? { semantic_consent: true } : {}) }, adviceOptions) as unknown as Promise<Reply<WritingMatchResult>>,
  evidencePreview: (fields: WritingFields) => api.post('/writing-requirements/evidence/preview', { fields }, adviceOptions) as unknown as Promise<Reply<EvidenceConditionPreview>>,
  reuseEvidence: (id: string, fields: WritingFields) => api.post(`${evidenceHistoryRoot}/${encodeURIComponent(id)}/reuse`, { fields }, historyOptions) as unknown as Promise<Reply<EvidenceConditionPreview>>,
  evidenceTerms: (fields: WritingFields, preview_token: string, condition: EvidenceCondition, signal?: AbortSignal) => api.post('/writing-requirements/evidence/terms', { fields, preview_token, condition }, { ...adviceOptions, signal }) as unknown as Promise<Reply<EvidenceTermSuggestions>>,
  evidenceCheck: (fields: WritingFields, preview_token: string, conditions: EvidenceCondition[]) => api.post('/writing-requirements/evidence/check', { fields, preview_token, conditions, confirmed: true }, adviceOptions) as unknown as Promise<Reply<WritingEvidenceResult>>,
  saveEvidence: (save_token: string) => api.post(evidenceHistoryRoot, { save_token }, historyOptions) as unknown as Promise<Reply<SavedWritingEvidence>>,
  evidenceHistory: (params: { q: string; page: number; page_size: number }) => api.get(evidenceHistoryRoot, { ...historyOptions, params }) as unknown as Promise<Reply<{ items: WritingEvidenceHistoryItem[]; total: number; page: number; page_size: number }>>,
  savedEvidence: (id: string) => api.get(evidenceHistoryRoot + '/' + encodeURIComponent(id), historyOptions) as unknown as Promise<Reply<SavedWritingEvidence>>,
  deleteEvidence: (id: string) => api.delete(evidenceHistoryRoot + '/' + encodeURIComponent(id), historyOptions) as unknown as Promise<Reply<{ id: string; deleted: boolean }>>,
  advicePreview: (fields: WritingFields, evidenceToken?: string) => api.post('/writing-requirements/advice/preview', { fields, retrieval_mode: evidenceToken ? 'local' : 'research', ...(evidenceToken ? { evidence_token: evidenceToken } : {}) }, adviceOptions) as unknown as Promise<Reply<WritingAdvicePreview>>,
  adviceGenerate: (fields: WritingFields, preview_token: string, evidenceToken?: string) => api.post('/writing-requirements/advice/generate', { fields, preview_token, consent: true, ...(evidenceToken ? { evidence_token: evidenceToken } : {}) }, { ...adviceOptions, timeout: 180000 }) as unknown as Promise<Reply<WritingAdviceResult>>,
  saveAdvice: (save_token: string) => api.post(historyRoot, { save_token }, historyOptions) as unknown as Promise<Reply<SavedWritingAdvice>>,
  adviceHistory: (params: { q: string; page: number; page_size: number }) => api.get(historyRoot, { ...historyOptions, params }) as unknown as Promise<Reply<{ items: WritingAdviceHistoryItem[]; total: number; page: number; page_size: number }>>,
  savedAdvice: (id: string) => api.get(historyRoot + '/' + encodeURIComponent(id), historyOptions) as unknown as Promise<Reply<SavedWritingAdvice>>,
  deleteAdvice: (id: string) => api.delete(historyRoot + '/' + encodeURIComponent(id), historyOptions) as unknown as Promise<Reply<{ id: string; deleted: boolean }>>,
  downloadUrl: '/api' + root + '/attachment/download',
}

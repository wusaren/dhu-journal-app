import api from './axios'
import type { EvidenceCandidate, ResearchOutcome } from './writingRequirementsService'

export interface PaperProfile { discipline: string; research_question: string; methods: string; outcome_type: ResearchOutcome; evidence_ids: string[] }
export interface PaperChunk { citation_id: string; section: string; text: string }
export interface PaperReference {
  status: 'not_indexed' | 'ready'; resource_id: string; sha256: string; revision: number
  profile?: PaperProfile; chunks: PaperChunk[]; headings?: { title: string; location: string }[]
  characters?: number; vector_status?: 'ready' | 'not_indexed'; embedding_model?: string | null
  outcome_review?: { status: 'confirmed' | 'cleared' | 'unreviewed'; reviewed_at: string | null }
  outcome_suggestion?: { outcome_type: ResearchOutcome; evidence_ids: string[]; rationale: string }
}
export interface EmbeddingPreview { preview_token: string; segments: PaperChunk[]; characters: number; revision: number; expires_in: number }
export interface WritingGuideTarget { resource_id: string; sha256: string; outcome_type?: ResearchOutcome; evidence_status?: EvidenceCandidate['status']; outline_subject?: string; section_focus?: string }
export type SectionRecommendationBasis = 'topic' | 'gap_evidence' | 'gap_review' | 'metric_definition' | 'metric_calculation' | 'metric_review' | 'workflow'
export interface PaperWritingGuide {
  resource_id: string; sha256: string; title: string; status: 'ready' | 'catalog_only'
  outcome: { requested: ResearchOutcome; paper: ResearchOutcome; match: 'same' | 'partial' | 'different' | 'unknown'; sources: Pick<PaperChunk, 'citation_id' | 'section'>[] } | null
  sections: { kind: 'method' | 'implementation' | 'evaluation' | 'background'; title: string; location: string; citation_id: string }[]
  contents?: { number: number; title: string; page?: number; citation_id?: string;
    sections: { number: string; title: string; page?: number; citation_id?: string }[] }[]
  recommendation?: { subject: string; focus: string; items: { citation_id: string; basis: SectionRecommendationBasis }[] }
}
export interface PaperWritingOutline {
  subject: string; outcome_type: ResearchOutcome; method: 'local_template'
  paper: Pick<PaperWritingGuide, 'resource_id' | 'sha256' | 'title'>
  sources: PaperWritingGuide['sections']; unassigned_ids: string[]
  chapters: { kind: string; title: string; points: string[]; materials: string[]; citation_ids: string[] }[]
}
type OutlineContext = Pick<PaperWritingOutline, 'paper' | 'subject' | 'outcome_type'>
export interface OutlineRefinementPreview extends OutlineContext {
  status: 'ready' | 'unconfigured' | 'no_body' | 'no_evidence'; preview_token?: string; expires_in?: number
  sources: (PaperWritingGuide['sections'][number] & { state: 'usable' | 'heading_only' | 'structure_only'; excerpt: string; excerpt_truncated: boolean })[]
  metric_evidence?: { status: 'calculation' | 'definition_only' | 'review_pending' | 'not_found'; calculation_requested: boolean; citation_ids: string[] }
}
export interface OutlineRefinement extends OutlineContext {
  method: 'local_model_refinement'; refinements: (OutlineSuggestion & { quote: string; review_kind?: 'research_gap' | 'metric_meaning' })[]; unresolved_chapters: string[]
}
export interface OutlineSuggestion { chapter: string; text: string; citation_id: string }
export interface OutlineDraftMeta { revision: number; saved_at: string | null }
export interface OutlineDraftState extends OutlineDraftMeta {
  draft: { schema_version: 1; outline: PaperWritingOutline; adopted: OutlineSuggestion[] } | null
  unavailable: boolean
  excluded_suggestions?: number
}
export interface PaperOutcomeReviewItem {
  id: string; title: string; author: string; sha256: string
  reference_pdf: { filename: string; sha256: string; size: number; page_count: number } | null
  status: 'unreviewed' | 'confirmed' | 'cleared' | 'catalog_only'; has_suggestion: boolean; outcome_type: ResearchOutcome; reviewed_at: string | null
}
interface Reply<T> { success: boolean; data?: T; message?: string }
const options = { timeout: 70000, validateStatus: (n: number) => n >= 200 && n < 300 || [400, 403, 404, 409, 413, 422, 503].includes(n) }
const path = (id: string) => '/paper-references/' + encodeURIComponent(id)
const refinementPath = (outline: PaperWritingOutline) => path(outline.paper.resource_id) + '/writing-outline/refinement'
const selection = (outline: PaperWritingOutline) => ({ expected_sha256: outline.paper.sha256, subject: outline.subject,
  outcome_type: outline.outcome_type, citation_ids: outline.sources.map(row => row.citation_id) })
const refinementOptions = { ...options, validateStatus: (n: number) => options.validateStatus(n) || [429, 502].includes(n) }
const draftPath = '/paper-references/outline-draft'
const draftOptions = { ...options, timeout: 20000 }
export const paperReferenceService = {
  outlineDraft: () => api.get(draftPath, draftOptions) as unknown as Promise<Reply<OutlineDraftState>>,
  outlineDraftMeta: () => api.get(draftPath, { ...draftOptions, params: { summary: '1' } }) as unknown as Promise<Reply<OutlineDraftMeta>>,
  saveOutlineDraft: (revision: number, outline: PaperWritingOutline, adopted: OutlineSuggestion[]) => api.put(draftPath, {
    revision, resource_id: outline.paper.resource_id, selection: selection(outline),
    adopted: adopted.map(({ chapter, text, citation_id }) => ({ chapter, text, citation_id })),
  }, draftOptions) as unknown as Promise<Reply<OutlineDraftMeta>>,
  deleteOutlineDraft: (revision: number) => api.delete(draftPath, { ...draftOptions, data: { revision } }) as unknown as Promise<Reply<OutlineDraftMeta>>,
  get: (id: string, expectedSha256?: string) => api.get(path(id), { ...options, params: { expected_sha256: expectedSha256 } }) as unknown as Promise<Reply<PaperReference>>,
  outcomeQueue: () => api.get('/paper-references/outcome-queue', options) as unknown as Promise<Reply<PaperOutcomeReviewItem[]>>,
  writingGuide: (target: WritingGuideTarget) => api.get(path(target.resource_id) + '/writing-guide', {
    ...options, timeout: 20000, params: { expected_sha256: target.sha256, outcome_type: target.outcome_type || 'unspecified' },
  }) as unknown as Promise<Reply<PaperWritingGuide>>,
  recommendSections: (target: WritingGuideTarget, subject: string, focus: string) => api.post(path(target.resource_id) + '/writing-guide', {
    expected_sha256: target.sha256, outcome_type: target.outcome_type || 'unspecified', subject, focus,
  }, { ...options, timeout: 20000 }) as unknown as Promise<Reply<PaperWritingGuide>>,
  writingOutline: (target: WritingGuideTarget, subject: string, citationIds: string[]) => api.post(path(target.resource_id) + '/writing-outline', {
    expected_sha256: target.sha256, subject, outcome_type: target.outcome_type || 'unspecified', citation_ids: citationIds,
  }, { ...options, timeout: 20000 }) as unknown as Promise<Reply<PaperWritingOutline>>,
  refinementPreview: (outline: PaperWritingOutline) => api.post(refinementPath(outline) + '/preview', selection(outline),
    { ...refinementOptions, timeout: 20000 }) as unknown as Promise<Reply<OutlineRefinementPreview>>,
  refineOutline: (outline: PaperWritingOutline, previewToken: string) => api.post(refinementPath(outline) + '/generate', {
    selection: selection(outline), preview_token: previewToken, confirmed: true,
  }, { ...refinementOptions, timeout: 80000 }) as unknown as Promise<Reply<OutlineRefinement>>,
  parse: (id: string, sha256: string) => api.post(path(id), { sha256 }, options) as unknown as Promise<Reply<PaperReference>>,
  save: (id: string, sha256: string, revision: number, profile: PaperProfile) => api.put(path(id), { sha256, revision, profile }, options) as unknown as Promise<Reply<PaperReference>>,
  reviewOutcome: (id: string, sha256: string, revision: number, outcome_type: ResearchOutcome, evidence_ids: string[]) =>
    api.put(path(id) + '/outcome-review', { sha256, revision, outcome_type, evidence_ids }, options) as unknown as Promise<Reply<PaperReference>>,
  preview: (id: string) => api.post(path(id) + '/embedding/preview', {}, options) as unknown as Promise<Reply<EmbeddingPreview>>,
  embed: (id: string, preview_token: string) => api.post(path(id) + '/embedding', { preview_token, consent: true }, options) as unknown as Promise<Reply<PaperReference>>,
}

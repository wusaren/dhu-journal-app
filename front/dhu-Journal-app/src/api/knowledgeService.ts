import apiClient from './axios'

export interface KnowledgeCategory { id: string; name: string; kinds: { id: string; name: string }[] }
export interface KnowledgeResource {
  id: string; category: string; kind: string; kind_name: string; title: string
  source: string; version: string; description: string; filename: string
  file_type: string; size: number; sha256: string; created_at: string
  shared: boolean; builtin: boolean; can_remove: boolean; validation: string
  index_status?: string
  paper_profile?: import('./paperReferenceService').PaperProfile
  vector_status?: string
  catalog_match?: 'semantic'
  content_index?: string; entry_count?: number
  reference_pdf?: { filename: string; sha256: string; size: number; page_count: number; downloadable?: boolean; model_excerpts?: boolean }
  paper?: { author: string; authors?: string[]; school?: string; college?: string; discipline: string; degree?: string
    selection_year?: number; selection_status?: string; selection_title?: string; selection_url?: string
    notice_date?: string; file_format: string; provenance?: 'public_local_thesis' | 'local_cohort'; cohort?: string; outcome_hint?: string
    year?: number; venue?: string; publication_type?: 'conference'; source_url?: string; license?: string; license_url?: string }
}
export interface KnowledgeList {
  items: KnowledgeResource[]; total: number; counts: Record<string, number>
  categories: KnowledgeCategory[]; can_manage: boolean; index_status: string; detector_linked: boolean
  indexed_resources?: number
  indexed_reference_papers?: number
  paper_filters?: { years: number[]; file_types: string[] }
}
export interface KnowledgeExcerpt {
  citation_id: string; resource_id: string; title: string; source: string; version: string
  section: string; excerpt: string; sha256: string; scope: string; content_kind: string
  file_type?: 'PDF'
  downloadable?: boolean
}
export interface KnowledgeSearchResult {
  status: 'found' | 'no_match' | 'not_indexed' | 'needs_specific_query'
  matches: KnowledgeExcerpt[]; version_precedence: string; detector_linked: boolean
}
export interface KnowledgePreview {
  resource: KnowledgeResource; kind: 'text' | 'table' | 'file' | 'paper'; text: string
  rows?: string[][]; truncated: boolean
  pagination?: { total: number; offset: number; limit: number; query: string; match_mode: 'prefix' }
}

const mutationStatus = { validateStatus: (status: number) => status >= 200 && status < 300 || [400, 403, 404, 409, 413, 422].includes(status) }
export const knowledgeService = {
  search(q: string): Promise<{ success: boolean; data: KnowledgeSearchResult }> {
    return apiClient.get('/knowledge/search', { params: { q } }) as unknown as Promise<{ success: boolean; data: KnowledgeSearchResult }>
  },
  excerpt(id: string, expectedSha256?: string): Promise<{ success: boolean; data: KnowledgeExcerpt; message?: string }> {
    return apiClient.get(`/knowledge/citations/${encodeURIComponent(id)}`, { ...mutationStatus, params: { expected_sha256: expectedSha256 } }) as unknown as Promise<{ success: boolean; data: KnowledgeExcerpt; message?: string }>
  },
  list(params: { category: string; kind: string; q: string; offset: number; limit: number; year?: string; file_type?: string }): Promise<{ success: boolean; data: KnowledgeList; message?: string }> {
    return apiClient.get('/knowledge/resources', { params }) as unknown as Promise<{ success: boolean; data: KnowledgeList; message?: string }>
  },
  upload(form: FormData): Promise<{ success: boolean; data?: KnowledgeResource; message?: string }> {
    return apiClient.post('/knowledge/resources', form, { ...mutationStatus, headers: { 'Content-Type': 'multipart/form-data' } }) as unknown as Promise<{ success: boolean; data?: KnowledgeResource; message?: string }>
  },
  preview(id: string, params?: { q?: string; offset?: number; limit?: number; expected_sha256?: string }): Promise<{ success: boolean; data: KnowledgePreview; message?: string }> {
    return apiClient.get(`/knowledge/resources/${encodeURIComponent(id)}`, { ...mutationStatus, params }) as unknown as Promise<{ success: boolean; data: KnowledgePreview; message?: string }>
  },
  remove(id: string): Promise<{ success: boolean; message?: string }> {
    return apiClient.delete(`/knowledge/resources/${encodeURIComponent(id)}`, mutationStatus) as unknown as Promise<{ success: boolean; message?: string }>
  },
  downloadUrl(id: string, expectedSha256?: string, fileType?: 'PDF', display?: 'inline') {
    const params = new URLSearchParams()
    if (expectedSha256 !== undefined) params.set('expected_sha256', expectedSha256)
    if (fileType) params.set('file_type', fileType)
    if (display) params.set('display', display)
    const query = params.toString()
    return `/api/knowledge/resources/${encodeURIComponent(id)}/download${query ? '?' + query : ''}`
  },
}

export function knowledgeOriginalUrl(resource: KnowledgeResource) {
  const pdf = resource.reference_pdf
  if (resource.file_type === '题录' || pdf?.downloadable === false) return undefined
  if (resource.file_type === 'PDF' && pdf) return knowledgeService.downloadUrl(resource.id, pdf.sha256, 'PDF')
  return knowledgeService.downloadUrl(resource.id, resource.sha256)
}

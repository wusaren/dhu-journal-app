export interface KnowledgeCatalogState {
  category: string; kind: string; q: string; year: string; file_type: string; page: number; fromWriting: boolean
}

const kinds: Record<string, string[]> = {
  templates: ['school_template', 'excellent_paper', 'project_template'],
  terms: ['glossary', 'terminology_standard', 'corpus_statistics', 'stopwords'],
  standards: ['writing_standard', 'structure', 'references'],
}
const formats = ['CAJ', 'PDF', 'DOCX', 'XLSX', 'CSV', 'JSON', 'TXT', 'MD']
const stringValue = (value: unknown) => typeof value === 'string' ? value : ''

export function readKnowledgeQuery(query: Record<string, unknown>): KnowledgeCatalogState {
  const rawCategory = stringValue(query.category)
  const category = Object.prototype.hasOwnProperty.call(kinds, rawCategory) ? rawCategory : 'templates'
  const rawKind = stringValue(query.kind), kind = kinds[category]!.includes(rawKind) ? rawKind : ''
  const paper = category === 'templates' && kind === 'excellent_paper'
  const rawYear = stringValue(query.year), rawFormat = stringValue(query.file_type).toUpperCase()
  const rawPage = stringValue(query.page), rawQuery = stringValue(query.q).trim()
  return {
    category, kind, q: rawQuery.length <= 200 ? rawQuery : '',
    year: paper && /^[12][0-9]{3}$/.test(rawYear) && Number(rawYear) >= 1900 && Number(rawYear) <= 2100 ? rawYear : '',
    file_type: paper && formats.includes(rawFormat) ? rawFormat : '',
    page: /^[1-9][0-9]{0,4}$/.test(rawPage) && Number(rawPage) <= 10000 ? Number(rawPage) : 1,
    fromWriting: query.from === 'writing',
  }
}

export function knowledgeQuery(state: KnowledgeCatalogState): Record<string, string> {
  const query: Record<string, string> = { category: state.category }
  if (state.kind) query.kind = state.kind
  if (state.q) query.q = state.q
  if (state.category === 'templates' && state.kind === 'excellent_paper') {
    if (state.year) query.year = state.year
    if (state.file_type) query.file_type = state.file_type
  }
  if (state.page > 1) query.page = String(state.page)
  if (state.fromWriting) query.from = 'writing'
  return query
}

export function safeSourceUrl(value: unknown): string {
  try { const url = new URL(stringValue(value)); return ['http:', 'https:'].includes(url.protocol) ? url.href : '' }
  catch { return '' }
}

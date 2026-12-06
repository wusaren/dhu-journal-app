export type FormatCheckState = 'passed' | 'failed' | 'unconfirmed' | 'skipped'
export interface FormatRuleSource {
  resource_id: string; sha256: string; citation_id: string; title: string; section: string; version: string; quote: string
}
function isRuleSource(value: unknown): value is FormatRuleSource {
  const s = object(value)
  return ['resource_id', 'title', 'section', 'version', 'quote'].every(key => typeof s[key] === 'string' && !!s[key])
    && typeof s.citation_id === 'string' && /^K[a-f0-9]{12}$/.test(s.citation_id)
    && typeof s.sha256 === 'string' && /^[a-f0-9]{64}$/.test(s.sha256)
}

export interface FormatCheckRow {
  id: string; moduleId: string; moduleLabel: string; checkId: string; label: string
  state: FormatCheckState; messages: string[]; expected: string[]; actual: string[]; suggestions: string[]
  sources: FormatRuleSource[]
}
export interface FormatModuleResult {
  id: string; label: string; rows: FormatCheckRow[]; summary: string[]; notice: string
  state: FormatCheckState; returned: boolean
}
export interface FormatResultDetails {
  modules: FormatModuleResult[]; rows: FormatCheckRow[]
  counts: Record<FormatCheckState, number>; diagnosticCount: number; unresolvedModules: number
  summary: { total: number | null; passed: number | null; failed: number | null }
  warnings: string[]; templateHash: string | null; incomplete: boolean
}

const checkLabels = new Map(Object.entries({
  structure: '结构', format: '格式', title_format: '标题格式', content_format: '内容格式',
  numbering: '编号', formula_detection: '公式检测', figure_detection: '图片检测', table_detection: '表格检测',
  references_structure: '文献结构', references_content: '文献格式', references_header: '参考文献标题',
  font: '字体', font_size: '字号', bold: '加粗', italic: '斜体', alignment: '对齐', spacing: '行距', indent: '缩进',
  toc_format: '目录格式', figure_list_format: '图录格式', table_list_format: '表录格式',
}))
const object = (value: unknown): Record<string, unknown> => value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {}
const messages = (value: unknown): string[] => typeof value === 'string' ? value.trim() ? [value] : []
  : Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string' && !!item.trim()) : []
const count = (value: unknown): number | null => typeof value === 'number' && Number.isSafeInteger(value) && value >= 0 ? value : null
function field(value: unknown): string[] {
  if (typeof value === 'string') return messages(value)
  if (typeof value === 'number' || typeof value === 'boolean') return [String(value)]
  if (value && typeof value === 'object') {
    try { return [JSON.stringify(value, null, 2)] } catch { return [] }
  }
  return []
}
function state(check: Record<string, unknown>): FormatCheckState {
  if (check.error === true || (typeof check.error === 'string' && check.error.trim())) return 'unconfirmed'
  if (check.skipped === true) return 'skipped'
  return check.ok === true ? 'passed' : check.ok === false ? 'failed' : 'unconfirmed'
}

export function normalizeFormatResult(data: unknown, requested: readonly string[], definitions: readonly { id: string; label: string }[]): FormatResultDetails {
  const source = object(data), results = object(source.results), summary = object(source.summary)
  const labels = new Map(definitions.map(module => [module.id, module.label]))
  // Keep requested-but-missing modules visible instead of interpreting absence as a pass.
  const ids = [...new Set([...requested, ...Object.keys(results)])]
  const modules = ids.map((id): FormatModuleResult => {
    const returned = Object.prototype.hasOwnProperty.call(results, id)
    const module = object(results[id]), checks = object(module.checks), label = labels.get(id) || id
    const moduleError = module.error === true || (typeof module.error === 'string' && !!module.error.trim())
    const details = object(module.details)
    const rules = [object(details.school_rule), object(details.school_caption_typography)]
    const rows = Object.entries(checks).map(([key, value]): FormatCheckRow => {
      const check = object(value)
      const rule = rules.find(r => typeof r.rule_id === 'string' && r.rule_id === check.rule_id)
      return { id: JSON.stringify([id, key]), moduleId: id, moduleLabel: label, checkId: key,
        label: messages(check.label)[0] || checkLabels.get(key) || key.replace(/^\[([^\]]+)\]$/, '$1'),
        sources: Array.isArray(rule?.sources) ? rule.sources.filter(isRuleSource) : [],
        state: moduleError ? 'unconfirmed' : state(check),
        messages: [...messages(check.messages), ...messages(check.error_message), ...messages(typeof check.error === 'string' ? check.error : null)],
        expected: field(check.expected), actual: field(check.actual), suggestions: field(check.suggestion) }
    })
    let notice = ''
    if (!returned) notice = '本次请求了该模块，但响应中未返回结果。'
    else if (moduleError) notice = messages(module.error_message)[0] || messages(module.error)[0] || '该模块未完成，检测器未返回错误详情。'
    else if (!rows.length) notice = '该模块没有返回结构化检查项，不能据此判断已通过。'
    const moduleState = notice || rows.some(row => row.state === 'unconfirmed') ? 'unconfirmed'
      : rows.some(row => row.state === 'failed') ? 'failed' : rows.every(row => row.state === 'skipped') ? 'skipped' : 'passed'
    return { id, label, returned, rows, summary: messages(module.summary), notice, state: moduleState }
  })
  const rows = modules.flatMap(module => module.rows)
  const counts: Record<FormatCheckState, number> = { passed: 0, failed: 0, unconfirmed: 0, skipped: 0 }
  for (const row of rows) counts[row.state]++
  // Detector aggregates and the number of visible diagnostic messages are different units.
  const aggregate = { total: count(summary.total_checks), passed: count(summary.passed_checks), failed: count(summary.failed_checks) }
  const warnings = [...messages(source.warnings), ...messages(source.annotation_warning)]
  const missingSummary = Object.values(aggregate).some(value => value === null)
  if (missingSummary) warnings.push('检测器未完整返回汇总统计，缺失值未用明细数量替代。')
  if (!ids.length) warnings.push('响应中没有可展示的模块明细，不能据此判断论文已通过。')
  const template = object(source.template_snapshot)
  const unresolvedModules = modules.filter(module => !!module.notice).length
  return { modules, rows, counts, summary: aggregate, warnings: [...new Set(warnings)],
    diagnosticCount: rows.reduce((total, row) => total + (row.state === 'failed' ? row.messages.length : 0), 0),
    unresolvedModules, templateHash: typeof template.sha256 === 'string' && /^[a-f0-9]{64}$/i.test(template.sha256) ? template.sha256 : null,
    incomplete: source.incomplete === true || missingSummary || !ids.length || unresolvedModules > 0 || counts.unconfirmed > 0 }
}

export function formatRowMatches(row: FormatCheckRow, query: string): boolean {
  const text = query.trim().toLocaleLowerCase()
  return !text || [row.moduleLabel, row.label, ...row.messages, ...row.expected, ...row.actual, ...row.suggestions]
    .some(value => value.toLocaleLowerCase().includes(text))
}

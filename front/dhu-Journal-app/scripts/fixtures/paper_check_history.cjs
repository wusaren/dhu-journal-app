// Artificial server journal contract for UI acceptance, not detector validation.
function snapshot(input, data, serial = 1, overrides = {}) {
  const id = serial.toString(16).padStart(32, '0') + `-${input.file_id}-${input.kind}`
  const summary = data.summary || {}, results = data.results || {}
  const incomplete = input.kind === 'format' && (summary.total_checks == null || !Object.keys(results).length
    || input.modules.some(name => !results[name]) || Object.values(results).some(module => module.error || !module.checks || !Object.keys(module.checks).length
      || Object.values(module.checks).some(check => check.error || (check.skipped !== true && typeof check.ok !== 'boolean'))))
  const record = { id, serverRunId: id, fileId: input.file_id, title: '人工验收论文', kind: input.kind,
    modules: input.modules, formatProfile: 'master_thesis', source: 'workspace', status: incomplete ? 'partial' : 'completed',
    incomplete, hasResult: true, createdAt: '2026-11-15T02:00:00Z', completedAt: '2026-11-15T02:00:01Z',
    total: input.kind === 'format' ? summary.total_checks ?? null : data.total_terms ?? null,
    passed: summary.passed_checks ?? null, failed: summary.failed_checks ?? null,
    reportUrl: data.report_download_url ? `/api/agent/tasks/${id.slice(0, 32)}/artifacts/${input.file_id}/report` : null,
    annotatedUrl: data.annotated_download_url ? `/api/agent/tasks/${id.slice(0, 32)}/artifacts/${input.file_id}/annotation` : null,
    ...overrides }
  return { record, result: { success: true, data }, accepted: true, status: record.status, requestId: input.request_id }
}
module.exports = { snapshot }

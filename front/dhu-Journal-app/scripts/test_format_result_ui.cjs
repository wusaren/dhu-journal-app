const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const ts = require('typescript')
const output = ts.transpileModule(fs.readFileSync(path.resolve(__dirname, '../src/api/formatResultUi.ts'), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
})
const exported = {}
vm.runInNewContext(output.outputText, { exports: exported })
const { normalizeFormatResult, formatRowMatches } = exported
const fixture = require('./fixtures/format_result_ui.json')
const plain = value => JSON.parse(JSON.stringify(value))
const definitions = ['Formula', 'Figure', 'Table', 'References', 'Content', 'TOC'].map(id => ({ id, label: id }))
let count = 0
function test(name, run) { run(); count++; console.log('PASS ' + name) }

test('check counts and diagnostic-message counts are distinct and source is unchanged', () => {
  const before = JSON.stringify(fixture)
  const model = normalizeFormatResult(fixture, definitions.map(row => row.id), definitions)
  assert.equal(model.rows.length, 7)
  assert.equal(model.counts.failed, 2)
  assert.equal(model.diagnosticCount, 4)
  assert.equal(model.unresolvedModules, 2)
  assert.equal(model.incomplete, true)
  assert.deepEqual(plain(model.summary), { total: 7, passed: 5, failed: 2 })
  assert.equal(JSON.stringify(fixture), before)
})
test('missing and error modules do not become passed checks', () => {
  const model = normalizeFormatResult(fixture, ['Formula', 'TOC'], definitions)
  assert.equal(model.modules.find(row => row.id === 'TOC').state, 'unconfirmed')
  assert.equal(model.modules.find(row => row.id === 'Content').state, 'unconfirmed')
  assert.ok(model.modules.find(row => row.id === 'Content').notice.includes('运行中断'))
  assert.equal(model.rows.some(row => row.moduleId === 'TOC'), false)
})
test('only matching checks inherit the archived school citations; legacy runs remain empty', () => {
  const source = { resource_id: 'school-template', sha256: 'a'.repeat(64), citation_id: 'K012345abcdef',
    title: '学校模板', section: '图表格式', version: '检测时版本', quote: '图题在图下方。' }
  const mod = { details: { school_rule: { rule_id: 'figure.v1', sources: [source, {}] } }, checks: {
    position: { rule_id: 'figure.v1', label: '图题位置 · 第7段', ok: false }, numbering: { ok: true } } }
  const rows = normalizeFormatResult({ results: { Figure: mod } }, [], definitions).rows
  assert.equal(rows[0].label, '图题位置 · 第7段')
  assert.deepEqual(plain(rows[0].sources), [source])
  assert.deepEqual(plain(rows[1].sources), [])
  assert.deepEqual(plain(normalizeFormatResult({ results: { Figure: { checks: mod.checks } } }, [], []).rows[0].sources), [])
  const style = { ...source, quote: '图名和表名用五号宋体加粗（居中）。' }
  mod.details.school_caption_typography = { rule_id: 'degree.caption.typography.v1', sources: [style] }
  mod.checks.font = { rule_id: 'degree.caption.typography.v1', label: '图题中文字体 · 第7段' }
  const both = normalizeFormatResult({ results: { Figure: mod } }, [], definitions).rows
  assert.deepEqual(plain(both[0].sources), [source])
  assert.deepEqual(plain(both[2].sources), [style])
  assert.equal(both[2].state, 'unconfirmed')
})
test('strict boolean outcomes, skipped outcomes and errors stay separate', () => {
  const model = normalizeFormatResult({ summary: fixture.summary, results: { Formula: { checks: {
    a: { ok: 'true', messages: ['not a boolean'] }, b: { ok: true, skipped: true },
    c: { ok: true, error: 'not completed' }, d: { ok: false }, e: null,
  } } } }, ['Formula'], definitions)
  assert.deepEqual(plain(model.counts), { passed: 0, failed: 1, unconfirmed: 3, skipped: 1 })
})
test('legacy labels and empty messages do not invent diagnosis', () => {
  const model = normalizeFormatResult({ summary: fixture.summary, results: { Formula: { checks: {
    numbering: { ok: false, messages: null }, '[格式]': { ok: true, messages: 'one actual message' },
  } } } }, ['Formula'], definitions)
  assert.equal(model.rows[0].label, '编号')
  assert.equal(model.rows[0].messages.length, 0)
  assert.equal(model.rows[0].expected.length, 0)
  assert.equal(model.rows[0].suggestions.length, 0)
  assert.deepEqual(plain(model.rows[1].messages), ['one actual message'])
})
test('missing aggregates stay unknown and are never replaced by visible row counts', () => {
  const model = normalizeFormatResult({ results: { Formula: { checks: { one: { ok: true } } } } }, ['Formula'], definitions)
  assert.deepEqual(plain(model.summary), { total: null, passed: null, failed: null })
  assert.equal(model.rows.length, 1)
  assert.equal(model.incomplete, true)
  const changed = normalizeFormatResult({ ...fixture, summary: { total_checks: 99, passed_checks: 97, failed_checks: 2 } }, [], definitions)
  assert.equal(changed.summary.total, 99)
})
test('empty results are not a clean bill of health; extra returned modules remain visible', () => {
  const empty = normalizeFormatResult({}, [], definitions)
  assert.equal(empty.incomplete, true)
  assert.equal(empty.rows.length, 0)
  assert.ok(empty.warnings.length)
  const model = normalizeFormatResult(fixture, ['Formula', 'Formula'], definitions)
  assert.equal(model.modules.filter(row => row.id === 'Formula').length, 1)
  assert.ok(model.modules.some(row => row.id === 'Figure'))
})
test('structured fields are preserved without guessing values from prose', () => {
  const model = normalizeFormatResult(fixture, [], definitions)
  const row = model.rows.find(row => row.moduleId === 'References')
  assert.equal(row.expected[0], '人工验收规则字段')
  assert.equal(row.actual[0], '人工验收实际值字段')
  assert.equal(row.suggestions[0], '人工验收建议字段')
  const formula = model.rows.find(row => row.moduleId === 'Formula')
  assert.equal(formula.expected.length, 0)
  assert.equal(formula.suggestions.length, 0)
})
test('search includes all saved messages and preserves markup as plain text', () => {
  const model = normalizeFormatResult(fixture, [], definitions)
  const row = model.rows.find(row => row.checkId === '[公式检测]')
  assert.equal(formatRowMatches(row, '公式（2-3）'), true)
  assert.equal(formatRowMatches(row, 'NOT PRESENT'), false)
  assert.equal(formatRowMatches(row, '   '), true)
  const source = JSON.parse('{"summary":{"total_checks":1,"passed_checks":0,"failed_checks":1},"results":{"constructor":{"checks":{"__proto__":{"ok":false,"messages":["<img src=x onerror=alert(1)>"]}}}}}')
  const safe = normalizeFormatResult(source, [], [])
  assert.equal(safe.rows[0].label, '__proto__')
  assert.equal(safe.rows[0].messages[0], '<img src=x onerror=alert(1)>')
})
console.log(`Passed ${count} format-result normalization cases.`)

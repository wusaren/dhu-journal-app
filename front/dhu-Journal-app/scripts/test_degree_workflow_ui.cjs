const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const ts = require('typescript')
const source = fs.readFileSync(path.resolve(__dirname, '../src/api/degreeWorkflowUi.ts'), 'utf8')
const output = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } })
const ui = {}
vm.runInNewContext(output.outputText, { exports: ui, require: name => { throw new Error('Unexpected runtime dependency: ' + name) } })
const reference = 'a'.repeat(32) + '-42-format'
assert.equal(ui.isCheckReference(reference), true)
assert.equal(ui.isCheckReference('a'.repeat(32) + '-2147483647-terms'), true)
for (const value of [undefined, null, [], [reference], '', 'latest', 'https://example.com', 'A'.repeat(32) + '-1-format',
  'a'.repeat(32) + '-0-format', 'a'.repeat(32) + '-01-format', 'a'.repeat(32) + '-2147483648-format',
  'a'.repeat(32) + '-42-other']) assert.equal(ui.isCheckReference(value), false, String(value))
const fields = { title: '  研究主题  ', discipline: '计算机技术', direction: '校园预约', stage: 'proposal',
  requirements: '私有需求正文', attachmentName: '需求附件.docx' }
const snapshot = ui.writingCheckSnapshot(fields)
assert.equal(snapshot.title, '研究主题')
assert.equal('requirements' in snapshot, false); assert.equal('attachmentName' in snapshot, false); assert.equal('stage' in snapshot, false)
snapshot.title = '新快照'; assert.equal(fields.title, '  研究主题  ')
assert.equal(ui.writingCheckSnapshot({ ...fields, title: ' ', discipline: '', direction: '' }), null)
const saved = { id: 'b'.repeat(32), fields: { ...fields }, saved_at: '2026-11-15T01:00:00Z', result: { generated_at: '2026-11-15T00:00:00Z' } }
const linked = ui.savedAdviceCheckContext(saved)
assert.equal(linked.advice.adviceId, saved.id)
assert.equal(linked.advice.fields.requirements, fields.requirements)
linked.advice.fields.title = '不覆盖保存时需求'
assert.equal(saved.fields.title, fields.title)
const row = { id: reference, fileId: 42, kind: 'format', status: 'completed', formatProfile: 'master_thesis', modules: ['Title', 'Table'] }
assert.equal(ui.recheckBlockReason(row), '')
for (const status of ['running', 'uncertain', 'invented']) assert.ok(ui.recheckBlockReason({ ...row, status }))
for (const status of ['partial', 'failed']) assert.equal(ui.recheckBlockReason({ ...row, status }), '')
assert.ok(ui.recheckBlockReason({ ...row, fileId: 43 }))
assert.ok(ui.recheckBlockReason({ ...row, formatProfile: 'english_journal' }))
assert.equal(ui.recheckBlockReason({ ...row, id: 'a'.repeat(32) + '-42-terms', kind: 'terms' }), '')
assert.deepEqual(Array.from(ui.recheckModules(row, ['Title', 'Table'])), ['Title', 'Table'])
for (const modules of [null, [], ['Title', 'invented'], ['Title', 'Title']])
  assert.equal(ui.recheckModules({ ...row, modules }, ['Title', 'Table']).length, 0, 'Unknown scope must not become a full check')
console.log('PASS exact round references, bounded writing-only snapshots, recheck states/profiles and explicit missing scopes')

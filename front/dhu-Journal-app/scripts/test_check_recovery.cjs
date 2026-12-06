const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const ts = require('typescript')
function moduleFor(name, dependencies = {}) {
  const source = fs.readFileSync(path.resolve(__dirname, '../src/api/' + name + '.ts'), 'utf8')
  const output = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } })
  const exported = {}
  vm.runInNewContext(output.outputText, { exports: exported, require: name => {
    if (!(name in dependencies)) throw new Error('Unexpected runtime import: ' + name)
    return dependencies[name]
  } })
  return exported
}
const workflow = moduleFor('degreeWorkflowUi')
const domain = moduleFor('../features/degree/checkRecovery', { '../../api/degreeWorkflowUi': workflow })
const ui = moduleFor('checkRecovery', { '../features/degree/checkRecovery': domain })
assert.equal(ui.checkRecoveryState, domain.checkRecoveryState, 'The old import remains a compatibility export')
class MemoryStorage {
  constructor() { this.values = new Map() }
  get length() { return this.values.size }
  key(index) { return Array.from(this.values.keys())[index] ?? null }
  getItem(key) { return this.values.get(key) ?? null }
  setItem(key, value) { this.values.set(key, String(value)) }
  removeItem(key) { this.values.delete(key) }
}
const storage = new MemoryStorage(), firstId = 'recovery-request-one', secondId = 'recovery-request-two'
const first = ui.rememberCheckRequest('721', firstId, storage)
assert.equal(ui.readCheckRecovery('721', storage).items.length, 1)
assert.equal(ui.readCheckRecovery('722', storage).items.length, 0)
assert.deepEqual(Object.keys(JSON.parse(storage.getItem(ui.checkRecoveryPrefix('721') + firstId))).sort(), ['createdAt', 'requestId', 'schemaVersion'])
assert.equal(ui.rememberCheckRequest('721', firstId, storage).createdAt, first.createdAt)
ui.rememberCheckRequest('721', secondId, storage)
ui.rememberCheckRequest('722', firstId, storage)
assert.equal(ui.readCheckRecovery('721', storage).items.length, 2, 'Each request must have its own key')
storage.setItem(ui.checkRecoveryPrefix('721') + 'broken', '{bad json')
assert.equal(ui.readCheckRecovery('721', storage).invalid, 1)
assert.throws(() => ui.rememberCheckRequest('721', 'another-request', storage))
ui.clearInvalidCheckRecovery('721', storage)
assert.equal(ui.readCheckRecovery('721', storage).invalid, 0)
assert.equal(ui.readCheckRecovery('721', storage).items.length, 2)
ui.forgetCheckRequest('721', firstId, storage)
assert.equal(ui.readCheckRecovery('722', storage).items.length, 1)
for (const value of ['', 'guest', '../721', '0']) assert.throws(() => ui.checkRecoveryPrefix(value))
for (const value of ['', '../requests', 'short']) assert.throws(() => ui.rememberCheckRequest('721', value, storage))
const full = new MemoryStorage()
for (let index = 0; index < 20; index++) ui.rememberCheckRequest('721', 'request-number-' + index, full)
assert.throws(() => ui.rememberCheckRequest('721', 'request-number-20', full))
const quota = new MemoryStorage(); quota.setItem = () => { throw new Error('Quota exceeded') }
assert.throws(() => ui.rememberCheckRequest('721', firstId, quota))
const malformed = new MemoryStorage(), prefix = ui.checkRecoveryPrefix('721')
for (const [index, value] of [{ ...first, schemaVersion: 2 }, { ...first, requestId: secondId },
    { ...first, createdAt: 'not-a-time' }, { ...first, paper: 'must not store content' }].entries())
  malformed.setItem(prefix + 'invalid-request-' + index, JSON.stringify(value))
assert.equal(ui.readCheckRecovery('721', malformed).invalid, 4)
assert.equal(ui.readCheckRecovery('721', malformed).items.length, 0)
const row = { id: 'a'.repeat(32) + '-42-format', serverRunId: 'a'.repeat(32) + '-42-format', fileId: 42,
  kind: 'format', title: 'Server-owned title', source: 'workspace', formatProfile: 'master_thesis', status: 'completed' }
const saved = { requestId: firstId, record: row, result: { success: true, data: {} } }
assert.equal(ui.checkRecoveryState(saved, firstId), 'settled')
for (const status of ['running', 'uncertain']) assert.equal(ui.checkRecoveryState({ ...saved, record: { ...row, status } }, firstId), 'pending')
assert.equal(ui.checkRecoveryState({ ...saved, record: { ...row, status: 'failed' }, result: { success: false } }, firstId), 'settled')
assert.equal(ui.checkRecoveryState({ ...saved, result: null }, firstId), 'pending')
assert.equal(ui.checkRecoveryState({ requestId: firstId, record: null, result: null, status: 'running', accepted: true }, firstId), 'pending')
assert.equal(ui.checkRecoveryState({ requestId: firstId, record: null, result: null, status: 'blocked', accepted: false }, firstId), 'settled')
for (const patch of [{ source: 'agent' }, { fileId: 43 }, { formatProfile: 'english_journal' }, { status: 'invented' }, { serverRunId: 'wrong' }])
  assert.throws(() => ui.checkRecoveryState({ ...saved, record: { ...row, ...patch } }, firstId))
assert.throws(() => ui.checkRecoveryState(saved, secondId))
assert.throws(() => ui.checkRecoveryState({ ...saved, requestId: undefined }, firstId))
const term = { record: { ...row, id: 'a'.repeat(32) + '-42-terms', serverRunId: 'a'.repeat(32) + '-42-terms', kind: 'terms' }, result: saved.result }
const combined = { ...saved, status: 'completed', checkKind: 'combined', checks: [saved, term] }
assert.equal(ui.checkRecoveryState(combined, firstId), 'settled')
assert.equal(ui.checkRecoveryState({ ...combined, status: 'running', checks: [saved] }, firstId), 'pending')
assert.equal(ui.checkRecoveryState({ ...combined, status: 'partial', checks: [saved, { record: { ...term.record, status: 'failed' }, result: { success: false } }] }, firstId), 'settled')
assert.throws(() => ui.checkRecoveryState({ ...combined, checks: [saved, { ...term, record: { ...term.record, fileId: 43 } }] }, firstId))
const numeric = { record: { ...row, id: 'a'.repeat(32) + '-42-numeric', serverRunId: 'a'.repeat(32) + '-42-numeric', kind: 'numeric' }, result: saved.result }
const structure = { record: { ...row, id: 'a'.repeat(32) + '-42-structure', serverRunId: 'a'.repeat(32) + '-42-structure', kind: 'structure' }, result: saved.result }
const selected = { ...combined, requestedKinds: ['format', 'numeric', 'structure'], checks: [saved, numeric, structure] }
assert.equal(ui.checkRecoveryState(selected, firstId), 'settled')
assert.equal(ui.checkRecoveryState({ ...selected, checks: [saved, numeric] }, firstId), 'pending')
assert.throws(() => ui.checkRecoveryState({ ...selected, checks: [saved, numeric, term] }, firstId))
console.log('PASS private minimal bookmarks, independent keys, corrupt/quota handling, request/profile identity and conservative terminal states')

const requests = []
const http = { post: (url, body) => requests.push({ method: 'POST', url, body }),
  get: url => requests.push({ method: 'GET', url }) }
const { paperCheckHistoryService: service } = moduleFor('paperCheckHistoryService', {
  './axios': { default: http }, './degreeWorkflowUi': workflow,
})
for (const [kind, checks, semantic] of [['structure', undefined, true], ['selection', ['structure', 'format'], true],
  ['selection', ['terms', 'numeric'], false], ['format', undefined, false], ['combined', undefined, false]]) {
  service.run({ request_id: firstId, file_id: 42, format_profile: 'master_thesis', modules: [], kind, checks })
  const submitted = requests.pop()
  assert.equal(submitted.method, 'POST')
  assert.equal(submitted.body.semantic_review, semantic ? true : undefined)
}
service.result('prior-round')
assert.deepEqual(requests, [{ method: 'GET', url: '/paper-checks/runs/prior-round' }])
console.log('PASS structure review follows the submitted scope; opening a saved report only reads it')

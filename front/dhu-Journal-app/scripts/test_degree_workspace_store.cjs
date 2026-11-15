const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const ts = require('typescript')
const pinia = require('pinia')
const values = new Map()
const localStorage = { getItem: key => values.get(key) ?? null, setItem: (key, value) => values.set(key, value), removeItem: key => values.delete(key) }
const output = ts.transpileModule(fs.readFileSync(path.resolve(__dirname, '../src/stores/degreeWorkspace.ts'), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
})
const exported = {}
vm.runInNewContext(output.outputText, { exports: exported, require, localStorage })
assert.equal(exported.thesisModules.length, 10)
assert.equal(exported.thesisModules.some(module => module.id === 'Chinese_section'), false, 'English-only Chinese section must not be offered as a master module')
pinia.setActivePinia(pinia.createPinia())
const store = exported.useDegreeWorkspace()
store.activate('student-a')
assert.equal(store.draftDirty, false)
store.draft.title = 'Draft A'
assert.equal(store.draftDirty, true, 'first edits before the first save must be marked unsaved')
store.saveDraft()
assert.ok(store.draft.savedAt)
store.draft.direction = 'Unsaved change'
assert.equal(store.draftDirty, true)
store.saveDraft()
assert.equal(store.draftDirty, false)
for (let i = 0; i < 35; i++) store.remember({ id: `run-${i}`, title: `Paper ${i}`, fileId: i + 1,
  kind: 'format', createdAt: new Date().toISOString(), modules: ['Formula'], total: 1, passed: 1, failed: 0 })
assert.equal(store.history.length, 30)
assert.equal(store.history[0].id, 'run-34')
store.activate('student-b')
assert.equal(store.draft.title, '')
assert.equal(store.history.length, 0)
store.activate('student-a')
assert.equal(store.draft.title, 'Draft A')
assert.equal(store.history.length, 30)
const saved = values.get('thesis-workspace:v1:student-a:history')
assert.ok(!saved.includes('tempFilePath') && !saved.includes('report_text'))
values.set('thesis-workspace:v1:corrupt:history', 'not json')
values.set('thesis-workspace:v1:corrupt:draft', JSON.stringify({ title: {}, discipline: 'valid' }))
store.activate('corrupt')
assert.equal(store.draft.title, '')
assert.equal(store.draft.discipline, 'valid')
assert.equal(store.history.length, 0)
store.remember({ id: 'unknown-total', title: 'Unknown summary', fileId: 99, kind: 'format',
  createdAt: new Date().toISOString(), modules: ['Formula'], total: null, passed: null, failed: null, incomplete: true })
store.activate('another-account')
store.activate('corrupt')
assert.equal(store.history[0].total, null)
assert.equal(store.history[0].failed, null)
assert.equal(store.history[0].incomplete, true)
store.draft.title = 'To clear'; store.saveDraft()
const savedBeforeFailure = values.get('thesis-workspace:v1:corrupt:draft')
store.draft.title = 'Unsaved after storage failure'
const originalSet = localStorage.setItem, originalRemove = localStorage.removeItem
localStorage.setItem = () => { throw new Error('Synthetic storage full') }
assert.throws(() => store.saveDraft(), /storage full/)
assert.equal(store.draftDirty, true)
assert.equal(values.get('thesis-workspace:v1:corrupt:draft'), savedBeforeFailure)
localStorage.setItem = originalSet
localStorage.removeItem = () => { throw new Error('Synthetic removal failure') }
assert.throws(() => store.clearDraft(), /removal failure/)
assert.equal(store.draft.title, 'Unsaved after storage failure')
localStorage.removeItem = originalRemove
const historyBeforeClear = values.get('thesis-workspace:v1:corrupt:history')
store.clearDraft()
assert.equal(store.draft.title, ''); assert.equal(store.draftDirty, false)
assert.equal(values.get('thesis-workspace:v1:corrupt:draft'), undefined)
assert.equal(values.get('thesis-workspace:v1:corrupt:history'), historyBeforeClear)
assert.ok(values.get('thesis-workspace:v1:student-a:draft'), 'clearing this account must not delete another account draft')
console.log('PASS account separation, draft restore, 30-record limit, metadata-only history and malformed-storage recovery')

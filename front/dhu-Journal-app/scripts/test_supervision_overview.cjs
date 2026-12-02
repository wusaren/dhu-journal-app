const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const ts = require('typescript')

const file = path.resolve(__dirname, '../src/features/degree/supervisionOverview.ts')
const output = ts.transpileModule(fs.readFileSync(file, 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
})
const exported = {}
vm.runInNewContext(output.outputText, { exports: exported, require: name => { throw new Error('Unexpected runtime import: ' + name) } })
const describe = exported.latestFormatOverview
const empty = { runCount: 0, formatRunCount: 0, termRunCount: 0, latestRun: null, latestFormatRun: null }
const run = { id: 'artificial', title: 'Artificial paper', kind: 'format', status: 'completed',
  incomplete: false, createdAt: '2026-11-16T00:00:00Z', total: 6, passed: 6, failed: 0 }
const summary = patch => ({ ...empty, runCount: 1, formatRunCount: 1, latestRun: run, latestFormatRun: { ...run, ...patch } })

assert.equal(describe().state, '概览暂不可用')
assert.equal(describe(empty).state, '暂无格式检测')
assert.equal(describe({ ...empty, runCount: 2, termRunCount: 2 }).state, '暂无格式检测')
assert.equal(describe(summary()).detail, '6 项检查 · 0 项未通过')
assert.equal(describe(summary({ status: 'partial', failed: 2 })).state, '部分项目未完成')
for (const status of ['running', 'failed', 'uncertain']) {
  assert.equal(describe(summary({ status })).detail, '尚未确认最终检测结果')
}
for (const failed of [null, undefined, -1, Infinity, NaN, 1.5, '0']) {
  assert.equal(describe(summary({ failed })).detail, '检查汇总未完整返回')
}
assert.equal(describe(summary({ kind: 'terms' })).state, '格式记录待核对')
console.log('PASS unavailable vs no records, term-only history, zero counts and incomplete/failed/running states')

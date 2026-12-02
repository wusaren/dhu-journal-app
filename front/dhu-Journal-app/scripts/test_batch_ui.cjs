const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const ts = require('typescript')
function compile(name, deps = {}) {
  const source = fs.readFileSync(path.resolve(__dirname, '../src/api', name + '.ts'), 'utf8')
  const exported = {}
  const output = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } })
  vm.runInNewContext(output.outputText, { exports: exported, require: id => { if (!(id in deps)) throw new Error('Unexpected dependency ' + id); return deps[id] } })
  return exported
}
async function main() {
  const ui = compile('batchUi')
  assert.equal(ui.formatRate(0), '0.0%')
  for (const rate of [null, undefined, '90', NaN, -1, 101]) assert.equal(ui.formatRate(rate), '--')
  const rows = [
    { check_status: 'completed', pass_rate: 75 }, { check_status: 'completed', pass_rate: 0 },
    { check_status: 'completed', pass_rate: null }, { check_status: 'failed', pass_rate: 99 },
    { check_status: 'pending', pass_rate: null },
  ]
  const counts = ui.batchResultCounts({ papers: rows, pass_threshold: 70 })
  assert.equal(counts.thresholdPassed, 1, 'use the batch threshold, not a hardcoded 85%')
  assert.equal(counts.needsRevision, 1); assert.equal(counts.unknownRate, 1)
  assert.equal(counts.executionFailed, 1); assert.equal(counts.pending, 1)
  assert.equal(ui.thresholdState(rows[1], 0), 'passed')
  assert.equal(ui.isBatchActive('cancelling'), true)
  assert.equal(ui.batchState('invented'), '状态待核对')
  const files = [{ name: '01_人工学生_论文.docx', size: 20 }, { name: 'unsupported.pdf', size: 20 },
    { name: '~$draft.docx', size: 20 }, { name: 'empty.docx', size: 0 }, { name: 'large.docx', size: 10 * 1024 * 1024 + 1 },
    { name: 'same.docx', size: 20 }, { name: 'SAME.DOCX', size: 20 }]
  const prepared = ui.prepareBatchFiles(files)
  assert.equal(prepared.accepted.length, 1); assert.equal(prepared.rejected.length, 6)
  assert.equal(prepared.rejected.filter(row => row.reason.includes('同名')).length, 2)
  await assert.rejects(ui.downloadBatchArtifact('https://example.com/private', 'x'), /下载地址/)
  const calls = [], replies = []
  const fake = { post: async (...args) => { calls.push(args); return replies.shift() }, get: async (...args) => { calls.push(args); return replies.shift() } }
  const { operatorService: service } = compile('operatorService', { './axios': { default: fake } })
  replies.push({ success: true, batch_id: 7, total_papers: 2, output_dir: '/synthetic' })
  const root = await service.startBatchCheckFromUpload([], '/synthetic', 70, ['Formula'])
  assert.equal(root.data.batch_id, 7); assert.equal(calls.length, 1)
  assert.equal(calls[0][1].pass_threshold, 70)
  replies.push({ success: true, data: { batch_id: 8, total_papers: 2, output_dir: '/synthetic' } })
  assert.equal((await service.startBatchCheckFromUpload([], '/synthetic')).data.batch_id, 8)
  replies.push({ success: true, files: [], total: 0 })
  assert.equal((await service.scanDirectory('/synthetic')).files.length, 0)
  replies.push({ success: true, progress: { batch_id: 7, processed: 0 } })
  assert.equal((await service.getBatchProgress(7)).progress.batch_id, 7)
  console.log('PASS batch thresholds, zero/unknown rates, failure separation, import preflight, safe download URLs and legacy response envelopes')
}
main().catch(error => { console.error(error); process.exitCode = 1 })

const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const ts = require('typescript')
const result = ts.transpileModule(fs.readFileSync(path.resolve(__dirname, '../src/api/knowledgeCatalogUi.ts'), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
})
const exported = {}
vm.runInNewContext(result.outputText, { exports: exported, URL })
const { readKnowledgeQuery: read, knowledgeQuery: write, safeSourceUrl: safe } = exported
const plain = value => JSON.parse(JSON.stringify(value))
const empty = { category: 'templates', kind: '', q: '', year: '', file_type: '', page: 1, fromWriting: false }
assert.deepEqual(plain(read({})), empty)
const paper = { category: 'templates', kind: 'excellent_paper', q: '测试作者', year: '2025', file_type: 'CAJ', page: 2, fromWriting: true }
assert.deepEqual(plain(read(write(paper))), paper)
assert.equal(read({ category: 'terms', kind: 'glossary', year: '2025', file_type: 'TXT' }).year, '')
assert.equal(read({ category: 'terms', kind: 'glossary', year: '2025', file_type: 'TXT' }).file_type, '')
for (const category of ['bad', '__proto__', 'constructor', ['terms']]) assert.equal(read({ category }).category, 'templates')
for (const page of ['-1', '0', '01', '10001', '1.5', '1e2', ['2']]) assert.equal(read({ page }).page, 1)
for (const year of ['２０２５', '2101', '18', '2025 OR 1=1']) assert.equal(read({ ...write(paper), year }).year, '')
assert.equal(read({ ...write(paper), file_type: 'exe' }).file_type, '')
assert.equal(read({ ...write(paper), file_type: 'pdf' }).file_type, 'PDF')
assert.equal(read({ q: 'x'.repeat(201) }).q, '')
assert.equal(read({ q: '  title  ' }).q, 'title')
assert.equal(read({ from: 'https://other.invalid' }).fromWriting, false)
for (const value of ['javascript:alert(1)', 'data:text/html,test', '/relative', '//example.org', {}, null]) assert.equal(safe(value), '')
assert.equal(safe('https://example.org/source'), 'https://example.org/source')
console.log('PASS catalog route roundtrip, category/format/year/page validation and safe source links')

// Pure presentation checks. No API client, browser storage or network is involved.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const ts = require('typescript')
const MarkdownIt = require('markdown-it')
const source = fs.readFileSync(path.resolve(__dirname, '../src/api/writingAdviceUi.ts'), 'utf8')
const output = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } })
const ui = {}
vm.runInNewContext(output.outputText, { exports: ui, require: name => {
  if (name === './writingRequirementsService') return { researchOutcomeLabels: { application: '应用为主' } }
  throw new Error('Unexpected dependency: ' + name)
} })
const id = 'K' + '1'.repeat(12)
const excerpt = '人工论文讨论预约平台设计与场景验证。'
const sourceRow = { citation_id: id, title: '人工论文', section: '摘要', excerpt, sha256: '1'.repeat(64),
  source: '人工验收资料', version: '人工版', content_kind: 'paper_reference', scope: '非强制规范', excerpt_truncated: false }
const advice = { schema_version: 2, summary: '人工建议', evidence: [{ id: 'E1', citation_id: id, quote: excerpt }],
  outline: [{ title: '研究准备', points: ['拟定验证方案。'], citation_ids: [], evidence_ids: ['E1'] }],
  suggestions: [{ text: '这是一条可选建议。', citation_ids: [], evidence_ids: [] }], questions: [] }
const result = { advice, sources: [sourceRow], generated_at: '2026-11-16T00:00:00Z', fields: {
  title: '图书预约研究', discipline: '计算机技术', direction: '系统设计', stage: 'proposal', requirements: '', outcome_type: 'application' } }
const original = JSON.stringify(result)
const placed = { ...result, advice: { ...advice, outline: [{ ...advice.outline[0],
  children: [{ title: '平台组织', children: [{ title: '消息推送流程' }] }] }] },
  work_placements: { mapped: [{ work: '消息推送', path: [1,1,1] }], needs_review: ['园区布点记录'] } }
assert.equal(ui.placementTitle(placed, [1,1,1]), '消息推送流程')
assert(ui.writingAdviceMarkdown(placed).includes('消息推送：1.1.1 消息推送流程'))
assert(ui.writingAdviceMarkdown(placed).includes('需核对位置：园区布点记录'))
assert(!ui.writingAdviceMarkdown(result).includes('研究内容的章节安排'))
assert.equal(ui.adviceHasCitations(result), true)
const markdown = ui.writingAdviceMarkdown(result)
assert(!markdown.includes('## 原文摘录') && !markdown.includes('资料片段快照'))
assert(markdown.includes('引用原文：人工论文 · 摘要 [' + id + ']'))
assert(markdown.includes('成果形式：应用为主'))
assert(markdown.includes('```text\n' + excerpt + '\n```'))
assert.equal(JSON.stringify(result), original, 'Export must not mutate the saved snapshot')
const legacyAdvice = { summary: '旧版人工建议', outline: [{ title: '旧章节', points: ['旧要点'], citation_ids: [id] }], suggestions: [], questions: [] }
const legacy = { ...result, advice: legacyAdvice }
const legacyMarkdown = ui.writingAdviceMarkdown(legacy)
assert(legacyMarkdown.includes('旧版建议按段关联引用，未作逐字摘录校验。'))
assert(legacyMarkdown.includes('旧要点')); assert(legacyMarkdown.includes('[' + id + ']'))
assert.equal(ui.adviceHasCitations(legacy), true)
const empty = { ...result, advice: { ...advice, evidence: [], outline: [], suggestions: [] } }
assert.equal(ui.adviceHasCitations(empty), false)
assert(!ui.writingAdviceMarkdown(empty).includes('## 原文摘录'))
const markup = '```\n![external](https://example.invalid/image)\n<script>test</script>\n```'
const withMarkup = { ...result, advice: { ...advice, evidence: [{ id: 'E1', citation_id: id, quote: markup }] } }
assert(ui.writingAdviceMarkdown(withMarkup).includes('````text\n' + markup + '\n````'))
const reviewed = { ...empty, sources: [], reviewed_reference: { status: 'borrow', title: '本地人工参考论文', sha256: sourceRow.sha256,
  reason: 'required_unverified', checks: [
    { condition: '研究对象', mode: 'required', status: 'supported', matched_term: '预约平台', citation_id: id, section: '第4页' },
    { condition: '验证条件', mode: 'required', status: 'not_verified' },
  ] } }
const reviewedMarkdown = ui.writingAdviceMarkdown(reviewed)
assert(reviewedMarkdown.includes('仅可借鉴：本地人工参考论文'))
assert(!reviewedMarkdown.includes('验证条件：未核实'))
assert(!reviewedMarkdown.includes('命中词：预约平台'))
assert(reviewedMarkdown.includes('论文片段仅作本地核对。'))
assert(!reviewedMarkdown.includes('## 原文摘录'))
const scaled = ui.writingAdviceMarkdown({ ...placed, advice: { ...placed.advice, questions: ['还有哪些数据待收集？'] },
  cohort_scale: { samples_per_type: 3, groups: [{ outcome: 'application', pages: [47,90], references: [20,34],
    example: { pages: 61, total: 26, zh: 3, en: 23 } }] } })
assert(scaled.indexOf('1.1.1 消息推送流程') < scaled.indexOf('## 篇幅与参考文献'))
assert(scaled.indexOf('引用原文：') < scaled.indexOf('## 篇幅与参考文献'))
assert(scaled.includes('同类本科样本：61 页，参考文献 26 篇（中文 3 篇、英文 23 篇）。'))
assert(!scaled.includes('样本范围'))
assert(!scaled.includes('还有哪些数据待收集') && !scaled.includes('待确认的问题'))
const extra = { ...sourceRow, citation_id:'K222222222222', title:'另一篇论文' }
const multiple = { ...result, sources:[sourceRow,extra], advice:{...advice,evidence:[...advice.evidence,
  {id:'E2',citation_id:extra.citation_id,quote:'第二篇的摘录。'}]} }
const lookup = ids => Array.from(ui.linkedWritingPassages(multiple,{citation_ids:[],evidence_ids:ids}), x=>x.text)
assert.deepEqual(lookup(['E2','unknown','E1','E2']), ['第二篇的摘录。',excerpt])
assert.deepEqual(lookup([]), [])
assert(!ui.writingAdviceMarkdown(multiple).includes('第二篇的摘录。'), 'Unlinked material must not be exported')
assert.equal(ui.linkedWritingPassages(legacy,legacyAdvice.outline[0])[0].text,excerpt)

const reference = reviewed.reviewed_reference
const personalized = ui.writingAdviceMarkdown({ ...empty, automatic_references: { status: 'borrow', papers: [{
  ...reference, work_sections: [{ aspect: '系统实现', title: '3.2 模块实现', location: '第22页第1行', citation_id: id }]
}] } })
assert(personalized.includes('研究内容：系统实现 → 3.2 模块实现（第22页第1行）'))
assert(personalized.includes(ui.workReadingNote('系统实现')))
const papers = [
  { ...reference, resource_id: 'first', advice_token: 'only-for-first' },
  { ...reference, resource_id: 'second', status: 'no_match', checks: [
    { ...reference.checks[0], status: 'background_only', citation_id: 'K' + '2'.repeat(12) },
    { ...reference.checks[1], status: 'supported' },
  ] },
]
const originalPapers = JSON.stringify(papers)
const comparison = ui.compareEvidenceConditions(papers)
assert.equal(comparison[0].condition, '研究对象')
assert.equal(comparison[0].cells[1].paper, papers[1])
assert.equal(comparison[0].cells[1].check.citation_id, papers[1].checks[0].citation_id)
assert.equal(comparison[1].cells[0].check.status, 'not_verified')
assert.equal(comparison[1].cells[1].check.status, 'supported')
assert.equal(JSON.stringify(papers), originalPapers, 'Comparison must not combine paper decisions or mutate evidence')
for (const invalid of [[], [papers[0]], [papers[0], { ...papers[1], checks: [...papers[1].checks].reverse() }],
  [papers[0], { ...papers[1], checks: [{ ...papers[1].checks[0], mode: 'excluded' }, papers[1].checks[1]] }],
  [papers[0], { ...papers[1], checks: papers[1].checks.slice(0, 1) }]]) {
  assert.equal(ui.compareEvidenceConditions(invalid), null)
}

const record = { subject: '人工预约课题\n# 非标题', checkedAt: '2026-11-21T12:30:00Z', conditions: [
  { text: '研究对象', kind: 'object', mode: 'required', terms: ['预约平台', '预约系统'] },
  { text: '验证条件 | 补充说明', kind: 'validation', mode: 'excluded', terms: ['![外部资源](https://example.invalid/a)'] },
], result: { status: 'borrow', retrieval_mode: 'local_hybrid', recall_terms_limited: true, candidates: papers } }
const serializedRecord = JSON.stringify(record)
const evidenceReport = ui.writingEvidenceMarkdown(record)
assert(evidenceReport.includes('研究主题：人工预约课题 \\# 非标题'))
assert(evidenceReport.includes('预约平台、预约系统'))
assert(evidenceReport.includes('20:30'))
assert(evidenceReport.includes('召回使用部分核对词'))
assert(evidenceReport.includes('判定：仅可借鉴'))
assert(evidenceReport.includes('判定：未达推荐条件'))
assert(evidenceReport.includes('第4页 | ' + id))
assert(!evidenceReport.includes('only-for-first'))
assert(!evidenceReport.includes(excerpt))
const renderedReport = new MarkdownIt({ html: true }).render(evidenceReport)
assert(!renderedReport.includes('<img'))
assert.equal((renderedReport.match(/<table>/g) || []).length, 3)
assert(renderedReport.includes('验证条件 | 补充说明'))
assert.equal(JSON.stringify(record), serializedRecord)
const emptyReport = ui.writingEvidenceMarkdown({ ...record, result: { ...record.result, candidates: [], status: 'no_match' } })
assert(emptyReport.includes('未检索到可核对的归档论文'))
assert(emptyReport.includes('预约平台、预约系统'))
assert(!emptyReport.includes(id))
const outline = { subject: '预约研究\n![外部图片](https://example.invalid/a)', outcome_type: 'application', method: 'local_template',
  paper: {resource_id: 'outline-paper',title: '<em>人工参考</em>',sha256: sourceRow.sha256},
  sources: [{citation_id:id, title:'第二章 系统实现',location:'第9页第1行',kind:'implementation'}], unassigned_ids:[id],
  chapters: [{kind:'design',title:'研究方案',points:['列出输入和输出。'],materials:['准备测试用例。'],citation_ids:[]}] }
const beforeOutline = JSON.stringify(outline)
const outlineReport = ui.writingOutlineMarkdown(outline)
assert(outlineReport.includes('待准备材料：准备测试用例。'))
assert(outlineReport.includes('通用建议，无关联参考章节。'))
assert(outlineReport.includes('仅作写法对照（未纳入建议章节）'))
assert(outlineReport.includes('第9页第1行 · `' + id + '`'))
assert(!outlineReport.includes(excerpt))
const outlineHtml = new MarkdownIt({html: true}).render(outlineReport)
assert(!outlineHtml.includes('<img'))
assert(!outlineHtml.includes('<em>人工参考</em>'))
assert.equal(JSON.stringify(outline), beforeOutline)

const boundOutline = { ...outline, unassigned_ids: [], chapters: [...outline.chapters,
  { kind: 'implementation', title: '实现过程', points: ['写清实现步骤。'], materials: ['准备实现记录。'], citation_ids: [id] }] }
const accepted = { chapter: 'implementation', citation_id: id, text: '按实际流程组织本章。\n![外部资源](https://example.invalid/a)', quote: excerpt }
const rejected = [
  { ...accepted, chapter: 'design', text: '跨章节引用' },
  { ...accepted, citation_id: 'K' + '2'.repeat(12), text: '不存在的引用' },
  { ...accepted, text: ' ' },
]
const requested = [accepted, { ...accepted }, ...rejected]
const untouched = JSON.stringify([boundOutline, requested])
assert.equal(ui.suggestionsForOutline(boundOutline, requested).length, 1)
assert.notEqual(ui.outlineSuggestionKey(accepted), ui.outlineSuggestionKey(rejected[0]))
const adoptedMarkdown = ui.writingOutlineMarkdown(boundOutline, requested)
assert(adoptedMarkdown.includes('## 2. 实现过程'))
assert(adoptedMarkdown.includes('章节参考：`' + id + '`\n\n### 已选用的写法建议'))
assert(adoptedMarkdown.includes('- 参考位置：第二章 系统实现 · 第9页第1行 · `' + id + '`'))
assert(adoptedMarkdown.includes('来源文件 SHA-256：' + sourceRow.sha256))
assert(adoptedMarkdown.includes('准备实现记录。'))
assert.equal(adoptedMarkdown.split('按实际流程组织本章。').length, 2)
for (const excluded of [excerpt, rejected[0].text, rejected[1].text]) assert(!adoptedMarkdown.includes(excluded))
assert(!new MarkdownIt({html: true}).render(adoptedMarkdown).includes('<img'))
assert(!ui.writingOutlineMarkdown(boundOutline).includes('### 已选用的写法建议'))
assert.equal(ui.writingOutlineMarkdown(boundOutline, rejected), ui.writingOutlineMarkdown(boundOutline))
assert.equal(JSON.stringify([boundOutline, requested]), untouched)
console.log('PASS writing advice, independent paper decisions, evidence and both local outline exports')

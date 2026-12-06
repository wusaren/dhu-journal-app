import assert from 'node:assert/strict'
import { createServer } from 'vite'
import { createSSRApp, h } from 'vue'
import { renderToString } from 'vue/server-renderer'

const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom',
  cacheDir: '../../backend/temp/numeric-evidence-vite', optimizeDeps: { noDiscovery: true, include: [] } })
try {
  const { default: Evidence } = await server.ssrLoadModule('/src/components/NumericTableEvidence.vue')
  const data = { summary: { tables: 1, matched: 1, numeric_mismatch: 0, unlinked_cells: 0 },
    findings: [{ table: 1, row: 3, column: 2, group: '甲', header: '准确率', section: '实验结果',
      cell: '84%', abstract_value: '4个百分点', abstract_evidence: '摘要原句', status: 'exact_match',
      label: '一致', diff: 0, diff_unit: '个百分点', change_basis: 'points',
      baseline_comparison: { group: '乙', row: 2, column: 2, cell: '80%', derived: 4,
        formula: '84 − 80 = 4 个百分点', calculation_unit: '%', direction: 'increase', claim_offset: 0 } }], notices: [] }
  async function render(value) {
    const app = createSSRApp(Evidence, { data: value })
    app.component('ElTag', (_props, { slots }) => h('span', slots.default?.()))
    return renderToString(app)
  }
  const original = await render(data)
  assert.match(original, /摘要增幅：4个百分点/)
  assert.doesNotMatch(original, /结论基线声明|声明出处/)
  const second = { ...data.findings[0], abstract_value: undefined, abstract_evidence: undefined,
    claim_source: { kind: 'conclusion', heading: '主要结论', line: 2, start: 92, end: 97,
      value: '5个百分点', evidence: '结论原句' }, status: 'numeric_mismatch', diff: -1, label: '数值不一致' }
  const rendered = await render({ ...data, findings: [...data.findings, second],
    conclusion_scope: { headings: ['主要结论'], status: 'checked', recognized: 1, matched: 1 } })
  assert.match(rendered, /主要结论增幅：5个百分点/)
  assert.match(rendered, /声明出处：主要结论 · 节内第 2 行/)
  assert.match(rendered, /结论原句/)
  assert.match(rendered, /摘要原句/)
  assert.equal((rendered.match(/<article/g) || []).length, 2)
  assert.doesNotMatch(original, /四舍五入为|按报告精度一致/)
  const rounded = { ...second, status: 'rounded_match', label: '按报告精度一致', change_basis: 'relative',
    claim_source: { ...second.claim_source, value: '5.19%', evidence: '结论的舍入声明' },
    baseline_comparison: { ...second.baseline_comparison, formula: '(81 − 77) ÷ 77 × 100% ≈ 5.19480519481%',
      reporting_precision: { mode: 'half_up', places: 2, rounded_value: '5.19' } }, diff: 0.00480519481 }
  const precision = await render({ ...data, findings: [rounded], summary: { ...data.summary, rounded_match: 1 } })
  assert.match(precision, /按报告精度一致 1 项/)
  assert.match(precision, /保留 2 位小数，四舍五入为 5.19%/)
  assert.match(precision, /舍入前差值[^<]*0\.00480519481/)
  const explained = await render({ ...data, findings: [{ ...second,
    configuration: [{ column: 3, header: '预处理', value: '滤波', role: 'model' }],
    baseline_comparison: { ...second.baseline_comparison, scale_note: '使用同句最终水平确认刻度',
      configuration: [{ column: 3, header: '预处理', value: '无', role: 'model' }] } }] })
  assert.match(explained, /基线行配置：预处理：无/)
  assert.match(explained, /模型行配置：预处理：滤波/)
  assert.match(explained, /使用同句最终水平确认刻度/)
  const text = '准确率85%，Macro-F1为0.91'
  const pos = text.indexOf('Macro-F1')
  const inline = await render({ ...data, findings: [{ ...data.findings[0], baseline_comparison: undefined,
    header: '宏平均 F1', cell: '0.91', abstract_value: '0.91', claim_offset: 12, diff_unit: 'F1 分值', change_basis: undefined,
    cell_metric: { text, label: 'Macro-F1', start: pos, value_start: text.indexOf('0.91'), end: text.length,
      header: '测试结果', row_subject: '检查模型', record: 'C-2', model_basis: '正文已确认' } }] })
  assert.match(inline, /准确率85%，<mark\b[^>]*>Macro-F1为0\.91<\/mark>/)
  assert.match(inline, /C-2 检查模型/)
  const level = await render({ ...data, findings: [{ ...second, baseline_comparison: undefined,
    claim_source: { ...second.claim_source, value: '0.91' }, change_basis: undefined,
    conclusion_binding: { model: '实验设置：方法甲对应 NetA', condition: '验证集', caption: '表2', aggregation: '每种方法取均值' } }] })
  assert.match(level, /主要结论：0.91/)
  assert.match(level, /模型依据：实验设置：方法甲对应 NetA/)
  assert.match(level, /实验条件：验证集 · 表2/)
  assert.match(level, /统计口径：每种方法取均值/)
  assert.doesNotMatch(level, /表格 − 摘要/)
  console.log('PASS: legacy abstract and scoped conclusion table evidence')
} finally {
  await server.close()
}

// Real HTTP/Core/Qwen queries over recorded original detector data in a temporary DB.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const { chromium } = require('playwright')

const base = 'http://127.0.0.1:5175'
const output = process.env.AGENT_DETAILS_OUTPUT || path.resolve(__dirname, '../../../backend/temp/agent_details_20261021')

async function main() {
  await fs.mkdir(output, { recursive: true })
  const report = { mode: 'real_browser_core_qwen_seeded_original_results_read_only', cases: [], responses: [],
    original_detectors_run_this_test: false, production_database_tested: false }
  const browser = await chromium.launch({ headless: true, channel: 'msedge' })
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const page = await context.newPage()
  const record = name => { report.cases.push({ name, passed: true }); console.log(name + ': PASS') }
  const snapshot = async () => {
    const response = await context.request.get('http://127.0.0.1:5060/acceptance/snapshot')
    assert.equal(response.status(), 200)
    return response.json()
  }
  const chat = async message => {
    const input = page.locator('.agent-panel textarea')
    await input.fill(message)
    const waiting = page.waitForResponse(r => r.url().endsWith('/api/agent/chat') && r.request().method() === 'POST', { timeout: 310000 })
    waiting.catch(() => {})
    await input.press('Enter')
    const response = await (await waiting).json()
    report.responses.push({ message, response })
    await page.waitForFunction(() => !document.querySelector('.agent-panel .thinking'))
    assert.equal(response.success, true, response.answer)
    assert.equal(response.status, 'completed')
    return response
  }
  try {
    await page.goto(base + '/login', { waitUntil: 'networkidle' })
    await page.getByPlaceholder('请输入用户名').fill('acceptance_student')
    await page.getByPlaceholder('请输入密码').fill('acceptance-only-password')
    await Promise.all([page.waitForResponse(r => r.url().endsWith('/api/login')),
      page.locator('.login-card').getByRole('button', { name: '登录', exact: true }).click()])
    await page.waitForURL(url => !url.pathname.endsWith('/login'))
    await page.goto(base + '/preliminary-review', { waitUntil: 'networkidle' })
    await page.locator('.preliminary-review').getByRole('button', { name: '在助手中使用' }).first().click()
    await page.locator('.agent-panel .current-paper').waitFor()
    const before = await snapshot()

    let result = await chat('请读取这篇论文英文摘要模块的具体格式失败说明，再查对应模板的格式参数，解释问题和依据。不要重新检测。')
    assert.ok(result.execution_trace.some(row => row.action === 'get_result_details' && row.module === 'English_Abstract'
      && row.success && row.item_ids.length > 0), 'must read the requested module, not an unrelated first page')
    assert.ok(result.execution_trace.some(row => row.action === 'get_format_rules' && row.success))
    let sources = result.tool_result.evidence_sources
    assert.ok(sources.some(source => source.kind === 'agent_tool_run'))
    assert.ok(sources.some(source => source.kind === 'project_template' && source.path.endsWith('English_Abstract.json')))
    record('original_english_abstract_details_and_real_rule_sources')

    result = await chat('继续看已有术语结果。请查询第9到第13组相似术语对，只要这5组，不要重新检测。')
    assert.ok(result.execution_trace.some(row => row.action === 'get_result_details' && row.section === 'term_pairs' && row.offset === 8 && row.success))
    record('term_pairs_beyond_the_old_eight_item_summary')

    result = await chat('中文摘要的字号和行距规则分别是什么？请查询项目模板并给出规则文件来源。')
    sources = result.tool_result.evidence_sources || []
    assert.ok(sources.some(source => source.kind === 'project_template' && source.path.endsWith('/Abstract.json')))
    record('standalone_rule_question_has_project_provenance')
    const after = await snapshot()
    assert.deepEqual(after.tool_runs, before.tool_runs)
    assert.equal(after.reports, before.reports)
    assert.equal(after.annotations, before.annotations)
    record('all_queries_leave_detector_runs_and_reports_unchanged')
    report.before = before
    report.after = after
    report.passed = true
    await page.screenshot({ path: path.join(output, 'details-chat-1440.png'), fullPage: true })
  } catch (error) {
    report.passed = false
    report.error = error.stack
    await page.screenshot({ path: path.join(output, 'details-chat-failure.png'), fullPage: true }).catch(() => {})
    throw error
  } finally {
    await fs.mkdir(output, { recursive: true })
    await fs.writeFile(path.join(output, 'browser-details-evaluation.json'), JSON.stringify(report, null, 2), 'utf8')
    await context.close()
    await browser.close()
  }
}
main().catch(error => { console.error(error.message); process.exitCode = 1 })

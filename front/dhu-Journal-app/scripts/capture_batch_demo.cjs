// Continue genuine batch screenshots using the already detected artificial batch.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const { chromium } = require('playwright')
const root = path.resolve(__dirname, '../../../backend/temp/agent_format_demo_20261024_final')
const output = path.join(root, 'deliverables')
const evidence = { mode: 'real_browser_qwen_jiuwen_core_existing_artificial_batch', responses: [], checks: [] }

async function main() {
  const browser = await chromium.launch({ headless: true, channel: 'msedge' })
  const context = await browser.newContext({ viewport: { width: 1600, height: 1000 }, acceptDownloads: true })
  const page = await context.newPage()
  page.setDefaultTimeout(30000)
  const panel = page.locator('.agent-panel')
  const receive = async send => {
    const wait = page.waitForResponse(r => r.url().endsWith('/api/agent/chat') && r.request().method() === 'POST', { timeout: 310000 })
    wait.catch(() => {})
    await send()
    const http = await wait
    assert.equal(http.status(), 200)
    const response = await http.json()
    evidence.responses.push(response)
    await panel.locator('.thinking').waitFor({ state: 'hidden' })
    assert.equal(response.success, true, response.answer + ' / ' + response.error_code)
    assert.equal(response.routed_by, 'jiuwen_react_agent')
    return response
  }
  const chat = async message => receive(async () => {
    await panel.locator('textarea').fill(message)
    await panel.locator('textarea').press('Enter')
  })
  const screenshot = async name => {
    await page.evaluate(() => { const el = document.querySelector('.message-list'); el.scrollTop = el.scrollHeight })
    await page.screenshot({ path: path.join(output, 'screenshots', name + '.png'), fullPage: true })
  }
  try {
    await page.goto('http://127.0.0.1:5175/login', { waitUntil: 'networkidle' })
    await page.getByPlaceholder('请输入用户名').fill('acceptance_secretary')
    await page.getByPlaceholder('请输入密码').fill('acceptance-only-password')
    await Promise.all([page.waitForResponse(r => r.url().endsWith('/api/login')),
      page.locator('.login-card').getByRole('button', { name: '登录', exact: true }).click()])
    await page.waitForURL(url => !url.pathname.endsWith('/login'))
    await page.goto('http://127.0.0.1:5175/preliminary-review', { waitUntil: 'networkidle' })
    const before = await (await context.request.get('http://127.0.0.1:5060/acceptance/snapshot')).json()
    let result = await chat('帮我生成已有批次的格式检测分析报告，不要重新检测。')
    assert.equal(result.status, 'awaiting_input')
    assert.ok(result.tool_result.batch_choices.length)
    await screenshot('04_生成报告前选择批次')
    console.log('PASS batch clarification')
    const id = result.tool_result.batch_choices[0].batch_id
    result = await receive(() => panel.getByRole('button', { name: '批次 #' + id, exact: true }).last().click())
    if (!result.tool_result.batch_artifacts?.length) {
      result = await chat('请导出当前批次的批量分析报告Word和汇总Excel，不重新检测。')
    }
    assert.equal(result.tool_result.batch_analysis.counts.completed, 2)
    assert.equal(result.tool_result.batch_artifacts.length, 2)
    await panel.locator('.operation-record').last().locator('summary').click()
    await screenshot('05_批量分析结果与报告下载入口')
    for (const [label, name] of [['批量分析报告 Word', '批量论文格式检测分析报告.docx'], ['批量汇总 Excel', '批量论文格式检测汇总.xlsx']]) {
      const wait = page.waitForEvent('download')
      await panel.getByRole('button', { name: label, exact: true }).last().click()
      await (await wait).saveAs(path.join(output, 'reports', name))
      assert.ok((await fs.stat(path.join(output, 'reports', name))).size > 0)
      console.log('PASS download ' + label)
    }
    await panel.locator('.batch-paper-records').last().locator('summary').click()
    await screenshot('06_批次中的单篇报告入口')
    const after = await (await context.request.get('http://127.0.0.1:5060/acceptance/snapshot')).json()
    const detections = rows => rows.filter(row => ['format_check', 'term_check'].includes(row.action))
    assert.deepEqual(detections(before.tool_runs), detections(after.tool_runs))
    assert.equal(before.reports, after.reports)
    assert.equal(before.annotations, after.annotations)
    evidence.analysis = result.tool_result.batch_analysis
    evidence.no_repeated_detection = true
    evidence.checks.push('catalog_requires_selection', 'actual_word_download', 'actual_excel_download', 'no_repeated_detection')
    console.log('PASS batch exports without new detection')
    await page.locator('.preliminary-review').getByRole('button', { name: '在助手中使用', exact: true }).first().click()
    await panel.locator('.current-paper').waitFor()
    result = await chat('读取这篇论文已保存的检测结果，原样引用前3条错误说明，不解释单位、不重新检测。')
    assert.ok(result.execution_trace.some(row => row.action === 'get_result_details' && row.success))
    const end = await (await context.request.get('http://127.0.0.1:5060/acceptance/snapshot')).json()
    assert.deepEqual(detections(after.tool_runs), detections(end.tool_runs))
    await screenshot('03_读取检测结果并给出修改建议')
    evidence.checks.push('quote_saved_issues_without_new_detection')
  } catch (error) {
    evidence.failure = error.stack
    await page.screenshot({ path: path.join(root, 'batch_failure.png'), fullPage: true }).catch(() => {})
    throw error
  } finally {
    await fs.writeFile(path.join(root, 'batch_browser_evidence.json'), JSON.stringify(evidence, null, 2))
    await context.close()
    await browser.close()
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })

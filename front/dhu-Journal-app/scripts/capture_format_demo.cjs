// Genuine browser calls against the isolated Flask/Core services. No API mocks.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const crypto = require('node:crypto')
const { chromium } = require('playwright')

const root = process.env.FORMAT_DEMO_ROOT || path.resolve(__dirname, '../../../backend/temp/agent_format_demo_20261024_r2')
const deliver = path.join(root, 'deliverables')
const screenshots = path.join(deliver, 'screenshots')
const reports = path.join(deliver, 'reports')
const base = 'http://127.0.0.1:5175'
const evidence = { mode: 'real_browser_qwen_jiuwen_core_actual_format_detector', artificial_papers_only: true,
  production_database_used: false, responses: [], checks: [], browser_errors: [] }

async function main() {
  await fs.mkdir(screenshots, { recursive: true })
  await fs.mkdir(reports, { recursive: true })
  const browser = await chromium.launch({ headless: true, channel: 'msedge' })
  const context = await browser.newContext({ viewport: { width: 1600, height: 1000 }, acceptDownloads: true })
  const page = await context.newPage()
  page.setDefaultTimeout(30000)
  page.on('pageerror', e => evidence.browser_errors.push(e.message))
  const panel = page.locator('.agent-panel')
  const check = (name, details = {}) => { evidence.checks.push({ name, passed: true, ...details }); console.log('PASS ' + name) }
  const capture = async name => {
    await page.evaluate(() => {
      const list = document.querySelector('.agent-panel .message-list')
      if (list) list.scrollTop = list.scrollHeight
    })
    await page.screenshot({ path: path.join(screenshots, name + '.png'), fullPage: true })
  }
  const receive = async (message, send) => {
    const wait = page.waitForResponse(r => r.url().endsWith('/api/agent/chat') && r.request().method() === 'POST', { timeout: 310000 })
    wait.catch(() => {})
    await send()
    const response = await wait
    assert.equal(response.status(), 200)
    const result = await response.json()
    evidence.responses.push({ message, response: result })
    await panel.locator('.thinking').waitFor({ state: 'hidden' })
    assert.equal(result.routed_by, 'jiuwen_react_agent')
    assert.equal(result.success, true, result.answer + ' / ' + result.error_code)
    return result
  }
  const chat = async message => receive(message, async () => {
    await panel.locator('textarea').fill(message)
    await panel.locator('textarea').press('Enter')
    assert.equal(await panel.locator('textarea').inputValue(), '')
  })
  const download = async (label, name) => {
    const wait = page.waitForEvent('download')
    await panel.getByRole('button', { name: label, exact: true }).last().click()
    await (await wait).saveAs(path.join(reports, name))
    assert.ok((await fs.stat(path.join(reports, name))).size > 0)
    check('download_' + name)
  }
  const snapshot = async () => {
    const response = await context.request.get('http://127.0.0.1:5060/acceptance/snapshot')
    assert.equal(response.status(), 200)
    return response.json()
  }
  try {
    await page.goto(base + '/login', { waitUntil: 'networkidle' })
    await page.getByPlaceholder('请输入用户名').fill('acceptance_secretary')
    await page.getByPlaceholder('请输入密码').fill('acceptance-only-password')
    await Promise.all([page.waitForResponse(r => r.url().endsWith('/api/login')),
      page.locator('.login-card').getByRole('button', { name: '登录', exact: true }).click()])
    await page.waitForURL(url => !url.pathname.endsWith('/login'))
    await page.goto(base + '/preliminary-review', { waitUntil: 'networkidle' })
    let result = await chat('只检查论文格式，术语不需要。')
    assert.equal(result.status, 'awaiting_input')
    assert.ok(result.tool_result.missing_slots.includes('file'))
    await capture('01_明确任务后请求上传')
    check('asks_for_missing_paper_without_detection')
    const papers = (await fs.readdir(path.join(root, 'papers'))).filter(n => n.endsWith('.docx')).sort()
    const paper = path.join(root, 'papers', papers[0])
    const before = crypto.createHash('sha256').update(await fs.readFile(paper)).digest('hex')
    await panel.locator('input[type="file"]').setInputFiles(paper)
    result = await chat('我上传好了，请开始格式检查。')
    assert.equal(result.status, 'completed')
    assert.equal(result.tool_result.format_check?.success, true)
    assert.ok(!result.tool_result.term_check)
    evidence.single_summary = result.tool_result.format_check.data.summary
    await panel.locator('.operation-record').last().locator('summary').click()
    await capture('02_智能体完成格式检测')
    check('real_format_detection', { summary: evidence.single_summary })
    await download('检测报告', '单篇论文格式检测报告.txt')
    await download('批注文档', '单篇论文批注报告.docx')
    const originalAfter = crypto.createHash('sha256').update(await fs.readFile(paper)).digest('hex')
    assert.equal(before, originalAfter)
    check('original_paper_unchanged')
    const old = await snapshot()
    result = await chat('根据刚才的实际检测结果，简要列出最先修改的3个格式问题，不要重新检测。')
    assert.ok(result.execution_trace.some(x => ['get_last_result', 'get_result_details'].includes(x.action) && x.success))
    assert.deepEqual((await snapshot()).tool_runs, old.tool_runs)
    await capture('03_读取检测结果并给出修改建议')
    check('followup_did_not_rerun_detection')
    result = await chat('帮我生成已有批次的格式检测分析报告，不要重新检测。')
    assert.ok(result.tool_result.batch_choices?.length)
    assert.equal(result.status, 'awaiting_input')
    await capture('04_生成报告前选择批次')
    check('batch_is_not_implicitly_selected')
    const id = result.tool_result.batch_choices[0].batch_id
    result = await receive('选择批次 #' + id, () => panel.getByRole('button', { name: '批次 #' + id, exact: true }).last().click())
    assert.equal(result.tool_result.batch_analysis?.counts.completed, 2)
    if (!result.tool_result.batch_artifacts?.length) {
      result = await chat('请导出当前批次的批量分析报告Word和汇总Excel，不重新检测。')
    }
    assert.equal(result.tool_result.batch_artifacts?.length, 2)
    evidence.batch_analysis = result.tool_result.batch_analysis
    await capture('05_批量分析结果与报告下载入口')
    await download('批量分析报告 Word', '批量论文格式检测分析报告.docx')
    await download('批量汇总 Excel', '批量论文格式检测汇总.xlsx')
    check('real_batch_analysis_and_export')
    await panel.locator('.batch-paper-records').last().locator('summary').click()
    await capture('06_批次中的单篇报告入口')
    assert.equal(evidence.browser_errors.length, 0, JSON.stringify(evidence.browser_errors))
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
    const composer = await panel.locator('.composer').boundingBox()
    assert.ok(composer && composer.y >= 0 && composer.y + composer.height <= 1001)
    evidence.final_snapshot = await snapshot()
    check('ui_no_errors_or_horizontal_overflow')
  } catch (error) {
    evidence.failure = error.stack
    await page.screenshot({ path: path.join(root, 'failure.png'), fullPage: true }).catch(() => {})
    throw error
  } finally {
    await fs.writeFile(path.join(root, 'browser_evidence.json'), JSON.stringify(evidence, null, 2))
    await context.close()
    await browser.close()
  }
}
main().catch(e => { console.error(e); process.exitCode = 1 })

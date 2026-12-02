// Actual current UI/routes/Core/detector. The test service scripts LLM and MinerU.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const crypto = require('node:crypto')
const { chromium } = require('playwright')

const workspace = path.resolve(__dirname, '../../..')
const output = path.resolve(process.env.SCREENSHOT_REFRESH_OUTPUT || path.join(workspace, 'demo_refresh_20261025'))
const evidence = { mode: 'current_ui_real_flask_core_detector_scripted_llm_and_mineru',
  system_name: '论文规范性质量监控智能体', external_calls: false, production_database_used: false,
  cases: [], responses: [], screenshots: [], browser_errors: [] }
const digest = data => crypto.createHash('sha256').update(data).digest('hex')

async function main() {
  for (const folder of ['format', 'pdf']) await fs.mkdir(path.join(output, 'screenshots', folder), { recursive: true })
  await fs.mkdir(path.join(output, 'reports'), { recursive: true })
  const browser = await chromium.launch({ channel: 'msedge', headless: true })
  const context = await browser.newContext({ viewport: { width: 1600, height: 1040 }, acceptDownloads: true })
  const page = await context.newPage()
  page.setDefaultTimeout(30000)
  page.on('pageerror', error => evidence.browser_errors.push(error.message))
  const panel = page.locator('.agent-panel')
  const record = name => { evidence.cases.push({ name, passed: true }); console.log('PASS ' + name) }
  const snapshot = async () => (await context.request.get('http://127.0.0.1:5060/acceptance/snapshot')).json()
  const receive = async (message, send) => {
    const wait = page.waitForResponse(response => response.url().endsWith('/api/agent/chat') && response.request().method() === 'POST', { timeout: 180000 })
    await send()
    const response = await wait
    assert.equal(response.status(), 200)
    const data = await response.json()
    evidence.responses.push({ message, data })
    assert.equal(data.success, true, data.answer + ' / ' + data.error_code)
    assert.equal(data.routed_by, 'jiuwen_react_agent')
    await panel.locator('.thinking').waitFor({ state: 'hidden' })
    return data
  }
  const chat = async message => {
    await page.waitForFunction(() => document.querySelector('.agent-panel textarea') && !document.querySelector('.agent-panel textarea').disabled)
    return receive(message, async () => {
      await panel.locator('textarea').fill(message)
      await panel.locator('textarea').press('Enter')
      assert.equal(await panel.locator('textarea').inputValue(), '')
    })
  }
  const fresh = async () => {
    const wait = page.waitForResponse(response => response.url().endsWith('/api/agent/conversations') && response.request().method() === 'POST')
    await panel.getByRole('button', { name: '新建对话', exact: true }).click()
    await wait
    await panel.locator('.message-row').waitFor({ state: 'hidden' })
  }
  const capture = async name => {
    assert.equal(await page.title(), evidence.system_name)
    await page.getByRole('heading', { name: evidence.system_name, exact: true }).first().waitFor()
    assert.equal(await page.getByText('东华学报编辑与论文检测系统', { exact: true }).count(), 0)
    await panel.locator('.message-list').evaluate(element => { element.scrollTop = element.scrollHeight })
    await page.mouse.move(900, 65)
    await page.getByRole('tooltip').waitFor({ state: 'hidden' })
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1))
    const filename = path.join(output, 'screenshots', name + '.png')
    await page.screenshot({ path: filename, fullPage: true, animations: 'disabled' })
    evidence.screenshots.push({ file: path.relative(output, filename), sha256: digest(await fs.readFile(filename)), system_name_verified: true })
  }
  const download = async (within, button, filename) => {
    const wait = page.waitForEvent('download')
    await within.getByRole('button', { name: button, exact: true }).last().click()
    await (await wait).saveAs(path.join(output, 'reports', filename))
    assert.ok((await fs.stat(path.join(output, 'reports', filename))).size > 0)
  }
  try {
    await page.goto('http://127.0.0.1:5175/login', { waitUntil: 'networkidle' })
    await page.getByPlaceholder('请输入用户名').fill('acceptance_secretary')
    await page.getByPlaceholder('请输入密码').fill('acceptance-only-password')
    await page.locator('.login-card').getByRole('button', { name: '登录', exact: true }).click()
    await page.waitForURL(url => !url.pathname.endsWith('/login'))
    await page.goto('http://127.0.0.1:5175/preliminary-review', { waitUntil: 'networkidle' })
    await fresh()
    let result = await chat('只检查论文格式，术语不需要。')
    assert.equal(result.status, 'awaiting_input')
    assert.ok(result.tool_result.missing_slots.includes('file'))
    await capture('format/01_明确任务后请求上传')
    record('format_missing_file_clarification')
    const paper = path.join(workspace, 'demo_outputs_20261024/papers/示例论文A_图书预约.docx')
    const beforeHash = digest(await fs.readFile(paper))
    await panel.locator('input[type="file"]').setInputFiles(paper)
    result = await chat('我上传好了，请开始格式检查。')
    assert.equal(result.tool_result.format_check.success, true)
    assert.ok(!result.tool_result.term_check)
    evidence.artificial_paper_summary = result.tool_result.format_check.data.summary
    await panel.locator('.operation-record').last().locator('summary').click()
    await capture('format/02_智能体完成格式检测')
    await download(panel, '检测报告', '示例论文A_格式检测报告.txt')
    await download(panel, '批注文档', '示例论文A_格式批注.docx')
    assert.equal(digest(await fs.readFile(paper)), beforeHash)
    record('real_local_format_detector_and_report_downloads')
    const before = await snapshot()
    result = await chat('读取已保存的前三条格式错误说明，不要重新检测。')
    assert.ok(result.execution_trace.some(row => row.action === 'get_result_details' && row.success))
    const detections = rows => rows.filter(row => ['format_check', 'term_check'].includes(row.action))
    assert.deepEqual(detections((await snapshot()).tool_runs), detections(before.tool_runs))
    await capture('format/03_读取已保存格式错误')
    record('saved_result_read_does_not_repeat_detection')
    result = await chat('帮我生成已有批次的格式检测分析报告，不要重新检测。')
    assert.equal(result.status, 'awaiting_input')
    assert.ok(result.tool_result.batch_choices.length)
    await capture('format/04_生成报告前选择批次')
    const batchId = result.tool_result.batch_choices[0].batch_id
    result = await receive('选择批次 #' + batchId, () => panel.getByRole('button', { name: '批次 #' + batchId, exact: true }).last().click())
    assert.equal(result.tool_result.batch_analysis.counts.completed, 2)
    assert.equal(result.tool_result.batch_artifacts.length, 2)
    await capture('format/05_批量分析结果与报告下载入口')
    await download(panel, '批量分析报告 Word', '批量论文格式检测分析报告.docx')
    await download(panel, '批量汇总 Excel', '批量论文格式检测汇总.xlsx')
    await panel.locator('.batch-paper-records').last().locator('summary').click()
    await capture('format/06_批次中的单篇报告入口')
    assert.deepEqual(detections((await snapshot()).tool_runs), detections(before.tool_runs))
    record('actual_batch_analysis_export_without_new_detection')
    await fresh()
    const thesis = 'C:\\Users\\57189\\Desktop\\论文检测系统\\毕业论文.docx'
    const thesisHash = digest(await fs.readFile(thesis))
    await panel.locator('input[type="file"]').setInputFiles(thesis)
    result = await chat('只检查这篇论文的格式，并提供单篇检测报告。')
    assert.equal(result.tool_result.format_check.success, true)
    evidence.real_thesis_summary = result.tool_result.format_check.data.summary
    await capture('format/07_毕业论文格式检测结果')
    const previewWait = page.waitForResponse(response => /\/api\/agent\/files\/\d+\/format-report$/.test(response.url()))
    await panel.getByRole('button', { name: '预览报告', exact: true }).click()
    const preview = (await (await previewWait).json()).data
    assert.deepEqual(preview.summary, evidence.real_thesis_summary)
    const dialog = page.getByRole('dialog', { name: '单篇论文格式检测报告', exact: true })
    await dialog.locator('.single-report-text').waitFor()
    await capture('format/08_毕业论文单篇格式检测报告')
    await download(dialog, '下载 TXT 报告', '毕业论文_单篇格式检测报告.txt')
    assert.equal(digest(await fs.readFile(path.join(output, 'reports', '毕业论文_单篇格式检测报告.txt'))), preview.sha256)
    await dialog.getByRole('button', { name: '关闭', exact: true }).click()
    assert.equal(digest(await fs.readFile(thesis)), thesisHash)
    evidence.original_thesis_unchanged = true
    record('original_thesis_local_report_preview_and_download')
    await fresh()
    const pdf = path.join(workspace, 'backend/temp/agent_format_demo_20261024_final/document_qa/paper_a.pdf')
    await panel.locator('input[type="file"]').setInputFiles({ name: '人工PDF样例_离线验收.pdf', mimeType: 'application/pdf', buffer: await fs.readFile(pdf) })
    result = await chat('提取这份PDF的论文信息，不进行格式检查。')
    assert.equal(result.status, 'awaiting_input')
    assert.equal(result.tool_result.background_job.status, 'staged')
    const afterPdfStage = await snapshot()
    await capture('pdf/01_PDF信息提取前请求授权')
    record('pdf_staged_without_external_consent')
    result = await receive('页面明确授权', () => panel.getByRole('button', { name: '允许交给MinerU处理', exact: true }).click())
    const jobId = result.tool_result.background_job.job_id
    let job
    for (let i = 0; i < 100; i++) {
      job = (await (await context.request.get('http://127.0.0.1:5060/api/agent/jobs/' + jobId)).json()).data
      if (['completed', 'failed'].includes(job.status)) break
      await page.waitForTimeout(100)
    }
    assert.equal(job.status, 'completed')
    await panel.getByRole('button', { name: '查询进度', exact: true }).click()
    await panel.getByRole('button', { name: '论文信息 JSON', exact: true }).waitFor()
    await panel.locator('.metadata-review summary').click()
    await panel.locator('.metadata-review pre').getByText(/模拟MinerU/).waitFor()
    await capture('pdf/02_PDF信息提取结果_离线适配器')
    await download(panel, '论文信息 JSON', 'PDF论文信息_离线模拟结果.json')
    assert.deepEqual((await snapshot()).tool_runs, afterPdfStage.tool_runs)
    evidence.pdf = { mode: 'scripted_mineru_fixture_not_remote_acceptance', job_status: job.status,
      format_check_executed: false, source: path.relative(workspace, pdf), metadata: job.result.metadata }
    record('pdf_metadata_review_download_without_format_detection')
    assert.deepEqual(evidence.browser_errors, [])
  } catch (error) {
    evidence.failure = error.stack
    await page.screenshot({ path: path.join(output, 'failure.png'), fullPage: true }).catch(() => {})
    throw error
  } finally {
    await fs.writeFile(path.join(output, 'evidence.json'), JSON.stringify(evidence, null, 2))
    await context.close()
    await browser.close()
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })

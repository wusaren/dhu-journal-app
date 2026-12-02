// Real browser + Qwen/Core + original detectors, using the isolated acceptance backend.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const crypto = require('node:crypto')
const { chromium } = require('playwright')

const base = 'http://127.0.0.1:5175'
const backend = 'http://127.0.0.1:5060'
const docx = process.env.AGENT_ACCEPTANCE_DOCX
const output = process.env.AGENT_ACCEPTANCE_OUTPUT || path.resolve(__dirname, '../../../backend/temp/agent_acceptance_20261021_browser')
const hash = async file => crypto.createHash('sha256').update(await fs.readFile(file)).digest('hex')

async function main() {
  assert.ok(docx, 'AGENT_ACCEPTANCE_DOCX must point to the user-supplied original .docx')
  await fs.mkdir(output, { recursive: true })
  const before = await hash(docx)
  const report = { mode: 'real_browser_qwen_core_original_detectors_isolated_db', cases: [], responses: [],
    production_database_tested: false, original_unchanged: null, browser_events: [] }
  const browser = await chromium.launch({ headless: true, channel: 'msedge' })
  let page
  const contexts = []
  const record = (name, details = {}) => { report.cases.push({ name, passed: true, ...details }); console.log(name + ': PASS') }
  const login = async role => {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, acceptDownloads: true })
    contexts.push(context)
    page = await context.newPage()
    const event = (kind, data) => report.browser_events.push({ at: new Date().toISOString(), kind, ...data })
    page.on('framenavigated', frame => { if (frame === page.mainFrame()) event('navigation', { url: frame.url() }) })
    page.on('requestfailed', request => event('requestfailed', { url: request.url(), error: request.failure()?.errorText }))
    page.on('pageerror', error => event('pageerror', { message: error.message }))
    page.on('console', message => { if (['error', 'warning'].includes(message.type())) event('console', { message: message.text().slice(0, 1500) }) })
    page.on('response', response => { if (response.url().includes('/api/agent/chat')) event('chat_response', { url: response.url(), status: response.status() }) })
    page.setDefaultTimeout(30000)
    await page.goto(base + '/login', { waitUntil: 'networkidle' })
    await page.getByPlaceholder('请输入用户名').fill('acceptance_' + role)
    await page.getByPlaceholder('请输入密码').fill('acceptance-only-password')
    const [response] = await Promise.all([
      page.waitForResponse(r => r.url().endsWith('/api/login') && r.request().method() === 'POST'),
      page.locator('.login-card').getByRole('button', { name: '登录', exact: true }).click(),
    ])
    const data = await response.json()
    assert.equal(data.user?.role, role, JSON.stringify(data))
    await page.waitForURL(url => !url.pathname.endsWith('/login'))
    await page.goto(base + '/preliminary-review', { waitUntil: 'networkidle' })
    return context
  }
  const chat = async text => {
    const panel = page.locator('.agent-panel')
    const input = panel.locator('textarea')
    await input.fill(text)
    const response = page.waitForResponse(r => r.url().endsWith('/api/agent/chat') && r.request().method() === 'POST', { timeout: 310000 })
    response.catch(() => {})
    await input.press('Enter')
    assert.equal(await input.inputValue(), '', 'sent text must be cleared immediately')
    const http = await response
    assert.equal(http.status(), 200)
    const result = await http.json()
    report.responses.push({ message: text, response: result })
    await page.waitForFunction(() => !document.querySelector('.agent-panel .thinking'))
    assert.equal(result.success, true, result.answer + ' / ' + result.error_code)
    return result
  }
  const snapshot = async context => {
    const response = await context.request.get(backend + '/acceptance/snapshot')
    assert.equal(response.status(), 200)
    return response.json()
  }
  try {
    const student = await login('student')
    record('actual_student_login')
    let result = await chat('只检查论文格式，术语不需要')
    assert.equal(result.status, 'awaiting_input')
    assert.deepEqual(result.pending_task.requested_checks, ['format_check'])
    assert.ok(result.tool_result.missing_slots.includes('file'))
    record('known_scope_requests_file')

    await page.locator('.agent-panel input[type="file"]').setInputFiles(docx)
    result = await chat('我上传好了')
    assert.equal(result.status, 'completed')
    assert.equal(result.tool_result.format_check?.success, true)
    assert.ok(!result.tool_result.term_check)
    const fileId = result.tool_result.file_id
    record('real_format_check_after_upload', { file_id: fileId, summary: result.tool_result.format_check.data.summary })
    await page.locator('.preliminary-review').getByRole('cell', { name: path.basename(docx, '.docx'), exact: true }).waitFor()

    const downloadPromise = page.waitForEvent('download', { timeout: 30000 })
    await page.locator('.agent-panel').getByRole('button', { name: '检测报告', exact: true }).last().click()
    const download = await downloadPromise
    const reportPath = path.join(output, 'downloaded-format-report.txt')
    await download.saveAs(reportPath)
    assert.ok((await fs.stat(reportPath)).size > 0)
    record('actual_report_button_download', { bytes: (await fs.stat(reportPath)).size })

    const annotationPromise = page.waitForEvent('download', { timeout: 30000 })
    await page.locator('.agent-panel').getByRole('button', { name: '批注文档', exact: true }).last().click()
    const annotation = await annotationPromise
    const annotationPath = path.join(output, 'downloaded-annotated.docx')
    await annotation.saveAs(annotationPath)
    assert.equal((await fs.readFile(annotationPath)).subarray(0, 2).toString(), 'PK')
    record('actual_annotated_document_download')

    const beforeFollowup = await snapshot(student)
    result = await chat('刚才哪些格式问题需要先改？')
    assert.equal(result.intent, 'result_followup')
    assert.ok(result.execution_trace.some(row => row.action === 'get_last_result' && row.success))
    const afterFollowup = await snapshot(student)
    assert.deepEqual(afterFollowup.tool_runs, beforeFollowup.tool_runs)
    assert.equal(afterFollowup.reports, beforeFollowup.reports)
    assert.equal(afterFollowup.annotations, beforeFollowup.annotations)
    record('followup_reads_without_rerunning_detector')

    await page.locator('.preliminary-review').getByRole('button', { name: '在助手中使用' }).first().click()
    await page.locator('.agent-panel .current-paper').waitFor()
    result = await chat('只核对专业用词，格式不用查')
    assert.equal(result.tool_result.term_check?.success, true)
    assert.ok(!result.tool_result.format_check)
    const afterTerms = await snapshot(student)
    assert.equal(afterTerms.files, 1)
    assert.equal(afterTerms.tool_runs.filter(row => row.action === 'format_check').length, 1)
    assert.equal(afterTerms.tool_runs.filter(row => row.action === 'term_check').length, 1)
    record('existing_paper_real_term_check', { data: result.tool_result.term_check.data, capabilities: afterTerms.term_capabilities })
    const popupPromise = page.waitForEvent('popup')
    await page.locator('.agent-panel').getByRole('button', { name: '术语结果', exact: true }).last().click()
    const popup = await popupPromise
    await popup.waitForLoadState('domcontentloaded')
    assert.ok(popup.url().endsWith('/api/paper-format/term-result/' + fileId))
    const termsResponse = await student.request.get(popup.url())
    assert.equal((await termsResponse.json()).has_result, true)
    await popup.close()
    record('actual_term_result_button')

    result = await chat('帮我检查一下')
    assert.equal(result.status, 'awaiting_input')
    assert.deepEqual(result.pending_task.requested_checks, [])
    await page.locator('.preliminary-review').getByRole('button', { name: '在助手中使用' }).first().click()
    await page.locator('.agent-panel .current-paper').waitFor()
    result = await chat('我选择好了')
    assert.equal(result.status, 'awaiting_input')
    assert.ok(result.tool_result.missing_slots.includes('task_type'))
    assert.equal((await snapshot(student)).tool_runs.length, afterTerms.tool_runs.length)
    record('vague_request_and_selection_still_ask_scope')
    result = await chat('取消这个检查任务')
    assert.equal(result.status, 'cancelled')
    assert.equal(await page.locator('.agent-panel .current-paper').count(), 0)
    record('cancel_clears_current_paper')
    for (const viewport of [{ width: 1440, height: 900 }, { width: 390, height: 844 }]) {
      await page.setViewportSize(viewport)
      await page.screenshot({ path: path.join(output, `real-agent-${viewport.width}.png`), fullPage: true })
      const box = await page.locator('.agent-panel .composer').boundingBox()
      assert.ok(box && box.y >= 0 && box.y + box.height <= viewport.height + 2, 'composer must stay within viewport')
    }
    record('desktop_mobile_composer_visible')
    const secretary = await login('secretary')
    result = await chat('累计有多少篇格式检查文件，完成了多少篇？')
    assert.equal(result.role, 'secretary')
    assert.equal(result.intent, 'statistics')
    assert.equal(result.tool_result.data.format_files.total, 1)
    assert.equal(result.tool_result.data.format_files.completed, 1)
    report.final_snapshot = await snapshot(secretary)
    record('actual_secretary_login_and_isolated_database_statistics')
    report.passed = true
  } catch (error) {
    report.passed = false
    report.error = error.stack
    if (page) await page.screenshot({ path: path.join(output, 'real-agent-failure.png'), fullPage: true }).catch(() => {})
    throw error
  } finally {
    report.original_unchanged = before === await hash(docx)
    await fs.writeFile(path.join(output, 'browser-evaluation.json'), JSON.stringify(report, null, 2), 'utf8')
    for (const context of contexts) await context.close()
    await browser.close()
    assert.equal(report.original_unchanged, true, 'original Word paper must remain unchanged')
  }
}
main().catch(error => { console.error(error.message); process.exitCode = 1 })

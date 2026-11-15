// Real browser/Flask/Core SDK/detector. LLM and MinerU are explicitly scripted fixtures.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const { chromium } = require('playwright')
const root = path.resolve(process.env.AGENT_ACCEPTANCE_OUTPUT || path.resolve(__dirname, '../../../backend/temp/agent_upgrade_browser_20261025'))
const examples = path.resolve(__dirname, '../../../backend/temp/agent_format_demo_20261024_final/papers')
const report = { mode: 'real_browser_flask_core_sdk_local_detector_scripted_llm_and_mineru', cases: [], errors: [] }
const greeting = '会话恢复验收' + Date.now()

async function main() {
  const browser = await chromium.launch({ headless: true, channel: 'msedge' })
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, acceptDownloads: true })
  const page = await context.newPage()
  page.setDefaultTimeout(30000)
  page.on('pageerror', error => report.errors.push(error.message))
  const panel = page.locator('.agent-panel')
  const record = name => { report.cases.push({ name, passed: true }); console.log('PASS ' + name) }
  const chat = async message => {
    await panel.locator('textarea').fill(message)
    await page.waitForFunction(() => document.querySelector('.agent-panel .send-button')?.disabled === false)
    const wait = page.waitForResponse(r => r.url().endsWith('/api/agent/chat') && r.request().method() === 'POST', { timeout: 120000 })
    await panel.locator('textarea').press('Enter')
    const response = await wait
    assert.equal(response.status(), 200)
    const data = await response.json()
    assert.equal(data.success, true, data.answer)
    assert.equal(data.routed_by, 'jiuwen_react_agent')
    await panel.locator('.thinking').waitFor({ state: 'hidden' })
    return data
  }
  const fresh = async () => {
    const wait = page.waitForResponse(r => r.url().endsWith('/api/agent/conversations') && r.request().method() === 'POST')
    await panel.getByRole('button', { name: '新建对话', exact: true }).click()
    await wait
    await panel.locator('.message-row').waitFor({ state: 'hidden' })
  }
  try {
    await page.goto('http://127.0.0.1:5175/login', { waitUntil: 'networkidle' })
    await page.getByPlaceholder('请输入用户名').fill('acceptance_secretary')
    await page.getByPlaceholder('请输入密码').fill('acceptance-only-password')
    await Promise.all([page.waitForResponse(r => r.url().endsWith('/api/login')),
      page.locator('.login-card').getByRole('button', { name: '登录', exact: true }).click()])
    await page.waitForURL(url => !url.pathname.endsWith('/login'))
    await page.goto('http://127.0.0.1:5175/preliminary-review', { waitUntil: 'networkidle' })
    await fresh()
    await chat(greeting)
    await page.reload({ waitUntil: 'networkidle' })
    await panel.locator('.user-text').filter({ hasText: greeting }).waitFor()
    record('refresh_restores_persisted_transcript')
    await fresh()
    assert.equal(await panel.locator('.user-text').filter({ hasText: greeting }).count(), 0)
    await panel.locator('.conversation-toolbar .el-select').click()
    await page.getByRole('option', { name: greeting, exact: true }).click()
    await panel.locator('.user-text').filter({ hasText: greeting }).waitFor()
    record('new_and_switch_conversation')
    await fresh()
    const files = (await fs.readdir(examples)).filter(name => name.endsWith('.docx')).map(name => path.join(examples, name))
    await panel.locator('input[type="file"]').setInputFiles(files)
    let result = await chat('请批量检查这两篇论文的格式')
    const job = result.tool_result.background_job
    assert.ok(job.job_id)
    assert.equal(await panel.locator('.message-attachments').count(), 1)
    assert.equal(await panel.locator('.message-attachments li').count(), 2)
    let state
    for (let i = 0; i < 100; i++) {
      const response = await context.request.get('http://127.0.0.1:5060/api/agent/jobs/' + job.job_id)
      state = (await response.json()).data
      if (state.status === 'completed') break
      await new Promise(resolve => setTimeout(resolve, 200))
    }
    assert.equal(state.status, 'completed')
    assert.equal(state.completed, 2)
    assert.equal(state.failed, 0)
    await panel.getByRole('button', { name: '查询进度', exact: true }).click()
    await panel.getByText('已结束', { exact: true }).waitFor()
    await page.screenshot({ path: path.join(root, 'batch-real-detector-desktop.png'), fullPage: true })
    record('actual_multi_upload_background_detection_and_progress')
    const waitReport = page.waitForResponse(r => r.url().endsWith('/api/agent/chat') && r.request().method() === 'POST')
    await panel.getByRole('button', { name: '分析并导出报告', exact: true }).click()
    result = await (await waitReport).json()
    assert.equal(result.success, true, result.answer)
    const downloadWait = page.waitForEvent('download')
    await panel.getByRole('button', { name: '批量分析报告 Word', exact: true }).last().click()
    await (await downloadWait).saveAs(path.join(root, 'batch-analysis.docx'))
    record('actual_new_batch_report_download')
    await page.reload({ waitUntil: 'networkidle' })
    await panel.getByRole('button', { name: '批量分析报告 Word', exact: true }).last().waitFor()
    record('refresh_restores_report_actions_and_background_reference')
    await fresh()
    await panel.locator('input[type="file"]').setInputFiles({ name: '人工PDF验收样例.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF-1.4\nArtificial offline fixture only') })
    result = await chat('提取这份PDF的论文信息')
    assert.equal(result.status, 'awaiting_input')
    assert.equal(result.tool_result.background_job.status, 'staged')
    record('pdf_waits_for_explicit_service_consent')
    const pdfChat = page.waitForResponse(r => r.url().endsWith('/api/agent/chat') && r.request().method() === 'POST')
    await panel.getByRole('button', { name: '允许交给MinerU处理', exact: true }).click()
    const pdfResult = await (await pdfChat).json()
    assert.equal(pdfResult.success, true, pdfResult.answer)
    await panel.getByRole('button', { name: '论文信息 JSON', exact: true }).waitFor()
    await panel.locator('.metadata-review summary').click()
    assert.ok((await panel.locator('.metadata-review').textContent()).includes('人工PDF验收样例'))
    record('scripted_mineru_adapter_produces_reviewable_metadata')
    for (const viewport of [{ width: 1440, height: 1000 }, { width: 390, height: 844 }, { width: 320, height: 640 }]) {
      await page.setViewportSize(viewport)
      const composer = await panel.locator('.composer').boundingBox()
      assert.ok(composer && composer.y >= 0 && composer.y + composer.height <= viewport.height + 1,
        'Composer must remain visible at ' + viewport.width)
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
      await page.screenshot({ path: path.join(root, `upgrade-${viewport.width}.png`), fullPage: true })
      record('responsive_' + viewport.width)
    }
    await fresh()
    await panel.locator('input[type="file"]').setInputFiles({ name: '第二份人工样例.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF-1.4\nA different offline fixture') })
    assert.equal(await panel.getByRole('checkbox').isChecked(), false)
    record('pdf_consent_is_not_inherited_by_new_attachments')
    assert.deepEqual(report.errors, [])
  } catch (error) {
    report.failure = error.stack
    await page.screenshot({ path: path.join(root, 'failure.png'), fullPage: true }).catch(() => {})
    throw error
  } finally {
    await fs.writeFile(path.join(root, 'browser-evaluation.json'), JSON.stringify(report, null, 2))
    await context.close()
    await browser.close()
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })

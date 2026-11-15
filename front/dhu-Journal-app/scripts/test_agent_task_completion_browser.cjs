// Real UI, Flask, Core SDK and format detector; explicitly scripted model/MinerU.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const { chromium } = require('playwright')
const output = path.resolve(process.env.TASK_COMPLETION_OUTPUT || path.resolve(__dirname, '../../../backend/temp/agent_task_completion_20261026_browser'))
const evidence = { mode: 'real_ui_flask_core_detector_artificial_papers_scripted_model_mineru_no_external_calls', cases: [], errors: [] }

async function main() {
  const browser = await chromium.launch({ channel: 'msedge', headless: true })
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } })
  const page = await context.newPage()
  const panel = page.locator('.agent-panel')
  let chatRequests = 0
  page.on('pageerror', error => evidence.errors.push(error.message))
  page.on('request', request => { if (new URL(request.url()).pathname === '/api/agent/chat') chatRequests++ })
  page.setDefaultTimeout(30000)
  await fs.mkdir(path.join(output, 'screenshots'), { recursive: true })
  const record = name => { evidence.cases.push({ name, passed: true }); console.log('PASS ' + name) }
  const capture = name => page.screenshot({ path: path.join(output, 'screenshots', name + '.png'), fullPage: true, animations: 'disabled' })
  const send = async text => {
    if (text) await panel.locator('textarea').fill(text)
    await page.waitForFunction(() => document.querySelector('.agent-panel .send-button')?.disabled === false)
    const wait = page.waitForResponse(response => new URL(response.url()).pathname === '/api/agent/chat')
    await panel.getByRole('button', { name: '发送消息', exact: true }).click()
    const response = await wait
    const result = await response.json()
    assert.equal(result.success, true, result.answer)
    await panel.locator('.thinking').waitFor({ state: 'hidden' })
    return result
  }
  const fresh = async () => {
    const wait = page.waitForResponse(response => new URL(response.url()).pathname === '/api/agent/conversations' && response.request().method() === 'POST')
    await panel.getByRole('button', { name: '新建对话', exact: true }).click()
    await wait
    await panel.locator('.message-row').waitFor({ state: 'hidden' })
  }
  try {
    await page.goto('http://127.0.0.1:5175/login', { waitUntil: 'networkidle' })
    await page.getByPlaceholder('请输入用户名').fill('acceptance_secretary')
    await page.getByPlaceholder('请输入密码').fill('acceptance-only-password')
    await page.locator('.login-card').getByRole('button', { name: '登录', exact: true }).click()
    await page.waitForURL(url => !url.pathname.endsWith('/login'))
    await page.goto('http://127.0.0.1:5175/preliminary-review', { waitUntil: 'networkidle' })
    await fresh()
    await send('帮我检查一下')
    await panel.getByRole('radiogroup', { name: '检查类型', exact: true }).waitFor()
    const before = chatRequests
    await panel.locator('.task-completion .el-radio-button__inner').getByText('格式检查', { exact: true }).click()
    await page.waitForTimeout(200)
    assert.equal(chatRequests, before)
    assert.equal(await panel.getByRole('button', { name: '发送消息', exact: true }).isDisabled(), true)
    assert.equal(await panel.locator('.missing-slots').count(), 0)
    await capture('01_选择类型后本地等待论文_不自动发消息')
    await panel.getByRole('button', { name: '已有论文', exact: true }).click()
    let picker = page.getByRole('dialog', { name: '选择已有论文', exact: true })
    await picker.locator('.file-picker-title').first().waitFor()
    await picker.getByRole('button', { name: '选择', exact: true }).first().click()
    await picker.waitFor({ state: 'hidden' })
    assert.equal(chatRequests, before)
    assert.equal(await panel.locator('textarea').inputValue(), '')
    const checked = await send()
    assert.equal(chatRequests, before + 1)
    assert.ok(checked.tool_result.format_check.success)
    assert.equal(checked.tool_result.term_check, undefined)
    record('local_type_and_existing_word_are_submitted_once_without_extra_text')

    await fresh()
    const extraction = await send('我想进行期刊论文信息提取')
    assert.equal(extraction.status, 'awaiting_input')
    assert.equal(extraction.clarification.work_action, 'start_pdf_extract')
    assert.equal(extraction.tool_result.clarification_options, undefined)
    assert.equal(await panel.getByRole('radiogroup', { name: '检查类型', exact: true }).count(), 0)
    await capture('02_期刊信息提取只请求PDF_无检查类型按钮')
    await panel.getByRole('button', { name: '已有论文', exact: true }).click()
    picker = page.getByRole('dialog', { name: '选择已有论文', exact: true })
    await picker.getByText('Artificial Journal Paper About Reliable Agents', { exact: true }).waitFor()
    assert.equal(await picker.getByRole('radio', { name: '期刊论文', exact: true }).isChecked(), true)
    await capture('03_已有论文可选择PDF原件')
    const pdfBefore = chatRequests
    await picker.getByRole('button', { name: '选择', exact: true }).first().click()
    await picker.waitFor({ state: 'hidden' })
    assert.equal(chatRequests, pdfBefore)
    await panel.getByText('允许将本次PDF交给已配置的MinerU服务处理', { exact: true }).click()
    assert.equal(await panel.locator('textarea').inputValue(), '')
    const submitted = await send()
    assert.equal(chatRequests, pdfBefore + 1)
    assert.ok(submitted.execution_trace.some(row => row.action === 'start_pdf_extract'))
    assert.ok(!submitted.execution_trace.some(row => ['format_check', 'term_check'].includes(row.action)))
    await panel.getByRole('button', { name: '论文信息 JSON', exact: true }).waitFor()
    await capture('04_已有PDF一次续接提取任务')
    record('pdf_task_has_no_unrelated_choices_and_existing_pdf_resumes_with_one_submission')

    await fresh()
    await send('我想进行期刊论文信息提取')
    await panel.locator('input[type="file"]').setInputFiles({ name: '新人工论文.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF-1.4\nArtificial offline fixture only') })
    assert.equal(await panel.getByRole('checkbox', { name: '允许将本次PDF交给已配置的MinerU服务处理', exact: true }).isChecked(), false)
    const noConsent = await send()
    assert.equal(noConsent.status, 'awaiting_input')
    assert.equal(noConsent.tool_result.background_job.extraction_consent, false)
    assert.equal(await panel.getByRole('radiogroup', { name: '检查类型', exact: true }).count(), 0)
    record('upload_without_text_continues_pdf_task_but_consent_does_not_leak')

    await fresh()
    await send('只检查格式')
    await panel.getByRole('button', { name: '已有论文', exact: true }).click()
    picker = page.getByRole('dialog', { name: '选择已有论文', exact: true })
    await picker.locator('.file-picker-title').first().waitFor()
    await picker.getByRole('button', { name: '选择', exact: true }).first().click()
    await picker.waitFor({ state: 'hidden' })
    assert.equal(await panel.locator('textarea').inputValue(), '')
    const known = await send()
    assert.equal(known.intent, 'format_check')
    record('known_format_task_accepts_existing_word_without_upload_confirmation_sentence')
    await fresh()
    await send('帮我检查一下')
    for (const width of [390, 320]) {
      await page.setViewportSize({ width, height: 860 })
      await panel.getByRole('radiogroup', { name: '检查类型', exact: true }).waitFor()
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1))
      const composer = await panel.locator('.composer-box').boundingBox()
      assert.ok(composer && composer.y + composer.height <= 861)
      await capture('任务补充_' + width)
      record('task_completion_responsive_' + width)
    }
    assert.deepEqual(evidence.errors, [])
  } catch (error) {
    evidence.failure = error.stack
    await capture('failure').catch(() => {})
    throw error
  } finally {
    await fs.writeFile(path.join(output, 'browser_evidence.json'), JSON.stringify(evidence, null, 2))
    await context.close(); await browser.close()
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })

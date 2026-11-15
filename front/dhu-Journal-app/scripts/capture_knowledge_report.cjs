// Genuine local browser/Flask/Core SDK/detector. The LLM is explicitly scripted.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const crypto = require('node:crypto')
const { chromium } = require('playwright')

const output = path.resolve(process.env.KNOWLEDGE_DEMO_OUTPUT || path.resolve(__dirname, '../../../demo_supplement_20261025'))
const source = process.env.KNOWLEDGE_DEMO_PAPER || 'C:\\Users\\57189\\Desktop\\论文检测系统\\毕业论文.docx'
const evidence = { mode: 'real_local_detector_core_sdk_and_browser_scripted_llm_no_external_connections',
  production_database_used: false, cases: [], browser_errors: [] }

async function main() {
  await fs.mkdir(path.join(output, 'screenshots'), { recursive: true })
  await fs.mkdir(path.join(output, 'reports'), { recursive: true })
  const hash = async () => crypto.createHash('sha256').update(await fs.readFile(source)).digest('hex')
  const before = await hash()
  const browser = await chromium.launch({ channel: 'msedge', headless: true })
  const context = await browser.newContext({ viewport: { width: 1600, height: 1040 }, acceptDownloads: true })
  const page = await context.newPage()
  page.setDefaultTimeout(30000)
  page.on('pageerror', error => evidence.browser_errors.push(error.message))
  const panel = page.locator('.agent-panel')
  const record = name => { evidence.cases.push({ name, passed: true }); console.log('PASS ' + name) }
  const screenshot = async name => {
    await page.getByRole('tooltip').evaluateAll(elements => elements.forEach(element => element.style.visibility = 'hidden'))
    await page.screenshot({ path: path.join(output, 'screenshots', name + '.png'), fullPage: true, animations: 'disabled' })
  }
  try {
    await page.goto('http://127.0.0.1:5175/login', { waitUntil: 'networkidle' })
    await page.getByPlaceholder('请输入用户名').fill('acceptance_secretary')
    await page.getByPlaceholder('请输入密码').fill('acceptance-only-password')
    await Promise.all([page.waitForResponse(response => response.url().endsWith('/api/login')),
      page.locator('.login-card').getByRole('button', { name: '登录', exact: true }).click()])
    await page.waitForURL(url => !url.pathname.endsWith('/login'))
    assert.equal(await page.title(), '论文规范性质量监控智能体')
    await page.getByRole('heading', { name: '论文规范性质量监控智能体', exact: true }).first().waitFor()
    record('system_name_updated')
    await page.goto('http://127.0.0.1:5175/preliminary-review', { waitUntil: 'networkidle' })
    await page.waitForFunction(() => document.querySelector('.agent-panel textarea') && !document.querySelector('.agent-panel textarea').disabled)
    await panel.locator('input[type="file"]').setInputFiles(source)
    await panel.locator('textarea').fill('只检查这篇论文的格式，并提供检测报告。')
    await page.waitForFunction(() => document.querySelector('.agent-panel .send-button')?.disabled === false)
    const chatWait = page.waitForResponse(response => response.url().endsWith('/api/agent/chat') && response.request().method() === 'POST', { timeout: 180000 })
    await panel.locator('textarea').press('Enter')
    const chatResponse = await chatWait
    assert.equal(chatResponse.status(), 200)
    const result = await chatResponse.json()
    assert.equal(result.success, true, result.answer)
    assert.equal(result.routed_by, 'jiuwen_react_agent')
    assert.equal(result.tool_result.format_check.success, true)
    assert.ok(!result.tool_result.term_check)
    evidence.detector_summary = result.tool_result.format_check.data.summary
    evidence.template_snapshot = result.tool_result.format_check.data.template_snapshot
    await panel.locator('.thinking').waitFor({ state: 'hidden' })
    await panel.getByRole('button', { name: '预览报告', exact: true }).waitFor()
    await screenshot('02_agent_single_format_result')
    record('real_paper_checked_locally_through_agent_tool')
    const previewWait = page.waitForResponse(response => /\/api\/agent\/files\/\d+\/format-report$/.test(response.url()))
    await panel.getByRole('button', { name: '预览报告', exact: true }).click()
    const previewResponse = await previewWait
    assert.equal(previewResponse.status(), 200)
    const report = (await previewResponse.json()).data
    assert.deepEqual(report.summary, evidence.detector_summary)
    assert.ok(report.report_text.includes('总检测项数: ' + report.summary.total_checks))
    assert.ok(report.report_text.includes('通过项数: ' + report.summary.passed_checks))
    assert.ok(report.report_text.includes('失败项数: ' + report.summary.failed_checks))
    assert.ok(report.report_text.includes('通过率: ' + Number(report.summary.pass_rate).toFixed(2) + '%'))
    const dialog = page.getByRole('dialog', { name: '单篇论文格式检测报告', exact: true })
    await dialog.locator('.single-report-text').getByText('论文格式检测综合报告', { exact: false }).waitFor()
    await screenshot('01_single_paper_format_report')
    const downloadWait = page.waitForEvent('download')
    await dialog.getByRole('button', { name: '下载 TXT 报告', exact: true }).click()
    const downloaded = await downloadWait
    await downloaded.saveAs(path.join(output, 'reports', '毕业论文_单篇格式检测报告.txt'))
    assert.equal(crypto.createHash('sha256').update(await fs.readFile(path.join(output, 'reports', '毕业论文_单篇格式检测报告.txt'))).digest('hex'), report.sha256)
    record('single_report_preview_download_and_summary_are_consistent')
    await dialog.getByRole('button', { name: '关闭', exact: true }).click()
    await page.getByRole('menuitem', { name: '知识库', exact: true }).click()
    const catalog = page.locator('.knowledge-view')
    await catalog.getByRole('button', { name: '项目现用中文论文格式模板', exact: true }).waitFor()
    await panel.getByRole('button', { name: '关闭助手', exact: true }).click()
    await screenshot('03_knowledge_templates')
    record('three_category_catalog_and_real_project_configuration')
    await catalog.getByRole('tab', { name: /专业术语库/ }).click()
    await catalog.getByText('暂无专业术语资料', { exact: true }).waitFor()
    record('missing_authoritative_glossary_not_fabricated')
    await catalog.locator('.knowledge-header').getByRole('button', { name: '添加资料', exact: true }).click()
    const upload = page.getByRole('dialog', { name: '添加知识资料', exact: true })
    await upload.locator('input[type="file"]').setInputFiles({ name: '人工界面示例.csv', mimeType: 'text/csv',
      buffer: Buffer.from('术语,释义,资料性质\n示例术语,用于验证表格资料预览,人工界面样例并非规范术语库\n', 'utf8') })
    await upload.getByRole('textbox', { name: '资料名称', exact: true }).fill('人工术语展示样例（非正式词表）')
    await upload.getByRole('textbox', { name: '资料来源', exact: true }).fill('本地界面验收人工编写')
    await upload.getByRole('textbox', { name: '资料版本', exact: true }).fill('演示 v1')
    assert.equal(await upload.getByRole('checkbox').isChecked(), false)
    const uploadedWait = page.waitForResponse(response => response.url().endsWith('/api/knowledge/resources') && response.request().method() === 'POST')
    await upload.getByRole('button', { name: '添加资料', exact: true }).click()
    const uploaded = await uploadedWait
    assert.equal(uploaded.status(), 201)
    evidence.artificial_catalog_resource_id = (await uploaded.json()).data.id
    await upload.waitFor({ state: 'hidden' })
    await catalog.getByRole('button', { name: '人工术语展示样例（非正式词表）', exact: true }).waitFor()
    await screenshot('04_knowledge_terms_artificial_sample')
    await page.reload({ waitUntil: 'networkidle' })
    await panel.getByRole('button', { name: '关闭助手', exact: true }).click()
    await catalog.getByRole('tab', { name: /专业术语库/ }).click()
    await catalog.getByRole('button', { name: '人工术语展示样例（非正式词表）', exact: true }).waitFor()
    record('private_upload_persists_across_refresh')
    const search = catalog.getByRole('textbox', { name: '搜索知识库', exact: true })
    await search.fill('不存在的资料')
    await search.press('Enter')
    await catalog.getByText('没有匹配的资料', { exact: true }).waitFor()
    await search.fill(''); await search.press('Enter')
    await catalog.getByRole('button', { name: '人工术语展示样例（非正式词表）', exact: true }).click()
    const drawer = page.getByRole('dialog', { name: '人工术语展示样例（非正式词表）', exact: true })
    await drawer.getByRole('cell', { name: '示例术语', exact: true }).waitFor()
    await screenshot('06_knowledge_document_preview')
    await drawer.getByRole('button', { name: /close/i }).click()
    await catalog.getByRole('tab', { name: /论文专业规范/ }).click()
    await catalog.getByRole('button', { name: '项目参考文献格式配置', exact: true }).waitFor()
    await screenshot('05_knowledge_structure_and_references')
    record('search_preview_and_professional_structure_reference_categories')
    for (const viewport of [{ width: 1440, height: 1000 }, { width: 390, height: 844 }, { width: 320, height: 640 }]) {
      await page.setViewportSize(viewport)
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
      await page.screenshot({ path: path.join(output, 'screenshots', `knowledge_responsive_${viewport.width}.png`), fullPage: true, animations: 'disabled' })
      record('knowledge_responsive_' + viewport.width)
    }
    evidence.source_sha256 = before
    evidence.source_unchanged = await hash() === before
    assert.equal(evidence.source_unchanged, true)
    assert.deepEqual(evidence.browser_errors, [])
    record('original_thesis_unchanged_and_no_browser_errors')
  } catch (error) {
    evidence.failure = error.stack
    await page.screenshot({ path: path.join(output, 'failure.png'), fullPage: true }).catch(() => {})
    throw error
  } finally {
    await fs.writeFile(path.join(output, 'evidence.json'), JSON.stringify(evidence, null, 2))
    await context.close(); await browser.close()
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })

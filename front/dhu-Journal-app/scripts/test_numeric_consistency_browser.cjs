// Isolated SQLite, actual app routes and PaddleNLP; no Qwen or real papers.
const assert = require('node:assert/strict')
const path = require('node:path')
const { chromium } = require('playwright')

async function main() {
  const showEvidence = process.argv.includes('--evidence')
  const captureBoth = process.argv.includes('--presentation')
  const browser = await chromium.launch({ channel: 'msedge', headless: true })
  const page = await browser.newPage({ viewport: { width: 1440, height: showEvidence ? 1120 : 840 } })
  const origin = 'http://127.0.0.1:5175'
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  try {
    const unauthorized = await page.request.get(origin + '/api/numeric-consistency/status', {
      headers: { Accept: 'application/json' }
    })
    assert.equal(unauthorized.status(), 401)
    await page.goto(origin + '/login')
    await page.getByPlaceholder('请输入用户名').fill(process.env.NUMERIC_ACCEPTANCE_USER || 'acceptance_secretary')
    await page.getByPlaceholder('请输入密码').fill('acceptance-only-password')
    await page.locator('.login-card').getByRole('button', { name: '登录', exact: true }).click()
    await page.waitForURL(url => !url.pathname.endsWith('/login'))
    await page.getByRole('menuitem', { name: '论文数值一致性检测', exact: true }).click()
    await page.waitForURL('**/numeric-consistency')
    const close = page.getByRole('button', { name: '关闭助手', exact: true })
    if (await close.isVisible()) await close.click()
    const view = page.locator('.numeric-workbench')
    await view.getByRole('heading', { name: '论文数值一致性检测', exact: true }).waitFor()
    assert.equal(await view.getByRole('button', { name: '开始检测', exact: true }).isDisabled(), true)
    const bad = await page.request.post(origin + '/api/numeric-consistency/compare', {
      data: { paperText: '没有摘要和结果章节标题的原文。', language: 'zh' }
    })
    assert.equal(bad.status(), 400)
    const badDocument = await page.request.post(origin + '/api/numeric-consistency/compare', {
      multipart: { language: 'zh', file: { name: 'paper.docx', mimeType: 'application/zip', buffer: Buffer.from('invalid') } }
    })
    assert.equal(badDocument.status(), 400)
    const filename = '固溶时效对铝合金室温力学性能的影响.docx'
    const paper = process.env.NUMERIC_ACCEPTANCE_DOCX || path.resolve(__dirname,
      '../../../backend/temp/numeric_docx_acceptance_20261105', filename)
    assert.equal(await view.locator('textarea').count(), 0)
    const picker = page.waitForEvent('filechooser')
    await view.getByRole('button', { name: '选择论文', exact: true }).click()
    await (await picker).setFiles(paper)
    await view.getByText(filename, { exact: true }).waitFor()
    const response = page.waitForResponse(r => new URL(r.url()).pathname === '/api/numeric-consistency/compare',
      { timeout: 150000 })
    await view.getByRole('button', { name: '开始检测', exact: true }).click()
    const data = await (await response).json()
    assert.equal(data.success, true, JSON.stringify(data))
    assert.equal(data.scope, 'paper_sections')
    assert.equal(data.mode, 'local_exact')
    assert.equal(data.llm.used, false)
    for (const side of ['A', 'B']) {
      assert.ok(data.extraction[side].uie_count > 0)
      assert.equal(data.extraction[side].uie_count + data.extraction[side].rule_count, 3)
    }
    assert.deepEqual(data.comparison.matches.map(row => row.status),
      ['numeric_mismatch', 'exact_match', 'near_mismatch'])
    assert.equal(data.comparison.matches[0].diff, 12.5)
    await view.getByRole('cell', { name: '+12.5', exact: true }).waitFor()
    await view.getByText('检测完成', { exact: true }).waitFor()
    await view.getByRole('heading', { name: '检测报告', exact: true }).waitFor()
    assert.equal(await view.locator('tbody tr').count(), 3)
    const capture = (name) => page.screenshot({
      path: path.resolve(__dirname, '../../../backend/temp/numeric_acceptance_20261104', name),
      animations: 'disabled'
    })
    if (captureBoth) await capture('数值一致性检测_中文样例.png')
    if (captureBoth) await page.setViewportSize({ width: 1440, height: 1120 })
    await view.locator('summary').click()
    assert.doesNotMatch(await view.innerText(), /百炼|Qwen|PaddleNLP|Quinex|UIE|填入样例|文本\s*[AB]/i)
    const evidence = view.locator('.numeric-evidence')
    assert.equal(await evidence.locator('li').count(), 6)
    assert.match(await evidence.innerText(), /铝合金试样的室温拉伸强度为 462\.5 MPa/)
    if (showEvidence || captureBoth) {
      const box = await evidence.boundingBox()
      assert.ok(box && box.y + box.height <= 1120, 'All evidence must fit in the screenshot')
    } else {
      await view.locator('summary').click()
    }
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), true)
    await capture(showEvidence || captureBoth
      ? '数值一致性检测_候选与原文证据.png' : '数值一致性检测_中文样例.png')
    await page.setViewportSize({ width: 390, height: 844 })
    const fit = await view.locator('.paper-file').evaluate(node => {
      const box = node.getBoundingClientRect()
      return box.left >= 0 && box.right <= innerWidth + 1
    })
    assert.equal(fit, true)
    assert.deepEqual(errors, [])
    console.log(JSON.stringify({ authorization: true, inputValidation: true, realUIE: true,
      localRules: true, desktop: true, mobileInput: true, screenshot: true }))
  } finally {
    await browser.close()
  }
}

main().catch(error => { console.error(error); process.exitCode = 1 })

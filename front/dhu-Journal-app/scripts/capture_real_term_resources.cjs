// Actual locally imported user resources; no sample uploads or model API calls.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const crypto = require('node:crypto')
const { chromium } = require('playwright')

const output = path.resolve(process.env.REAL_KNOWLEDGE_OUTPUT || path.resolve(__dirname, '../../../knowledge_real_resources_20261025'))
const evidence = { mode: 'actual_user_corpus_local_index_real_browser_no_model_calls', cases: [], browser_errors: [] }
const hash = bytes => crypto.createHash('sha256').update(bytes).digest('hex')

async function main() {
  await fs.mkdir(path.join(output, 'screenshots'), { recursive: true })
  const browser = await chromium.launch({ channel: 'msedge', headless: true })
  const context = await browser.newContext({ viewport: { width: 1600, height: 1100 }, acceptDownloads: true })
  const page = await context.newPage()
  page.setDefaultTimeout(30000)
  page.on('pageerror', error => evidence.browser_errors.push(error.message))
  const record = name => { evidence.cases.push({ name, passed: true }); console.log('PASS ' + name) }
  const catalog = page.locator('.knowledge-view')
  const capture = async name => {
    assert.equal(await page.title(), '论文规范性质量监控智能体')
    await page.mouse.move(5, 65)
    await page.waitForTimeout(250)
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1))
    await page.screenshot({ path: path.join(output, 'screenshots', name + '.png'), fullPage: true, animations: 'disabled' })
  }
  try {
    await page.goto('http://127.0.0.1:5175/login', { waitUntil: 'networkidle' })
    await page.getByPlaceholder('请输入用户名').fill('acceptance_secretary')
    await page.getByPlaceholder('请输入密码').fill('acceptance-only-password')
    await page.locator('.login-card').getByRole('button', { name: '登录', exact: true }).click()
    await page.waitForURL(url => !url.pathname.endsWith('/login'))
    await page.goto('http://127.0.0.1:5175/knowledge', { waitUntil: 'networkidle' })
    await page.locator('.agent-panel').getByRole('button', { name: '关闭助手', exact: true }).click()
    await catalog.getByText('全文索引：2 份', { exact: true }).waitFor()
    assert.equal(await catalog.getByRole('tab', { name: /模板与参考论文/ }).getAttribute('aria-selected'), 'true')
    const listing = (await (await context.request.get('http://127.0.0.1:5060/api/knowledge/resources?category=terms')).json()).data
    assert.equal(listing.total, 2)
    assert.equal(listing.indexed_resources, 2)
    assert.equal(listing.detector_linked, false)
    assert.equal(listing.items.find(row => row.id === 'computer-science-idf').entry_count, 1641413)
    assert.equal(listing.items.find(row => row.id === 'corpus-stopwords').entry_count, 2992)
    evidence.resources = listing.items
    await capture('00_知识库主页面_模板与优秀论文')
    record('default_templates_and_two_real_corpus_resources_without_demo_glossaries')
    await catalog.getByRole('tab', { name: /专业术语库/ }).click()
    await catalog.getByRole('button', { name: '计算机领域词项统计资源', exact: true }).waitFor()
    await catalog.locator('.el-loading-mask').waitFor({ state: 'hidden' })
    assert.equal(await catalog.getByText(/演示样例/).count(), 0)
    await capture('01_真实词项与停用词资源目录')
    await catalog.getByRole('button', { name: '计算机领域词项统计资源', exact: true }).click()
    let drawer = page.getByRole('dialog', { name: '计算机领域词项统计资源', exact: true })
    await drawer.getByRole('textbox', { name: '资源内容关键词', exact: true }).waitFor()
    await drawer.locator('.el-loading-mask').waitFor({ state: 'hidden' })
    const search = async (container, id, query) => {
      await container.getByRole('textbox', { name: '资源内容关键词', exact: true }).fill(query)
      const wait = page.waitForResponse(response => new URL(response.url()).pathname.endsWith('/api/knowledge/resources/' + id))
      await container.getByRole('button', { name: '搜索资源内容', exact: true }).click()
      const response = await wait
      assert.equal(response.status(), 200)
      const result = (await response.json()).data
      await container.locator('.el-loading-mask').waitFor({ state: 'hidden' })
      return result
    }
    const first = await search(drawer, 'computer-science-idf', '')
    assert.equal(first.pagination.total, 1641413)
    assert.equal(first.rows.length, 11)
    assert.equal(first.rows[0][1], 'DF')
    const next = page.waitForResponse(response => new URL(response.url()).pathname.endsWith('/api/knowledge/resources/computer-science-idf'))
    await drawer.locator('.content-pagination .btn-next').click()
    const second = (await (await next).json()).data
    assert.equal(second.pagination.offset, 10)
    assert.equal(new Set([...first.rows.slice(1), ...second.rows.slice(1)].map(row => row[0])).size, 20)
    record('large_json_is_served_as_bounded_nonoverlapping_pages')
    const found = await search(drawer, 'computer-science-idf', '人工智能')
    assert.ok(found.pagination.total > 0)
    assert.ok(found.rows.slice(1).every(row => row[0].replaceAll('_', '').startsWith('人工智能')))
    assert.ok(found.rows.slice(1).every(row => Number.isFinite(Number(row[2]))))
    evidence.idf_query = { query: '人工智能', total: found.pagination.total, rows: found.rows }
    await capture('02_真实词项DF_IDF检索与内容展示')
    const missing = await search(drawer, 'computer-science-idf', 'ZZZ_NO_MATCH_20261025')
    assert.equal(missing.pagination.total, 0)
    await drawer.getByText('没有匹配的词项', { exact: true }).waitFor()
    record('literal_prefix_search_and_no_match_are_correct')
    await search(drawer, 'computer-science-idf', '人工智能')
    const previewResponse = await context.request.get('http://127.0.0.1:5060/api/knowledge/resources/computer-science-idf?q=人工智能')
    assert.ok((await previewResponse.body()).length < 50000)
    await drawer.locator('.el-drawer__close-btn').click()
    await catalog.getByRole('button', { name: '中英文停用词资源', exact: true }).click()
    drawer = page.getByRole('dialog', { name: '中英文停用词资源', exact: true })
    await drawer.getByRole('textbox', { name: '资源内容关键词', exact: true }).waitFor()
    const stops = await search(drawer, 'corpus-stopwords', '我们')
    assert.ok(stops.rows.some(row => row[0] === '我们'))
    evidence.stopword_query = { query: '我们', total: stops.pagination.total, rows: stops.rows }
    await capture('03_真实停用词内容与检索')
    const downloadWait = page.waitForEvent('download')
    await drawer.getByRole('button', { name: '下载原件', exact: true }).click()
    const download = await downloadWait
    const downloaded = path.join(output, 'stopwords_verified_download.txt')
    await download.saveAs(downloaded)
    assert.equal(hash(await fs.readFile(downloaded)), listing.items.find(row => row.id === 'corpus-stopwords').sha256)
    record('stopword_preview_and_original_download_match_the_user_file')
    for (const width of [390, 320]) {
      await page.setViewportSize({ width, height: 860 })
      await capture('停用词内容_' + width)
      await drawer.locator('.el-drawer__close-btn').click()
      await catalog.getByRole('button', { name: '计算机领域词项统计资源', exact: true }).click()
      drawer = page.getByRole('dialog', { name: '计算机领域词项统计资源', exact: true })
      await drawer.getByRole('textbox', { name: '资源内容关键词', exact: true }).waitFor()
      await search(drawer, 'computer-science-idf', '人工智能')
      await capture('词项内容_' + width)
      await drawer.locator('.el-drawer__close-btn').click()
      await catalog.getByRole('button', { name: '中英文停用词资源', exact: true }).click()
      drawer = page.getByRole('dialog', { name: '中英文停用词资源', exact: true })
      await drawer.getByRole('textbox', { name: '资源内容关键词', exact: true }).waitFor()
      await search(drawer, 'corpus-stopwords', '我们')
      record('resource_preview_responsive_' + width)
    }
    await drawer.locator('.el-drawer__close-btn').click()
    await page.setViewportSize({ width: 1600, height: 1100 })
    await page.reload({ waitUntil: 'networkidle' })
    if (await page.locator('.agent-panel').isVisible()) await page.locator('.agent-panel').getByRole('button', { name: '关闭助手', exact: true }).click()
    await catalog.getByRole('button', { name: '东华大学研究生论文格式模板', exact: true }).waitFor()
    assert.equal(await catalog.getByRole('tab', { name: /模板与参考论文/ }).getAttribute('aria-selected'), 'true')
    await capture('00_知识库主页面_模板与优秀论文')
    const searchScope = (await (await context.request.get('http://127.0.0.1:5060/api/knowledge/search?q=人工智能')).json()).data
    assert.ok(searchScope.matches.every(row => ['school-template', 'school-requirements'].includes(row.resource_id)))
    record('reload_keeps_templates_default_and_corpus_does_not_become_school_rule_evidence')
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

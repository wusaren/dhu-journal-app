// Synthetic failures and deliberately reordered requests; no real API or model calls.
const assert = require('node:assert/strict')
const { chromium } = require('playwright')
const base = process.env.DEGREE_UI_BASE_URL || 'http://127.0.0.1:5180'
const resource = (id, title) => ({ id, title, kind: 'excellent_paper', category: 'templates', kind_name: '专业优秀论文',
  source: '人工验收', file_type: 'TXT', description: '', sha256: 'a'.repeat(64), shared: true, validation: '人工资料',
  paper: { author: '人工作者', discipline: '计算机技术', selection_url: 'javascript:alert(1)' } })
async function main() {
  const browser = await chromium.launch({ headless: true, channel: 'msedge' })
  const context = await browser.newContext({ viewport: { width: Number(process.env.REFERENCE_UI_WIDTH || 1440), height: 1000 } }), page = await context.newPage()
  page.setDefaultTimeout(15000)
  const errors = [], unexpected = []
  let listFailure = true, previewFailure = true, slowStarted, releaseSlow
  const slowSeen = new Promise(resolve => { slowStarted = resolve })
  const slowRelease = new Promise(resolve => { releaseSlow = resolve })
  let slowFinished
  const slowDone = new Promise(resolve => { slowFinished = resolve })
  page.on('pageerror', error => errors.push(error.message))
  await context.addInitScript(() => localStorage.setItem('user', JSON.stringify({ id: 919, username: '资料错误验收', role: 'student' })))
  await page.route('**/*', async route => {
    const url = new URL(route.request().url()), reply = json => route.fulfill({ json })
    if (!['localhost', '127.0.0.1'].includes(url.hostname)) { unexpected.push(url.href); return route.abort() }
    if (!url.pathname.startsWith('/api/')) return route.continue()
    if (url.pathname === '/api/knowledge/resources') {
      if (listFailure) return reply({ success: false, message: '人工资料加载失败' })
      const q = url.searchParams.get('q')
      if (q === '慢查询') { slowStarted(); await slowRelease }
      const paper = q === '慢查询' ? resource('old', '过期查询结果') : resource('current', '当前查询结果：结构与实验方法')
      await reply({ success: true, data: { items: [paper], total: 1, paper_filters: { years: [], file_types: ['TXT'] } } })
      if (q === '慢查询') slowFinished()
      return
    }
    if (url.pathname === '/api/knowledge/resources/current') return reply(previewFailure ? { success: false } : { success: true, data: { resource: resource('current', '当前查询结果：结构与实验方法'), kind: 'text', text: '<script>window.unsafePreview = true</script>人工正文', truncated: true } })
    if (url.pathname === '/api/writing-requirements/draft') return reply({ success: true, data: { revision: 0, fields: { title: '', discipline: '', direction: '', stage: 'proposal', requirements: '' }, attachment: null, updatedAt: null } })
    if (url.pathname === '/api/agent/conversations') return reply({ success: true, data: { conversations: [], messages: [], paper_tasks: [] } })
    if (url.pathname === '/api/agent/current-file') return reply({ success: true, data: { current_file: null } })
    if (url.pathname === '/api/agent/preferences') return reply({ success: true, data: {} })
    unexpected.push(url.pathname); return reply({ success: false })
  })
  try {
    await page.goto(base + '/degree-papers?role=student&view=writing', { waitUntil: 'networkidle' })
    const references = page.locator('.writing-references')
    await references.getByText('人工资料加载失败', { exact: true }).waitFor()
    listFailure = false
    await references.getByRole('button', { name: '重试', exact: true }).click()
    await references.getByRole('button', { name: '当前查询结果：结构与实验方法', exact: true }).waitFor()
    const query = references.getByRole('textbox', { name: '搜索优秀论文', exact: true })
    await query.fill('慢查询'); await references.getByRole('button', { name: '搜索论文', exact: true }).click(); await slowSeen
    await query.fill('快查询'); await references.getByRole('button', { name: '搜索论文', exact: true }).click()
    await references.getByRole('button', { name: '当前查询结果：结构与实验方法', exact: true }).waitFor()
    releaseSlow(); await slowDone
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
    assert.equal(await references.getByRole('button', { name: '过期查询结果', exact: true }).count(), 0)
    await query.fill(''); await references.getByRole('button', { name: '搜索论文', exact: true }).click()
    await references.getByRole('button', { name: '当前查询结果：结构与实验方法', exact: true }).click()
    const detail = page.locator('.paper-reference-detail')
    await detail.getByText('资料详情暂未加载，请重试。', { exact: true }).waitFor()
    assert.equal(await detail.getByRole('link', { name: '下载原件', exact: true }).count(), 0)
    previewFailure = false
    await detail.getByRole('button', { name: '重试', exact: true }).click()
    await detail.locator('.paper-text').waitFor()
    assert.ok((await detail.locator('.paper-text').innerText()).includes('<script>'))
    assert.equal(await page.evaluate(() => window.unsafePreview), undefined)
    assert.equal(await detail.locator('a[href^="javascript:"]').count(), 0)
    await detail.getByText('当前为部分内容，完整内容请查看原件。', { exact: true }).waitFor()
    assert.deepEqual(errors, []); assert.deepEqual(unexpected, [])
    console.log('PASS list/detail retry, stale response suppression, safe text rendering and truncated-content status')
  } finally { releaseSlow(); await context.close(); await browser.close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })

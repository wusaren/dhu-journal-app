// Synthetic picker/upload acceptance, no real documents or live backend/model calls.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const { chromium } = require('playwright')
const { snapshot } = require('./fixtures/paper_check_history.cjs')
const base = process.env.DEGREE_UI_BASE_URL || 'http://127.0.0.1:5178'
const output = path.resolve(__dirname, '../../../backend/temp/word_picker_ui_20261115')
const paper = (id, title, available = true) => ({ id, fileId: id, title, fileType: 'docx', formatProfile: 'master_thesis',
  createdAt: '2026-11-15T02:00:00Z', updatedAt: '2026-11-15T03:00:00Z', submitDate: '2026-11-15',
  checkStatus: id % 2 ? 'pending' : 'completed', totalChecks: id % 2 ? 0 : 2, passedChecks: 0, failedChecks: id % 2 ? 0 : 2,
  passRate: 0, available, unavailableReason: available ? '' : '原件已不可用，请重新上传。', byteSize: available ? 28 : null })
async function main() {
  await fs.mkdir(output, { recursive: true })
  const browser = await chromium.launch({ headless: true, channel: 'msedge' }), results = []
  try {
    for (const width of [1440, 1024, 390, 320]) {
      const context = await browser.newContext({ viewport: { width, height: 960 } }), page = await context.newPage()
      const errors = [], unexpected = [], external = [], starts = [], uploads = [], reads = []
      const records = Array.from({ length: 23 }, (_, index) => paper(index + 1, `人工论文 ${index + 1}`, index !== 0))
      let failure = false
      page.on('pageerror', error => errors.push(error.message))
      await context.addInitScript(() => localStorage.setItem('user', JSON.stringify({ id: 741, username: '论文选择验收', role: 'student' })))
      await page.route('**/*', async route => {
        const request = route.request(), url = new URL(request.url()), reply = json => route.fulfill({ json })
        if (!['localhost', '127.0.0.1'].includes(url.hostname)) { external.push(url.href); return route.abort() }
        if (!url.pathname.startsWith('/api/')) return route.continue()
        if (url.pathname === '/api/agent/conversations') return reply({ success: true, data: { active_id: 'picker-test', conversations: [], messages: [], paper_tasks: [] } })
        if (url.pathname === '/api/agent/preferences') return reply({ success: true, data: {} })
        if (url.pathname === '/api/agent/current-file') return reply({ success: true, data: { current_file: null } })
        if (url.pathname === '/api/knowledge/resources') return reply({ success: true, data: { items: [], total: 0 } })
        if (url.pathname === '/api/paper-checks/files') {
          reads.push(url.search)
          if (failure) return reply({ success: false, message: '人工验收：列表暂不可用' })
          const query = url.searchParams.get('q') || '', status = url.searchParams.get('status') || ''
          if (query === '慢请求') { await new Promise(resolve => setTimeout(resolve, 700)); return reply({ success: true, data: { items: [paper(90, '过期请求结果')], total: 1 } }) }
          const filtered = records.filter(row => (!query || (query.startsWith('#') ? row.id === Number(query.slice(1)) : row.title.includes(query))) && (!status || row.checkStatus === status))
          const pageNumber = Number(url.searchParams.get('page') || 1)
          return reply({ success: true, data: { items: filtered.slice((pageNumber - 1) * 10, pageNumber * 10), total: filtered.length, page: pageNumber, pageSize: 10, scope: 'legacy_word_library' } })
        }
        if (url.pathname === '/api/paper-format/save-temp') {
          uploads.push(request.postDataBuffer().toString('utf8')); records.unshift(paper(50, '重新命名的人工论文'))
          return reply({ success: true, data: { file_id: 50, temp_file_path: '/synthetic/new.docx' } })
        }
        if (url.pathname === '/api/paper-checks/runs' && request.method() === 'POST') {
          const input = request.postDataJSON(); starts.push(input)
          return reply({ success: true, data: snapshot(input, { summary: { total_checks: 1, passed_checks: 0, failed_checks: 1 }, results: { Formula: { checks: { format: { ok: false, messages: ['人工验收：公式编号不符。'] } } } } }, starts.length, { title: records.find(row => row.id === input.file_id)?.title }) })
        }
        unexpected.push({ path: url.pathname, method: request.method() }); return reply({ success: false })
      })
      try {
        await page.goto(base + '/degree-papers?role=student&view=check', { waitUntil: 'networkidle' })
        await page.getByRole('button', { name: '选择已有论文', exact: true }).click()
        const dialog = page.locator('.word-paper-picker')
        const visibleList = () => width < 700 ? dialog.locator('.word-picker-mobile') : dialog.locator('.word-picker-table')
        await dialog.getByText('共 23 篇 · 学位论文原稿', { exact: true }).waitFor()
        await visibleList().getByText('人工论文 1', { exact: true }).waitFor()
        const missing = width < 700 ? visibleList().locator('article').filter({ hasText: '人工论文 1' }).first() : visibleList().locator('.el-table__row').first()
        assert.equal(await missing.getByRole('button', { name: '选择', exact: true }).isDisabled(), true)
        await dialog.locator('.el-loading-mask').waitFor({ state: 'hidden' })
        await page.screenshot({ path: path.join(output, `paper-picker-${width}.png`), animations: 'disabled' })
        await dialog.locator('.picker-footer .btn-next').click()
        await visibleList().getByText('人工论文 11', { exact: true }).waitFor()
        await dialog.getByRole('textbox', { name: '搜索已有论文', exact: true }).fill('#22')
        await dialog.getByRole('textbox', { name: '搜索已有论文', exact: true }).press('Enter')
        await dialog.getByText('共 1 篇 · 学位论文原稿', { exact: true }).waitFor()
        await visibleList().getByRole('button', { name: '选择', exact: true }).click()
        await dialog.waitFor({ state: 'hidden' })
        await page.locator('.selected-document').getByText('人工论文 22', { exact: true }).waitFor()
        assert.equal(await page.locator('.document-drop').count(), 0)
        assert.equal(starts.length, 0); assert.equal(uploads.length, 0)
        await page.getByRole('button', { name: '选择已有论文', exact: true }).click()
        failure = true; await dialog.getByRole('button', { name: '刷新已有论文列表', exact: true }).click()
        await dialog.getByText('人工验收：列表暂不可用', { exact: true }).waitFor()
        await dialog.getByRole('button', { name: '取消', exact: true }).click()
        await page.locator('.selected-document').getByText('人工论文 22', { exact: true }).waitFor()
        failure = false; await page.getByRole('button', { name: '选择已有论文', exact: true }).click()
        const search = dialog.getByRole('textbox', { name: '搜索已有论文', exact: true })
        await search.fill('慢请求')
        await page.waitForRequest(request => request.url().includes(encodeURIComponent('慢请求')))
        await search.fill('#12'); await search.press('Enter')
        await visibleList().getByText('人工论文 12', { exact: true }).waitFor()
        await page.waitForResponse(response => response.url().includes(encodeURIComponent('慢请求')))
        assert.equal(await visibleList().getByText('过期请求结果', { exact: true }).count(), 0)
        await dialog.getByRole('button', { name: '取消', exact: true }).click()
        await page.getByRole('button', { name: '更换文件', exact: true }).click()
        await page.locator('.thesis-detector input[type=file]').setInputFiles({ name: '本地人工论文.docx', mimeType: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', buffer: Buffer.from('Artificial uploaded document') })
        await page.getByRole('textbox', { name: '上传论文题目', exact: true }).fill('')
        assert.equal(await page.getByRole('button', { name: '开始格式检测', exact: true }).isDisabled(), true)
        await page.getByRole('textbox', { name: '上传论文题目', exact: true }).fill('重新命名的人工论文')
        if (await page.getByRole('button', { name: /^格式配置/ }).getAttribute('aria-expanded') !== 'true') await page.getByRole('button', { name: /^格式配置/ }).click()
        await page.getByText('全选检测范围', { exact: true }).click(); await page.locator('.module-name').getByText('公式', { exact: true }).click()
        await page.screenshot({ path: path.join(output, `paper-upload-${width}.png`), animations: 'disabled' })
        await page.getByRole('button', { name: '开始格式检测', exact: true }).click()
        await page.getByRole('heading', { name: '本次检测结果', exact: true }).waitFor()
        assert.equal(uploads.length, 1); assert.equal(starts.length, 1); assert.equal(starts[0].file_id, 50)
        assert.ok(uploads[0].includes('重新命名的人工论文'))
        await page.getByRole('button', { name: '选择已有论文', exact: true }).click()
        await visibleList().getByText('重新命名的人工论文', { exact: true }).waitFor()
        assert.equal(records.some(row => row.id === 22), true)
        await visibleList().getByRole('button', { name: '选用当前', exact: true }).click()
        await dialog.waitFor({ state: 'hidden' })
        assert.equal(await page.getByRole('heading', { name: '本次检测结果', exact: true }).count(), 1, 'reselecting the current paper preserves its result')
        assert.equal(starts.length, 1)
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
        assert.equal(await page.getByRole('button', { name: '打开论文助手', exact: true }).isVisible(), true)
        assert.deepEqual(errors, []); assert.deepEqual(unexpected, []); assert.deepEqual(external, [])
        results.push({ width, passed: true, explicit_checks: starts.length, uploads: uploads.length, reads: reads.length, fixture_only: true })
      } catch (failure) { await page.screenshot({ path: path.join(output, `failure-${width}.png`), animations: 'disabled' }); throw failure }
      finally { await context.close() }
    }
  } finally { await browser.close() }
  await fs.writeFile(path.join(output, 'acceptance.json'), JSON.stringify({ results, note: 'Artificial HTTP only; not detector or authorization validation.' }, null, 2))
  console.log(JSON.stringify({ results, output }))
}
main().catch(failure => { console.error(failure); process.exitCode = 1 })

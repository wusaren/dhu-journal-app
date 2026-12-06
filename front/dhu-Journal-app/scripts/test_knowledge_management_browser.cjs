// Artificial multipart API with delayed/rejected/ambiguous mutations; no real data or paid models.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const { chromium } = require('playwright')
const base = process.env.DEGREE_UI_BASE_URL || 'http://127.0.0.1:5180'
const output = path.resolve(__dirname, '../../../backend/temp/knowledge_management_ui_20261115')
const categories = [{ id: 'templates', name: '模板与优秀论文', kinds: [{ id: 'school_template', name: '学校论文模板' }, { id: 'excellent_paper', name: '专业优秀论文' }] }, { id: 'terms', name: '专业术语库', kinds: [{ id: 'glossary', name: '专业术语词表' }] }]
const resource = (id, title) => ({ id, title, category: 'templates', kind: 'excellent_paper', kind_name: '专业优秀论文', filename: title + '.txt', file_type: 'TXT', source: '人工维护验收', version: '', description: '', size: 128, created_at: '2026-11-15T00:00:00Z', shared: false, can_remove: true, builtin: false, validation: '上传资料，待核验' })
async function main() {
  await fs.mkdir(output, { recursive: true })
  const browser = await chromium.launch({ headless: true, channel: 'msedge' }), results = []
  try {
    for (const width of [1440, 1100, 390, 320]) {
      const context = await browser.newContext({ viewport: { width, height: 1000 } }), page = await context.newPage()
      page.setDefaultTimeout(15000)
      const errors = [], unexpected = [], uploads = [], deletes = []
      let records = [], mode = 'reject', deleteMode = 'reject', releaseUpload, uploadStarted
      const holdingUpload = new Promise(resolve => { releaseUpload = resolve }), uploadSeen = new Promise(resolve => { uploadStarted = resolve })
      page.on('pageerror', error => errors.push(error.message))
      await context.addInitScript(() => localStorage.setItem('user', JSON.stringify({ id: 951, username: '人工资料维护验收', role: 'secretary' })))
      await page.route('**/*', async route => {
        const request = route.request(), url = new URL(request.url()), reply = (json, status = 200) => route.fulfill({ json, status })
        if (!['localhost', '127.0.0.1'].includes(url.hostname)) { unexpected.push(url.href); return route.abort() }
        if (!url.pathname.startsWith('/api/')) return route.continue()
        if (url.pathname === '/api/knowledge/resources' && request.method() === 'POST') {
          const form = await new Response(request.postDataBuffer(), { headers: { 'content-type': request.headers()['content-type'] } }).formData()
          const fields = Object.fromEntries([...form.entries()].filter(([key]) => key !== 'file'))
          uploads.push(fields)
          if (mode === 'reject') return reply({ success: false, message: '人工校验：资料来源不正确' }, 400)
          if (mode === 'hold') { uploadStarted(); await holdingUpload }
          const row = { ...resource('created-' + uploads.length, fields.title), ...fields, shared: fields.shared === 'true' }
          records.unshift(row)
          if (mode === 'ambiguous') return route.abort('connectionreset')
          return reply({ success: true, data: row }, 201)
        }
        if (url.pathname === '/api/knowledge/resources') {
          const q = url.searchParams.get('q'), offset = Number(url.searchParams.get('offset') || 0), limit = Number(url.searchParams.get('limit') || 20)
          const selected = records.filter(row => !q || row.title.includes(q))
          return reply({ success: true, data: { items: selected.slice(offset, offset + limit), total: selected.length, categories, counts: { templates: records.length, terms: 0 }, indexed_resources: 0, can_manage: true, paper_filters: { years: [2025], file_types: ['CAJ', 'TXT'] } } })
        }
        if (url.pathname.startsWith('/api/knowledge/resources/')) {
          const id = url.pathname.split('/').at(-1)
          if (request.method() === 'DELETE') {
            deletes.push(id)
            if (deleteMode === 'reject') return reply({ success: false, message: '人工校验：仅上传者可移除' }, 403)
            records = records.filter(row => row.id !== id); return reply({ success: true })
          }
          return reply({ success: true, data: { resource: records.find(row => row.id === id), kind: 'text', text: '人工资料正文', truncated: false } })
        }
        if (url.pathname === '/api/agent/conversations') return reply({ success: true, data: { conversations: [], messages: [], paper_tasks: [] } })
        if (url.pathname === '/api/agent/current-file') return reply({ success: true, data: { current_file: null } })
        if (url.pathname === '/api/agent/preferences') return reply({ success: true, data: {} })
        unexpected.push(url.pathname); return reply({ success: false })
      })
      try {
        await page.goto(base + '/knowledge?category=templates&kind=excellent_paper&year=2025&file_type=CAJ', { waitUntil: 'networkidle' })
        const catalog = page.locator('.knowledge-view'), dialog = page.getByRole('dialog', { name: '添加知识资料', exact: true })
        await catalog.locator('.knowledge-header').getByRole('button', { name: '添加资料', exact: true }).click()
        await dialog.getByText('专业优秀论文', { exact: true }).waitFor()
        await dialog.getByRole('button', { name: '取消', exact: true }).click(); await dialog.waitFor({ state: 'hidden' })
        await catalog.locator('.knowledge-header').getByRole('button', { name: '添加资料', exact: true }).click()
        await dialog.locator('input[type=file]').setInputFiles({ name: 'original.txt', mimeType: 'text/plain', buffer: Buffer.from('Artificial local material') })
        await dialog.getByRole('textbox', { name: '资料名称', exact: true }).fill('人工手动命名')
        await dialog.locator('input[type=file]').setInputFiles({ name: 'replacement.txt', mimeType: 'text/plain', buffer: Buffer.from('Artificial replacement') })
        assert.equal(await dialog.getByRole('textbox', { name: '资料名称', exact: true }).inputValue(), '人工手动命名')
        await dialog.locator('input[type=file]').setInputFiles({ name: 'empty.txt', mimeType: 'text/plain', buffer: Buffer.alloc(0) })
        await dialog.getByText('replacement.txt', { exact: true }).waitFor()
        await dialog.getByRole('textbox', { name: '资料来源', exact: true }).fill('人工维护验收')
        await dialog.getByRole('button', { name: '取消', exact: true }).click()
        await page.locator('.el-message-box').getByRole('button', { name: '继续填写', exact: true }).click()
        await dialog.getByRole('button', { name: '添加资料', exact: true }).click()
        await dialog.getByText('人工校验：资料来源不正确', { exact: true }).waitFor()
        assert.equal(await dialog.getByRole('textbox', { name: '资料名称', exact: true }).inputValue(), '人工手动命名')
        mode = 'hold'
        await dialog.getByRole('button', { name: '添加资料', exact: true }).click(); await uploadSeen
        assert.equal(await dialog.getByRole('textbox', { name: '资料名称', exact: true }).isDisabled(), true)
        assert.equal(await dialog.getByRole('textbox', { name: '资料来源', exact: true }).isDisabled(), true)
        assert.equal(await dialog.getByRole('button', { name: '取消', exact: true }).isDisabled(), true)
        assert.equal(await catalog.getByRole('textbox', { name: '搜索知识库', exact: true }).isDisabled(), true)
        await dialog.locator('form').dispatchEvent('submit')
        assert.equal(uploads.length, 2, 'A repeated submit during an active POST must not upload again')
        await page.keyboard.press('Escape'); assert.equal(await dialog.isVisible(), true)
        await page.locator('.work-menu').getByRole('menuitem', { name: '期刊论文', exact: true }).dispatchEvent('click')
        assert.equal(new URL(page.url()).pathname, '/knowledge')
        releaseUpload()
        await dialog.waitFor({ state: 'hidden' }); await page.locator('.knowledge-preview .document-text').waitFor()
        assert.equal(new URL(page.url()).searchParams.get('kind'), 'excellent_paper')
        assert.equal(new URL(page.url()).searchParams.get('year'), null)
        assert.equal(new URL(page.url()).searchParams.get('file_type'), null)
        assert.equal(uploads[1].title, '人工手动命名'); assert.equal(uploads[1].shared, 'false')
        await page.getByRole('button', {name:'返回资料列表'}).click(); await page.locator('.knowledge-preview').waitFor({ state: 'hidden' })
        await catalog.getByRole('button', { name: '移除人工手动命名', exact: true }).click()
        assert.equal(await catalog.getByRole('textbox', { name: '搜索知识库', exact: true }).isDisabled(), true)
        await page.locator('.el-message-box').getByRole('button', { name: '移除', exact: true }).click()
        await page.getByText('人工校验：仅上传者可移除', { exact: true }).waitFor()
        assert.equal(records.length, 1)
        deleteMode = 'success'
        await catalog.getByRole('button', { name: '移除人工手动命名', exact: true }).click()
        await page.locator('.el-message-box').getByRole('button', { name: '移除', exact: true }).click()
        await catalog.getByText('没有匹配的资料', { exact: true }).waitFor()

        records = Array.from({ length: 21 }, (_, index) => resource('seed-' + index, '人工分页资料' + index))
        await page.goto(base + '/knowledge?category=templates&kind=excellent_paper&page=2', { waitUntil: 'networkidle' })
        await catalog.getByRole('button', { name: '移除人工分页资料20', exact: true }).click()
        await page.locator('.el-message-box').getByRole('button', { name: '移除', exact: true }).click()
        await page.waitForURL(url => !url.searchParams.has('page'))
        await catalog.getByText('20 份资料', { exact: true }).waitFor()
        assert.equal(await catalog.locator('.el-table__body-wrapper .el-table__row').count(), 20)
        mode = 'ambiguous'
        await catalog.locator('.knowledge-header').getByRole('button', { name: '添加资料', exact: true }).click()
        await dialog.locator('input[type=file]').setInputFiles({ name: 'unconfirmed.txt', mimeType: 'text/plain', buffer: Buffer.from('Artificial ambiguous result') })
        await dialog.getByRole('textbox', { name: '资料来源', exact: true }).fill('人工维护验收')
        await dialog.getByRole('button', { name: '添加资料', exact: true }).click()
        await dialog.getByText('提交结果未确认，请先核对目录，避免重复添加。', { exact: true }).waitFor()
        assert.equal(await dialog.getByRole('button', { name: '添加资料', exact: true }).isDisabled(), true)
        assert.equal(uploads.length, 3)
        await dialog.getByRole('button', { name: '取消', exact: true }).click()
        await page.locator('.el-message-box').getByText('提交结果待核对', { exact: true }).waitFor()
        await page.locator('.el-message-box').getByRole('button', { name: '留在窗口', exact: true }).click()
        await page.waitForFunction(() => !document.querySelector('.el-message'))
        await page.screenshot({ path: path.join(output, `uncertain-${width}.png`), animations: 'disabled' })
        await dialog.getByRole('button', { name: '核对目录', exact: true }).click()
        await dialog.waitFor({ state: 'hidden' })
        await catalog.getByRole('button', { name: 'unconfirmed', exact: true }).waitFor()
        assert.equal(uploads.length, 3)
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
        assert.deepEqual(errors, []); assert.deepEqual(unexpected, [])
        results.push({ width, passed: true, context_defaults: true, validation_keeps_form: true, locked_and_single_submit: true, removal_rejection: true, last_page_restore: true, ambiguous_result_no_retry: true })
      } catch (error) { await page.screenshot({ path: path.join(output, `failure-${width}.png`), animations: 'disabled' }); throw error }
      finally { releaseUpload(); await context.close() }
    }
    await fs.writeFile(path.join(output, 'acceptance.json'), JSON.stringify({ results, synthetic_http: true, model_calls: 0 }, null, 2))
    console.log(JSON.stringify({ results, output }))
  } finally { await browser.close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })

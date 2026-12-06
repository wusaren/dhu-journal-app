// Artificial catalog HTTP for route/history/error cases; no real backend or paid models.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const { chromium } = require('playwright')
const base = process.env.DEGREE_UI_BASE_URL || 'http://127.0.0.1:5180'
const output = path.resolve(__dirname, '../../../backend/temp/knowledge_navigation_ui_20261115')
const categories = [
  { id: 'templates', name: '模板与优秀论文', kinds: [{ id: 'school_template', name: '学校论文模板' }, { id: 'excellent_paper', name: '专业优秀论文' }] },
  { id: 'terms', name: '专业术语库', kinds: [{ id: 'glossary', name: '专业术语词表' }] },
  { id: 'standards', name: '论文专业规范', kinds: [{ id: 'writing_standard', name: '论文写作规范' }] },
]
const papers = Array.from({ length: 27 }, (_, index) => ({ id: `paper-${index + 1}`, title: `人工论文${index + 1}：结构与实验方法`, category: 'templates', kind: 'excellent_paper', kind_name: '专业优秀论文',
  description: '人工目录资料', source: '人工验收', version: '2025', filename: `paper-${index + 1}.caj`, file_type: index < 26 ? 'CAJ' : 'TXT', size: 512, created_at: '2026-11-15T00:00:00Z', shared: true, builtin: true, validation: '人工验收',
  paper: { author: `人工作者${String(index + 1).padStart(3, '0')}`, school: '人工学校', degree: '硕士', discipline: '计算机技术', selection_year: 2025, selection_url: 'javascript:alert(1)', file_format: 'CAJ', selection_status: '人工资料' } }))
const term = { ...papers[0], id: 'terms', title: '人工术语词表', category: 'terms', kind: 'glossary', kind_name: '专业术语词表', file_type: 'CSV', paper: undefined }
async function main() {
  await fs.mkdir(output, { recursive: true })
  const browser = await chromium.launch({ headless: true, channel: 'msedge' }), results = []
  try {
    for (const width of [1440, 1100, 390, 320]) {
      const context = await browser.newContext({ viewport: { width, height: 1000 } }), page = await context.newPage()
      page.setDefaultTimeout(15000)
      const errors = [], unexpected = [], queries = []
      let listFailure = false, previewFailure = false
      let draft = { revision: 0, fields: { title: '', discipline: '', direction: '', stage: 'proposal', requirements: '' }, attachment: null, updatedAt: null }
      page.on('pageerror', error => errors.push(error.message))
      await context.addInitScript(() => localStorage.setItem('user', JSON.stringify({ id: 941, username: '知识库导航验收', role: 'student' })))
      await page.route('**/*', async route => {
        const request = route.request(), url = new URL(request.url()), reply = json => route.fulfill({ json })
        if (!['localhost', '127.0.0.1'].includes(url.hostname)) { unexpected.push(url.href); return route.abort() }
        if (!url.pathname.startsWith('/api/')) return route.continue()
        if (url.pathname === '/api/writing-requirements/draft') {
          if (request.method() === 'PUT') draft = { ...draft, fields: request.postDataJSON().fields, revision: draft.revision + 1, updatedAt: new Date().toISOString() }
          return reply({ success: true, data: draft })
        }
        if (url.pathname === '/api/knowledge/resources') {
          const p = Object.fromEntries(url.searchParams); queries.push(p)
          if (listFailure) return reply({ success: false, message: '人工目录服务暂不可用' })
          if ((p.year || p.file_type) && (p.category !== 'templates' || p.kind !== 'excellent_paper')) unexpected.push('paper filters on another category')
          let items = p.category === 'terms' ? [term] : p.category === 'standards' ? [] : papers
          if (p.kind) items = items.filter(item => item.kind === p.kind)
          if (p.q) items = items.filter(item => [item.title, item.paper?.author, item.paper?.discipline].join(' ').includes(p.q))
          if (p.year) items = items.filter(item => String(item.paper?.selection_year) === p.year)
          if (p.file_type) items = items.filter(item => item.file_type === p.file_type)
          const offset = Number(p.offset || 0), limit = Number(p.limit || 20)
          return reply({ success: true, data: { items: items.slice(offset, offset + limit), total: items.length, categories, counts: { templates: 27, terms: 1, standards: 0 }, can_manage: false, indexed_resources: 0, paper_filters: { years: [2025], file_types: ['CAJ', 'TXT'] } } })
        }
        if (url.pathname.startsWith('/api/knowledge/resources/')) {
          if (previewFailure) return reply({ success: false })
          const id = url.pathname.split('/').at(-1), item = id === 'terms' ? term : papers.find(row => row.id === id)
          return reply({ success: true, data: { resource: item, kind: id === 'terms' ? 'table' : 'paper', text: '', rows: [['术语', '释义'], ['人工术语', '人工定义']], truncated: false, ...(id === 'terms' ? { pagination: { total: 1, offset: 0, limit: 10 } } : {}) } })
        }
        if (url.pathname === '/api/agent/conversations') return reply({ success: true, data: { conversations: [], messages: [], paper_tasks: [] } })
        if (url.pathname === '/api/agent/current-file') return reply({ success: true, data: { current_file: null } })
        if (url.pathname === '/api/agent/preferences') return reply({ success: true, data: {} })
        unexpected.push(url.pathname); return reply({ success: false })
      })
      const rows = () => page.locator('.resource-table .el-table__body-wrapper .el-table__row')
      const ready = async count => { await page.waitForFunction(expected => document.querySelectorAll('.resource-table .el-table__body-wrapper .el-table__row').length === expected, count); await page.locator('.knowledge-view .el-loading-mask').waitFor({ state: 'hidden' }); assert.equal(await rows().count(), count) }
      try {
        await page.goto(base + '/degree-papers?role=student&view=writing', { waitUntil: 'networkidle' })
        const references = page.locator('.writing-references')
        await references.locator('.reference-list li').first().waitFor()
        await references.getByRole('textbox', { name: '搜索优秀论文', exact: true }).fill('人工作者006')
        await references.getByRole('button', { name: '搜索论文', exact: true }).click()
        await references.getByRole('button', { name: papers[5].title, exact: true }).waitFor()
        const sourceTitle = page.getByRole('textbox', { name: '论文题目', exact: true })
        await sourceTitle.fill('人工验证：返回时需求仍保留')
        await references.getByRole('link', { name: '查看知识库', exact: true }).click()
        await page.locator('.el-message-box').getByRole('button', { name: '返回继续编辑', exact: true }).click()
        assert.equal(new URL(page.url()).pathname, '/degree-papers')
        await page.getByRole('button', { name: '保存需求', exact: true }).click()
        await page.getByText('已保存至当前账号', { exact: true }).waitFor()
        await references.getByRole('link', { name: '查看知识库', exact: true }).click()
        const catalog = page.locator('.knowledge-view')
        await catalog.getByRole('button', { name: papers[5].title, exact: true }).waitFor(); await ready(1)
        assert.equal(new URL(page.url()).searchParams.get('kind'), 'excellent_paper')
        await page.reload({ waitUntil: 'networkidle' }); await ready(1)
        assert.equal(await catalog.getByRole('textbox', { name: '搜索知识库', exact: true }).inputValue(), '人工作者006')
        await page.screenshot({ path: path.join(output, `filtered-${width}.png`), animations: 'disabled' })
        await catalog.getByRole('button', { name: '清除筛选', exact: true }).click(); await ready(20)
        await catalog.locator('.catalog-pagination .btn-next').click()
        await page.waitForURL(url => url.searchParams.get('page') === '2'); await ready(7)
        await page.reload({ waitUntil: 'networkidle' }); await ready(7)
        assert.equal(new URL(page.url()).searchParams.get('page'), '2')
        await page.goBack({ waitUntil: 'networkidle' }); await ready(20)
        await page.goForward({ waitUntil: 'networkidle' }); await ready(7)
        await catalog.getByRole('tab', { name: /专业术语库/ }).click()
        await page.waitForURL(url => url.searchParams.get('category') === 'terms'); await ready(1)
        assert.equal(await catalog.locator('.paper-catalog-filters').count(), 0)
        await catalog.getByRole('button', { name: term.title, exact: true }).click()
        await page.locator('.knowledge-preview .preview-table').getByText('人工定义', { exact: true }).waitFor()
        await page.keyboard.press('Escape'); await page.locator('.knowledge-preview').waitFor({ state: 'hidden' })
        await page.goBack({ waitUntil: 'networkidle' }); await ready(7)
        assert.equal(new URL(page.url()).searchParams.get('kind'), 'excellent_paper')
        await catalog.getByRole('button', { name: '返回写作指导', exact: true }).click()
        await sourceTitle.waitFor(); await page.getByText('已保存至当前账号', { exact: true }).waitFor()
        assert.equal(await sourceTitle.inputValue(), '人工验证：返回时需求仍保留')
        await page.goto(base + '/knowledge', { waitUntil: 'networkidle' }); await ready(20)
        assert.equal(await catalog.getByRole('tab', { name: /模板与参考论文/ }).getAttribute('aria-selected'), 'true')
        assert.equal(await catalog.getByRole('button', { name: '返回写作指导', exact: true }).count(), 0)
        listFailure = true; await catalog.getByRole('button', { name: '刷新资料', exact: true }).click()
        await catalog.getByText('人工目录服务暂不可用', { exact: true }).waitFor()
        await catalog.getByText('资料暂未加载', { exact: true }).waitFor()
        assert.equal(await catalog.getByText('没有匹配的资料', { exact: true }).count(), 0)
        listFailure = false; await catalog.getByRole('button', { name: '重试', exact: true }).click(); await ready(20)
        previewFailure = true; await catalog.getByRole('button', { name: papers[0].title, exact: true }).click()
        await page.getByText('资料预览失败，请重试。', { exact: true }).waitFor()
        previewFailure = false; await page.locator('.knowledge-preview').getByRole('button', { name: '重试', exact: true }).click()
        await page.getByRole('region', { name: '论文书目信息' }).waitFor()
        assert.equal(await page.locator('.knowledge-preview a[href^="javascript:"]').count(), 0)
        await page.getByRole('button', {name:'返回资料列表'}).click(); await page.locator('.knowledge-preview').waitFor({ state: 'hidden' })
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
        assert.deepEqual(errors, []); assert.deepEqual(unexpected, [])
        assert.ok(queries.some(params => params.offset === '20'))
        results.push({ width, passed: true, filter_transfer: true, draft_leave_guard: true, refresh_and_page_restore: true, back_forward: true, category_switch: true, retry: true })
      } catch (error) { await page.screenshot({ path: path.join(output, `failure-${width}.png`), animations: 'disabled' }); throw error }
      finally { await context.close() }
    }
    await fs.writeFile(path.join(output, 'acceptance.json'), JSON.stringify({ results, synthetic_http: true, real_detector: false, model_calls: 0 }, null, 2))
    console.log(JSON.stringify({ results, output }))
  } finally { await browser.close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })

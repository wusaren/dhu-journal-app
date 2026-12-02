// Installed paper metadata and school clauses through real HTTP; accounts/drafts are isolated.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const { chromium } = require('playwright')
const base = process.env.WORKSPACE_LIVE_BASE, output = process.env.WORKSPACE_LIVE_OUTPUT
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(base || '') || !output) throw new Error('Use verify_workspace_live.py --writing-real-matches-only')

async function main() {
  await fs.mkdir(path.join(output, 'screenshots'), { recursive: true })
  const browser = await chromium.launch({ headless: true, channel: 'msedge' })
  const results = [], errors = [], external = [], audit = []
  try {
    for (const width of [1440, 1100, 390, 320]) {
      const context = await browser.newContext({ viewport: { width, height: 1000 } }), page = await context.newPage()
      page.setDefaultTimeout(20000)
      context.on('page', current => current.on('pageerror', error => errors.push(error.message)))
      context.on('response', response => {
        const url = new URL(response.url())
        if (url.pathname.startsWith('/api/')) audit.push({ path: url.pathname, method: response.request().method(), status: response.status() })
      })
      await context.route('**/*', route => {
        const url = new URL(route.request().url())
        if (!['localhost', '127.0.0.1'].includes(url.hostname)) { external.push(url.href); return route.abort() }
        return route.continue()
      })
      try {
        assert.equal((await (await page.request.get(base + '/acceptance/workspace-health')).json()).mode, 'isolated_real_workspace')
        await page.goto(base + '/login', { waitUntil: 'networkidle' })
        await page.getByPlaceholder('请输入用户名', { exact: true }).fill('acceptance_student')
        await page.getByPlaceholder('请输入密码', { exact: true }).fill('acceptance-only-password')
        await page.locator('.login-form').getByRole('button', { name: '登录', exact: true }).click()
        await page.getByRole('heading', { name: '写作需求', exact: true }).waitFor()
        await page.locator('.el-message').waitFor({ state: 'hidden' })
        if (width <= 1080 && await page.getByRole('button', { name: '收起助手', exact: true }).isVisible()) await page.getByRole('button', { name: '收起助手', exact: true }).click()
        const before = (await (await page.request.get(base + '/api/writing-requirements/draft')).json()).data
        const matches = page.getByRole('region', { name: '写作参考资料匹配', exact: true })
        const title = page.getByRole('textbox', { name: '论文题目或研究主题', exact: true })
        const discipline = page.getByRole('textbox', { name: '所属专业', exact: true })
        const direction = page.getByRole('textbox', { name: '研究方向', exact: true })
        const requirements = page.getByRole('textbox', { name: '希望梳理的结构问题', exact: true })
        const papers = matches.locator('.match-group').filter({ has: page.getByRole('heading', { name: '相关论文目录', exact: true }) })
        async function match() {
          const response = page.waitForResponse(row => new URL(row.url()).pathname === '/api/writing-requirements/matches')
          await matches.getByRole('button', { name: '匹配参考资料', exact: true }).click()
          const reply = await (await response).json()
          assert.equal(reply.success, true)
          await matches.locator('.matched-groups').waitFor()
          return reply.data
        }
        async function shot(name, locator) {
          await locator.evaluate(element => element.scrollIntoView({ block: 'center' })); await page.mouse.move(5, 70)
          assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
          await page.screenshot({ path: path.join(output, `screenshots/${name}-${width}.png`), animations: 'disabled' })
        }
        await title.fill('小样本语义分割'); await discipline.fill('电子信息')
        await direction.fill('语义分割'); await requirements.fill('中文摘要字数')
        let data = await match()
        assert.equal(data.paper_match_mode, 'topic')
        assert.equal(data.groups.papers.total, 1)
        assert.equal(data.groups.papers.items[0].resource.id, 'dhu-master-2025-wangyicong')
        assert.equal(data.groups.papers.items[0].match_basis, 'topic')
        assert.equal(data.model_used, false); assert.equal(data.embedding_used, false)
        assert.ok(data.groups.standards.items.some(item => item.excerpts.some(excerpt => excerpt.excerpt.includes('中文摘要'))))
        await papers.getByText('作者：王熠聪', { exact: true }).waitFor()
        await papers.getByText('2025 年度', { exact: true }).waitFor()
        await papers.getByText('主题相关', { exact: true }).waitFor()
        await papers.getByText('仅匹配目录信息，未解析 CAJ 正文', { exact: true }).waitFor()
        await shot('real-topic', papers.getByRole('heading', { name: '相关论文目录', exact: true }))
        await matches.getByRole('button', { name: '查看条款', exact: true }).first().click()
        await page.locator('.excerpt-body pre').waitFor()
        assert.ok((await page.locator('.excerpt-body pre').innerText()).includes('摘要'))
        await page.keyboard.press('Escape'); await page.locator('.excerpt-body').waitFor({ state: 'hidden' })
        const popupEvent = page.waitForEvent('popup')
        await papers.getByRole('link', { name: '查看资料', exact: true }).click()
        const popup = await popupEvent; await popup.waitForLoadState('networkidle')
        await popup.locator('.knowledge-view .resource-table .el-table__row').first().waitFor()
        assert.equal(await title.inputValue(), '小样本语义分割'); await popup.close()
        await title.fill('古代诗词意象'); await direction.fill('古代诗词意象')
        await matches.getByText('需求或匹配方式已修改，请重新匹配。', { exact: true }).waitFor()
        data = await match()
        assert.equal(data.groups.papers.total, 0); assert.ok(data.groups.standards.total > 0)
        await papers.getByText('当前收录论文中暂无该研究主题或方向的匹配项。', { exact: true }).waitFor()
        await shot('no-topic-filler', papers)
        await title.fill(''); await direction.fill(''); await requirements.fill('')
        data = await match()
        assert.equal(data.paper_match_mode, 'discipline'); assert.equal(data.groups.papers.total, 7)
        assert.equal(data.groups.standards.total, 0, 'A discipline such as electronics must not retrieve electronic-upload clauses')
        assert.ok(data.groups.papers.items.every(item => item.match_basis === 'discipline'))
        await papers.getByText('尚未指定研究主题，当前结果主要按专业匹配。', { exact: true }).waitFor()
        await papers.getByText('同专业目录', { exact: true }).first().waitFor()
        const next = page.waitForResponse(row => new URL(row.url()).pathname === '/api/writing-requirements/matches')
        await papers.locator('.btn-next').click()
        data = (await (await next).json()).data
        assert.equal(data.groups.papers.page, 2); assert.equal(data.groups.papers.items.length, 3)
        await papers.locator('.match-pagination').getByText('第 2 页', { exact: true }).waitFor()
        await shot('same-discipline-page-two', papers.getByRole('heading', { name: '相关论文目录', exact: true }))
        const after = (await (await page.request.get(base + '/api/writing-requirements/draft')).json()).data
        assert.deepEqual(after, before)
        results.push({ width, passed: true, real_installed_metadata: true, real_school_citations: true,
          topic_not_discipline_filler: true, author_year_visible: true, independent_pagination: true,
          no_implicit_save: true, no_model_or_detector: true })
      } catch (error) { await page.screenshot({ path: path.join(output, `screenshots/failure-${width}.png`), animations: 'disabled' }); throw error }
      finally { await context.close() }
    }
    assert.deepEqual(errors, []); assert.deepEqual(external, [])
    assert.deepEqual(audit.filter(row => row.method !== 'GET' && !['/api/login', '/api/writing-requirements/matches'].includes(row.path)), [])
    assert.equal(audit.filter(row => row.path.includes('/download') || row.path === '/api/agent/chat').length, 0)
    await fs.writeFile(path.join(output, 'acceptance.json'), JSON.stringify({ results, errors, external, audit,
      real_http: true, real_installed_sources: true, isolated_accounts_and_drafts: true, model_calls: 0 }, null, 2))
    console.log(JSON.stringify({ passed: true, results, output }))
  } finally { await browser.close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })

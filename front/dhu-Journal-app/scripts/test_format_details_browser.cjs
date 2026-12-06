// Synthetic HTTP acceptance. No real document, detector, business DB or model calls.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const { chromium } = require('playwright')
const fixture = require('./fixtures/format_result_ui.json')
const { snapshot } = require('./fixtures/paper_check_history.cjs')

const base = process.env.DEGREE_UI_BASE_URL || 'http://127.0.0.1:5178'
const output = path.resolve(__dirname, '../../../backend/temp/format_details_ui_20261115')
const scope = ['公式', '图片', '表格', '参考文献', '正文', '目录']
const copy = data => JSON.parse(JSON.stringify(data))

async function main() {
  await fs.mkdir(output, { recursive: true })
  const browser = await chromium.launch({ headless: true, channel: 'msedge' })
  const results = []
  try {
    for (const width of [1440, 1024, 390, 320]) {
      const context = await browser.newContext({ viewport: { width, height: 960 } })
      const page = await context.newPage(), errors = [], requests = [], external = [], unexpected = []
      let mode = 'mixed', uploads = 0
      const snapshots = new Map()
      page.on('pageerror', error => errors.push(error.message))
      await context.addInitScript(() => localStorage.setItem('user', JSON.stringify({ id: 711, username: '明细界面验收', role: 'student' })))
      await page.route('**/*', async route => {
        const request = route.request(), url = new URL(request.url())
        if (!['localhost', '127.0.0.1'].includes(url.hostname)) { external.push(url.href); return route.abort() }
        if (!url.pathname.startsWith('/api/')) return route.continue()
        const reply = json => route.fulfill({ json })
        if (url.pathname === '/api/agent/conversations') return reply({ success: true, data: { active_id: 'detail-ui', conversations: [], messages: [], paper_tasks: [] } })
        if (url.pathname === '/api/agent/current-file') return reply({ success: true, data: { current_file: null } })
        if (url.pathname === '/api/agent/preferences') return reply({ success: true, data: { result_style: null } })
        if (url.pathname === '/api/knowledge/resources') return reply({ success: true, data: { items: [], total: 0 } })
        if (url.pathname === '/api/paper-format/files') return reply({ success: true, data: [] })
        if (url.pathname === '/api/paper-format/save-temp') { uploads++; return reply({ success: true, data: { file_id: 42, temp_file_path: '/synthetic/detail.docx' } }) }
        if (url.pathname === '/api/paper-checks/runs' && request.method() === 'GET')
          return reply({ success: true, data: { items: [...snapshots.values()].map(item => item.record), total: snapshots.size } })
        const stored = snapshots.get(url.pathname.split('/').pop())
        if (stored && url.pathname.startsWith('/api/paper-checks/runs/')) return reply({ success: true, data: stored })
        if (url.pathname === '/api/paper-checks/runs' && request.method() === 'POST') {
          const input = request.postDataJSON(); requests.push(input)
          const saved = data => {
            const result = snapshot(input, data, requests.length)
            snapshots.set(result.record.id, result)
            return reply({ success: true, data: result })
          }
          if (mode === 'mixed') {
            const data = copy(fixture)
            data.results.Formula.checks['[公式检测]'].messages[1] += ' <img src="https://invalid.example/x" onerror="window.__unsafe=1">'
            return saved(data)
          }
          if (mode === 'long') {
            const checks = Object.fromEntries(Array.from({ length: 23 }, (_, i) => [`规则${i + 1}`, { ok: false, messages: [`人工验收说明 #${i + 1}`] }]))
            return saved({ summary: { total_checks: 23, passed_checks: 0, failed_checks: 23 }, results: { Formula: { checks } } })
          }
          if (mode === 'unknown') return saved({ results: { Formula: { checks: {
            '无效判定': { ok: 'true', messages: ['人工验收：判定不是布尔值。'] }, '跳过项目': { ok: true, skipped: true },
          } } } })
          return saved({ summary: { total_checks: 1, passed_checks: 1, failed_checks: 0 }, results: { Formula: { checks: { '[编号]': { ok: true, messages: [] } } } } })
        }
        unexpected.push({ path: url.pathname, method: request.method() })
        return reply({ success: true, data: {} })
      })
      const details = page.locator('.result-workspace .format-check-details')
      const rows = () => details.locator('.check-row')
      const status = label => details.locator('.status-filter .el-radio-button').filter({ hasText: new RegExp('^' + label) }).click()
      const selectModule = async label => {
        if (await details.locator('.module-navigation').isVisible()) await details.getByRole('navigation', { name: '结果模块筛选' }).getByRole('button', { name: new RegExp('^' + label) }).click()
        else { await details.locator('.mobile-module-select .el-select__wrapper').click(); await page.getByRole('option', { name: label, exact: true }).click() }
      }
      const openSetup = async () => {
        const setup = page.locator('.workspace-view').getByText('检测配置', { exact: true })
        if (!await page.getByRole('button', { name: /^格式配置/ }).isVisible() && await setup.isVisible()) await setup.click()
      }
      const selectScope = async labels => {
        await openSetup()
        await page.getByRole('button', { name: /^格式配置/ }).click()
        const formatDialog = page.getByRole('dialog', { name: '格式检测范围' })
        const allLabel = formatDialog.getByText('全选检测范围', { exact: true })
        if (!await formatDialog.getByRole('checkbox', { name: '全选检测范围', exact: true }).isChecked()) await allLabel.click()
        await allLabel.click()
        for (const label of labels) await formatDialog.getByText(label, { exact: true }).click()
        await formatDialog.getByRole('button', { name: '完成', exact: true }).click()
      }
      const run = async () => {
        const previous = requests.length
        await openSetup()
        await page.getByRole('button', { name: '开始格式检测', exact: true }).click()
        await details.waitFor()
        assert.equal(requests.length, previous + 1)
      }
      try {
        await page.goto(base + '/degree-papers?role=student&view=check', { waitUntil: 'networkidle' })
        await page.getByRole('region', { name: '单篇论文检测', exact: true }).waitFor()
        await page.locator('.thesis-detector input[type=file]').setInputFiles({ name: '人工验收论文.docx', mimeType: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', buffer: Buffer.from('Synthetic document; HTTP detector mocked') })
        await selectScope(scope)
        await run()
        assert.equal(uploads, 1)
        await details.getByText('2 个未通过检查项 · 4 条未通过说明', { exact: true }).waitFor()
        if (width === 1440) assert.equal(await details.locator('.module-navigation').isVisible(), true)
        if (width <= 390) assert.equal(await details.locator('.mobile-module-select').isVisible(), true)
        assert.equal(await rows().count(), 2)
        assert.equal(await page.locator('.result-state').textContent(), '待核对')
        assert.ok((await details.locator('.module-notices').textContent()).includes('正文'))
        assert.ok((await details.locator('.module-notices').textContent()).includes('未返回结果'))
        await details.getByRole('button', { name: '查看公式的公式检测详情', exact: true }).click()
        const drawer = page.locator('.format-check-drawer')
        await drawer.getByText('检测器未单独返回规则要求，请结合检测说明核对。', { exact: true }).waitFor()
        assert.equal(await drawer.locator('li').count(), 2)
        assert.equal(await drawer.locator('img').count(), 0)
        assert.equal(await page.evaluate(() => window.__unsafe), undefined)
        await page.screenshot({ path: path.join(output, `detail-drawer-${width}.png`), animations: 'disabled' })
        await page.keyboard.press('Escape')
        await drawer.waitFor({ state: 'hidden' })
        await selectModule('公式')
        assert.equal(await rows().count(), 1)
        await details.getByRole('textbox', { name: '搜索格式检查明细', exact: true }).fill('公式（2-3）')
        assert.equal(await rows().count(), 1, 'search must include second diagnostic message')
        await details.getByRole('button', { name: '重置明细筛选', exact: true }).click()
        assert.equal(await rows().count(), fixture.summary.total_checks)
        await status('通过')
        assert.equal(await rows().count(), fixture.summary.passed_checks)
        await selectModule('参考文献')
        await details.getByRole('button', { name: '查看参考文献的格式详情', exact: true }).click()
        await drawer.getByText('人工验收规则字段', { exact: true }).waitFor()
        await drawer.getByText('人工验收实际值字段', { exact: true }).waitFor()
        await drawer.getByText('人工验收建议字段', { exact: true }).waitFor()
        await page.keyboard.press('Escape'); await drawer.waitFor({ state: 'hidden' })
        await details.getByRole('button', { name: '重置明细筛选', exact: true }).click()
        await status('未通过')
        await details.scrollIntoViewIfNeeded()
        await page.screenshot({ path: path.join(output, `format-details-${width}.png`), animations: 'disabled' })
        assert.equal(requests.length, 1, 'filters, pagination and detail drawers must not restart detection')
        const saved = await page.evaluate(() => JSON.parse(localStorage.getItem('thesis-workspace:v1:711:history')))
        assert.equal(saved, null, 'new server-backed runs must not overwrite the legacy local-only history')

        mode = 'long'; await selectScope(['公式']); await run()
        assert.equal(await rows().count(), 8)
        const pager = await details.locator('.detail-pagination').boundingBox()
        assert.ok(pager && pager.y >= 0 && pager.y + pager.height <= page.viewportSize().height)
        await details.locator('.detail-pagination .btn-next').click()
        await rows().filter({ hasText: '规则9' }).waitFor()
        assert.equal(await rows().count(), 8)
        await details.getByRole('textbox', { name: '搜索格式检查明细', exact: true }).fill('说明 #23')
        await rows().filter({ hasText: '规则23' }).waitFor()
        assert.equal(await rows().count(), 1, 'filter must reset the page')
        assert.equal(requests.length, 2)

        mode = 'unknown'; await run()
        await rows().filter({ hasText: '无效判定' }).waitFor()
        assert.equal(await rows().count(), 1)
        assert.equal(await page.locator('.result-numbers strong').first().textContent(), '--')
        assert.equal(await details.locator('.check-row[data-state=passed]').count(), 0)
        await status('已跳过')
        await rows().filter({ hasText: '跳过项目' }).waitFor()
        assert.equal(await details.locator('.check-row[data-state=skipped]').count(), 1)
        assert.equal(requests.length, 3)

        mode = 'passed'; await run()
        assert.equal(await details.locator('.check-row[data-state=passed]').count(), 1)
        await status('未通过')
        await details.getByText('当前筛选范围没有未通过检查项', { exact: true }).waitFor()
        await details.getByRole('textbox', { name: '搜索格式检查明细', exact: true }).fill('找不到的内容')
        await details.getByText('没有匹配的检查项', { exact: true }).waitFor()
        await details.getByRole('button', { name: '重置明细筛选', exact: true }).click()
        assert.equal(await rows().count(), 1)
        assert.equal(await page.locator('.result-state').textContent(), '已完成')
        assert.equal(requests.length, 4)

        await page.getByRole('button', { name: '本轮历史详情', exact: true }).click()
        const dialog = page.getByRole('dialog', { name: '检测轮次详情' })
        await dialog.locator('.format-run-result .check-row').waitFor()
        assert.equal(await dialog.locator('.run-meta time').getAttribute('datetime'), '2026-11-15T02:00:00Z')
        assert.ok((await dialog.locator('.run-meta').textContent()).includes('公式'))
        const header = await dialog.locator('.el-dialog__header').boundingBox()
        const heading = await dialog.locator('.detail-heading').boundingBox()
        assert.ok(header && heading && heading.y - header.y < 220, 'history should show details near the top')
        await page.screenshot({ path: path.join(output, `format-history-${width}.png`), animations: 'disabled' })
        await dialog.locator('.el-dialog__headerbtn').click()
        await dialog.waitFor({ state: 'hidden' })

        await page.getByRole('tab', { name: '导师', exact: true }).click()
        await page.getByRole('region', { name: '单篇论文检测', exact: true }).waitFor()
        mode = 'passed'; await run()
        assert.equal(await rows().count(), 1)
        assert.equal(await page.getByRole('tab', { name: '术语检测', exact: true }).count(), 0)
        if (width === 1440) {
          await page.getByRole('button', { name: '打开论文助手', exact: true }).click()
          await page.locator('.agent-panel').waitFor()
          assert.equal(await details.locator('.check-row').count(), 1)
          await page.locator('.agent-panel').getByRole('button', { name: '关闭助手', exact: true }).click()
        }
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
        assert.equal(await details.evaluate(el => el.scrollWidth > el.clientWidth + 1), false)
        assert.deepEqual(errors, [])
        assert.deepEqual(external, [])
        assert.deepEqual(unexpected, [])
        results.push({ width, passed: true, explicit_checks: requests.length, fixture_only: true })
      } catch (error) {
        await page.screenshot({ path: path.join(output, `failure-${width}.png`), animations: 'disabled' })
        throw error
      } finally { await context.close() }
    }
  } finally { await browser.close() }
  await fs.writeFile(path.join(output, 'acceptance.json'), JSON.stringify({ results, note: 'Artificial detector responses only; validates presentation, not algorithm accuracy.' }, null, 2))
  console.log(JSON.stringify({ results, output }))
}
main().catch(error => { console.error(error); process.exitCode = 1 })

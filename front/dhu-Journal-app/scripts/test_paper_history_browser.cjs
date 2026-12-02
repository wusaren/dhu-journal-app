// Mocked HTTP acceptance: no production DB, real paper or paid API is accessed.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const { chromium } = require('playwright')
const { snapshot } = require('./fixtures/paper_check_history.cjs')
const base = process.env.DEGREE_UI_BASE_URL || 'http://127.0.0.1:5178'
const output = path.resolve(__dirname, '../../../backend/temp/paper_history_ui_20261115')
const artificial = label => ({ summary: { total_checks: 1, passed_checks: 0, failed_checks: 1 },
  results: { Formula: { checks: { '[公式检测]': { ok: false, messages: [label] } } } },
  report_download_url: '/synthetic-report', annotated_download_url: '/synthetic-annotation' })

async function main() {
  await fs.mkdir(output, { recursive: true })
  const browser = await chromium.launch({ headless: true, channel: 'msedge' }), results = []
  try {
    for (const width of [1440, 1024, 390, 320]) {
      const context = await browser.newContext({ viewport: { width, height: 960 } }), page = await context.newPage()
      const errors = [], unexpected = [], external = [], writes = [], reads = []
      const saved = Array.from({ length: 23 }, (_, index) => snapshot({ file_id: 42, kind: 'format', modules: ['Formula'] },
        artificial(index === 0 ? '第一轮原始错误：公式编号缺失。' : `其他轮次说明 ${index}`), index + 1,
        { title: index === 0 ? '验收论文 · 第一轮' : `其他验收论文 ${index}`, source: index % 2 ? 'agent' : 'workspace' }))
      saved[1].record.status = 'failed'; saved[1].result = { success: false, message: '人工注入的检测执行错误。' }
      saved[2].record.status = 'uncertain'; saved[2].result = { success: false, message: '人工注入的状态未确认。' }
      saved[3].record.status = 'running'; saved[3].record.hasResult = false; saved[3].result = null
      const requestMap = new Map()
      let listFailure = false, abortSubmission = false, originalAvailable = true
      page.on('pageerror', failure => errors.push(failure.message))
      await context.addInitScript(() => {
        localStorage.setItem('user', JSON.stringify({ id: 721, username: '历史验收账号', role: 'student' }))
        if (!sessionStorage.getItem('history-initialized')) {
          localStorage.setItem('thesis-workspace:v1:721:history', JSON.stringify([{ id: 'old-local', fileId: 42, title: '本机旧条目', kind: 'format', createdAt: '2026-11-14T02:00:00Z', modules: ['Title'], total: 1 }]))
          sessionStorage.setItem('history-initialized', 'yes')
        }
      })
      await page.route('**/*', async route => {
        const request = route.request(), url = new URL(request.url())
        if (!['127.0.0.1', 'localhost'].includes(url.hostname)) { external.push(url.href); return route.abort() }
        if (!url.pathname.startsWith('/api/')) return route.continue()
        const reply = json => route.fulfill({ json })
        if (url.pathname === '/api/agent/conversations') return reply({ success: true, data: { active_id: 'history-test', conversations: [], messages: [], paper_tasks: [] } })
        if (url.pathname === '/api/agent/preferences') return reply({ success: true, data: {} })
        if (url.pathname === '/api/agent/current-file') return reply({ success: true, data: { current_file: null } })
        if (url.pathname === '/api/knowledge/resources') return reply({ success: true, data: { items: [], total: 0 } })
        if (url.pathname === '/api/writing-requirements/draft' && request.method() === 'GET') return reply({ success: true, data: {
          revision: 0, fields: { title: '', discipline: '', direction: '', stage: 'proposal', requirements: '' }, attachment: null, updatedAt: null } })
        if (url.pathname === '/api/paper-checks/files') return reply({ success: true, data: { items: [{ id: 42, fileId: 42, title: '重新检测的论文', fileType: 'docx', formatProfile: 'master_thesis', available: originalAvailable, unavailableReason: originalAvailable ? '' : '人工原件不可用，请重新上传。', checkStatus: 'pending', createdAt: null, byteSize: 20 }], total: 1, page: 1, pageSize: 10, scope: 'legacy_word_library' } })
        if (url.pathname === '/api/paper-checks/runs' && request.method() === 'GET') {
          reads.push(url.search)
          if (listFailure) return reply({ success: false, message: '人工注入：历史服务暂不可用' })
          const filtered = saved.filter(run => (!url.searchParams.get('q') || run.record.title.includes(url.searchParams.get('q')))
            && (!url.searchParams.get('source') || run.record.source === url.searchParams.get('source'))
            && (!url.searchParams.get('kind') || run.record.kind === url.searchParams.get('kind')))
          const pageNumber = Number(url.searchParams.get('page') || 1)
          return reply({ success: true, data: { items: filtered.slice((pageNumber - 1) * 20, pageNumber * 20).map(run => run.record), total: filtered.length, page: pageNumber, pageSize: 20 } })
        }
        if (url.pathname === '/api/paper-checks/runs' && request.method() === 'POST') {
          const input = request.postDataJSON(); writes.push(input)
          const run = snapshot(input, artificial('新一轮错误：公式间距不符。'), saved.length + 1, { title: '重新检测的论文' })
          saved.unshift(run); requestMap.set(input.request_id, run)
          if (abortSubmission) return route.abort('failed')
          return reply({ success: true, data: run })
        }
        if (url.pathname.startsWith('/api/paper-checks/runs/')) {
          const reference = url.pathname.split('/').at(-1), run = saved.find(item => item.record.id === reference)
          return run ? reply({ success: true, data: run }) : route.fulfill({ status: 404, json: { success: false, message: '原轮次不可用' } })
        }
        if (url.pathname.startsWith('/api/paper-checks/requests/')) return reply({ success: true, data: requestMap.get(url.pathname.split('/').at(-1)) })
        if (url.pathname.startsWith('/api/agent/tasks/') && url.pathname.endsWith('/report')) return route.fulfill({ status: 404, json: { success: false, message: '原报告不存在' } })
        unexpected.push({ path: url.pathname, method: request.method() })
        return reply({ success: false, message: 'Unexpected mocked API' })
      })
      try {
        await page.goto(base + '/degree-papers?role=student&view=history', { waitUntil: 'networkidle' })
        await page.getByText('共 23 条检测记录', { exact: true }).waitFor()
        assert.equal(await page.locator('.history-table .el-table__row').count(), 20)
        await page.getByText('本机旧记录 · 1 条（未迁移）', { exact: true }).waitFor()
        await page.locator('.history-pagination .btn-next').click()
        await page.locator('.history-table').getByText('其他验收论文 22', { exact: true }).waitFor()
        assert.equal(await page.locator('.history-table .el-table__row').count(), 3)
        await page.getByRole('textbox', { name: '搜索检测历史', exact: true }).fill('第一轮')
        await page.getByRole('textbox', { name: '搜索检测历史', exact: true }).press('Enter')
        await page.getByText('共 1 条检测记录', { exact: true }).waitFor()
        await page.locator('.history-table').getByRole('button', { name: '查看结果', exact: true }).click()
        const dialog = page.locator('.history-result-dialog')
        await dialog.getByText('第一轮原始错误：公式编号缺失。', { exact: true }).waitFor()
        await page.screenshot({ path: path.join(output, `history-detail-${width}.png`), animations: 'disabled' })
        await dialog.getByRole('button', { name: '本轮检测报告', exact: true }).click()
        await page.getByText('本轮报告文件已不可用，不会替换为其他轮次的报告。', { exact: true }).waitFor()
        originalAvailable = false
        await dialog.getByRole('button', { name: '准备复检', exact: true }).click()
        await page.getByText('人工原件不可用，请重新上传。', { exact: true }).waitFor()
        assert.equal(writes.length, 0, 'Missing originals must never start a recheck')
        assert.equal(new URL(page.url()).searchParams.get('view'), 'history')
        originalAvailable = true
        await page.keyboard.press('Escape'); await dialog.waitFor({ state: 'hidden' })
        assert.equal(writes.length, 0, 'history/detail/report reads must never start a detector')
        await page.evaluate(() => localStorage.removeItem('thesis-workspace:v1:721:history'))
        await page.reload({ waitUntil: 'networkidle' })
        await page.getByText('共 23 条检测记录', { exact: true }).waitFor()
        assert.equal(await page.locator('.legacy-history').count(), 0, 'server records survive browser cache removal')
        await page.locator('.history-table .el-table__row').filter({ hasText: '其他验收论文 1' }).first().getByRole('button', { name: '查看结果', exact: true }).click()
        await dialog.getByText('人工注入的检测执行错误。', { exact: true }).waitFor()
        assert.equal(await dialog.locator('.snapshot-summary').count(), 0, 'execution failures are not normal paper results')
        await page.keyboard.press('Escape'); await dialog.waitFor({ state: 'hidden' })
        await page.screenshot({ path: path.join(output, `history-list-${width}.png`), animations: 'disabled' })
        listFailure = true
        await page.getByRole('button', { name: '刷新检测历史', exact: true }).click()
        await page.getByText('人工注入：历史服务暂不可用', { exact: true }).waitFor()
        listFailure = false
        await page.getByRole('button', { name: '刷新检测历史', exact: true }).click()
        await page.getByText('共 23 条检测记录', { exact: true }).waitFor()

        await page.getByRole('button', { name: '新建检测', exact: true }).click()
        await page.getByRole('button', { name: '选择已有论文', exact: true }).click()
        await page.getByRole('dialog', { name: '选择已有学位论文' }).getByRole('button', { name: '选择', exact: true }).click()
        await page.getByRole('button', { name: /^格式配置/ }).click()
        const scopeDialog = page.getByRole('dialog', { name: '格式检测范围' })
        await scopeDialog.getByText('全选检测范围', { exact: true }).click()
        await scopeDialog.getByText('公式', { exact: true }).click()
        await scopeDialog.getByRole('button', { name: '完成', exact: true }).click()
        abortSubmission = true
        await page.getByRole('button', { name: '开始格式检测', exact: true }).click()
        await page.getByText('未收到可靠结果，原请求可能仍在执行。请查询原请求或查看检测历史，不会自动重跑。', { exact: true }).waitFor()
        assert.equal(writes.length, 1)
        assert.equal(await page.getByRole('button', { name: '开始格式检测', exact: true }).isDisabled(), true)
        await page.getByRole('navigation', { name: '学位论文功能' }).getByRole('button', { name: '写作指导', exact: true }).click()
        await page.getByRole('button', { name: '进入论文检测', exact: true }).click()
        await page.getByText('原检测请求尚待确认，请先查询原请求或查看历史。', { exact: true }).waitFor()
        assert.equal(new URL(page.url()).searchParams.get('view'), 'writing')
        assert.equal(writes.length, 1, 'Uncertain requests cannot be cleared by the writing-to-check shortcut')
        await page.getByRole('navigation', { name: '学位论文功能' }).getByRole('button', { name: '论文检测', exact: true }).click()
        await page.getByRole('button', { name: '查询原请求', exact: true }).click()
        await page.getByText('新一轮错误：公式间距不符。', { exact: true }).waitFor()
        assert.equal(writes.length, 1, 'transport recovery only queries the original request')
        await page.getByRole('navigation', { name: '学位论文功能' }).getByRole('button', { name: '检测历史', exact: true }).click()
        await page.getByRole('textbox', { name: '搜索检测历史', exact: true }).fill('第一轮')
        await page.getByRole('textbox', { name: '搜索检测历史', exact: true }).press('Enter')
        await page.getByText('共 1 条检测记录', { exact: true }).waitFor()
        await page.locator('.history-table').getByRole('button', { name: '查看结果', exact: true }).click()
        await dialog.getByText('第一轮原始错误：公式编号缺失。', { exact: true }).waitFor()
        assert.equal(await dialog.getByText('新一轮错误：公式间距不符。', { exact: true }).count(), 0)
        await page.keyboard.press('Escape'); await dialog.waitFor({ state: 'hidden' })
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
        assert.equal(await page.getByRole('button', { name: '打开论文助手', exact: true }).isVisible(), true)
        assert.deepEqual(errors, []); assert.deepEqual(unexpected, []); assert.deepEqual(external, [])
        results.push({ width, passed: true, explicit_checks: writes.length, server_reads: reads.length, fixture_only: true })
      } catch (failure) {
        await page.screenshot({ path: path.join(output, `failure-${width}.png`), animations: 'disabled' }); throw failure
      } finally { await context.close() }
    }
  } finally { await browser.close() }
  await fs.writeFile(path.join(output, 'acceptance.json'), JSON.stringify({ results, note: 'Artificial server journal; UI verification only.' }, null, 2))
  console.log(JSON.stringify({ results, output }))
}
main().catch(failure => { console.error(failure); process.exitCode = 1 })

// Real local requests/checker, artificial DOCX, transport loss and explicit artificial timing. No model calls.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const crypto = require('node:crypto')
const { chromium } = require('playwright')
const base = process.env.WORKSPACE_LIVE_BASE, output = process.env.WORKSPACE_LIVE_OUTPUT
if (!base || !output) throw new Error('Use verify_workspace_live.py --check-recovery-only')
const hash = bytes => crypto.createHash('sha256').update(bytes).digest('hex')
async function main() {
  await fs.mkdir(path.join(output, 'screenshots'), { recursive: true })
  await fs.mkdir(path.join(output, 'downloads'), { recursive: true })
  const paper = (await fs.readdir(path.join(output, 'samples'))).find(name => name.endsWith('.docx'))
  const browser = await chromium.launch({ headless: true, channel: 'msedge' }), results = [], errors = [], audit = []
  try {
    for (const width of [1440, 1100, 390, 320]) {
      const context = await browser.newContext({ viewport: { width, height: 1000 }, acceptDownloads: true })
      context.setDefaultTimeout(45000)
      let page = await context.newPage()
      function watchPage(current) {
        current.on('pageerror', error => errors.push(error.message))
        current.on('request', request => { const url = new URL(request.url()); if (url.pathname.startsWith('/api/')) audit.push({ path: url.pathname, method: request.method() }) })
      }
      watchPage(page)
      await context.route('**/*', route => { const url = new URL(route.request().url()); if (!['localhost', '127.0.0.1'].includes(url.hostname)) throw new Error('External request not permitted: ' + url.href); return route.continue() })
      const posts = () => audit.filter(row => row.path === '/api/paper-checks/runs' && row.method === 'POST').length
      const initial = posts()
      let detector = page.getByRole('region', { name: '单篇论文检测', exact: true })
      let first, originalRequest
      try {
        await page.goto(base + '/login', { waitUntil: 'networkidle' })
        await page.getByPlaceholder('请输入用户名', { exact: true }).fill('acceptance_student')
        await page.getByPlaceholder('请输入密码', { exact: true }).fill('acceptance-only-password')
        await page.locator('.login-form').getByRole('button', { name: '登录', exact: true }).click()
        await page.getByRole('textbox', { name: '论文题目', exact: true }).waitFor()
        if (width <= 1080 && await page.getByRole('button', { name: '收起助手', exact: true }).isVisible()) await page.getByRole('button', { name: '收起助手', exact: true }).click()
        await page.getByRole('navigation', { name: '学位论文功能', exact: true }).getByRole('button', { name: '论文检测', exact: true }).click()
        await detector.locator('input[type=file]').setInputFiles(path.join(output, 'samples', paper))
        const title = '人工恢复验收论文' + width
        await detector.getByRole('textbox', { name: '上传论文题目', exact: true }).fill(title)
        const formatDialog = page.getByRole('dialog', { name: '格式检测范围' })
        await detector.getByRole('button', { name: /^格式配置/ }).click()
        await formatDialog.getByText('全选检测范围', { exact: true }).click()
        for (const label of ['标题', '表格']) await formatDialog.getByText(label, { exact: true }).click()
        await formatDialog.getByRole('button', { name: '完成', exact: true }).click()
        const loseResponse = async route => {
          originalRequest = route.request().postDataJSON().request_id
          first = (await (await route.fetch()).json()).data
          await route.abort('failed')
        }
        await page.route('**/api/paper-checks/runs', loseResponse)
        await detector.getByRole('button', { name: '开始格式检测', exact: true }).click()
        await detector.getByText('未收到可靠结果，原请求可能仍在执行。请查询原请求或查看检测历史，不会自动重跑。', { exact: true }).waitFor()
        assert.equal(posts(), initial + 1)
        const stored = await page.evaluate(() => Object.entries(localStorage).filter(([key]) => key.startsWith('thesis-check-recovery:')))
        assert.equal(stored.length, 1)
        assert.deepEqual(Object.keys(JSON.parse(stored[0][1])).sort(), ['createdAt', 'requestId', 'schemaVersion'])
        assert.equal(JSON.parse(stored[0][1]).requestId, originalRequest)
        assert.ok(!stored[0][1].includes(title))
        await page.unroute('**/api/paper-checks/runs', loseResponse)
        const returnUrl = page.url()
        await page.close()
        page = await context.newPage(); watchPage(page)
        detector = page.getByRole('region', { name: '单篇论文检测', exact: true })
        const restored = page.waitForResponse(response => new URL(response.url()).pathname === '/api/paper-checks/requests/' + originalRequest)
        await page.goto(returnUrl, { waitUntil: 'networkidle' })
        if (width <= 1080 && await page.getByRole('button', { name: '收起助手', exact: true }).isVisible()) await page.getByRole('button', { name: '收起助手', exact: true }).click()
        assert.equal((await (await restored).json()).data.requestId, originalRequest)
        await detector.getByRole('region', { name: '本次检测结果', exact: true }).waitFor()
        await detector.locator('.result-identity').getByText(title, { exact: true }).waitFor()
        assert.equal(posts(), initial + 1)
        await detector.locator('.workspace-view').getByText('检测配置', { exact: true }).click()
        assert.match(await detector.getByRole('button', { name: /^格式配置/ }).innerText(), /已选 2 项/)
        await detector.locator('.workspace-view').getByText('本轮结果', { exact: true }).click()
        assert.equal(await detector.locator('.check-recovery').count(), 0)
        assert.equal((await page.evaluate(() => Object.keys(localStorage).filter(key => key.startsWith('thesis-check-recovery:')))).length, 0)
        await page.mouse.move(5, 70)
        await page.screenshot({ path: path.join(output, `screenshots/completed-recovered-${width}.png`), animations: 'disabled' })
        await detector.getByRole('button', { name: '本轮历史详情', exact: true }).click()
        const details = page.locator('.history-result-dialog')
        await details.locator('.format-check-details').waitFor()
        assert.equal(new URL(page.url()).searchParams.get('run'), first.record.id)
        const reportHash = hash(await (await page.request.get(base + first.record.reportUrl)).body())
        for (const [label, suffix] of [['本轮检测报告', 'report.txt'], ['本轮批注文档', 'annotation.docx']]) {
          const pending = page.waitForEvent('download'); await details.getByRole('button', { name: label, exact: true }).click()
          await (await pending).saveAs(path.join(output, `downloads/recovery-${width}-${suffix}`))
        }
        await details.getByRole('button', { name: '准备复检', exact: true }).click()
        await page.locator('.el-message-box').getByRole('button', { name: '继续准备', exact: true }).click()
        await detector.locator('.selected-document').getByText(title, { exact: true }).waitFor()
        const started = page.waitForRequest(request => new URL(request.url()).pathname === '/api/paper-checks/runs' && request.method() === 'POST')
        await detector.getByRole('button', { name: '开始格式检测', exact: true }).click()
        const secondId = (await started).postDataJSON().request_id
        let running = false
        for (let attempt = 0; attempt < 30; attempt++) {
          const response = await page.request.get(base + '/api/paper-checks/requests/' + secondId)
          if (response.ok() && (await response.json()).data.record?.status === 'running') { running = true; break }
          await page.waitForTimeout(60)
        }
        assert.equal(running, true, 'Server must actually have a running journal row before reload')
        await page.reload({ waitUntil: 'networkidle' })
        await detector.getByText('检测请求已登记，尚未取得最终结果。请稍后查询原请求或查看检测历史。', { exact: true }).waitFor()
        assert.equal(posts(), initial + 2)
        assert.equal(await detector.getByRole('button', { name: '开始格式检测', exact: true }).isDisabled(), true)
        await page.mouse.move(5, 70)
        await page.screenshot({ path: path.join(output, `screenshots/running-recovered-${width}.png`), animations: 'disabled' })
        let completed
        for (let attempt = 0; attempt < 70; attempt++) {
          const response = await page.request.get(base + '/api/paper-checks/requests/' + secondId)
          const data = response.ok() ? (await response.json()).data : null
          if (data?.record?.status === 'completed') { completed = data; break }
          await page.waitForTimeout(200)
        }
        assert.ok(completed)
        await detector.getByRole('button', { name: '查询原请求', exact: true }).click()
        await detector.getByRole('region', { name: '本次检测结果', exact: true }).waitFor()
        assert.equal(await detector.locator('.check-recovery').count(), 0)
        assert.equal(posts(), initial + 2)
        assert.notEqual(completed.record.id, first.record.id)
        assert.equal(hash(await (await page.request.get(base + first.record.reportUrl)).body()), reportHash)
        assert.equal((await page.evaluate(() => Object.keys(localStorage).filter(key => key.startsWith('thesis-check-recovery:')))).length, 0)
        results.push({ width, passed: true, response_loss_then_reopen_tab: true, running_then_reload: true,
          read_only_recovery: true, exactly_two_explicit_checks: true, minimal_bookmarks_removed_after_verified_result: true,
          exact_original_scope: true, old_report_unchanged: true, first_run: first.record.id, second_run: completed.record.id })
      } catch (error) { await page.screenshot({ path: path.join(output, `screenshots/failure-${width}.png`), animations: 'disabled' }); throw error }
      finally { await context.close() }
    }
    assert.deepEqual(errors, [])
    assert.equal(audit.filter(row => row.path === '/api/agent/chat' || row.path.endsWith('/advice/generate')).length, 0)
    await fs.writeFile(path.join(output, 'acceptance.json'), JSON.stringify({ passed: true, results, errors, audit, real_http: true,
      real_master_detector: true, artificial_documents: true, artificial_timing: true, paid_model_calls: 0 }, null, 2))
    console.log(JSON.stringify({ passed: true, results, output }))
  } finally { await browser.close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })

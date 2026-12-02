// Artificial server states for page recovery only; no real database, files or models.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const { chromium } = require('playwright')
const { snapshot } = require('./fixtures/paper_check_history.cjs')
const base = process.env.DEGREE_UI_BASE_URL || 'http://127.0.0.1:5180'
const output = path.resolve(__dirname, '../../../backend/temp/check_recovery_ui_20261115')
const prefix = owner => `thesis-check-recovery:v1:${owner}:master_thesis:`
const bookmark = requestId => ({ schemaVersion: 1, requestId, createdAt: '2026-11-15T00:00:00Z' })
const data = { summary: { total_checks: 1, passed_checks: 0, failed_checks: 1 }, results: { Formula: { checks: { '[公式]': { ok: false, messages: ['人工恢复结果：公式编号缺失'] } } } } }
async function main() {
  await fs.mkdir(output, { recursive: true })
  const browser = await chromium.launch({ headless: true, channel: 'msedge' }), results = []
  try {
    for (const width of [1440, 1100, 390, 320]) {
      const context = await browser.newContext({ viewport: { width, height: 1000 } }), page = await context.newPage()
      page.setDefaultTimeout(20000)
      const requests = [], writes = [], errors = [], unexpected = [], states = new Map()
      let slowRelease, slowSeen
      const slowGate = new Promise(resolve => { slowRelease = resolve }), slowStarted = new Promise(resolve => { slowSeen = resolve })
      page.on('pageerror', error => errors.push(error.message))
      await context.addInitScript(() => localStorage.setItem('user', JSON.stringify({ id: 721, username: '恢复验收账号', role: 'student' })))
      await page.route('**/*', async route => {
        const request = route.request(), url = new URL(request.url()), reply = (json, status = 200) => route.fulfill({ json, status })
        if (!['localhost', '127.0.0.1'].includes(url.hostname)) { unexpected.push(url.href); return route.abort() }
        if (!url.pathname.startsWith('/api/')) return route.continue()
        if (request.method() !== 'GET') writes.push(url.pathname)
        if (url.pathname === '/api/writing-requirements/draft') return reply({ success: true, data: { revision: 0, fields: { title: '', discipline: '', direction: '', stage: 'proposal', requirements: '' }, attachment: null, updatedAt: null } })
        if (url.pathname === '/api/knowledge/resources') return reply({ success: true, data: { items: [], total: 0 } })
        if (url.pathname === '/api/agent/conversations') return reply({ success: true, data: { conversations: [], messages: [], paper_tasks: [] } })
        if (url.pathname === '/api/agent/preferences') return reply({ success: true, data: {} })
        if (url.pathname === '/api/agent/current-file') return reply({ success: true, data: { current_file: null } })
        if (url.pathname.startsWith('/api/paper-checks/requests/')) {
          const id = decodeURIComponent(url.pathname.split('/').at(-1)), state = states.get(id)
          requests.push(id)
          if (state === 'slow') { slowSeen(); await slowGate }
          if (!state || state === 'missing') return reply({ success: false, message: '人工：该账号没有此请求' }, 404)
          const run = snapshot({ file_id: 42, kind: 'format', modules: ['Formula'], request_id: id }, data, 1, { title: '人工原请求论文', status: ['running', 'uncertain', 'failed'].includes(state) ? state : 'completed' })
          if (state === 'running') { run.result = null; run.record.hasResult = false }
          if (state === 'failed' || state === 'uncertain') run.result = { success: false, message: '人工执行失败或待核对' }
          if (state === 'wrong') run.requestId = 'different-request-id'
          return reply({ success: true, data: run })
        }
        if (url.pathname === '/api/paper-checks/files') return reply({ success: true, data: { items: [{ id: 42, fileId: 42, title: '仅用于存储失败验收', fileType: 'docx', formatProfile: 'master_thesis', available: true, checkStatus: 'pending', createdAt: null, byteSize: 20 }], total: 1, page: 1, pageSize: 10 } })
        unexpected.push(url.pathname); return reply({ success: false })
      })
      const detector = page.getByRole('region', { name: '单篇论文检测', exact: true }), recovery = detector.getByRole('region', { name: '检测请求恢复', exact: true })
      async function seed(ids, owner = '721') {
        await page.evaluate(({ ids, owner }) => {
          const prefix = `thesis-check-recovery:v1:${owner}:master_thesis:`
          for (const key of Object.keys(localStorage)) if (key.startsWith(prefix)) localStorage.removeItem(key)
          for (const id of ids) localStorage.setItem(prefix + id, JSON.stringify({ schemaVersion: 1, requestId: id, createdAt: '2026-11-15T00:00:00Z' }))
        }, { ids, owner })
        await page.goto(base + '/degree-papers?role=student&view=check', { waitUntil: 'networkidle' })
      }
      async function forget(id, cancel = false) {
        await recovery.getByRole('button', { name: '移除本机恢复记录 ' + id.slice(0, 8), exact: true }).click()
        await page.locator('.el-message-box').getByRole('button', { name: cancel ? '继续核对' : '仅移除本机记录', exact: true }).click()
      }
      try {
        await page.goto(base + '/degree-papers?role=student&view=check', { waitUntil: 'networkidle' })
        if (width <= 1080 && await page.getByRole('button', { name: '收起助手', exact: true }).isVisible()) await page.getByRole('button', { name: '收起助手', exact: true }).click()
        const id = 'running-request-001'; states.set(id, 'running')
        await seed([id])
        await detector.getByText('检测请求已登记，尚未取得最终结果。请稍后查询原请求或查看检测历史。', { exact: true }).waitFor()
        assert.equal(await detector.getByRole('button', { name: '开始格式检测', exact: true }).isDisabled(), true)
        assert.equal(requests.filter(value => value === id).length, 1)
        states.set(id, 'uncertain')
        await recovery.getByRole('button', { name: '查询原请求', exact: true }).click()
        await detector.getByText('原请求执行状态仍待核对，不会自动重跑；可查看原检测轮次或稍后查询。', { exact: true }).waitFor()
        assert.equal(await detector.getByRole('region', { name: '本次检测结果', exact: true }).count(), 0)
        assert.ok(await page.evaluate(key => localStorage.getItem(key), prefix('721') + id))
        states.set(id, 'failed')
        await recovery.getByRole('button', { name: '查询原请求', exact: true }).click()
        await detector.getByText('人工执行失败或待核对', { exact: true }).waitFor()
        assert.equal(await recovery.count(), 0)
        await detector.getByRole('button', { name: '查看原检测轮次', exact: true }).waitFor()
        const one = 'first-request-001', two = 'second-request-002'; states.set(one, 'completed'); states.set(two, 'wrong')
        const before = requests.length
        await seed([one, two])
        await recovery.getByText('2 项', { exact: true }).waitFor()
        assert.equal(requests.length, before, 'Multiple bookmarks must not select one implicitly')
        await recovery.locator('.recovery-row').filter({ hasText: one.slice(0, 8) }).getByRole('button', { name: '查询此请求', exact: true }).click()
        await detector.getByText('人工恢复结果：公式编号缺失', { exact: true }).waitFor()
        await recovery.getByText('1 项', { exact: true }).waitFor()
        await recovery.getByRole('button', { name: '查询原请求', exact: true }).click()
        await detector.getByText('原请求编号未核对一致，未显示其他检测结果。', { exact: true }).waitFor()
        assert.equal(await detector.locator('.selected-document').count(), 0, 'A different pending request must not retain the prior paper selection')
        states.set(two, 'failed')
        await recovery.getByRole('button', { name: '查询原请求', exact: true }).click()
        await detector.getByText('人工执行失败或待核对', { exact: true }).waitFor()
        assert.equal(await recovery.count(), 0)
        const missing = 'missing-request-001'; states.set(missing, 'missing')
        await seed([missing])
        await detector.getByText('暂未找到或无法读取当前账号的原请求，不能据此断定未执行。请稍后查询或核对检测历史。', { exact: true }).waitFor()
        await forget(missing, true); assert.equal(await recovery.count(), 1)
        await forget(missing); await recovery.waitFor({ state: 'hidden' })
        const foreign = 'foreign-request-001'
        await page.evaluate(({ key, value }) => localStorage.setItem(key, value), { key: prefix('722') + foreign, value: JSON.stringify(bookmark(foreign)) })
        await seed([])
        assert.equal(requests.includes(foreign), false)
        assert.equal(await recovery.count(), 0)
        const wrong = 'wrong-request-001'; states.set(wrong, 'wrong')
        await seed([wrong])
        await detector.getByText('原请求编号未核对一致，未显示其他检测结果。', { exact: true }).waitFor()
        assert.equal(await detector.locator('.selected-document').count(), 0)
        await forget(wrong)
        await page.evaluate(key => localStorage.setItem(key, '{invalid'), prefix('721') + 'invalid-key')
        await page.reload({ waitUntil: 'networkidle' })
        await recovery.getByText('1 条本机恢复记录格式异常', { exact: true }).waitFor()
        await recovery.getByRole('button', { name: '清理无效记录', exact: true }).click()
        await page.locator('.el-message-box').getByRole('button', { name: '清理无效记录', exact: true }).click()
        await recovery.waitFor({ state: 'hidden' })
        assert.ok(await page.evaluate(key => localStorage.getItem(key), prefix('722') + foreign))
        if (width === 1440) {
          const slow = 'slow-request-0001'; states.set(slow, 'slow')
          const start = seed([slow]); await slowStarted
          await page.evaluate(() => { localStorage.setItem('user', JSON.stringify({ id: 722, username: '另一个账号', role: 'student' })); dispatchEvent(new StorageEvent('storage', { key: 'user' })) })
          slowRelease(); await start
          await recovery.getByText('登录账号已变化，请刷新页面。', { exact: true }).waitFor()
          assert.equal(await detector.locator('.selected-document').count(), 0)
          assert.equal(await detector.getByRole('region', { name: '本次检测结果', exact: true }).count(), 0)
          await seed([])
        }
        await detector.getByRole('button', { name: '选择已有论文', exact: true }).click()
        await page.getByRole('dialog', { name: '选择已有学位论文' }).getByRole('button', { name: '选择', exact: true }).click()
        await page.evaluate(() => { const original = Storage.prototype.setItem; Storage.prototype.setItem = function(key, value) { if (key.startsWith('thesis-check-recovery:')) throw new DOMException('Artificial quota failure', 'QuotaExceededError'); return original.call(this, key, value) } })
        await detector.getByRole('button', { name: '开始格式检测', exact: true }).click()
        await recovery.getByText('浏览器无法保存恢复记录，本轮未提交检测。请检查浏览器存储并核对检测历史。', { exact: true }).waitFor()
        assert.deepEqual(writes, [])
        assert.deepEqual(errors, []); assert.deepEqual(unexpected, [])
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
        await page.screenshot({ path: path.join(output, `storage-blocked-${width}.png`), animations: 'disabled' })
        results.push({ width, passed: true, running_and_uncertain_retained: true, failed_not_success: true, multiple_not_guessed: true,
          missing_not_assumed_unexecuted: true, owner_isolation: true, wrong_echo_rejected: true, corrupt_cleanup_scoped: true, quota_prevents_submission: true })
      } catch (error) { await page.screenshot({ path: path.join(output, `failure-${width}.png`), animations: 'disabled' }); throw error }
      finally { slowRelease(); await context.close() }
    }
    await fs.writeFile(path.join(output, 'acceptance.json'), JSON.stringify({ results, synthetic_http: true, detector_posts: 0, paid_model_calls: 0 }, null, 2))
    console.log(JSON.stringify({ passed: true, results, output }))
  } finally { await browser.close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })

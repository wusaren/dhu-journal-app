// Hold the POST in flight, lose its response, then recover the saved result by GET.
const assert = require('node:assert/strict')
const { chromium } = require('playwright')
const { snapshot } = require('./fixtures/paper_check_history.cjs')

async function main() {
  const base = process.env.DEGREE_UI_BASE_URL || 'http://127.0.0.1:5173'
  const browser = await chromium.launch({ channel: 'msedge', headless: true })
  let release, posts = 0, recovered = 0, submitted
  const gate = new Promise(resolve => { release = resolve })
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
    await page.addInitScript(() => localStorage.setItem('user', JSON.stringify({ id: 721, username: 'ui-test', role: 'student' })))
    await page.route(url => url.pathname.startsWith('/api/'), async route => {
      const req = route.request(), path = new URL(req.url()).pathname
      const ok = data => route.fulfill({ json: { success: true, data } })
      if (path === '/api/me') return ok({ user: { id: 721, username: 'ui-test', role: 'student' } })
      if (path === '/api/paper-checks/files') return ok({ items: [{ id: 42, fileId: 42, title: '人工测试论文', fileType: 'docx', formatProfile: 'master_thesis', available: true }], total: 1, page: 1, pageSize: 10 })
      if (path === '/api/paper-checks/runs' && req.method() === 'POST') {
        posts++; submitted = req.postDataJSON()
        await gate
        return route.abort('failed')
      }
      if (submitted && path === '/api/paper-checks/requests/' + submitted.request_id) {
        recovered++
        return ok(snapshot(submitted, {
          summary: { total_checks: submitted.modules.length, passed_checks: submitted.modules.length, failed_checks: 0 },
          results: Object.fromEntries(submitted.modules.map(name => [name, { checks: { test: { ok: true, messages: [] } } }])),
        }))
      }
      return ok({ items: [], conversations: [], messages: [], paper_tasks: [], total: 0 })
    })
    await page.goto(base + '/degree-papers?role=student&view=check')
    const detector = page.getByRole('region', { name: '单篇论文检测', exact: true })
    const recovery = detector.getByRole('region', { name: '检测请求恢复' })
    await detector.getByRole('button', { name: '选择已有论文' }).click()
    await page.getByRole('dialog', { name: '选择已有学位论文' }).getByRole('button', { name: '选择', exact: true }).click()
    const sent = page.waitForRequest(r => r.method() === 'POST' && new URL(r.url()).pathname === '/api/paper-checks/runs')
    await detector.getByRole('button', { name: '开始格式检测' }).click()
    const id = (await sent).postDataJSON().request_id
    await detector.getByRole('button', { name: '正在检测' }).waitFor()
    assert.equal(await recovery.count(), 0)
    assert.ok(await page.evaluate(id => Object.keys(localStorage).some(key => key.endsWith(':' + id)), id))
    release()
    await recovery.getByRole('button', { name: '查询原请求' }).click()
    await detector.getByRole('region', { name: '本次检测结果' }).waitFor()
    assert.equal(await recovery.count(), 0)
    assert.equal(await page.evaluate(id => Object.keys(localStorage).some(key => key.endsWith(':' + id)), id), false)
    assert.deepEqual([posts, recovered], [1, 1])
    console.log('PASS: no recovery prompt while running; lost response recovered by GET, without resubmission.')
  } finally { release(); await browser.close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })

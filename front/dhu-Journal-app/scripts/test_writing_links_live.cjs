// Real local checks, artificial documents and pre-seeded signed advice snapshots. No model calls.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const crypto = require('node:crypto')
const { chromium } = require('playwright')
const base = process.env.WORKSPACE_LIVE_BASE, output = process.env.WORKSPACE_LIVE_OUTPUT
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(base || '') || !output) throw new Error('Use verify_workspace_live.py --writing-links-only')
const hash = bytes => crypto.createHash('sha256').update(bytes).digest('hex')
async function main() {
  const fixtures = JSON.parse(await fs.readFile(path.join(output, 'writing_link_fixtures.json'), 'utf8'))
  await fs.mkdir(path.join(output, 'screenshots'), { recursive: true })
  await fs.mkdir(path.join(output, 'downloads'), { recursive: true })
  const paper = (await fs.readdir(path.join(output, 'samples'))).filter(name => name.endsWith('.docx')).sort()[0]
  const browser = await chromium.launch({ headless: true, channel: 'msedge' })
  const results = [], errors = [], external = [], audit = []
  async function login(page, username) {
    await page.goto(base + '/login', { waitUntil: 'networkidle' })
    await page.getByPlaceholder('请输入用户名', { exact: true }).fill(username)
    await page.getByPlaceholder('请输入密码', { exact: true }).fill('acceptance-only-password')
    await page.locator('.login-form').getByRole('button', { name: '登录', exact: true }).click()
    await page.waitForURL(url => url.pathname !== '/login')
  }
  try {
    for (const { width, advice } of fixtures) {
      const context = await browser.newContext({ viewport: { width, height: 1000 }, acceptDownloads: true }), page = await context.newPage()
      page.setDefaultTimeout(45000)
      page.on('pageerror', error => errors.push(error.message))
      page.on('response', response => { const url = new URL(response.url()); if (url.pathname.startsWith('/api/')) audit.push({ path: url.pathname, method: response.request().method(), status: response.status() }) })
      await context.route('**/*', route => { const url = new URL(route.request().url()); if (!['localhost', '127.0.0.1'].includes(url.hostname)) { external.push(url.href); return route.abort() }; return route.continue() })
      const detector = page.getByRole('region', { name: '单篇论文检测', exact: true }), history = page.locator('.writing-advice-history'), details = page.locator('.history-result-dialog')
      const checkCount = () => audit.filter(row => row.path === '/api/paper-checks/runs' && row.method === 'POST').length
      const initialCount = checkCount()
      async function run() {
        const pending = page.waitForResponse(response => new URL(response.url()).pathname === '/api/paper-checks/runs' && response.request().method() === 'POST')
        await detector.getByRole('button', { name: '开始格式检测', exact: true }).click()
        const response = await pending, data = await response.json()
        return { status: response.status(), ...data }
      }
      async function screenshot(name, target) {
        await page.waitForFunction(() => !document.querySelector('.el-message'), null, { timeout: 10000 })
        await target.evaluate(element => element.scrollIntoView({ block: 'center' }))
        await page.mouse.move(5, 70); await page.waitForTimeout(200)
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
        await page.screenshot({ path: path.join(output, `screenshots/${name}-${width}.png`), animations: 'disabled' })
      }
      try {
        await login(page, 'acceptance_student')
        await page.getByRole('heading', { name: '写作需求', exact: true }).waitFor()
        if (width <= 1080 && await page.getByRole('button', { name: '收起助手', exact: true }).isVisible()) await page.getByRole('button', { name: '收起助手', exact: true }).click()
        const draft = (await (await page.request.get(base + '/api/writing-requirements/draft')).json()).data
        const currentFields = { title: '当前独立草稿' + width, discipline: '计算机技术', direction: '不同方向', requirements: '这份当前草稿不应被历史建议覆盖。' }
        assert.equal((await (await page.request.put(base + '/api/writing-requirements/draft', { data: { revision: draft.revision, fields: currentFields } })).json()).success, true)
        await page.reload({ waitUntil: 'networkidle' })
        await page.getByRole('textbox', { name: '论文题目或研究主题', exact: true }).waitFor()
        assert.equal(await page.getByRole('textbox', { name: '论文题目或研究主题', exact: true }).inputValue(), currentFields.title)
        await page.getByRole('button', { name: '建议历史', exact: true }).click()
        await history.locator('.history-title').getByText(advice.fields.title, { exact: true }).click()
        await history.getByRole('tab', { name: '关联检测', exact: true }).click()
        await history.locator('.checks-empty:visible').getByText('暂无关联检测', { exact: true }).waitFor()
        await history.getByRole('button', { name: '用于论文检测', exact: true }).click()
        await detector.locator('.writing-origin-summary').getByText(advice.fields.title, { exact: true }).waitFor()
        assert.equal(checkCount(), initialCount)
        assert.equal(await detector.locator('.selected-document').count(), 0)
        assert.equal(await detector.getByRole('checkbox', { name: '将此建议关联到本次检测', exact: true }).isDisabled(), true)
        await detector.locator('input[type=file]').setInputFiles(path.join(output, 'samples', paper))
        const actualTitle = '实际待检论文' + width
        await detector.getByRole('textbox', { name: '上传论文题目', exact: true }).fill(actualTitle)
        if (await detector.getByRole('button', { name: /^格式配置/ }).getAttribute('aria-expanded') !== 'true') await detector.getByRole('button', { name: /^格式配置/ }).click()
        await detector.getByText('全选检测范围', { exact: true }).click()
        for (const label of ['标题', '表格']) await detector.locator('.module-name').getByText(label, { exact: true }).click()
        const checkbox = detector.getByRole('checkbox', { name: '将此建议关联到本次检测', exact: true })
        assert.equal(await checkbox.isChecked(), false)
        const independent = await run()
        assert.equal(independent.success, true); assert.equal(independent.data.record.writingOrigin, null)
        const filteredPath = base + '/api/paper-checks/runs?writing_advice_id=' + advice.id
        assert.equal((await (await page.request.get(filteredPath)).json()).data.total, 0)
        await detector.locator('.writing-link-confirm').click(); assert.equal(await checkbox.isChecked(), true)
        const linked = await run(), row = linked.data.record
        assert.equal(linked.success, true); assert.equal(row.title, actualTitle)
        assert.deepEqual(row.modules.slice().sort(), ['Table', 'Title'])
        assert.deepEqual(row.writingOrigin.fields, advice.fields); assert.equal(row.writingOrigin.adviceId, advice.id)
        assert.equal(row.fileId, independent.data.record.fileId)
        await detector.getByRole('button', { name: '本轮历史详情', exact: true }).click()
        await details.locator('.writing-origin-summary').waitFor()
        await page.reload({ waitUntil: 'networkidle' })
        await details.locator('.writing-origin-summary').getByText(advice.fields.title, { exact: true }).waitFor()
        assert.equal(new URL(page.url()).searchParams.get('run'), row.id)
        await details.locator('.writing-origin-summary summary').click()
        await details.locator('.writing-origin-summary').getByText(advice.fields.requirements, { exact: true }).waitFor()
        await screenshot('linked-detection', details.locator('.writing-origin-summary'))
        for (const [label, suffix] of [['本轮检测报告', 'report.txt'], ['本轮批注文档', 'annotation.docx']]) {
          const pending = page.waitForEvent('download'); await details.getByRole('button', { name: label, exact: true }).click()
          await (await pending).saveAs(path.join(output, `downloads/linked-${width}-${suffix}`))
        }
        const reportHash = hash(await (await page.request.get(base + row.reportUrl)).body())
        await details.getByRole('button', { name: '查看原建议', exact: true }).click()
        await history.locator('.saved-advice-detail h2').getByText(advice.fields.title, { exact: true }).waitFor()
        assert.equal(await page.getByRole('textbox', { name: '论文题目或研究主题', exact: true }).inputValue(), currentFields.title)
        await history.getByRole('tab', { name: '关联检测', exact: true }).click()
        await history.getByText('1 条关联检测', { exact: true }).waitFor()
        assert.ok((await history.locator('.advice-checks').innerText()).includes(actualTitle))
        await screenshot('advice-linked-rounds', history.locator('.advice-checks'))
        await history.getByRole('button', { name: '查看本轮', exact: true }).click()
        await details.locator('.writing-origin-summary').waitFor()
        assert.equal(new URL(page.url()).searchParams.get('run'), row.id)
        await details.getByRole('button', { name: '准备复检', exact: true }).click()
        await detector.locator('.selected-document').getByText(actualTitle, { exact: true }).waitFor()
        assert.equal(await checkbox.isChecked(), false, 'A recheck requires fresh link confirmation')
        assert.equal(checkCount(), initialCount + 2)
        const foreign = await browser.newContext(), otherPage = await foreign.newPage()
        try {
          await login(otherPage, 'acceptance_secretary')
          assert.equal((await (await foreign.request.get(filteredPath)).json()).data.total, 0)
          assert.equal((await foreign.request.get(base + '/api/paper-checks/runs/' + row.id)).status(), 404)
          const rejection = await foreign.request.post(base + '/api/paper-checks/runs', { data: { request_id: 'foreign-source-' + width, file_id: row.fileId, kind: 'format', format_profile: 'master_thesis', modules: ['Title'], writing_advice_id: advice.id } })
          assert.equal(rejection.status(), 409); assert.equal((await rejection.json()).data.accepted, false)
        } finally { await foreign.close() }
        assert.equal((await page.request.delete(base + '/api/writing-requirements/advice/history/' + advice.id)).status(), 200)
        await detector.locator('.writing-link-confirm').click(); assert.equal(await checkbox.isChecked(), true)
        const rejected = await run()
        assert.equal(rejected.status, 409); assert.equal(rejected.data.accepted, false)
        await detector.getByText('写作建议已删除、不可用或不属于当前账号；本轮未启动检测，请重新选择或取消关联。', { exact: true }).waitFor()
        assert.equal(await detector.getByRole('button', { name: '查询原请求', exact: true }).count(), 0)
        await detector.locator('.writing-link-confirm').click(); assert.equal(await checkbox.isChecked(), false)
        const retry = await run()
        assert.equal(retry.success, true); assert.equal(retry.data.record.writingOrigin, null)
        assert.equal(hash(await (await page.request.get(base + row.reportUrl)).body()), reportHash)
        await page.goto(base + '/degree-papers?role=student&view=history&run=' + row.id, { waitUntil: 'networkidle' })
        await details.locator('.writing-origin-summary').getByText(advice.fields.title, { exact: true }).waitFor()
        await details.getByRole('button', { name: '查看原建议', exact: true }).click()
        await history.getByText('建议历史不存在或不属于当前账号。', { exact: true }).waitFor()
        assert.equal(await history.locator('.saved-advice-detail').count(), 0)
        assert.deepEqual((await (await page.request.get(base + '/api/writing-requirements/draft')).json()).data.fields, currentFields)
        results.push({ width, explicit_confirmation_only: true, separate_paper_and_topic: true, source_snapshot_immutable: true,
          bidirectional_history: true, reload_same_round: true, recheck_needs_confirmation: true, foreign_source_rejected: true,
          deleted_source_rejected_before_execution: true, prior_snapshot_survives: true, draft_unchanged: true, linked_run: row.id })
      } catch (error) { await page.screenshot({ path: path.join(output, `screenshots/failure-${width}.png`), animations: 'disabled' }); throw error }
      finally { await context.close() }
    }
    assert.deepEqual(errors, []); assert.deepEqual(external, [])
    assert.equal(audit.filter(row => row.path === '/api/agent/chat' || row.path.endsWith('/advice/generate')).length, 0)
    await fs.writeFile(path.join(output, 'acceptance.json'), JSON.stringify({ passed: true, results, errors, external, audit,
      real_http: true, real_scoped_detector: true, artificial_saved_advice: true, actual_model_generation: false, paid_model_calls: 0 }, null, 2))
    console.log(JSON.stringify({ passed: true, results, output }))
  } finally { await browser.close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })

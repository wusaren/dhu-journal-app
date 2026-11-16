// Real login, grants, check rounds and downloads. Artificial documents; no cloud model.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const crypto = require('node:crypto')
const { chromium } = require('playwright')
const base = process.env.WORKSPACE_LIVE_BASE, output = process.env.WORKSPACE_LIVE_OUTPUT
if (!base || !output) throw new Error('Use verify_workspace_live.py --supervision-only')
const hash = bytes => crypto.createHash('sha256').update(bytes).digest('hex')

async function main() {
  await fs.mkdir(path.join(output, 'screenshots'), { recursive: true })
  await fs.mkdir(path.join(output, 'downloads'), { recursive: true })
  const paper = (await fs.readdir(path.join(output, 'samples'))).find(name => name.endsWith('.docx'))
  const browser = await chromium.launch({ headless: true, channel: 'msedge' })
  const results = [], errors = [], audit = []
  function observe(page) {
    page.on('pageerror', error => errors.push(error.message))
    page.on('request', request => {
      const url = new URL(request.url())
      if (url.pathname.startsWith('/api/')) audit.push({ path: url.pathname, method: request.method() })
    })
  }
  async function login(page, username) {
    observe(page)
    await page.goto(base + '/login', { waitUntil: 'networkidle' })
    await page.getByPlaceholder('请输入用户名', { exact: true }).fill(username)
    await page.getByPlaceholder('请输入密码', { exact: true }).fill('acceptance-only-password')
    await page.locator('.login-form').getByRole('button', { name: '登录', exact: true }).click()
    await page.getByRole('heading', { name: '写作需求', exact: true }).waitFor()
  }
  async function compact(page) {
    const collapse = page.getByRole('button', { name: '收起助手', exact: true })
    if (await collapse.isVisible()) await collapse.click()
  }
  try {
    for (const width of [1440, 1100, 390, 320]) {
      const studentContext = await browser.newContext({ viewport: { width, height: 1000 }, acceptDownloads: true })
      const advisorContext = await browser.newContext({ viewport: { width, height: 1000 }, acceptDownloads: true })
      const strangerContext = await browser.newContext()
      const contexts = [studentContext, advisorContext, strangerContext]
      for (const context of contexts) {
        context.setDefaultTimeout(45000)
        await context.route('**/*', route => {
          const url = new URL(route.request().url())
          if (!['localhost', '127.0.0.1'].includes(url.hostname)) throw new Error('External request forbidden')
          return route.continue()
        })
      }
      const student = await studentContext.newPage(), advisor = await advisorContext.newPage()
      try {
        await login(student, 'acceptance_student')
        await login(advisor, 'acceptance_supervisor')
        await compact(student); await compact(advisor)
        await strangerContext.request.post(base + '/api/login', { data: { username: 'acceptance_secretary', password: 'acceptance-only-password' } })
        assert.equal((await (await advisor.request.get(base + '/api/supervision/students')).json()).data.total, 0)

        await student.goto(base + '/degree-papers?role=student&view=check', { waitUntil: 'networkidle' })
        const detector = student.getByRole('region', { name: '单篇论文检测', exact: true })
        await detector.locator('input[type=file]').setInputFiles(path.join(output, 'samples', paper))
        const title = '人工师生历史论文' + width
        await detector.getByRole('textbox', { name: '上传论文题目', exact: true }).fill(title)
        await detector.getByText('全部模块', { exact: true }).click()
        for (const name of ['标题', '表格']) await detector.locator('.module-name').getByText(name, { exact: true }).click()
        const firstResponse = student.waitForResponse(r => new URL(r.url()).pathname === '/api/paper-checks/runs' && r.request().method() === 'POST')
        await detector.getByRole('button', { name: '开始格式检测', exact: true }).click()
        const first = (await (await firstResponse).json()).data.record
        await detector.getByRole('region', { name: '本次检测结果', exact: true }).waitFor()
        const originalHash = hash(await (await student.request.get(base + first.reportUrl)).body())

        await student.goto(base + '/personality-center', { waitUntil: 'networkidle' })
        const settings = student.getByRole('region', { name: '师生关联', exact: true })
        await settings.getByText('尚未关联', { exact: true }).waitFor()
        await settings.getByRole('textbox', { name: '导师账号', exact: true }).fill('acceptance_supervisor')
        assert.equal(await settings.getByRole('button', { name: '确认关联', exact: true }).isDisabled(), true)
        await settings.locator('.sharing-consent').click()
        const linkedResponse = student.waitForResponse(r => new URL(r.url()).pathname === '/api/supervision/advisor' && r.request().method() === 'PUT')
        await settings.getByRole('button', { name: '确认关联', exact: true }).click()
        assert.equal((await linkedResponse).status(), 200)
        await settings.locator('.current-advisor strong').getByText('acceptance_supervisor', { exact: true }).waitFor()
        await student.screenshot({ path: path.join(output, `screenshots/student-advisor-${width}.png`), fullPage: true, animations: 'disabled' })
        assert.equal(await student.evaluate(() => document.documentElement.scrollWidth > innerWidth + 2), false, 'Personal center must fit the viewport')

        await advisor.goto(base + '/degree-papers?role=supervisor&view=students', { waitUntil: 'networkidle' })
        await advisor.getByText('acceptance_student', { exact: true }).waitFor()
        await advisor.screenshot({ path: path.join(output, `screenshots/advisor-students-${width}.png`), animations: 'disabled' })
        await advisor.getByRole('button', { name: '查看检测记录', exact: true }).click()
        const history = advisor.getByRole('region', { name: '学生检测历史', exact: true })
        await history.getByRole('textbox', { name: '搜索检测历史', exact: true }).fill(title)
        await history.getByRole('button', { name: '查询', exact: true }).click()
        await history.getByText(title, { exact: true }).waitFor()
        assert.equal(await history.getByRole('button', { name: '新建检测', exact: true }).count(), 0)
        await history.getByRole('row').filter({ hasText: title }).getByRole('button', { name: '查看结果', exact: true }).click()
        const details = advisor.locator('.history-result-dialog:visible')
        await details.locator('.format-check-details').waitFor()
        assert.equal(await details.getByRole('button', { name: '准备复检', exact: true }).count(), 0)
        assert.equal(await details.locator('.writing-origin').count(), 0)
        await advisor.screenshot({ path: path.join(output, `screenshots/advisor-result-${width}.png`), animations: 'disabled' })
        for (const [label, suffix] of [['本轮检测报告', 'report.txt'], ['本轮批注文档', 'annotation.docx']]) {
          const download = advisor.waitForEvent('download')
          await details.getByRole('button', { name: label, exact: true }).click()
          await (await download).saveAs(path.join(output, `downloads/supervision-${width}-${suffix}`))
        }
        // The actual student ID comes from the authorized list, not a demo assumption.
        const authorized = (await (await advisor.request.get(base + '/api/supervision/students')).json()).data.items
        assert.equal(authorized.length, 1)
        const roundUrl = `/api/supervision/students/${authorized[0].id}/runs/${first.id}`
        const shared = (await (await advisor.request.get(base + roundUrl)).json()).data
        assert.equal(shared.record.id, first.id)
        assert.equal(hash(await fs.readFile(path.join(output, `downloads/supervision-${width}-report.txt`))), originalHash)
        assert.equal((await strangerContext.request.get(base + roundUrl)).status(), 404)
        assert.equal((await advisor.request.get(base + '/api/paper-checks/runs/' + first.id)).status(), 404)
        await details.getByRole('button', { name: '关闭', exact: true }).click()

        await student.goto(base + '/degree-papers?role=student&view=history&run=' + first.id, { waitUntil: 'networkidle' })
        const ownDetail = student.locator('.history-result-dialog:visible')
        await ownDetail.getByRole('button', { name: '准备复检', exact: true }).click()
        await detector.getByRole('button', { name: '开始格式检测', exact: true }).waitFor()
        const secondResponse = student.waitForResponse(r => new URL(r.url()).pathname === '/api/paper-checks/runs' && r.request().method() === 'POST')
        await detector.getByRole('button', { name: '开始格式检测', exact: true }).click()
        const second = (await (await secondResponse).json()).data.record
        assert.notEqual(first.id, second.id)
        const refreshed = (await (await advisor.request.get(base + `/api/supervision/students/${authorized[0].id}/runs?q=${encodeURIComponent(title)}`)).json()).data
        assert.deepEqual(new Set(refreshed.items.map(r => r.id)), new Set([first.id, second.id]))
        assert.equal(hash(await (await advisor.request.get(base + shared.record.reportUrl)).body()), originalHash)

        await student.goto(base + '/personality-center', { waitUntil: 'networkidle' })
        await settings.getByRole('button', { name: '解除关联', exact: true }).click()
        await student.locator('.el-message-box').getByRole('button', { name: '确认解除', exact: true }).click()
        await settings.getByText('尚未关联', { exact: true }).waitFor()
        for (const resource of [roundUrl, shared.record.reportUrl, shared.record.annotatedUrl]) {
          assert.equal((await advisor.request.get(base + resource)).status(), 404)
        }
        assert.equal((await student.request.get(base + '/api/paper-checks/runs/' + first.id)).status(), 200)
        await history.getByRole('button', { name: '刷新检测历史', exact: true }).click()
        await history.getByText('学生未关联、关联已解除或账号不可用。', { exact: true }).waitFor()
        assert.equal(await history.getByText(title, { exact: true }).count(), 0)
        await advisor.screenshot({ path: path.join(output, `screenshots/advisor-revoked-${width}.png`), animations: 'disabled' })
        const overflow = await advisor.evaluate(() => document.documentElement.scrollWidth > innerWidth + 2)
        assert.equal(overflow, false, 'Advisor page must fit the viewport')
        results.push({ width, passed: true, explicit_consent: true, exact_original_round: true,
          read_only: true, old_and_new_history: true, revoked_downloads: true, original_owner_retains_history: true })
      } catch (error) {
        await advisor.screenshot({ path: path.join(output, `screenshots/failure-advisor-${width}.png`), fullPage: true }).catch(() => {})
        await student.screenshot({ path: path.join(output, `screenshots/failure-student-${width}.png`), fullPage: true }).catch(() => {})
        throw error
      } finally { for (const context of contexts) await context.close() }
    }
    assert.deepEqual(errors, [])
    const posts = audit.filter(r => r.path === '/api/paper-checks/runs' && r.method === 'POST')
    assert.equal(posts.length, 8, 'Only two explicit student checks per viewport; advisor reads never start checks')
    await fs.writeFile(path.join(output, 'acceptance.json'), JSON.stringify({ passed: true, results, errors, audit,
      real_http: true, real_master_detector: true, artificial_documents: true, paid_model_calls: 0 }, null, 2))
    console.log(JSON.stringify({ passed: true, widths: results.map(r => r.width) }))
  } finally { await browser.close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })

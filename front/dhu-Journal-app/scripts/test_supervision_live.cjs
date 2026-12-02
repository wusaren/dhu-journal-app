const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const { chromium } = require('playwright')

const base = process.env.WORKSPACE_LIVE_BASE, output = process.env.WORKSPACE_LIVE_OUTPUT
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(base || '') || !output) throw new Error('Use verify_workspace_live.py --supervision-only')
const advisorPath = '/degree-papers?role=supervisor&view=students'
const lookupPath = '/api/supervision/student-lookup'

async function main() {
  const health = await fetch(base + '/acceptance/workspace-health').then(reply => reply.json())
  assert.equal(health.mode, 'isolated_real_workspace')
  const sample = (await fs.readdir(path.join(output, 'samples'))).find(name => name.endsWith('.docx'))
  const browser = await chromium.launch({ headless: true, channel: 'msedge' })
  const errors = [], checkPosts = []
  const post = (page, route) => page.waitForResponse(r => new URL(r.url()).pathname === route && r.request().method() === 'POST')

  async function login(username, width) {
    const context = await browser.newContext({ viewport: { width, height: 950 }, acceptDownloads: true })
    const page = await context.newPage(); page.setDefaultTimeout(30000)
    page.on('pageerror', error => errors.push(error.message))
    page.on('request', req => {
      if (req.method() === 'POST' && new URL(req.url()).pathname === '/api/paper-checks/runs') checkPosts.push(username)
    })
    await page.route('**/*', route => ['127.0.0.1', 'localhost'].includes(new URL(route.request().url()).hostname) ? route.continue() : route.abort())
    await page.goto(base + '/login')
    await page.getByPlaceholder('请输入用户名', { exact: true }).fill(username)
    await page.getByPlaceholder('请输入密码', { exact: true }).fill('acceptance-only-password')
    await page.locator('.login-form').getByRole('button', { name: '登录', exact: true }).click()
    await page.getByRole('heading', { name: '写作需求', exact: true }).waitFor()
    return page
  }

  async function lookup(page, username) {
    await page.getByRole('textbox', { name: '学生账号', exact: true }).fill(username)
    const response = post(page, lookupPath)
    await page.getByRole('button', { name: '查询', exact: true }).click()
    return response
  }

  try {
    const student = await login('acceptance_student', 1440)
    await student.goto(base + '/degree-papers?role=student&view=check')
    const detector = student.getByRole('region', { name: '单篇论文检测', exact: true })
    await detector.locator('input[type=file]').setInputFiles(path.join(output, 'samples', sample))
    const title = '人工论文检测样稿'
    await detector.getByRole('textbox', { name: '上传论文题目', exact: true }).fill(title)
    const formatCheck = post(student, '/api/paper-checks/runs')
    await detector.getByRole('button', { name: '开始格式检测', exact: true }).click()
    const format = (await (await formatCheck).json()).data.record
    await detector.getByRole('heading', { name: '格式检测结果', exact: true }).waitFor()
    await detector.locator('.check-modes').getByText('格式检测', { exact: true }).click()
    await detector.locator('.check-modes').getByText('术语检测', { exact: true }).click()
    const termCheck = post(student, '/api/paper-checks/runs')
    await detector.getByRole('button', { name: '开始术语检测', exact: true }).click()
    const term = (await (await termCheck).json()).data.record
    assert.equal(format.kind, 'format'); assert.equal(term.kind, 'terms')
    const original = await student.request.get(base + format.reportUrl)
    assert.equal(original.status(), 200)
    await student.goto(base + advisorPath)
    assert.equal((await lookup(student, 'acceptance_student')).status(), 403)
    await student.getByText('仅导师账号可按学生账号查询检测历史。', { exact: true }).waitFor()

    for (const width of [1440, 390]) {
      const teacher = await login('acceptance_supervisor', width)
      await teacher.goto(base + advisorPath)
      const collapse = teacher.getByRole('button', { name: '收起助手', exact: true })
      if (await collapse.isVisible()) await collapse.click()
      assert.equal(await teacher.getByRole('button', { name: '查询', exact: true }).isDisabled(), true)
      assert.equal((await lookup(teacher, 'acceptance_stu')).status(), 404)
      await teacher.getByText('未找到可查询的学生账号，请核对账号。', { exact: true }).waitFor()
      const match = await lookup(teacher, 'acceptance_student')
      assert.equal(match.status(), 200)
      const { id, summary } = (await match.json()).data
      assert.deepEqual([summary.runCount, summary.formatRunCount, summary.termRunCount], [2, 1, 1])
      const result = teacher.getByRole('article', { name: '学生查询结果' })
      await result.getByText('acceptance_student', { exact: true }).waitFor()
      assert.equal(await teacher.evaluate(() => document.documentElement.scrollWidth > innerWidth + 2), false)
      await teacher.screenshot({ path: path.join(output, `advisor-${width}.png`), animations: 'disabled' })
      await result.getByRole('button', { name: '查看检测记录', exact: true }).click()
      const history = teacher.getByRole('region', { name: '学生检测历史', exact: true })
      await history.getByText(title, { exact: true }).first().waitFor()
      assert.equal(await history.getByRole('button', { name: '新建检测', exact: true }).count(), 0)
      const round = `${base}/api/supervision/students/${id}/runs/${format.id}`
      const { record, result: saved } = (await (await teacher.request.get(round)).json()).data
      assert.equal(record.id, format.id); assert.equal(saved.success, true)
      assert.ok(record.reportUrl && record.annotatedUrl, 'Use the project backend environment with python-docx comment support')
      assert.equal((await teacher.request.get(`${base}/api/supervision/students/${id}/runs/${term.id}`)).status(), 200)
      assert.equal((await student.request.get(base + record.reportUrl)).status(), 404)
      const report = await teacher.request.get(base + record.reportUrl)
      assert.equal(report.status(), 200); assert.deepEqual(await report.body(), await original.body())
      assert.equal((await teacher.request.get(base + record.annotatedUrl)).status(), 200)
      await teacher.getByRole('button', { name: '返回查询', exact: true }).click()
      await result.getByRole('button', { name: '查看最近格式', exact: true }).click()
      const detail = teacher.locator('.history-result-dialog:visible')
      await detail.locator('.format-check-details').waitFor()
      assert.equal(await detail.getByRole('button', { name: '准备复检', exact: true }).count(), 0)
      await teacher.context().close()
    }

    for (const width of [1440, 390]) {
      const secretary = await login('acceptance_secretary', width)
      const collapse = secretary.getByRole('button', { name: '收起助手', exact: true })
      if (await collapse.isVisible()) await collapse.click()
      await secretary.getByRole('tab', { name: '教务秘书', exact: true }).click()
      const modules = secretary.locator('.batch-modules')
      const termCard = modules.locator('label').filter({ hasText: '术语检测' })
      const termCheck = modules.getByRole('checkbox', { name: '批量术语检测', exact: true })
      const formatCard = modules.locator('label').filter({ hasText: '公式' })
      assert.equal(await termCheck.isChecked(), false)
      const styling = node => { const s = getComputedStyle(node); return [s.borderWidth, s.borderRadius, s.padding] }
      assert.deepEqual(await termCard.evaluate(styling), await formatCard.evaluate(styling))
      await secretary.getByText('全选检测范围', { exact: true }).click()
      assert.equal(await termCheck.isChecked(), true)
      assert.equal(await modules.locator('input:not(:checked)').count(), 0)
      await secretary.getByText('全选检测范围', { exact: true }).click()
      assert.equal(await modules.locator('input:checked').count(), 0)
      await termCard.click()
      assert.equal(await termCheck.isChecked(), true)
      assert.equal(await secretary.getByText('格式审核阈值', { exact: true }).isVisible(), false)
      assert.equal(await secretary.evaluate(() => document.documentElement.scrollWidth > innerWidth + 2), false)
      await secretary.screenshot({ path: path.join(output, `batch-${width}.png`), animations: 'disabled' })
      await secretary.context().close()
    }
    assert.deepEqual(checkPosts, ['acceptance_student'])
    assert.deepEqual(errors, [])
  } finally { await browser.close() }
}

main().catch(error => { console.error(error); process.exitCode = 1 })

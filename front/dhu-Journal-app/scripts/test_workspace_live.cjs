// Real local HTTP. No fulfill/mocked API replies or scripted detector/model results.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const crypto = require('node:crypto')
const { chromium } = require('playwright')
const base = process.env.WORKSPACE_LIVE_BASE, output = process.env.WORKSPACE_LIVE_OUTPUT
const digest = bytes => crypto.createHash('sha256').update(bytes).digest('hex')
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(base || '') || !output) throw new Error('Explicit isolated server/output required')
async function main() {
  await fs.mkdir(path.join(output, 'downloads'), { recursive: true })
  await fs.mkdir(path.join(output, 'screenshots'), { recursive: true })
  const samples = (await fs.readdir(path.join(output, 'samples'))).filter(name => name.endsWith('.docx')).sort().map(name => path.join(output, 'samples', name))
  assert.equal(samples.length, 2)
  const browser = await chromium.launch({ headless: true, channel: 'msedge' })
  const audit = [], errors = [], external = [], batches = [], evidence = { real_http: true, mock_responses: false, paid_models: false, production_ready: false }
  const setup = async username => {
    const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, acceptDownloads: true })
    const page = await context.newPage()
    page.setDefaultTimeout(120000)
    page.on('pageerror', error => errors.push(error.message))
    await page.route('**/*', route => {
      const host = new URL(route.request().url()).hostname
      if (!['127.0.0.1', 'localhost'].includes(host)) { external.push(route.request().url()); return route.abort() }
      return route.continue()
    })
    page.on('response', response => {
      const url = new URL(response.url())
      if (url.pathname.startsWith('/api/')) audit.push({ method: response.request().method(), path: url.pathname, status: response.status() })
    })
    const health = await page.request.get(base + '/acceptance/workspace-health')
    assert.equal((await health.json()).mode, 'isolated_real_workspace')
    await page.goto(base + '/login', { waitUntil: 'networkidle' })
    await page.getByPlaceholder('请输入用户名', { exact: true }).fill(username)
    await page.getByPlaceholder('请输入密码', { exact: true }).fill('acceptance-only-password')
    await page.locator('.login-form').getByRole('button', { name: '登录', exact: true }).click()
    await page.getByRole('textbox', { name: '论文题目', exact: true }).waitFor()
    return { context, page }
  }
  const download = async (page, button, filename) => {
    const pending = page.waitForEvent('download')
    await button.click()
    const artifact = await pending
    assert.equal(await artifact.failure(), null)
    const target = path.join(output, 'downloads', filename)
    await artifact.saveAs(target)
    assert.ok((await fs.stat(target)).size > 100)
    return target
  }
  try {
    const student = await setup('acceptance_student'), page = student.page
    await page.getByRole('navigation', { name: '学位论文功能' }).getByRole('button', { name: '论文检测', exact: true }).click()
    await page.locator('.thesis-detector input[type=file]').setInputFiles(samples[0])
    await page.getByRole('textbox', { name: '上传论文题目', exact: true }).fill('人工联调论文A')
    const firstResponse = page.waitForResponse(response => new URL(response.url()).pathname === '/api/paper-checks/runs' && response.request().method() === 'POST')
    await page.getByRole('button', { name: '开始格式检测', exact: true }).click()
    const first = await (await firstResponse).json()
    assert.equal(first.success, true, first.message)
    assert.ok(first.data.record.reportUrl && first.data.record.annotatedUrl, JSON.stringify(first.data.result?.data?.annotation_warning))
    assert.ok(first.data.result.data.summary.total_checks > 0)
    evidence.single = { run: first.data.record.id, file_id: first.data.record.fileId, status: first.data.record.status,
      summary: first.data.result.data.summary, annotation_info: first.data.result.data.annotation_info }
    await page.getByRole('heading', { name: '本次检测结果', exact: true }).waitFor()
    await page.locator('.detector-result').scrollIntoViewIfNeeded()
    await page.screenshot({ path: path.join(output, 'screenshots/01-single-result.png'), animations: 'disabled' })
    await page.getByRole('navigation', { name: '学位论文功能' }).getByRole('button', { name: '检测历史', exact: true }).click()
    await page.locator('.history-table').getByText('人工联调论文A', { exact: true }).waitFor()
    await page.locator('.history-table').getByRole('button', { name: '查看结果', exact: true }).click()
    const detail = page.locator('.history-result-dialog')
    await detail.locator('.format-check-details').waitFor()
    const firstReport = await download(page, detail.getByRole('button', { name: '本轮检测报告', exact: true }), 'single-round-1-report.txt')
    await download(page, detail.getByRole('button', { name: '本轮批注文档', exact: true }), 'single-round-1-annotation.docx')
    await page.keyboard.press('Escape'); await detail.waitFor({ state: 'hidden' })
    await page.evaluate(() => {
      const user = JSON.parse(localStorage.getItem('user'))
      localStorage.removeItem(`thesis-workspace:v1:${user.id}:history`)
    })
    await page.reload({ waitUntil: 'networkidle' })
    await page.locator('.history-table').getByText('人工联调论文A', { exact: true }).waitFor()
    assert.equal(await page.locator('.history-table .el-table__row').count(), 1)
    await page.getByRole('button', { name: '新建检测', exact: true }).click()
    await page.getByRole('button', { name: '选择已有论文', exact: true }).click()
    const picker = page.locator('.word-paper-picker')
    await picker.getByText('人工联调论文A', { exact: true }).first().waitFor()
    await picker.getByRole('button', { name: '选择', exact: true }).click()
    await picker.waitFor({ state: 'hidden' })
    if (await page.getByRole('button', { name: /^格式配置/ }).getAttribute('aria-expanded') !== 'true') await page.getByRole('button', { name: /^格式配置/ }).click()
    await page.getByText('全选检测范围', { exact: true }).click()
    for (const label of ['标题', '表格']) await page.locator('.module-name').getByText(label, { exact: true }).click()
    const secondResponse = page.waitForResponse(response => new URL(response.url()).pathname === '/api/paper-checks/runs' && response.request().method() === 'POST')
    await page.getByRole('button', { name: '开始格式检测', exact: true }).click()
    const second = await (await secondResponse).json()
    assert.equal(second.success, true, second.message)
    assert.notEqual(second.data.record.id, first.data.record.id)
    assert.equal(second.data.record.fileId, first.data.record.fileId)
    assert.deepEqual(second.data.record.modules.slice().sort(), ['Table', 'Title'])
    const old = await page.request.get(base + '/api/paper-checks/runs/' + first.data.record.id)
    const restored = await old.json()
    assert.deepEqual(restored.data.result.data.summary, first.data.result.data.summary)
    const oldReport = await page.request.get(base + first.data.record.reportUrl)
    assert.equal(digest(await oldReport.body()), digest(await fs.readFile(firstReport)))
    evidence.history = { refresh_restored: true, previous_report_unchanged_after_recheck: true, second_run: second.data.record.id }
    await page.getByRole('navigation', { name: '学位论文功能' }).getByRole('button', { name: '检测历史', exact: true }).click()
    await page.getByText('共 2 条检测记录', { exact: true }).waitFor()
    await page.screenshot({ path: path.join(output, 'screenshots/02-history-rounds.png'), animations: 'disabled' })

    const supervisor = await setup('acceptance_supervisor'), teacherPage = supervisor.page
    const identity = await teacherPage.evaluate(() => JSON.parse(localStorage.getItem('user')).role)
    await teacherPage.getByRole('tab', { name: '导师', exact: true }).click()
    await teacherPage.getByRole('heading', { name: '格式检测', exact: true }).waitFor()
    assert.equal(await teacherPage.getByRole('tab', { name: '术语检测', exact: true }).count(), 0)
    const ownBefore = await teacherPage.request.get(base + '/api/paper-checks/runs')
    assert.equal((await ownBefore.json()).data.total, 0, 'The supervisor fixture must not inherit student history')
    await teacherPage.locator('.thesis-detector input[type=file]').setInputFiles(samples[1])
    await teacherPage.getByRole('textbox', { name: '上传论文题目', exact: true }).fill('人工导师个人检测稿')
    const teacherResponse = teacherPage.waitForResponse(response => new URL(response.url()).pathname === '/api/paper-checks/runs' && response.request().method() === 'POST')
    await teacherPage.getByRole('button', { name: '开始格式检测', exact: true }).click()
    const teacher = await (await teacherResponse).json()
    assert.equal(teacher.success, true, teacher.message)
    assert.notEqual(teacher.data.record.fileId, first.data.record.fileId)
    assert.ok(teacher.data.record.reportUrl && teacher.data.record.annotatedUrl)
    await teacherPage.getByRole('heading', { name: '本次检测结果', exact: true }).waitFor()
    await teacherPage.locator('.detector-result').scrollIntoViewIfNeeded()
    await teacherPage.screenshot({ path: path.join(output, 'screenshots/05-supervisor-result.png'), animations: 'disabled' })
    await teacherPage.getByRole('navigation', { name: '学位论文功能' }).getByRole('button', { name: '我的检测历史', exact: true }).click()
    await teacherPage.locator('.history-table').getByText('人工导师个人检测稿', { exact: true }).waitFor()
    assert.equal(await teacherPage.locator('.history-table .el-table__row').count(), 1)
    await teacherPage.locator('.history-table').getByRole('button', { name: '查看结果', exact: true }).click()
    const teacherDetail = teacherPage.locator('.history-result-dialog')
    await teacherDetail.locator('.format-check-details').waitFor()
    await download(teacherPage, teacherDetail.getByRole('button', { name: '本轮检测报告', exact: true }), 'supervisor-report.txt')
    await download(teacherPage, teacherDetail.getByRole('button', { name: '本轮批注文档', exact: true }), 'supervisor-annotation.docx')
    await teacherPage.keyboard.press('Escape'); await teacherDetail.waitFor({ state: 'hidden' })
    await teacherPage.reload({ waitUntil: 'networkidle' })
    await teacherPage.locator('.history-table').getByText('人工导师个人检测稿', { exact: true }).waitFor()
    assert.equal(await teacherPage.locator('.history-table .el-table__row').count(), 1)
    const teacherReadsStudent = await teacherPage.request.get(base + '/api/paper-checks/runs/' + first.data.record.id)
    const teacherReadsArtifact = await teacherPage.request.get(base + first.data.record.reportUrl)
    const studentReadsTeacher = await page.request.get(base + '/api/paper-checks/runs/' + teacher.data.record.id)
    assert.equal(teacherReadsStudent.status(), 404); assert.equal(teacherReadsArtifact.status(), 404); assert.equal(studentReadsTeacher.status(), 404)
    await teacherPage.getByRole('navigation', { name: '学位论文功能' }).getByRole('button', { name: '学生检测历史', exact: true }).click()
    await teacherPage.getByText('师生关联待接入', { exact: true }).waitFor()
    assert.equal(await teacherPage.getByRole('textbox', { name: '搜索学生检测历史', exact: true }).isDisabled(), true)
    assert.equal(await teacherPage.locator('.student-history .el-table__row').count(), 0)
    await teacherPage.screenshot({ path: path.join(output, 'screenshots/06-supervisor-association-pending.png'), animations: 'disabled' })
    assert.equal(await teacherPage.evaluate(() => JSON.parse(localStorage.getItem('user')).role), identity)
    evidence.supervisor = { separate_fixture_account: true, underlying_login_role: identity, role_tabs_are_views: true,
      run: teacher.data.record.id, file_id: teacher.data.record.fileId, summary: teacher.data.result.data.summary,
      own_history_restored: true, foreign_result_status: teacherReadsStudent.status(), foreign_report_status: teacherReadsArtifact.status(),
      student_foreign_result_status: studentReadsTeacher.status(), student_association: 'not_implemented' }

    const secretary = await setup('acceptance_secretary'), batchPage = secretary.page
    await batchPage.getByRole('tab', { name: '教务秘书', exact: true }).click()
    await batchPage.getByRole('group', { name: '批量检测类型', exact: true }).waitFor()
    const stagedResponse = batchPage.waitForResponse(response => new URL(response.url()).pathname === '/api/operator/batch/upload-and-check')
    await batchPage.locator('.batch-setup input[type=file]:not([webkitdirectory])').setInputFiles(samples)
    const staged = await (await stagedResponse).json()
    assert.equal(staged.success, true, staged.message); assert.equal(staged.data.total, 2); assert.equal(staged.data.batch_id, null)
    const before = await batchPage.request.get(base + '/api/operator/batch/jobs')
    assert.equal((await before.json()).data.jobs.length, 0, 'Staging actual files must not start the worker')
    const startedResponse = batchPage.waitForResponse(response => new URL(response.url()).pathname === '/api/operator/batch/start-from-upload')
    await batchPage.getByRole('button', { name: '开始批量检测', exact: true }).click()
    const started = await (await startedResponse).json()
    assert.equal(started.success, true, started.message)
    const batchId = started.batch_id
    assert.ok(batchId > 0)
    await batchPage.locator('.active-results .batch-results').waitFor({ timeout: 180000 })
    const batchDetail = await batchPage.request.get(base + `/api/operator/batch/jobs/${batchId}`)
    const actualBatch = (await batchDetail.json()).data.job
    assert.equal(actualBatch.status, 'completed')
    assert.equal(actualBatch.processed, 2); assert.equal(actualBatch.total_papers, 2)
    assert.equal(actualBatch.failed, 0, JSON.stringify(actualBatch.papers.map(row => row.error_message)))
    assert.match(actualBatch.created_at, /(?:Z|\+00:00)$/)
    assert.ok(actualBatch.papers.every(row => row.report_path && row.annotated_path))
    batches.push(actualBatch.id)
    evidence.batch = { batch_id: batchId, status: actualBatch.status, processed: actualBatch.processed,
      papers: actualBatch.papers.map(row => ({ id: row.id, check_status: row.check_status, review_status: row.review_status, pass_rate: row.pass_rate })) }
    const active = batchPage.locator('.active-results')
    await active.scrollIntoViewIfNeeded()
    assert.equal(await active.locator('.batch-paper-table .el-scrollbar__wrap').first().evaluate(element => element.scrollWidth > element.clientWidth + 1), false, 'report actions should fit beside the open assistant at desktop width')
    await batchPage.screenshot({ path: path.join(output, 'screenshots/03-real-batch-results.png'), animations: 'disabled' })
    const firstPaper = active.locator('.batch-paper-table .el-table__row').first()
    await download(batchPage, firstPaper.getByRole('button', { name: '报告', exact: true }), 'batch-paper-1-report.txt')
    await download(batchPage, firstPaper.getByRole('button', { name: '批注', exact: true }), 'batch-paper-1-annotation.docx')
    await download(batchPage, active.getByRole('button', { name: '导出批次 Excel', exact: true }), 'batch-summary.xlsx')
    await batchPage.getByRole('navigation', { name: '学位论文功能' }).getByRole('button', { name: '检测历史', exact: true }).click()
    await batchPage.reload({ waitUntil: 'networkidle' })
    await batchPage.locator('.batch-history-table').getByText(`批次 #${batchId}`, { exact: true }).waitFor()
    await batchPage.locator('.batch-history-table').getByRole('button', { name: '查看结果', exact: true }).click()
    const savedResult = batchPage.getByRole('region', {name:'打开的批次结果'})
    await savedResult.locator('.batch-results').waitFor()
    await savedResult.locator('.el-loading-mask').waitFor({ state: 'hidden' })
    await batchPage.screenshot({ path: path.join(output, 'screenshots/04-batch-history.png'), animations: 'disabled' })
    await savedResult.getByRole('button', {name:'返回批次列表'}).click(); await savedResult.waitFor({state:'hidden'})
    const studentBatchRead = await page.request.get(base + '/api/operator/batch/jobs')
    const studentCanReadBatches = studentBatchRead.status() === 200
    assert.ok([200, 403].includes(studentBatchRead.status()))
    evidence.boundaries = { supervisor_is_a_business_view: true, new_production_role_added: false,
      supervisor_student_association: 'pending', batch_student_read_status: studentBatchRead.status(),
      batch_read_role_isolation: studentCanReadBatches ? 'not_implemented_login_only_observed' : 'role_restricted',
      detailed_batch_ownership: 'not_verified', pdf_terms_agent_planning: 'outside_this_run' }
    evidence.responsive = []
    for (const width of [1440, 1100, 390, 320]) {
      for (const current of [page, teacherPage, batchPage]) {
        await current.setViewportSize({ width, height: 1000 })
        if (width <= 1080 && await current.getByRole('button', { name: '收起助手', exact: true }).isVisible())
          await current.getByRole('button', { name: '收起助手', exact: true }).click()
      }
      const firstRow = page.locator('.history-table .el-table__row').filter({ hasText: first.data.record.id.slice(0, 8) })
      await firstRow.getByRole('button', { name: '查看结果', exact: true }).click()
      await detail.locator('.format-check-details').waitFor()
      assert.equal(await detail.getByRole('button', { name: '本轮检测报告', exact: true }).isVisible(), true)
      await page.screenshot({ path: path.join(output, `screenshots/student-report-${width}.png`), animations: 'disabled' })
      await page.keyboard.press('Escape'); await detail.waitFor({ state: 'hidden' })
      await teacherPage.getByRole('navigation', { name: '学位论文功能' }).getByRole('button', { name: '我的检测历史', exact: true }).click()
      await teacherPage.locator('.history-table').getByText('人工导师个人检测稿', { exact: true }).waitFor()
      await teacherPage.screenshot({ path: path.join(output, `screenshots/supervisor-history-${width}.png`), animations: 'disabled' })
      await batchPage.locator('.batch-history-table').getByRole('button', { name: '查看结果', exact: true }).click()
      const batchModal = savedResult
      await batchModal.locator('.batch-results').waitFor(); await batchModal.locator('.el-loading-mask').waitFor({ state: 'hidden' })
      if (width <= 600) {
        assert.equal(await batchModal.locator('.mobile-paper-list article').count(), 2)
        assert.equal(await batchModal.locator('.mobile-paper-list').isVisible(), true)
        assert.equal(await batchModal.locator('.mobile-paper-list article').first().getByRole('button', { name: '报告', exact: true }).isVisible(), true)
      }
      await batchPage.screenshot({ path: path.join(output, `screenshots/secretary-batch-${width}.png`), animations: 'disabled' })
      await batchModal.getByRole('button', {name:'返回批次列表'}).click(); await batchModal.waitFor({state:'hidden'})
      for (const current of [page, teacherPage, batchPage]) {
        assert.equal(await current.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
        assert.equal(await current.getByRole('button', { name: '打开论文助手', exact: true }).isVisible(), true)
      }
      evidence.responsive.push({ width, student_report: true, supervisor_own_history: true, secretary_batch: true, passed: true })
    }
    assert.equal(audit.filter(row => row.path === '/api/agent/chat').length, 0)
    assert.equal(audit.filter(row => row.path === '/api/paper-checks/runs' && row.method === 'POST').length, 3)
    assert.equal(audit.filter(row => row.path === '/api/operator/batch/start-from-upload' && row.method === 'POST').length, 1)
    assert.deepEqual(audit.filter(row => row.status >= 400), [])
    assert.deepEqual(errors, []); assert.deepEqual(external, [])
    await fs.writeFile(path.join(output, 'browser-evidence.json'), JSON.stringify({ ...evidence, audit, errors, batches }, null, 2))
    console.log(JSON.stringify({ passed: true, real_http: true, batch_id: batchId, output }))
  } catch (error) {
    for (const context of browser.contexts()) {
      for (const page of context.pages()) await page.screenshot({ path: path.join(output, `failure-${browser.contexts().indexOf(context)}.png`) }).catch(() => {})
    }
    await fs.writeFile(path.join(output, 'browser-failure.json'), JSON.stringify({ audit, errors, external, error: String(error) }, null, 2))
    throw error
  } finally { await browser.close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })

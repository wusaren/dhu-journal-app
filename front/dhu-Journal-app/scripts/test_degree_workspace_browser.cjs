// UI acceptance uses synthetic HTTP only; no real papers, detectors or model calls.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const { chromium } = require('playwright')
const { snapshot } = require('./fixtures/paper_check_history.cjs')

const base = process.env.DEGREE_UI_BASE_URL || 'http://127.0.0.1:5178'
const output = path.resolve(__dirname, '../../../backend/temp/degree_workspace_ui_20261114')
const papers = [
  ['面向复杂场景的视觉表征与语义分割方法研究', '计算机科学与技术'],
  ['多模态信息融合与智能诊断方法研究', '软件工程'],
  ['边缘计算中的任务调度与资源优化研究', '计算机技术'],
  ['面向科研场景的知识组织与语义检索研究', '计算机科学与技术'],
].map(([title, discipline], i) => ({ id: `ui-reference-${i}`, title, category: 'templates', kind: 'excellent_paper',
  kind_name: '专业优秀论文', file_type: 'CAJ', source: '界面验收资料', filename: `ui-${i}.caj`,
  paper: { author: '界面验收作者', selection_year: 2025, discipline } }))

async function main() {
  await fs.mkdir(output, { recursive: true })
  const browser = await chromium.launch({ headless: true, channel: 'msedge' })
  const results = []
  try {
    for (const width of [1440, 768, 390, 320]) {
      const context = await browser.newContext({ viewport: { width, height: width === 1440 ? 1000 : 900 } })
      const page = await context.newPage(), errors = [], checks = [], chats = [], external = []
      const savedRuns = []
      let writingDraft = { revision: 0, fields: { title: '', discipline: '', direction: '', stage: 'proposal', requirements: '' }, attachment: null, updatedAt: null }
      page.on('pageerror', e => errors.push(e.message))
      await context.addInitScript(() => {
        if (!localStorage.getItem('user')) localStorage.setItem('user', JSON.stringify({ id: 701, username: '界面验收账号', role: 'student' }))
      })
      await page.route('**/*', async route => {
        const request = route.request(), url = new URL(request.url())
        if (!['127.0.0.1', 'localhost'].includes(url.hostname)) { external.push(url.href); return route.abort() }
        if (!url.pathname.startsWith('/api/')) return route.continue()
        const reply = json => route.fulfill({ json })
        if (url.pathname === '/api/writing-requirements/draft') {
          if (request.method() === 'PUT') writingDraft = { ...writingDraft, fields: request.postDataJSON().fields, revision: writingDraft.revision + 1, updatedAt: new Date().toISOString() }
          return reply({ success: true, data: writingDraft })
        }
        if (url.pathname === '/api/knowledge/resources') return reply({ success: true, data: { items: papers, total: 4, counts: { templates: 4 }, categories: [], can_manage: false } })
        if (url.pathname === '/api/agent/current-file') return reply({ success: true, data: { current_file: null } })
        if (url.pathname === '/api/agent/conversations') return reply({ success: true, data: { active_id: 'ui-conversation', conversations: [{ id: 'ui-conversation', title: '界面验收', updated: 1 }], messages: [], paper_tasks: [] } })
        if (url.pathname === '/api/agent/preferences') return reply({ success: true, data: { result_style: null } })
        if (url.pathname === '/api/paper-format/files') return reply({ success: true, data: [{ id: 42, fileId: 42, title: '界面验收样稿', tempFilePath: '/synthetic/paper.docx', submitDate: '2026-11-14', checkStatus: 'pending' }] })
        if (url.pathname === '/api/paper-format/save-temp') return reply({ success: true, data: { file_id: 42, temp_file_path: '/synthetic/paper.docx' } })
        if (url.pathname === '/api/paper-checks/runs' && request.method() === 'GET') return reply({ success: true, data: { items: savedRuns.map(run => run.record), total: savedRuns.length, page: 1, pageSize: 20 } })
        if (url.pathname === '/api/paper-checks/runs' && request.method() === 'POST') {
          const input = request.postDataJSON(); checks.push(input)
          const saved = snapshot(input, { summary: { total_checks: 6, passed_checks: 4, failed_checks: 2, pass_rate: 66.67 }, results: {}, report_download_url: '/api/download/ui-synthetic-report.txt', annotated_download_url: '/api/download/ui-synthetic-annotated.docx' }, checks.length, { title: '界面验收样稿' })
          savedRuns.unshift(saved)
          return reply({ success: true, data: saved })
        }
        if (url.pathname === '/api/agent/chat') {
          chats.push(request.postData() || '')
          return reply({ success: true, role: 'student', intent: 'clarification', status: 'awaiting_input',
            answer: '请提供英文期刊 Word 论文。', tool_result: {},
            pending_task: { task_kind: 'paper_check', requested_checks: ['format_check'], missing_slots: ['file'], format_profile: 'english_journal' } })
        }
        if (url.pathname === '/api/operator/batch/jobs') return reply({ success: true, data: { jobs: [{ id: 17, directory_path: '界面验收批次', total_papers: 3, processed: 3, passed: 2, failed: 1, status: 'completed', pass_threshold: 85, created_at: '2026-11-14T10:00:00' }] } })
        return reply({ success: true, data: [], papers: [], journals: [], total: 0, jobs: [] })
      })
      try {
        await page.goto(base + '/degree-papers', { waitUntil: 'networkidle' })
        assert.equal(await page.locator('.work-menu .el-menu-item').count(), 4)
        assert.deepEqual(await page.locator('.work-menu .el-menu-item').allTextContents(), ['学位论文', '期刊论文', '知识库', '个人中心'])
        await page.getByRole('heading', { name: '写作需求', exact: true }).waitFor()
        assert.equal(await page.locator('.reference-list li').count(), 4)
        assert.equal(await page.getByRole('button', { name: '获取写作建议', exact: true }).isDisabled(), true)
        await page.getByRole('textbox', { name: '论文题目或研究主题' }).fill('面向学术论文的规范性检测研究')
        await page.getByRole('textbox', { name: '所属专业', exact: true }).fill('计算机科学与技术')
        await page.getByRole('textbox', { name: '研究方向', exact: true }).fill('智能信息处理')
        await page.getByRole('textbox', { name: '希望梳理的结构问题', exact: true }).fill('希望了解相关论文的章节组织和参考文献写法。')
        await page.getByRole('button', { name: '保存需求', exact: true }).click()
        await page.getByText('已保存至当前账号', { exact: true }).waitFor()
        await page.reload({ waitUntil: 'networkidle' })
        assert.equal(await page.getByRole('textbox', { name: '研究方向', exact: true }).inputValue(), '智能信息处理')
        await page.screenshot({ path: path.join(output, `student-writing-${width}.png`), fullPage: true, animations: 'disabled' })

        await page.getByRole('navigation', { name: '学位论文功能' }).getByRole('button', { name: '论文检测', exact: true }).click()
        await page.getByRole('heading', { name: '论文检测', exact: true }).waitFor()
        await page.locator('.thesis-detector input[type=file]').setInputFiles({ name: '界面验收样稿.docx', mimeType: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', buffer: Buffer.from('UI fixture only') })
        if (await page.getByRole('button', { name: /^格式配置/ }).getAttribute('aria-expanded') !== 'true') await page.getByRole('button', { name: /^格式配置/ }).click()
        await page.getByText('全选检测范围', { exact: true }).click()
        for (const name of ['公式', '图片', '表格']) await page.locator('.module-name').getByText(name, { exact: true }).click()
        await page.screenshot({ path: path.join(output, `student-format-${width}.png`), fullPage: true, animations: 'disabled' })
        await page.getByRole('button', { name: '开始格式检测', exact: true }).click()
        await page.getByRole('heading', { name: '本次检测结果', exact: true }).waitFor()
        assert.equal(checks.length, 1)
        assert.deepEqual(checks[0].modules.slice().sort(), ['Figure', 'Formula', 'Table'])
        await page.getByRole('button', { name: '检测历史', exact: true }).first().click()
        await page.locator('.history-table').getByText('界面验收样稿', { exact: true }).waitFor()
        await page.reload({ waitUntil: 'networkidle' })
        assert.equal(await page.locator('.history-table .el-table__row').count(), 1)
        assert.equal(checks.length, 1, 'refreshing must not repeat detection')
        await page.screenshot({ path: path.join(output, `student-history-${width}.png`), fullPage: true, animations: 'disabled' })

        await page.getByRole('tab', { name: '导师', exact: true }).click()
        await page.getByRole('heading', { name: '格式检测', exact: true }).waitFor()
        assert.equal(await page.getByRole('tab', { name: '术语检测', exact: true }).count(), 0)
        await page.getByRole('navigation', { name: '学位论文功能' }).getByRole('button', { name: '学生检测历史', exact: true }).click()
        await page.getByText('师生关联待接入', { exact: true }).waitFor()
        assert.equal(await page.locator('.student-history .el-table__row').count(), 0)
        await page.screenshot({ path: path.join(output, `supervisor-students-${width}.png`), fullPage: true, animations: 'disabled' })

        await page.getByRole('tab', { name: '教务秘书', exact: true }).click()
        await page.getByRole('heading', { name: '批量论文检测', exact: true }).waitFor()
        await page.screenshot({ path: path.join(output, `secretary-batch-${width}.png`), fullPage: true, animations: 'disabled' })
        await page.getByRole('navigation', { name: '学位论文功能' }).getByRole('button', { name: '检测历史', exact: true }).click()
        await page.getByRole('heading', { name: '批次检测历史', exact: true }).waitFor()
        await page.getByText('界面验收批次', { exact: true }).waitFor()

        await page.locator('.work-menu').getByRole('menuitem', { name: '期刊论文', exact: true }).click()
        await page.getByRole('navigation', { name: '期刊论文功能' }).getByRole('button', { name: '英文规范性检测', exact: true }).click()
        await page.getByRole('button', { name: '打开论文助手', exact: true }).click()
        await page.locator('.agent-panel').getByText('英文期刊规范性检测', { exact: true }).waitFor()
        await page.locator('.agent-panel .composer textarea').fill('请按英文期刊模板检查格式')
        await page.locator('.agent-panel .composer textarea').press('Enter')
        await page.locator('.agent-panel').getByText('请提供英文期刊 Word 论文。', { exact: true }).waitFor()
        assert.equal(chats.length, 1)
        assert.ok(chats[0].includes('english_journal'), 'new journal route must preserve the English profile')
        assert.equal(await page.evaluate(() => JSON.parse(localStorage.getItem('user')).role), 'student', 'view tabs must not change login identity')
        await page.locator('.agent-panel').getByRole('button', { name: '关闭助手', exact: true }).click()
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
        assert.equal(await page.locator('.university-mark').evaluate(img => img.complete && img.naturalWidth > 0), true)
        assert.deepEqual(errors, [])
        assert.deepEqual(external, [])
        results.push({ width, passed: true, detector_requests: checks.length, fixture_only: true })
      } catch (error) {
        await page.screenshot({ path: path.join(output, `failure-${width}.png`), fullPage: true, animations: 'disabled' })
        throw error
      } finally { await context.close() }
    }
  } finally { await browser.close() }
  await fs.writeFile(path.join(output, 'acceptance.json'), JSON.stringify({ results, note: 'Synthetic HTTP UI acceptance, not detection or recommendation accuracy.' }, null, 2))
  console.log(JSON.stringify({ results, output }))
}
main().catch(error => { console.error(error); process.exitCode = 1 })

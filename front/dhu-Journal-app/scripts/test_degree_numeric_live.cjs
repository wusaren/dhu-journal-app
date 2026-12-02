const assert = require('node:assert/strict')
const path = require('node:path')
const { chromium } = require('playwright')

async function main() {
  const base = process.env.WORKSPACE_LIVE_BASE, output = process.env.WORKSPACE_LIVE_OUTPUT
  if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(base || '') || !output) throw new Error('Use verify_workspace_live.py --numeric-only')
  const browser = await chromium.launch({ channel: 'msedge', headless: true })
  try {
    for (const [role, language, file, width] of [
      ['student', 'zh', 'numeric-chinese.docx', 1440], ['supervisor', 'en', 'numeric-english.docx', 390]
    ]) {
      const height = width === 1440 ? 768 : 844
      const page = await browser.newPage({ viewport: { width, height } })
      const errors = [], external = []
      page.on('pageerror', error => errors.push(error.message))
      await page.route('**/*', route => {
        const host = new URL(route.request().url()).hostname
        if (host !== 'localhost' && host !== '127.0.0.1') { external.push(host); return route.abort() }
        return route.continue()
      })
      if (role === 'student') {
        const anonymous = await page.request.get(base + '/api/numeric-consistency/status', { headers: { Accept: 'application/json' } })
        assert.equal(anonymous.status(), 401)
      }
      await page.goto(base + '/login')
      await page.getByPlaceholder('请输入用户名', { exact: true }).fill('acceptance_' + role)
      await page.getByPlaceholder('请输入密码', { exact: true }).fill('acceptance-only-password')
      await page.locator('.login-form').getByRole('button', { name: '登录', exact: true }).click()
      await page.getByRole('heading', { name: '学位论文', exact: true }).waitFor()
      const collapse = page.getByRole('button', { name: '收起助手', exact: true })
      if (width <= 1080 && await collapse.isVisible()) await collapse.click()
      if (role === 'supervisor') await page.getByRole('tab', { name: '导师', exact: true }).click()
      const nav = page.getByRole('navigation', { name: '学位论文功能' })
      assert.equal(await nav.getByRole('button', { name: '数值一致性', exact: true }).count(), 0)
      await nav.getByRole('button', { name: '论文检测', exact: true }).click()
      const view = page.getByRole('region', { name: '单篇论文检测' })
      await view.getByRole('button', { name: '上传 Word', exact: true }).waitFor()
      await view.getByRole('button', { name: '选择已有论文', exact: true }).waitFor()
      const formatToggle = view.getByRole('button', { name: /^格式配置/ })
      const formatDialog = page.getByRole('dialog', { name: '格式检测范围' })
      const formatOptions = formatDialog.getByRole('group', { name: '格式检测模块' })
      assert.equal(await formatToggle.getAttribute('aria-expanded'), 'false')
      assert.equal(await formatOptions.isVisible(), false)
      if (role === 'student') {
        await view.getByText('全选检测项目', { exact: true }).click()
        assert.equal(await view.getByRole('checkbox', { name: '结构合理性', exact: true }).isChecked(), true)
        await formatToggle.click()
        await formatOptions.waitFor()
        await formatOptions.getByText('标题', { exact: true }).click()
        await formatDialog.getByRole('button', { name: '完成', exact: true }).click()
        await formatDialog.waitFor({ state: 'hidden' })
        assert.equal(await formatOptions.isVisible(), false)
        assert.match(await formatToggle.innerText(), /已选 9 项/)
      } else {
        await view.getByText('格式检测', { exact: true }).click()
        await view.getByText('数值一致性', { exact: true }).click()
        await view.getByText('英文', { exact: true }).click()
      }
      const run = view.getByRole('button', { name: role === 'student' ? '开始综合检测' : '开始数值一致性', exact: true })
      assert.equal(await run.isDisabled(), true)
      const chooser = page.waitForEvent('filechooser')
      await view.getByRole('button', { name: '上传 Word', exact: true }).click()
      await (await chooser).setFiles(path.join(output, file))
      await view.getByRole('textbox', { name: '上传论文题目', exact: true }).waitFor()
      const button = await run.boundingBox()
      assert.ok(button && button.y >= 0 && button.y + button.height <= height, 'Run button should fit before scrolling')
      await page.screenshot({ path: path.join(output, `compact-${role}.png`), animations: 'disabled' })
      let uploads = 0
      page.on('request', request => { if (new URL(request.url()).pathname.endsWith('/paper-format/save-temp')) uploads++ })
      const response = page.waitForResponse(row => row.request().method() === 'POST' && new URL(row.url()).pathname === '/api/paper-checks/runs', { timeout: 280000 })
      await run.click()
      const envelope = await (await response).json()
      assert.equal(envelope.success, true, JSON.stringify(envelope).slice(0, 600))
      const saved = envelope.data
      const checks = saved.checks || [saved]
      assert.equal(uploads, 1)
      if (role === 'student') {
        assert.deepEqual(checks.map(part => part.record.kind), ['format', 'terms', 'numeric', 'structure'])
        assert.equal(checks[0].record.modules.length, 9)
        assert.equal(checks[0].record.modules.includes('Title'), false)
        assert.equal(new Set(checks.map(part => part.record.fileId)).size, 1)
        assert.equal(new Set(checks.map(part => part.record.id.split('-')[0])).size, 1)
        const structure = checks[3]
        assert.equal(structure.result.data.state, 'mismatch')
        assert.equal(structure.result.data.reasonableness.state, 'no_obvious_issue')
        const body = structure.result.data.content_alignment
        assert.equal(body.summary.review, 1)
        assert.equal(body.chapters.find(row => row.state === 'review').title, '2 材料与方法')
        assert.equal(structure.record.status, 'partial')
        await view.locator('.result-tabs .el-radio-button').filter({ hasText: '结构合理性' }).click()
        await view.getByText('标题与正文匹配', { exact: false }).waitFor()
        await view.getByText(/审批结果可以按状态检索/).waitFor()
        await view.getByText('未发现明显结构问题', { exact: true }).waitFor()
        await view.getByText('发现目录差异', { exact: true }).waitFor()
        await view.getByText('3 旧结果与讨论', { exact: true }).waitFor()
        const frames = await page.request.get(base + '/api/paper-checks/requests/' + saved.requestId).then(result => result.json())
        assert.deepEqual(frames.data, saved)
        const entry = view.getByRole('region', { name: '本次检测结果' }).filter({ has: page.getByRole('heading', { name: '结构合理性结果' }) })
        await entry.getByRole('button', { name: '本轮历史详情', exact: true }).click()
        const history = page.getByRole('dialog', { name: '检测轮次详情', exact: true })
        await history.getByText('3 旧结果与讨论', { exact: true }).waitFor()
        await history.getByText(/审批结果可以按状态检索/).waitFor()
        await page.keyboard.press('Escape')
        await history.waitFor({ state: 'hidden' })
        await nav.getByRole('button', { name: '论文检测', exact: true }).click()
        await view.locator('.result-tabs .el-radio-button').filter({ hasText: '数值一致性' }).click()
      }
      const reply = checks.find(part => part.record.kind === 'numeric').result.data
      assert.equal(reply.scope, 'paper_sections')
      assert.equal(reply.language, language)
      assert.equal(reply.llm.used, false)
      assert.equal(reply.sections.included_count, 1)
      await view.getByText(/比对范围：摘要/).waitFor()
      assert.ok(reply.raw.A.length > 0 && reply.raw.B.length > 0)
      assert.equal(reply.comparison.summary.numeric_mismatch, 1)
      await view.getByText(language === 'zh' ? '+12.5' : '+35', { exact: true }).waitFor()
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), true)
      await page.screenshot({ path: path.join(output, language + '.png'), animations: 'disabled' })
      assert.deepEqual(errors, []); assert.deepEqual(external, [])
      await page.close()
    }
  } finally { await browser.close() }
}

main().catch(error => { console.error(error); process.exitCode = 1 })

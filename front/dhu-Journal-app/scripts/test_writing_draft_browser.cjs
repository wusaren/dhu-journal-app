// Synthetic server drafts and HTTP. Real upload/parse checks live in test_writing_live.cjs.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const { chromium } = require('playwright')
const base = process.env.DEGREE_UI_BASE_URL || 'http://127.0.0.1:5178'
const output = path.resolve(__dirname, '../../../backend/temp/writing_draft_ui_20261115')
async function main() {
  await fs.mkdir(output, { recursive: true })
  const browser = await chromium.launch({ headless: true, channel: 'msedge' }), results = []
  try {
    for (const width of [1440, 1024, 390, 320]) {
      const context = await browser.newContext({ viewport: { width, height: 960 } }), page = await context.newPage()
      const errors = [], unexpected = [], external = []
      let knowledgeFailure = true
      const blank = () => ({ title: '', discipline: '', direction: '', stage: 'proposal', requirements: '' })
      let draft = { revision: 0, fields: blank(), attachment: null, updatedAt: null }
      page.on('pageerror', failure => errors.push(failure.message))
      await context.addInitScript(() => {
        localStorage.setItem('user', JSON.stringify({ id: 751, username: '需求草稿验收', role: 'student' }))
        localStorage.setItem('thesis-workspace:v1:752:draft', JSON.stringify({ title: '其他账号草稿' }))
      })
      await page.route('**/*', async route => {
        const request = route.request(), url = new URL(request.url()), reply = json => route.fulfill({ json })
        if (!['localhost', '127.0.0.1'].includes(url.hostname)) { external.push(url.href); return route.abort() }
        if (!url.pathname.startsWith('/api/')) return route.continue()
        if (url.pathname === '/api/writing-requirements/draft/attachment' && request.method() === 'POST') {
          draft = { ...draft, revision: draft.revision + 1, attachment: { id: 'synthetic', filename: '人工写作需求.docx', suffix: '.docx', byteSize: 42, textLength: 15 }, updatedAt: new Date().toISOString() }
          return reply({ success: true, data: draft })
        }
        if (url.pathname === '/api/writing-requirements/draft') {
          if (request.method() !== 'GET') draft = { ...draft, revision: draft.revision + 1, fields: request.method() === 'PUT' ? request.postDataJSON().fields : blank(), attachment: request.method() === 'DELETE' ? null : draft.attachment, updatedAt: new Date().toISOString() }
          return reply({ success: true, data: draft })
        }
        if (url.pathname === '/api/knowledge/resources') return reply(knowledgeFailure ? { success: false, message: '人工验收：资料服务暂不可用' } : { success: true, data: { items: [], total: 0 } })
        if (url.pathname === '/api/agent/conversations') return reply({ success: true, data: { active_id: 'draft-test', conversations: [], messages: [], paper_tasks: [] } })
        if (url.pathname === '/api/agent/current-file') return reply({ success: true, data: { current_file: null } })
        if (url.pathname === '/api/agent/preferences') return reply({ success: true, data: {} })
        unexpected.push({ path: url.pathname, method: request.method() }); return reply({ success: false })
      })
      try {
        await page.goto(base + '/degree-papers?role=student&view=writing', { waitUntil: 'networkidle' })
        await page.getByText('人工验收：资料服务暂不可用', { exact: true }).waitFor()
        knowledgeFailure = false
        await page.locator('.writing-references').getByRole('button', { name: '重试', exact: true }).click()
        await page.getByText('暂无已收录的优秀论文', { exact: true }).waitFor()
        const title = page.getByRole('textbox', { name: '论文题目或研究主题', exact: true })
        assert.equal(await page.getByRole('button', { name: '保存需求', exact: true }).isDisabled(), true)
        await title.fill('人工验收：论文写作需求')
        await page.getByText('更改未保存', { exact: true }).waitFor()
        assert.equal(await page.getByRole('button', { name: '保存需求', exact: true }).isEnabled(), true)
        await page.locator('.work-menu').getByRole('menuitem', { name: '期刊论文', exact: true }).click()
        const confirmation = page.locator('.el-message-box')
        await confirmation.getByText('写作需求尚未保存到当前账号。确定暂不保存并离开吗？', { exact: true }).waitFor()
        await confirmation.getByRole('button', { name: '返回继续编辑', exact: true }).click()
        assert.equal(await title.inputValue(), '人工验收：论文写作需求')
        await page.getByRole('textbox', { name: '希望梳理的结构问题', exact: true }).fill('人工验收：希望参考章节结构和参考文献组织。')
        await page.locator('.writing-main input[type=file]').setInputFiles({ name: '人工写作需求.docx', mimeType: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', buffer: Buffer.from('Artificial attachment name only') })
        await page.locator('.requirement-attachment').getByText(/已上传并解析/).waitFor()
        await page.getByRole('button', { name: '保存需求', exact: true }).click()
        await page.getByText('已保存至当前账号', { exact: true }).waitFor()
        assert.equal(await page.getByRole('button', { name: '保存需求', exact: true }).isDisabled(), true)
        await page.reload({ waitUntil: 'networkidle' })
        assert.equal(await title.inputValue(), '人工验收：论文写作需求')
        await page.locator('.requirement-attachment').getByText(/已上传并解析/).waitFor()
        assert.equal(await page.getByRole('button', { name: '获取写作建议', exact: true }).isDisabled(), false)
        await page.screenshot({ path: path.join(output, `writing-draft-${width}.png`), fullPage: true, animations: 'disabled' })
        const nativePrompts = []
        page.on('dialog', async dialog => { nativePrompts.push(dialog.type()); await dialog.dismiss() })
        await title.fill('人工验收：尚未保存的修改')
        await page.reload({ waitUntil: 'networkidle', timeout: 3000 }).catch(() => {})
        assert.ok(nativePrompts.includes('beforeunload'))
        assert.equal(await title.inputValue(), '人工验收：尚未保存的修改')
        await page.getByRole('button', { name: '保存需求', exact: true }).click()
        await page.getByText('已保存至当前账号', { exact: true }).waitFor()
        await page.locator('.writing-actions').getByRole('button', { name: '清空需求', exact: true }).click()
        await confirmation.getByRole('button', { name: '返回', exact: true }).click()
        await confirmation.waitFor({ state: 'hidden' })
        assert.equal(await title.inputValue(), '人工验收：尚未保存的修改')
        await page.locator('.writing-actions').getByRole('button', { name: '清空需求', exact: true }).click()
        await confirmation.getByRole('button', { name: '清空需求', exact: true }).click()
        await confirmation.waitFor({ state: 'hidden' })
        assert.equal(await title.inputValue(), '')
        assert.equal(await page.locator('.requirement-attachment').count(), 0)
        assert.equal(await page.getByRole('button', { name: '保存需求', exact: true }).isDisabled(), true)
        assert.equal(await page.evaluate(() => localStorage.getItem('thesis-workspace:v1:751:draft')), null)
        assert.ok(await page.evaluate(() => localStorage.getItem('thesis-workspace:v1:752:draft')))
        await page.getByRole('tab', { name: '导师', exact: true }).click()
        await page.getByRole('navigation', { name: '学位论文功能' }).getByRole('button', { name: '学生检测历史', exact: true }).click()
        await page.getByText('师生关联待接入', { exact: true }).first().waitFor()
        assert.equal(await page.getByRole('textbox', { name: '搜索学生检测历史', exact: true }).isDisabled(), true)
        assert.equal(await page.locator('.student-history .el-table__row').count(), 0)
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
        assert.equal(await page.getByRole('button', { name: '打开论文助手', exact: true }).isVisible(), true)
        assert.deepEqual(errors, []); assert.deepEqual(unexpected, []); assert.deepEqual(external, [])
        results.push({ width, passed: true, before_unload_verified: true, fixture_only: true })
      } catch (failure) { await page.screenshot({ path: path.join(output, `failure-${width}.png`), animations: 'disabled' }); throw failure }
      finally { await context.close() }
    }
  } finally { await browser.close() }
  await fs.writeFile(path.join(output, 'acceptance.json'), JSON.stringify({ results, note: 'Synthetic server responses. Real parsing is verified separately by test_writing_live.cjs.' }, null, 2))
  console.log(JSON.stringify({ results, output }))
}
main().catch(failure => { console.error(failure); process.exitCode = 1 })

// UI fixtures only: no business database, detector or model API is used.
const assert = require('node:assert/strict')
const path = require('node:path')
const { chromium } = require('playwright')

const baseUrl = process.env.AGENT_UI_BASE_URL || 'http://127.0.0.1:5173'
const outputDir = process.env.AGENT_UI_SCREENSHOT_DIR || path.resolve(__dirname, '../../../backend/temp')

async function main() {
  const browser = await chromium.launch({ headless: true, channel: process.env.AGENT_UI_BROWSER || 'msedge' })
  try {
    for (const viewport of [{ width: 1440, height: 900 }, { width: 390, height: 844 }]) {
      const page = await browser.newPage({ viewport })
      const errors = []
      const chats = []
      let listReads = 0
      let pageUploads = 0
      let deletes = 0
      let active = null
      const rows = [{ id: 42, fileId: 42, title: '已有的毕业论文', submitDate: '2026-10-21',
        checkStatus: 'pending', reviewStatus: 'pending', tempFilePath: '/fixture/paper.docx' }]
      const reference = row => ({ file_id: row.id, title: row.title, source: 'existing_selection' })
      const reply = data => ({ success: true, role: 'student', role_name: '学生用户', confidence: 0,
        routed_by: 'ui_test_fixture', intent: 'general_chat', tool_result: {}, ...data })
      const field = (body, name) => body.match(new RegExp(`name="${name}"\\r\\n\\r\\n([^\\r]*)`))?.[1]
      page.on('pageerror', error => errors.push(error.message))
      page.on('console', message => { if (message.type() === 'error') console.error('Browser:', message.text()) })
      page.on('requestfailed', request => console.error('Request failed:', request.url(), request.failure()?.errorText))
      await page.addInitScript(() => localStorage.setItem('user', JSON.stringify({ id: 1, username: 'UI Test', role: 'student' })))
      await page.route('**/api/**', async route => {
        const request = route.request()
        const url = new URL(request.url())
        if (!url.pathname.startsWith('/api/')) return route.continue()
        const body = request.postData() || ''
        if (url.pathname === '/api/agent/current-file') {
          if (request.method() === 'PUT') {
            const id = request.postDataJSON().file_id
            active = reference(rows.find(row => row.id === id))
          } else if (request.method() === 'DELETE') active = null
          return route.fulfill({ json: { success: true, data: { current_file: active } } })
        }
        if (url.pathname === '/api/paper-format/files') {
          listReads++
          return route.fulfill({ json: { success: true, data: rows } })
        }
        if (url.pathname === '/api/agent/files') {
          listReads++
          return route.fulfill({ json: { success: true, data: { items: rows.map(row => ({ ...row,
            file_type: 'docx', selection_source: 'format_check', file_name: row.title + '.docx' })), can_select_pdf: false, truncated: false } } })
        }
        if (url.pathname === '/api/paper-format/save-temp') {
          pageUploads++
          const row = { ...rows[0], id: 44, fileId: 44, title: field(body, 'title') }
          rows.push(row)
          return route.fulfill({ json: { success: true, data: { file_id: row.id, temp_file_path: '/fixture/page.docx' } } })
        }
        if (url.pathname.includes('check-duplicate') || request.method() === 'DELETE') deletes++
        if (url.pathname === '/api/agent/chat') {
          const selection = JSON.parse(field(body, 'file_selection'))
          const upload = body.includes('name="files"')
          chats.push({ selection, upload, message: field(body, 'message') })
          if (upload) {
            const row = { ...rows[0], id: 43, fileId: 43, title: '聊天上传论文' }
            rows.push(row)
            active = reference(row)
            return route.fulfill({ json: reply({ file_received: true, status: 'awaiting_input', intent: 'clarification',
              answer: '论文已保存，尚未执行检测。', tool_result: { missing_slots: ['task_type'] } }) })
          }
          const id = selection.file_id
          const row = rows.find(row => row.id === id)
          row.checkStatus = 'completed'
          row.totalChecks = 25
          row.passedChecks = 12
          row.failedChecks = 13
          row.reportPath = '/fixture/report.txt'
          active = null
          return route.fulfill({ json: reply({ intent: 'format_check', status: 'completed', answer: '格式检查已完成。',
            tool_result: { file_id: id, title: row.title, format_check: { success: true,
              data: { summary: { total_checks: 25, passed_checks: 12, failed_checks: 13 } } } } }) })
        }
        return route.fulfill({ json: { success: true, data: [], total: 0 } })
      })

      try {
        await page.goto(baseUrl + '/preliminary-review', { waitUntil: 'networkidle' })
        const panel = page.locator('.agent-panel')
        const input = panel.locator('textarea')
        const list = page.locator('.preliminary-review')
        const revealList = async () => {
          if (viewport.width <= 1080 && await panel.isVisible()) await panel.getByRole('button', { name: '关闭助手', exact: true }).click()
        }
        const selectFromList = async () => {
          await revealList()
          await list.getByRole('button', { name: '在助手中使用' }).first().click()
        }
        await selectFromList()
        await panel.locator('.current-paper').getByText('已有的毕业论文', { exact: true }).waitFor()
        assert.equal(chats.length, 0, 'selecting from the page must not submit a task')
        const readsBefore = listReads
        await input.fill('只检查格式')
        await input.press('Enter')
        await panel.getByText('格式检查已完成。', { exact: true }).waitFor()
        await page.waitForFunction(() => !document.querySelector('.agent-panel .thinking'))
        assert.equal(chats.length, 1)
        assert.equal(chats[0].selection.file_id, 42)
        assert.equal(chats[0].upload, false, 'existing files must be referenced, not reuploaded')
        assert.ok(listReads > readsBefore, 'results must refresh the original list')
        assert.equal(await input.inputValue(), '')

        await panel.getByRole('button', { name: '已有论文' }).click()
        const picker = page.getByRole('dialog', { name: '选择已有论文' })
        await picker.getByRole('textbox', { name: '搜索已有论文' }).fill('毕业论文')
        await picker.getByRole('button', { name: '选择', exact: true }).click()
        await panel.locator('.current-paper').getByText('已有的毕业论文', { exact: true }).waitFor()
        assert.equal(chats.length, 1)
        await panel.getByRole('button', { name: '取消选择论文' }).click()
        await panel.locator('.current-paper').waitFor({ state: 'detached' })
        assert.equal(chats.length, 1, 'clearing a selection must not call the model')

        await panel.locator('input[type="file"]').setInputFiles({ name: '聊天上传论文.docx',
          mimeType: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', buffer: Buffer.from('UI fixture') })
        assert.equal(rows.length, 1, 'choosing an attachment must not upload or run a check')
        await input.fill('论文先放这里，暂时不要检测')
        await input.press('Enter')
        await panel.getByText('论文已保存，尚未执行检测。', { exact: true }).waitFor()
        await panel.locator('.current-paper').getByText('聊天上传论文', { exact: true }).waitFor()
        await list.getByRole('cell', { name: '聊天上传论文', exact: true }).waitFor()
        assert.equal(rows.length, 2)
        assert.equal(chats[1].selection.file_id, null)
        assert.equal(chats[1].upload, true)
        assert.equal(await panel.locator('.selected-files').count(), 0)

        await page.waitForFunction(() => !document.querySelector('.agent-panel .thinking'))
        await page.mouse.move(0, 0)
        await page.waitForFunction(() => !document.querySelector('.el-message'))
        await page.screenshot({ path: path.join(outputDir, `agent-files-${viewport.width}.png`), fullPage: true })
        const composer = await panel.locator('.composer').boundingBox()
        assert.ok(composer && composer.y >= 0 && composer.y + composer.height <= viewport.height + 1,
          'current file and input must stay inside the viewport')
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)

        await panel.locator('input[type="file"]').setInputFiles({ name: 'wrong.txt', mimeType: 'text/plain', buffer: Buffer.from('fixture') })
        await panel.locator('.selected-files').waitFor({ state: 'detached' })
        assert.equal(await panel.locator('.selected-files').count(), 0, 'unsupported files must not remain selected')
        assert.equal(chats.length, 2)

        for (const pendingName of ['尚未发送.docx', '再次选择.docx']) {
          await panel.locator('input[type="file"]').setInputFiles({ name: pendingName,
            mimeType: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', buffer: Buffer.from('pending fixture') })
          await panel.locator('.selected-files').waitFor()
          await selectFromList()
          await panel.locator('.selected-files').waitFor({ state: 'detached' })
          await panel.locator('.current-paper').getByText('已有的毕业论文', { exact: true }).waitFor()
        }
        assert.equal(chats.length, 2, 'list selection replaces unsent attachments without submitting')

        await revealList()
        await list.getByRole('button', { name: '添加论文', exact: true }).click()
        const add = page.getByRole('dialog', { name: '添加论文', exact: true })
        await add.getByPlaceholder('请输入论文标题').fill('已有的毕业论文')
        await add.locator('input[type="file"]').setInputFiles({ name: '同名稿件.docx',
          mimeType: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', buffer: Buffer.from('new version fixture') })
        await add.getByPlaceholder('请输入论文标题').fill('已有的毕业论文')
        await add.getByRole('button', { name: '确定', exact: true }).click()
        await add.waitFor({ state: 'hidden' })
        await page.waitForFunction(() => document.querySelectorAll('.preliminary-review .el-table__body tr').length >= 3)
        assert.equal(pageUploads, 1)
        assert.equal(deletes, 0, 'same titles must not trigger deletion or replacement')
        assert.equal(rows.length, 3)
        assert.equal(rows[0].title, rows[2].title, 'same-title test must actually create a second record with the same title')
        assert.deepEqual(errors, [])
        console.log(`PASS ${viewport.width}px: list selection, explicit file ID, no reupload, refresh, chat upload, clear, same-name preservation`)
      } catch (error) {
        console.error('Page errors:', errors)
        await page.screenshot({ path: path.join(outputDir, `agent-files-failed-${viewport.width}.png`), fullPage: true })
        throw error
      } finally {
        await page.close()
      }
    }
  } finally {
    await browser.close()
  }
}

main().catch(error => { console.error(error); process.exitCode = 1 })

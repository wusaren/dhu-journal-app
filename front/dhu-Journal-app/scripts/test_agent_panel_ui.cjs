// Simulated HTTP only. Never invokes a model, detector or production database.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const { chromium } = require('playwright')

const base = process.env.AGENT_UI_BASE_URL || 'http://127.0.0.1:5176'
const output = process.env.AGENT_UI_SCREENSHOT_DIR || path.resolve(__dirname, '../../../backend/temp/agent_panel_context_20261022')
const source = { kind: 'project_template', path: 'services/Chinese_paper_detect_templates/English_Abstract.json', sha256: 'a'.repeat(64) }
const recordSource = { kind: 'agent_tool_run', file_id: 42, title: '毕业论文', task_id: 'fixture-read-task' }
const pageData = offset => ({ file_id: 42, title: '毕业论文', section: 'format_issues', module: 'English_Abstract',
  offset, limit: 5, next_offset: offset + 5 < 14 ? offset + 5 : null, total_items: 14, returned_count: Math.min(5, 14 - offset),
  first_item: offset + 1, last_item: Math.min(offset + 5, 14), label: '格式诊断说明', counter: '条',
  display: `本页第 ${offset + 1} 至 ${Math.min(offset + 5, 14)} 条，共 14 条格式诊断说明。`,
  source: recordSource })

async function main() {
  await fs.mkdir(output, { recursive: true })
  const results = []
  const browser = await chromium.launch({ headless: true, channel: 'msedge' })
  try {
    for (const viewport of [{ width: 1440, height: 900 }, { width: 1024, height: 768 }, { width: 390, height: 844 }, { width: 320, height: 640 }]) {
      const context = await browser.newContext({ viewport })
      const page = await context.newPage()
      const errors = [], chats = [], external = []
      let active = { file_id: 42, title: '毕业论文', source: 'existing_selection' }
      let releaseFirst
      let submitted
      const firstSubmitted = new Promise(resolve => { submitted = resolve })
      const waiting = new Promise(resolve => { releaseFirst = resolve })
      page.on('pageerror', error => errors.push(error.message))
      await page.addInitScript(() => localStorage.setItem('user', JSON.stringify({ id: 1, username: '测试同学', role: 'student' })))
      await page.route('**/*', async route => {
        const request = route.request()
        const url = new URL(request.url())
        if (!['127.0.0.1', 'localhost'].includes(url.hostname)) { external.push(url.href); return route.abort() }
        if (!url.pathname.startsWith('/api/')) return route.continue()
        if (url.pathname.endsWith('/agent/current-file')) {
          if (request.method() === 'PUT') active = { file_id: request.postDataJSON().file_id, title: '另一篇论文', source: 'existing_selection' }
          if (request.method() === 'DELETE') active = null
          return route.fulfill({ json: { success: true, data: { current_file: active } } })
        }
        if (url.pathname.endsWith('/paper-format/files')) return route.fulfill({ json: { success: true, data: [
          { id: 43, title: '另一篇论文', submitDate: '2026-10-21' }] } })
        if (url.pathname.endsWith('/agent/files')) return route.fulfill({ json: { success: true, data: {
          items: [{ id: 43, title: '另一篇论文', submitDate: '2026-10-21', file_type: 'docx', selection_source: 'format_check', file_name: '另一篇论文.docx' }],
          can_select_pdf: false, truncated: false } } })
        if (url.pathname.endsWith('/agent/chat')) {
          const body = request.postData() || ''
          chats.push(body)
          if (chats.length === 1) { submitted(); await waiting }
          if (chats.length >= 4) {
            const clarify = chats.length === 4
            return route.fulfill({ json: { success: true, role: 'student', role_name: '学生用户', confidence: 0,
              intent: clarify ? 'clarification' : 'general_chat', status: clarify ? 'awaiting_input' : 'completed',
              answer: clarify ? '请选择检查范围。' : '你好，请继续。', tool_result: clarify ? {
                missing_slots: ['task_type'], clarification_options: [{ intent: 'format_check', label: '只查格式', message: '只检查格式' }]
              } : {} } })
          }
          const text = chats.length === 1
            ? '**英文摘要格式**\n\n- 行距应为 **1.25 倍**。\n- 首行缩进应为 `4 字符`。\n\n请结合原文核对。\n\n[参考](https://example.com/)'
            : chats.length === 2 ? '已读取第二页已有明细，没有重新检测。'
            : '这是最后一页已有记录，没有重新检测。\n\n<img src="https://tracker.invalid/html" onerror="window.__unsafe=1">\n\n![外部图片](https://tracker.invalid/image)\n\n[不安全链接](javascript:alert(1))'
          return route.fulfill({ json: { success: true, role: 'student', role_name: '学生用户', confidence: 0,
            intent: 'result_followup', status: 'completed', routed_by: 'ui_test_fixture', answer: text,
            plan: { steps: ['查询已有明细，不重新检测'] },
            execution_trace: [{ action: 'get_result_details', success: true }, { action: 'get_format_rules', success: true },
              { action: 'format_check', status: 'blocked' }, { action: 'internal_debug', success: true }],
            tool_result: { success: true, detail_pages: [pageData((chats.length - 1) * 5)],
              evidence_sources: [source, source, recordSource] } } })
        }
        return route.fulfill({ json: { success: true, data: [], total: 0 } })
      })
      try {
        await page.goto(base, { waitUntil: 'networkidle' })
        const panel = page.locator('.agent-panel')
        const input = panel.locator('textarea')
        await input.fill('中文输入中')
        await input.dispatchEvent('keydown', { key: 'Enter', code: 'Enter', isComposing: true })
        assert.equal(chats.length, 0, 'IME confirmation must not send')
        assert.equal(await input.inputValue(), '中文输入中')
        await input.fill('还没发送的草稿')
        const before = await page.locator('.content').boundingBox()
        await panel.getByRole('button', { name: '收起助手', exact: true }).click()
        assert.equal(await panel.isVisible(), false)
        assert.ok(await page.locator('.agent-rail').isVisible())
        const collapsed = await page.locator('.content').boundingBox()
        if (viewport.width > 1080) assert.ok(collapsed.width > before.width)
        else assert.ok(collapsed.height > viewport.height / 2, 'closing the mobile overlay leaves business content visible')
        await page.getByRole('button', { name: '展开论文助手', exact: true }).click()
        assert.equal(await input.inputValue(), '还没发送的草稿')
        await input.press('Enter')
        await firstSubmitted
        assert.equal(await panel.getByRole('status').textContent(), '正在处理')
        assert.equal(await input.inputValue(), '')
        await panel.getByRole('button', { name: '关闭助手', exact: true }).click()
        assert.equal(await panel.isVisible(), false)
        assert.equal(await page.locator('.agent-rail').count(), 0)
        assert.equal(await page.getByRole('button', { name: '打开论文助手', exact: true }).getAttribute('aria-expanded'), 'false')
        releaseFirst()
        await page.getByRole('button', { name: '打开论文助手', exact: true }).click()
        await panel.getByText('本页第 1 至 5 条，共 14 条格式诊断说明。', { exact: true }).waitFor()
        assert.equal(chats.length, 1, 'closing must not resend or cancel the request')
        assert.equal(await panel.locator('.message-row.user').count(), 1)
        assert.equal(await panel.locator('.message-row.agent').count(), 1)
        const operationRecord = panel.locator('.operation-record').first()
        await operationRecord.locator('summary').click()
        assert.ok((await operationRecord.textContent()).includes('读取已有检测明细'))
        assert.ok((await operationRecord.textContent()).includes('已拦截'))
        assert.ok(!(await operationRecord.textContent()).includes('internal_debug'))
        assert.ok((await panel.locator('.message-row.agent .message-paper').first().textContent()).includes('#42'))
        await operationRecord.locator('summary').click()
        assert.equal(await panel.locator('.message-content strong').first().textContent(), '英文摘要格式')
        assert.ok(await panel.locator('.message-content li').count() >= 2)
        assert.equal(await panel.locator('.message-content img').count(), 0)
        assert.equal(await panel.locator('.message-content a[href^="javascript:"]').count(), 0)
        assert.equal(await page.evaluate(() => window.__unsafe), undefined)
        assert.deepEqual(external, [])
        const safeLink = panel.locator('.message-content a[href="https://example.com/"]')
        assert.equal(await safeLink.getAttribute('rel'), 'noopener noreferrer')
        await panel.locator('.evidence-sources summary').click()
        assert.equal(await panel.locator('.evidence-sources li').count(), 2, 'same source is not shown twice')
        await panel.locator('.message-list').evaluate(element => { element.scrollTop = element.scrollHeight })
        const composer = await panel.locator('.composer').boundingBox()
        assert.ok(composer && composer.y >= 0 && composer.y + composer.height <= viewport.height + 1)
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
        await page.screenshot({ path: path.join(output, `panel-${viewport.width}.png`), fullPage: true })
        await panel.getByRole('button', { name: '继续查看', exact: true }).click()
        await panel.getByText('已读取第二页已有明细，没有重新检测。', { exact: true }).waitFor()
        assert.ok(chats[1].includes('第 6 条') && chats[1].includes('不重新检测'))
        await panel.getByRole('button', { name: '继续查看', exact: true }).last().click()
        await panel.locator('.message-content p').filter({ hasText: '这是最后一页已有记录，没有重新检测。' }).waitFor()
        assert.ok(chats[2].includes('第 11 条'))
        assert.equal(await panel.locator('.message-content img').count(), 0)
        assert.equal(await panel.locator('.message-content a[href^="javascript:"]').count(), 0)
        assert.equal(await page.evaluate(() => window.__unsafe), undefined)
        assert.deepEqual(external, [])
        assert.equal(await panel.locator('.page-end').count(), 1)
        await input.fill('帮我检查一下')
        await input.press('Enter')
        await panel.getByText('请选择检查范围。', { exact: true }).waitFor()
        assert.equal(await panel.getByRole('status').textContent(), '待补充信息')
        const oldOption = panel.getByRole('radio', { name: '只查格式', exact: true })
        assert.equal(await oldOption.isDisabled(), false)
        await input.fill('你好')
        await input.press('Enter')
        await panel.getByText('你好，请继续。', { exact: true }).waitFor()
        assert.equal(await oldOption.count(), 0, 'historical clarification cannot resubmit an old task')
        await page.screenshot({ path: path.join(output, `business-${viewport.width}.png`), fullPage: true })
        await panel.getByRole('button', { name: '关闭助手', exact: true }).click()
        await page.getByRole('menuitem', { name: '初审系统', exact: true }).click()
        assert.equal(await panel.isVisible(), false, 'closed stays closed across business pages')
        await page.getByRole('button', { name: '打开论文助手', exact: true }).click()
        assert.equal(await panel.locator('.message-row.agent').count(), 5)
        await panel.getByRole('button', { name: '已有论文', exact: true }).click()
        await page.getByRole('dialog').getByRole('button', { name: '选择', exact: true }).click()
        assert.ok((await panel.locator('.message-row.agent .message-paper').first().textContent()).includes('#42'), 'old reply keeps its own paper reference')
        assert.equal(await panel.getByRole('button', { name: '继续查看', exact: true }).first().isDisabled(), true,
          'old pagination cannot target a newly selected paper')
        await page.evaluate(() => {
          localStorage.setItem('user', JSON.stringify({ id: 2, username: '另一位同学', role: 'student' }))
          dispatchEvent(new Event('user-login'))
        })
        await panel.locator('.empty-state').waitFor()
        assert.equal(await panel.locator('.message-row').count(), 0, 'account switch clears the visible conversation')
        assert.deepEqual(errors, [])
        results.push({ viewport, passed: true, requests: chats.length })
        console.log(`PASS ${viewport.width}: collapse, close, draft, in-flight reply, Markdown safety, provenance, pagination, file switch`)
      } catch (error) {
        await page.screenshot({ path: path.join(output, `failure-${viewport.width}.png`), fullPage: true }).catch(() => {})
        results.push({ viewport, passed: false, error: error.stack })
        throw error
      } finally { releaseFirst(); await context.close() }
    }
  } finally {
    await fs.writeFile(path.join(output, 'evaluation.json'), JSON.stringify({ mode: 'mock_api_ui_regression', results }, null, 2))
    await browser.close()
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })

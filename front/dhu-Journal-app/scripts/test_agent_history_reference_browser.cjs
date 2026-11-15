// Browser requests are intercepted; no production data, detector or model is used.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const { chromium } = require('playwright')

const sourceId = 'a'.repeat(32)
const targetId = 'b'.repeat(32)
const runId = 'c'.repeat(32)
const reference = { conversation_id: sourceId, run_id: runId }
const row = { ...reference, conversation_title: '旧稿检查', title: '隔振实验的历史检测记录',
  file_id: 7, updated_at: 1794000000, checks: ['format_check'] }
const current = { file_id: 9, title: '当前论文', file_type: 'docx', selection_source: 'format_check' }
const output = path.resolve(__dirname, '../../../backend/temp/agent_history_reference_browser')

async function verify(browser, base, width, height) {
  const page = await browser.newPage({ viewport: { width, height }, reducedMotion: 'reduce' })
  const errors = [], submissions = [], queries = []
  const user = { id: 1, username: '离线测试', role: 'student' }
  page.on('pageerror', error => errors.push(error.message))
  await page.addInitScript(value => localStorage.setItem('user', JSON.stringify(value)), user)
  await page.route('**/*', async route => {
    const request = route.request(), url = new URL(request.url())
    if (url.origin !== base) return route.abort()
    if (!url.pathname.startsWith('/api/')) return route.continue()
    let data = {}
    if (url.pathname.endsWith('/me')) data = { user }
    else if (url.pathname.endsWith('/agent/current-file')) data = { current_file: current }
    else if (url.pathname.endsWith('/agent/conversations')) {
      data = { active_id: targetId, conversations: [{ id: targetId, title: '当前对话' }], messages: [],
        paper_tasks: [], selected_paper_task_id: null }
    } else if (url.pathname.endsWith('/reference-results')) {
      const query = url.searchParams.get('q')
      queries.push(query)
      data = { items: !query || row.title.includes(query) ? [row] : [], next_offset: null }
    } else if (url.pathname.endsWith('/agent/chat')) {
      const payload = await new Response(request.postDataBuffer(), { headers: {
        'Content-Type': request.headers()['content-type'] } }).formData()
      submissions.push(payload)
      const imported = payload.has('history_reference')
      return route.fulfill({ json: {
        success: true, role: 'student', role_name: '学生用户', status: 'completed', conversation_id: targetId,
        intent: imported ? 'result_followup' : 'general_chat', read_only_reference: imported,
        answer: imported ? '已读取旧稿原检测。' : '这是普通消息。',
        tool_result: imported ? { detail_pages: [{ history_ref: 'R-' + runId.slice(0, 12), external_reference: reference,
          file_id: 7, title: row.title, section: 'format_issues', module: 'Title', offset: 0, limit: 1,
          next_offset: submissions.length === 1 ? 1 : null, total_items: 2, label: '格式诊断说明',
          display: '标题未居中', source: { kind: 'agent_tool_run', task_id: runId } }] } : {},
      } })
    } else if (url.pathname.endsWith('/paper-format/files')) data = []
    return route.fulfill({ json: { success: true, data, total: 0 } })
  })
  try {
    await page.goto(base + '/preliminary-review', { waitUntil: 'networkidle' })
    const panel = page.locator('.agent-panel')
    const button = panel.getByRole('button', { name: '引用检测', exact: true })
    await button.click()
    const dialog = page.getByRole('dialog', { name: '引用历史检测' })
    await dialog.getByText(row.title, { exact: true }).waitFor()
    await dialog.getByRole('textbox', { name: '搜索检测记录' }).fill('隔振')
    await page.waitForResponse(response => response.url().includes('/reference-results') && response.url().includes('q=%E9'))
    assert.ok(queries.includes('隔振'))
    await dialog.locator('.el-loading-mask').waitFor({ state: 'hidden' })
    await page.screenshot({ path: path.join(output, `reference_picker_${width}.png`), animations: 'disabled' })
    await dialog.getByRole('button', { name: '引用', exact: true }).click()
    await panel.getByText('检测引用 · 只读', { exact: false }).waitFor()
    assert.equal(submissions.length, 0)
    assert.equal(await panel.getByRole('button', { name: '上传论文', exact: true }).isDisabled(), true)
    const send = panel.getByRole('button', { name: '发送消息', exact: true })
    await send.click()
    const next = panel.getByRole('button', { name: '继续查看', exact: true })
    await next.waitFor()
    assert.deepEqual(JSON.parse(submissions[0].get('history_reference')), reference)
    assert.equal(submissions[0].has('file_selection'), false)
    assert.equal(submissions[0].has('files'), false)
    const input = panel.locator('textarea')
    await input.fill('下一条普通消息')
    await next.click()
    await panel.getByText('已到最后一页', { exact: true }).waitFor()
    assert.deepEqual(JSON.parse(submissions[1].get('history_reference')), reference)
    assert.equal(await input.inputValue(), '下一条普通消息')
    assert.equal(await panel.getByText('检测引用 · 只读', { exact: false }).count(), 0)
    await send.click()
    await panel.getByText('这是普通消息。', { exact: true }).waitFor()
    assert.equal(submissions[2].has('history_reference'), false)
    assert.equal(JSON.parse(submissions[2].get('file_selection')).file_id, current.file_id)
    const bounds = await button.boundingBox()
    assert.ok(bounds && bounds.x >= 0 && bounds.x + bounds.width <= width)
    assert.deepEqual(errors, [])
    console.log(`PASS ${width}px: explicit selection, isolated multipart, same-run pagination, ordinary next message`)
  } finally {
    await page.close()
  }
}

async function main() {
  const { createServer } = await import('vite')
  const server = await createServer({ server: { host: '127.0.0.1', port: 5177 } })
  let browser
  try {
    await server.listen()
    const base = `http://127.0.0.1:${server.httpServer.address().port}`
    await fs.mkdir(output, { recursive: true })
    browser = await chromium.launch({ headless: true, channel: 'msedge' })
    await verify(browser, base, 1440, 900)
    await verify(browser, base, 320, 690)
  } finally {
    if (browser) await browser.close()
    await server.close()
  }
}

main().catch(error => { console.error(error); process.exitCode = 1 })

// Browser-only acceptance with intercepted API requests.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const { chromium } = require('playwright')

const output = path.resolve(__dirname, '../../../backend/temp/agent_preferences_browser')
const user = { id: 1, username: '离线测试', role: 'student' }
const prompt = '请记住，以后解读检测结果先列三项修改建议。'

async function verify(browser, base, width, height) {
  const page = await browser.newPage({ viewport: { width, height }, reducedMotion: 'reduce' })
  const writes = [], errors = []
  let stored = null, active = 'a'.repeat(32)
  page.on('pageerror', error => errors.push(error.message))
  await page.addInitScript(value => localStorage.setItem('user', JSON.stringify(value)), user)
  await page.route('**/*', async route => {
    const request = route.request(), url = new URL(request.url())
    if (url.origin !== base) return route.abort()
    if (!url.pathname.startsWith('/api/')) return route.continue()
    let data = {}
    if (url.pathname.endsWith('/me')) data = { user }
    else if (url.pathname.endsWith('/agent/current-file')) data = { current_file: null }
    else if (url.pathname.endsWith('/agent/conversations')) {
      if (request.method() === 'POST') active = 'b'.repeat(32)
      data = { active_id: active, conversations: [{ id: active, title: '测试对话' }], messages: [],
        paper_tasks: [], selected_paper_task_id: null }
    } else if (url.pathname.endsWith('/agent/preferences')) {
      if (request.method() === 'PUT') {
        const body = request.postDataJSON()
        writes.push({ method: 'PUT', body })
        stored = body.result_style
      } else if (request.method() === 'DELETE') {
        writes.push({ method: 'DELETE' })
        stored = null
      }
      data = { result_style: stored }
    } else if (url.pathname.endsWith('/agent/chat')) {
      return route.fulfill({ json: { success: true, role: 'student', role_name: '学生用户',
        status: 'completed', conversation_id: active, intent: 'general_chat', answer: '请确认后保存答复偏好。',
        tool_result: { preference_proposal: 'enable_priority_three' } } })
    } else if (url.pathname.endsWith('/paper-format/files')) data = []
    return route.fulfill({ json: { success: true, data, total: 0 } })
  })
  try {
    await page.goto(base + '/preliminary-review', { waitUntil: 'networkidle' })
    const panel = page.locator('.agent-panel')
    await panel.locator('textarea').fill(prompt)
    await panel.getByRole('button', { name: '发送消息', exact: true }).click()
    const confirm = panel.getByRole('button', { name: '确认保存偏好' })
    await confirm.waitFor()
    assert.deepEqual(writes, [])
    await confirm.click()
    const dialog = page.getByRole('dialog', { name: '答复偏好' })
    const toggle = dialog.getByRole('switch')
    await dialog.getByRole('button', { name: '保存偏好', exact: true }).waitFor()
    await page.waitForFunction(() => document.querySelector('[role="dialog"] [role="switch"]')?.getAttribute('aria-checked') === 'true')
    assert.deepEqual(writes, [], 'Opening the confirmation must not write the preference')
    await dialog.locator('.el-loading-mask').waitFor({ state: 'hidden' })
    await dialog.getByText('待确认', { exact: true }).waitFor()
    await page.screenshot({ path: path.join(output, `preference_confirm_${width}.png`), animations: 'disabled' })
    await dialog.getByRole('button', { name: '取消', exact: true }).click()
    await dialog.waitFor({ state: 'hidden' })
    assert.deepEqual(writes, [])
    await confirm.click()
    await dialog.getByRole('button', { name: '保存偏好', exact: true }).click()
    await dialog.waitFor({ state: 'hidden' })
    assert.deepEqual(writes, [{ method: 'PUT', body: { result_style: 'priority_three' } }])

    await panel.getByRole('button', { name: '新建对话', exact: true }).click()
    await panel.locator('.empty-state').waitFor()
    const settings = panel.getByRole('button', { name: '答复偏好', exact: true })
    await settings.click()
    await dialog.getByText('已保存', { exact: true }).waitFor()
    assert.equal(await toggle.getAttribute('aria-checked'), 'true')
    await dialog.locator('.el-switch__core').click()
    assert.equal(await toggle.getAttribute('aria-checked'), 'false')
    assert.equal(writes.length, 1, 'Toggling the draft must not write')
    await dialog.getByRole('button', { name: '移除偏好', exact: true }).click()
    await dialog.waitFor({ state: 'hidden' })
    assert.deepEqual(writes, [{ method: 'PUT', body: { result_style: 'priority_three' } }, { method: 'DELETE' }])
    await settings.click()
    await dialog.getByText('默认关闭', { exact: true }).waitFor()
    assert.equal(await toggle.getAttribute('aria-checked'), 'false')
    const box = await dialog.boundingBox()
    assert.ok(box && box.x >= 0 && box.x + box.width <= width)
    assert.deepEqual(errors, [])
    console.log(`PASS ${width}px: proposal, cancel, confirm, new conversation, explicit deletion`)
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

// Real UI and isolated Flask; the acceptance server blocks external services.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const { chromium } = require('playwright')
const base = process.env.AGENT_UI_BASE_URL || 'http://127.0.0.1:5175'
const output = path.resolve(__dirname, '../../../backend/temp/agent_conversation_delete_20261026_browser')

async function main() {
  await fs.mkdir(output, { recursive: true })
  const browser = await chromium.launch({ headless: true, channel: 'msedge' })
  const page = await browser.newPage({ viewport: { width: 1440, height: 960 } })
  const errors = [], deletions = []
  page.on('pageerror', error => errors.push(error.message))
  page.on('request', request => { if (request.method() === 'DELETE') deletions.push(new URL(request.url()).pathname) })
  const panel = page.locator('.agent-panel')
  const waitIdle = () => page.waitForFunction(() => document.querySelector('.conversation-toolbar button[aria-label="新建对话"]')?.disabled === false)
  const remove = async cancel => {
    await panel.getByRole('button', { name: '删除当前对话', exact: true }).click()
    const dialog = page.getByRole('dialog', { name: '删除对话', exact: true })
    await dialog.waitFor()
    assert.ok((await dialog.textContent()).includes('论文和检测报告会保留'))
    if (cancel) {
      await dialog.getByRole('button', { name: '取消', exact: true }).click()
      await dialog.waitFor({ state: 'hidden' })
      await waitIdle()
      return
    }
    const result = page.waitForResponse(response => response.request().method() === 'DELETE'
      && new URL(response.url()).pathname.includes('/agent/conversations/'))
    await dialog.getByRole('button', { name: '删除', exact: true }).click()
    const response = await result
    assert.equal(response.status(), 200)
    await dialog.waitFor({ state: 'hidden' })
    await waitIdle()
    return (await response.json()).data
  }
  try {
    await page.goto(base + '/login', { waitUntil: 'networkidle' })
    await page.getByPlaceholder('请输入用户名').fill('acceptance_secretary')
    await page.getByPlaceholder('请输入密码').fill('acceptance-only-password')
    await page.locator('.login-card').getByRole('button', { name: '登录', exact: true }).click()
    await page.waitForURL(url => !url.pathname.endsWith('/login'))
    await page.goto(base + '/preliminary-review', { waitUntil: 'networkidle' })
    await waitIdle()
    const initial = await page.evaluate(() => sessionStorage.getItem('agent-active-conversation'))
    await panel.getByRole('button', { name: '新建对话', exact: true }).click()
    await page.waitForFunction(old => sessionStorage.getItem('agent-active-conversation') !== old, initial)
    await waitIdle()
    const target = await page.evaluate(() => sessionStorage.getItem('agent-active-conversation'))
    await remove(true)
    assert.equal(deletions.length, 0, 'cancel must not send a deletion request')
    assert.equal(await page.evaluate(() => sessionStorage.getItem('agent-active-conversation')), target)
    await page.screenshot({ path: path.join(output, '删除入口_桌面.png'), fullPage: true })
    const result = await remove(false)
    assert.equal(result.active_id, initial)
    assert.ok(!result.conversations.some(row => row.id === target))
    assert.equal(await page.evaluate(() => sessionStorage.getItem('agent-active-conversation')), initial)
    await page.reload({ waitUntil: 'networkidle' })
    await waitIdle()
    assert.equal(await page.evaluate(() => sessionStorage.getItem('agent-active-conversation')), initial)
    const last = await remove(false)
    assert.notEqual(last.active_id, initial)
    assert.equal(last.conversations.length, 1)
    assert.equal(last.messages.length, 0)
    await panel.locator('.empty-state').waitFor()
    assert.equal(await page.locator('.preliminary-review .el-table__body tr').count(), 1,
      'the artificial business paper must still be present')
    await page.setViewportSize({ width: 320, height: 640 })
    const button = await panel.getByRole('button', { name: '删除当前对话', exact: true }).boundingBox()
    assert.ok(button && button.x >= 0 && button.x + button.width <= 320)
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
    await page.screenshot({ path: path.join(output, '删除入口_320.png'), fullPage: true })
    assert.deepEqual(errors, [])
    console.log('PASS cancel, confirm, switch history, persisted deletion, last-conversation replacement, business paper retention, 320px layout')
  } finally {
    await browser.close()
  }
}

main().catch(error => { console.error(error); process.exitCode = 1 })

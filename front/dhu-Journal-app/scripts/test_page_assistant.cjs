// Render the production bundle with isolated responses; no request reaches an account or model.
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const path = require('node:path')
const dist = path.resolve(__dirname, '../dist')
const user = { id: 51, username: 'workspace-test', role: 'student' }
async function main() {
  const browser = await chromium.launch({ channel: 'msedge', headless: true })
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 960 } })
    page.setDefaultTimeout(8000)
    const runs = [], chats = [], errors = []
    page.on('pageerror', e => errors.push(String(e)))
    await page.addInitScript(u => localStorage.setItem('user', JSON.stringify(u)), user)
    await page.route('**/*', async route => {
      const req = route.request(), url = new URL(req.url()), p = url.pathname
      if (!['localhost', '127.0.0.1'].includes(url.hostname)) return route.abort()
      if (!p.startsWith('/api/')) return route.fulfill({ path: p.startsWith('/assets/') ? path.join(dist, p) : path.join(dist, 'index.html') })
      let body = { success: true, data: {} }
      if (p.endsWith('/me')) body = { user, data: { user } }
      if (p.includes('/conversations')) body.data = { active_id: 'sync-test', conversations: [{ id: 'sync-test', title: '演示' }], messages: [] }
      if (p.endsWith('/draft')) body.data = { revision: 1, fields: { title: '', discipline: '', direction: '', requirements: '', completed_work: '', outcome_type: 'unspecified' } }
      if (p.endsWith('/knowledge/resources')) body.data = { items: [], total: 0, counts: {}, categories: [
        { id: 'templates', name: '模板与参考论文', kinds: [] }, { id: 'terms', name: '专业术语库', kinds: [] },
        { id: 'standards', name: '论文专业规范', kinds: [] }] }
      if (p.endsWith('/save-temp')) body.data = { file_id: 51 }
      if (p.endsWith('/paper-checks/runs') && req.method() === 'POST') {
        runs.push(req.postDataJSON())
        body = { success: false, data: { accepted: false }, message: '测试：请求未被接受' }
      }
      if (p.endsWith('/agent/chat')) { chats.push(req.postData()); body = { success: true, intent: 'general_chat', answer: '仅说明当前选项。', status: 'completed', role: 'student' } }
      return route.fulfill({ json: body })
    })
    await page.goto('http://127.0.0.1:5173/degree-papers')
    await page.getByRole('button', { name: '展开论文助手', exact: true }).click()
    const hint = page.getByRole('region', { name: '当前页面提示' })
    await hint.getByText('写作指导', { exact: true }).waitFor()
    await page.locator('.writing-form .el-select__wrapper').click()
    await page.getByRole('option', { name: '算法与应用结合' }).click()
    await hint.getByText('成果形式：算法与应用结合').waitFor()
    await page.getByRole('button', { name: '收起助手', exact: true }).click()
    await page.getByRole('navigation', { name: '学位论文功能' }).getByRole('button', { name: '论文检测', exact: true }).click()
    const detector = page.locator('.thesis-detector')
    await detector.getByText('格式检测', { exact: true }).click()
    await detector.getByText('结构合理性', { exact: true }).click()
    await detector.locator('input[type=file]').setInputFiles({ name: '人工同步测试.docx', mimeType: 'application/octet-stream', buffer: Buffer.from('synthetic') })
    await page.getByRole('button', { name: '展开论文助手', exact: true }).click()
    await hint.getByText('页面论文：人工同步测试').waitFor()
    await hint.getByText('结构合理性', { exact: true }).waitFor()
    assert.equal(runs.length, 0)
    assert.equal(chats.length, 0)
    await page.getByRole('button', { name: '当前勾选的项目分别检查什么？' }).click()
    await page.getByRole('button', { name: '发送消息' }).click()
    await page.getByText('仅说明当前选项。', { exact: true }).waitFor()
    assert.match(chats[0], /"workspace":\{[^}]*结构合理性/)
    assert.match(chats[0], /"paper_state":"local_selected"/)
    assert.match(chats[0], /"start_available":true/)
    assert.equal(runs.length, 0)
    await hint.getByRole('button', { name: '按页面配置开始检测' }).click()
    await hint.getByText('请求未完成', { exact: true }).waitFor()
    assert.equal(runs.length, 1)
    assert.equal(runs[0].file_id, 51)
    assert.equal(runs[0].kind, 'structure')
    assert.equal(chats.length, 1)
    await page.getByRole('navigation', { name: '学位论文功能' }).getByRole('button', { name: '检测历史', exact: true }).click()
    await hint.getByText('检测历史', { exact: true }).waitFor()
    assert.doesNotMatch(await hint.innerText(), /人工同步测试/)
    await page.getByRole('tab', { name: '教务秘书' }).click()
    await hint.getByText('准备批次', { exact: true }).waitFor()
    await page.getByRole('navigation', { name: '学位论文功能' }).getByRole('button', { name: '检测历史', exact: true }).click()
    await hint.getByText('批次历史', { exact: true }).waitFor()
    await page.goto('http://127.0.0.1:5173/knowledge')
    await page.getByRole('tab', { name: /专业术语库/ }).click()
    const expand = page.getByRole('button', { name: '展开论文助手', exact: true })
    if (await expand.isVisible()) await expand.click()
    await hint.getByText('专业术语库', { exact: true }).waitFor()
    assert.equal(chats.length, 1)
    assert.equal(runs.length, 1)
    assert.deepEqual(errors, [])
    console.log('PASS: writing, hidden panel, selection, read-only chat snapshot, exact check submission, rejection, history, batch and knowledge tabs')
  } finally { await browser.close() }
}
main().catch(e => { console.error(e); process.exitCode = 1 })

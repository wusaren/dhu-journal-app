// Real authentication/uploads/previews/soft removal on isolated SQLite and artificial text files.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const crypto = require('node:crypto')
const { chromium } = require('playwright')
const base = process.env.WORKSPACE_LIVE_BASE, output = process.env.WORKSPACE_LIVE_OUTPUT
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(base || '') || !output) throw new Error('Use verify_workspace_live.py --knowledge-management-only')
const digest = raw => crypto.createHash('sha256').update(raw).digest('hex')
async function main() {
  await fs.mkdir(path.join(output, 'screenshots'), { recursive: true }); await fs.mkdir(path.join(output, 'downloads'), { recursive: true })
  const browser = await chromium.launch({ headless: true, channel: 'msedge' }), results = [], errors = [], external = [], audit = []
  async function login(width, username) {
    const context = await browser.newContext({ viewport: { width, height: 1000 }, acceptDownloads: true }), page = await context.newPage()
    page.setDefaultTimeout(20000)
    page.on('pageerror', error => errors.push(error.message))
    await page.route('**/*', route => { const url = new URL(route.request().url()); if (!['localhost', '127.0.0.1'].includes(url.hostname)) { external.push(url.href); return route.abort() }; return route.continue() })
    page.on('response', response => { const url = new URL(response.url()); if (url.pathname.startsWith('/api/')) audit.push({ path: url.pathname, method: response.request().method(), status: response.status() }) })
    const health = await page.request.get(base + '/acceptance/workspace-health'); assert.equal((await health.json()).mode, 'isolated_real_workspace')
    await page.goto(base + '/login', { waitUntil: 'networkidle' })
    await page.getByPlaceholder('请输入用户名', { exact: true }).fill(username)
    await page.getByPlaceholder('请输入密码', { exact: true }).fill('acceptance-only-password')
    await page.locator('.login-form').getByRole('button', { name: '登录', exact: true }).click()
    await page.getByRole('textbox', { name: '论文题目', exact: true }).waitFor()
    if (width <= 1080 && await page.getByRole('button', { name: '收起助手', exact: true }).isVisible()) await page.getByRole('button', { name: '收起助手', exact: true }).click()
    return { context, page }
  }
  try {
    for (const width of [1440, 1100, 390, 320]) {
      const owner = await login(width, 'acceptance_secretary'), page = owner.page
      let student
      try {
        await page.locator('.work-menu').getByRole('menuitem', { name: '知识库', exact: true }).click()
        const catalog = page.locator('.knowledge-view'), dialog = page.getByRole('dialog', { name: '添加知识资料', exact: true })
        await catalog.getByRole('combobox', { name: '资料类型', exact: true }).press('Enter')
        await page.getByRole('option', { name: '专业优秀论文', exact: true }).click()
        await page.waitForURL(url => url.searchParams.get('kind') === 'excellent_paper')
        await catalog.locator('.knowledge-header').getByRole('button', { name: '添加资料', exact: true }).click()
        await dialog.getByText('专业优秀论文', { exact: true }).waitFor()
        assert.equal(await dialog.getByRole('checkbox', { name: '对其他已登录用户共享', exact: true }).isChecked(), false)
        await dialog.getByRole('button', { name: '添加资料', exact: true }).click()
        await dialog.getByText('请选择文件，并填写资料名称、来源和有效类型。', { exact: true }).waitFor()
        const privateTitle = `人工私有资料${width}`
        const raw = Buffer.from('人工资料：用于验证本地知识库上传、预览、权限和移除流程。\n不包含真实论文或正式规范。\n'.repeat(3))
        await dialog.locator('input[type=file]').setInputFiles({ name: privateTitle + '.txt', mimeType: 'text/plain', buffer: raw })
        await dialog.getByRole('textbox', { name: '资料来源', exact: true }).fill('人工资料维护验收')
        assert.equal(await dialog.getByRole('textbox', { name: '资料名称', exact: true }).inputValue(), privateTitle)
        await dialog.getByRole('button', { name: '取消', exact: true }).click()
        await page.locator('.el-message-box').getByRole('button', { name: '继续填写', exact: true }).click()
        assert.equal(await dialog.getByRole('textbox', { name: '资料来源', exact: true }).inputValue(), '人工资料维护验收')
        const uploaded = page.waitForResponse(response => new URL(response.url()).pathname === '/api/knowledge/resources' && response.request().method() === 'POST')
        await dialog.getByRole('button', { name: '添加资料', exact: true }).click()
        const saved = await (await uploaded).json(); assert.equal(saved.success, true, saved.message)
        const resource = saved.data
        assert.equal(resource.kind, 'excellent_paper'); assert.equal(resource.shared, false); assert.equal(resource.sha256, digest(raw))
        await dialog.waitFor({ state: 'hidden' })
        await page.locator('.knowledge-preview .document-text').waitFor()
        assert.equal((await page.locator('.knowledge-preview .document-text').innerText()).trim(), raw.toString().trim())
        await page.locator('.knowledge-preview').getByText('仅上传者', { exact: true }).waitFor()
        assert.equal(new URL(page.url()).searchParams.get('q'), privateTitle)
        const pending = page.waitForEvent('download')
        await page.locator('.knowledge-preview .preview-heading').getByRole('button', { name: '下载原件', exact: true }).click()
        const download = await pending, target = path.join(output, `downloads/private-${width}.txt`)
        await download.saveAs(target); assert.equal(digest(await fs.readFile(target)), digest(raw))
        await page.waitForFunction(() => !document.querySelector('.el-message'))
        await page.mouse.move(5, 65)
        await page.screenshot({ path: path.join(output, `screenshots/private-detail-${width}.png`), animations: 'disabled' })
        await page.getByRole('button', {name:'返回资料列表'}).click(); await page.locator('.knowledge-preview').waitFor({ state: 'hidden' })

        student = await login(width, 'acceptance_student')
        assert.equal((await student.page.request.get(base + '/api/knowledge/resources/' + resource.id)).status(), 404)
        const studentPrivate = await student.page.request.get(base + '/api/knowledge/resources?category=templates&kind=excellent_paper&q=' + encodeURIComponent(privateTitle))
        assert.equal((await studentPrivate.json()).data.total, 0)
        const removeButton = catalog.getByRole('button', { name: '移除' + privateTitle, exact: true })
        await removeButton.click()
        await page.locator('.el-message-box').getByRole('button', { name: '取消', exact: true }).click()
        await catalog.getByRole('button', { name: privateTitle, exact: true }).waitFor()
        const removed = page.waitForResponse(response => new URL(response.url()).pathname === '/api/knowledge/resources/' + resource.id && response.request().method() === 'DELETE')
        await removeButton.click(); await page.locator('.el-message-box').getByRole('button', { name: '移除', exact: true }).click()
        assert.equal((await (await removed).json()).success, true)
        await catalog.getByText('没有匹配的资料', { exact: true }).waitFor()
        assert.equal((await page.request.get(base + '/api/knowledge/resources/' + resource.id + '/download')).status(), 404)

        await catalog.locator('.knowledge-header').getByRole('button', { name: '添加资料', exact: true }).click()
        const sharedTitle = `人工共享资料${width}`
        await dialog.locator('input[type=file]').setInputFiles({ name: sharedTitle + '.csv', mimeType: 'text/csv', buffer: Buffer.from('term,definition\nexample,Artificial definition\n') })
        await dialog.getByRole('textbox', { name: '资料来源', exact: true }).fill('人工资料维护验收')
        await dialog.getByText('对其他已登录用户共享', { exact: true }).click()
        assert.equal(await dialog.getByRole('checkbox', { name: '对其他已登录用户共享', exact: true }).isChecked(), true)
        await page.waitForFunction(() => !document.querySelector('.el-message'))
        await page.screenshot({ path: path.join(output, `screenshots/shared-upload-${width}.png`), animations: 'disabled' })
        const sharedResponse = page.waitForResponse(response => new URL(response.url()).pathname === '/api/knowledge/resources' && response.request().method() === 'POST')
        await dialog.getByRole('button', { name: '添加资料', exact: true }).click()
        const shared = (await (await sharedResponse).json()).data; assert.equal(shared.shared, true)
        await page.locator('.knowledge-preview .preview-table').getByText('Artificial definition', { exact: true }).waitFor()
        await student.page.locator('.work-menu').getByRole('menuitem', { name: '知识库', exact: true }).click()
        await student.page.getByRole('button', { name: sharedTitle, exact: true }).waitFor()
        assert.equal(await student.page.locator('.knowledge-header').getByRole('button', { name: '添加资料', exact: true }).count(), 0)
        assert.equal(await student.page.getByRole('button', { name: '移除' + sharedTitle, exact: true }).count(), 0)
        assert.equal((await student.page.request.delete(base + '/api/knowledge/resources/' + shared.id)).status(), 403)
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
        results.push({ width, passed: true, real_upload_preview_download: true, context_kind_preserved: true, private_and_shared_access: true, soft_removal: true })
      } catch (error) { await page.screenshot({ path: path.join(output, `screenshots/failure-${width}.png`), animations: 'disabled' }); throw error }
      finally { await student?.context.close(); await owner.context.close() }
    }
    assert.deepEqual(errors, []); assert.deepEqual(external, [])
    assert.equal(audit.filter(row => row.path === '/api/agent/chat').length, 0)
    await fs.writeFile(path.join(output, 'acceptance.json'), JSON.stringify({ results, errors, external, audit, real_http: true, artificial_files: true, models: 0 }, null, 2))
    console.log(JSON.stringify({ passed: true, results, output }))
  } finally { await browser.close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })

// Real local UI, no mocks. Generation is opt-in and never retried by this test.
const assert = require('node:assert/strict')
const { createHash } = require('node:crypto')
const { chromium, request } = require('playwright')

async function main() {
  const base = 'http://127.0.0.1:5173'
  const title = '面向极端事件的时间序列预测算法研究'
  const run = process.env.ACCEPTANCE_STRUCTURE_RUN
  assert.match(run, /^[a-f0-9]{32}-\d+-structure$/)
  assert.ok(process.env.ACCEPTANCE_STUDENT_PASSWORD)
  const browser = await chromium.launch({ channel: 'msedge', headless: true })
  const anon = await request.newContext({ baseURL: base })
  try {
    const ctx = await browser.newContext({ viewport: { width: 1580, height: 1080 } })
    const page = await ctx.newPage()
    page.setDefaultTimeout(20000)
    await page.goto(base + '/login')
    await page.getByPlaceholder('请输入用户名', { exact: true }).fill('1001')
    await page.getByPlaceholder('请输入密码', { exact: true }).fill(process.env.ACCEPTANCE_STUDENT_PASSWORD)
    await page.locator('.login-form').getByRole('button', { name:'登录', exact:true }).click()
    await page.waitForURL(url => !url.pathname.endsWith('/login'))

    async function verify(area, paperTitle, scope) {
      const inline = scope.getByLabel('预览 PDF：' + paperTitle, {exact:true})
      const download = scope.getByLabel('下载 PDF：' + paperTitle, {exact:true})
      for (const [action, hint] of [[inline, '预览 PDF'], [download, '下载 PDF']]) {
        assert.equal((await action.innerText()).trim(), '')
        await action.hover()
        await page.getByRole('tooltip', {name: hint, exact: true}).waitFor()
      }
      if (area === '知识库') {
        assert.equal(await scope.locator('.resource-actions').locator('button,a').count(), 2)
      }
      const href = new URL(await inline.getAttribute('href'), base)
      const attachment = new URL(await download.getAttribute('href'), base)
      assert.equal(href.origin, base)
      assert.equal(attachment.origin, base)
      assert.equal(href.pathname, attachment.pathname)
      const digest = href.searchParams.get('expected_sha256')
      assert.match(digest, /^[a-f0-9]{64}$/)
      assert.equal(attachment.searchParams.get('expected_sha256'),digest)
      const [resp, popup] = await Promise.all([
        ctx.waitForEvent('response', r => r.url() === href.href && r.status() < 400),
        page.waitForEvent('popup'), inline.click(),
      ])
      assert.match(resp.headers()['content-disposition'], /^inline;/)
      assert.match(resp.headers()['content-type'], /^application\/pdf/)
      const head = await ctx.request.get(href.href, {headers:{Range:'bytes=0-7'}})
      assert.equal(head.status(),206)
      assert.ok((await head.body()).subarray(0,5).equals(Buffer.from('%PDF-')))
      await head.dispose()
      await popup.close()

      const [file] = await Promise.all([page.waitForEvent('download'), download.click()])
      assert.match(file.suggestedFilename(), /\.pdf$/i)
      const hash = createHash('sha256')
      let size = 0
      for await (const piece of await file.createReadStream()) { hash.update(piece); size += piece.length }
      assert.equal(hash.digest('hex'), digest)
      const denied = []
      for (const url of [href, attachment]) {
        const r = await anon.get(url.href, {maxRedirects:0, headers:{Accept:'application/json', Range:'bytes=0-7'}})
        assert.ok([401,403].includes(r.status()) || (r.status() === 302 && new URL(r.headers().location,base).pathname === '/login'))
        assert.doesNotMatch(r.headers()['content-type'] || '', /application\/pdf/)
        denied.push(r.status()); await r.dispose()
      }
      console.log(JSON.stringify({area, title:paperTitle, digest, downloaded_bytes:size, anonymous:denied}))
    }
    if (!process.argv.includes('--writing-only')) {
      await page.goto(base+'/knowledge?category=templates&kind=excellent_paper&q='+encodeURIComponent(title))
      const row = page.getByRole('row').filter({hasText:title})
      await verify('知识库',title,row)
      await row.getByRole('button',{name:title,exact:true}).click()
      const detail = page.getByRole('region',{name:'当前参考论文'})
      await detail.locator('.paper-profile .profile-meta').first().waitFor()
      assert.equal(await detail.locator('.outcome-review').count(),0)
      assert.equal((await detail.getByLabel('预览 PDF：'+title,{exact:true}).innerText()).trim(),'')
      await detail.getByRole('button',{name:'返回资料列表'}).click()
      await page.goto(base+'/degree-papers?role=student&view=history&run='+run)
      const paper = page.locator('article.reference-paper').filter({hasText:title})
      await verify('结构报告',title,paper)
    }
    if (!process.argv.includes('--generate-once')) return
    await page.goto(base+'/degree-papers?role=student&view=writing')
    const fields = {'论文题目':'基于时序预测的运维指标异常检测','所属专业':'计算机科学与技术',
      '研究方向':'时间序列预测与运维异常检测','研究内容与关键技术':'利用服务器运维指标训练预测模型，检测异常，并开发告警展示平台。',
      '论文结构问题':'算法对比实验和告警平台测试如何分章？'}
    for (const [label,value] of Object.entries(fields)) await page.getByRole('textbox',{name:label, exact:true}).fill(value)
    const outcome = page.locator('.el-select').filter({has:page.getByRole('combobox',{name:'成果形式'})})
    if (!(await outcome.innerText()).includes('算法与应用结合')) {
      await outcome.locator('.el-select__wrapper').click()
      await page.getByRole('option',{name:'算法与应用结合',exact:true}).click()
    }
    const reply = page.waitForResponse(r => r.url().endsWith('/advice/generate') && r.request().method()==='POST', {timeout:250000})
    await page.getByRole('button',{name:'生成结构建议',exact:true}).click()
    const body = await (await reply).json()
    assert.ok(body.success, JSON.stringify({code:body.code,message:body.message}))
    const selected = body.data.automatic_references.papers
    const picked = selected.find(p=>p.title===title) || selected.find(p=>p.resource_id.startsWith('zh-degree-'))
    assert.ok(picked,'No newly opened paper in the generated recommendations')
    const result = page.getByRole('region',{name:'论文结构建议'})
    await result.getByRole('button',{name:'询问这份建议'}).waitFor()
    await verify('新生成的写作建议', picked.title, result.locator('.reviewed-reference').filter({hasText:picked.title}))
  } finally { await anon.dispose(); await browser.close() }
}
main().catch(err => {console.error(err.message); process.exitCode=1})

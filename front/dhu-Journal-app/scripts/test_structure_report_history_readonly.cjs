const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const { chromium } = require('playwright')
const base = 'http://127.0.0.1:5173'
const inputs = path.resolve(process.argv[2]), sourceFile = path.resolve(process.argv[3]), out = path.resolve(process.argv[4])
const json = async file => JSON.parse(await fs.readFile(file, 'utf8'))

async function main() {
  const sources = await json(sourceFile)
  const writes = [], reports = []
  assert.ok(process.env.ACCEPTANCE_STUDENT_PASSWORD)
  await fs.mkdir(out,{recursive:true})
  const browser = await chromium.launch({channel:'msedge',headless:true})
  try {
    const ctx = await browser.newContext({viewport:{width:1440,height:1000},serviceWorkers:'block'})
    await ctx.route('**/api/**', route => {
      const req = route.request(), url = new URL(req.url())
      if (['GET','HEAD','OPTIONS'].includes(req.method()) || (req.method()==='POST' && url.pathname==='/api/login')) return route.continue()
      writes.push(req.method()+' '+url.pathname); return route.abort()
    })
    const page = await ctx.newPage()
    await page.goto(base+'/login')
    await page.getByPlaceholder('请输入用户名',{exact:true}).fill('1001')
    await page.getByPlaceholder('请输入密码',{exact:true}).fill(process.env.ACCEPTANCE_STUDENT_PASSWORD)
    await page.locator('.login-form').getByRole('button',{name:'登录',exact:true}).click()
    await page.waitForURL(url=>url.pathname!=='/login')
    for (const key of ['measured','missing']) {
      const {id,adviceId} = await json(path.join(inputs,key+'-receipt.json'))
      const saved = page.waitForResponse(r=>new URL(r.url()).pathname==='/api/paper-checks/runs/'+id && r.request().method()==='GET')
      await page.goto(base+'/degree-papers?role=student&view=history&run='+id)
      const response = await saved
      assert.equal(response.status(),200)
      const payload = (await response.json()).data
      assert.equal(payload.record.id,id); assert.equal(payload.record.writingOrigin.adviceId,adviceId)
      const report = page.locator('.structure-result:visible')
      await report.waitFor()
      assert.deepEqual(await report.locator(':scope > section > h3').allTextContents(), ['01论文结构','02规则检查结果','03结构问题与修改建议','04相关优秀论文'])
      assert.equal(await report.locator('details[open], blockquote:visible').count(),0)
      const overview = report.getByRole('region',{name:'结构问题与修改建议'})
      const displayed = await overview.innerText()
      console.log(key,displayed)
      assert.match(displayed,/第三章 平台实现[\s\S]*不必为此另设一章/)
      assert.equal(await report.getByRole('heading',{name:'章节与正文核对'}).count(),0)
      await report.screenshot({path:path.join(out,key+'-overview.png')})
      assert.equal(await overview.getByText(/查看本稿依据|查看已确认部分的依据/).count(),0)
      assert.equal(await overview.locator('blockquote').count(),0)
      if (key === 'measured') {
        assert.equal(await overview.locator('.revision-list > li').count(),0)
        assert.match(displayed,/未发现明显结构问题/)
      } else {
        assert.equal(await overview.locator('.revision-list > li').count(),1)
        assert.match(displayed,/摘要/); assert.match(displayed,/第四章 对比实验/); assert.match(displayed,/误报/); assert.match(displayed,/修改建议/)
        await overview.getByText('判断说明',{exact:true}).click()
        assert.match(await overview.innerText(),/误报率/)
      }
      const evidence = payload.result.data.semantic_review.findings.find(f=>f.axis==='validation').evidence
      for (const n of [3,14]) assert.ok(evidence.some(e=>e.paragraph===n && e.text===sources[key].paragraphs[n-1]), '保存的引用须仍与原稿一致')
      reports.push({run:id,adviceId,displayed,verifiedParagraphs:[3,14]})
    }
    if (process.argv.includes('--references')) {
      const basePath = '/api/paper-checks/runs'
      const list = await (await ctx.request.get(base+basePath, {params:{kind:'structure',q:'运维',page:1,page_size:50}})).json()
      let found = false
      for (const row of list.data.items.filter(row=>row.kind === 'structure')) {
        const saved = await (await ctx.request.get(base+basePath+'/'+row.id)).json()
        const refs = saved.data?.result?.data?.knowledge_structure?.references
        if (!refs?.length) continue
        await page.goto(base+'/degree-papers?role=student&view=history&run='+row.id)
        const section = page.getByRole('region',{name:'相关优秀论文',exact:true})
        for (const width of [1440,390]) {
          await page.setViewportSize({width,height:960})
          const papers = section.locator('article.reference-paper')
          await papers.first().waitFor()
          assert.equal(await papers.count(),refs.length)
          for (const [i,ref] of refs.slice(0,2).entries()) {
            const paper = papers.nth(i)
            assert.equal(await paper.locator('.paper-title').innerText(),ref.title)
            for (const label of ['预览 PDF：','下载 PDF：']) await paper.getByLabel(label+ref.title,{exact:true}).waitFor()
            await paper.getByRole('button',{name:'查看论文结构',exact:true}).click()
            const dialog = page.getByRole('dialog',{name:'论文结构',exact:true})
            await dialog.getByRole('heading',{name:ref.title,exact:true}).waitFor()
            assert.equal(await dialog.locator('.reference-outline ol > li').count(),ref.chapters.length)
            await page.keyboard.press('Escape'); await dialog.waitFor({state:'hidden'})
          }
          await section.screenshot({path:path.join(out,'references-'+width+'.png')})
        }
        found=true; console.log('已核对相关优秀论文：'+refs.length+' 篇，桌面和小屏结构入口均指向本轮记录。');break
      }
      assert.ok(found,'账号暂无带参照论文的运维报告')
    }
    assert.deepEqual(writes,[])
    await fs.writeFile(path.join(out,'result.json'),JSON.stringify({reports,nonLoginWriteAttempts:writes},null,2))
    console.log('两份历史报告验收通过；除登录外写请求为 0。')
  } finally { await browser.close() }
}
main().catch(err=>{console.error(err);process.exitCode=1})

// Actual student page, real routes and local-only model from verify_structure_demo.py --local --page.
const assert = require('node:assert/strict'), fs = require('node:fs'), path = require('node:path')
const { chromium } = require('playwright')
const base = process.env.CHAPTER_TEST_URL, out = process.env.CHAPTER_TEST_OUT
assert(/^http:\/\/127\.0\.0\.1:\d+$/.test(base))
const cases = [
  ['ops', JSON.parse(process.env.CHAPTER_TEST_FIELDS), '算法与应用结合', true],
  ['monitor', {title:'基于STM32的智能温室大棚监控系统设计与实现',discipline:'计算机科学与技术',
    direction:'温室环境监控',completed_work:'采集温室环境数据，在手机端查看监控信息。',
    requirements:'采集方式、系统实现与平台测试怎样组织？'},'应用为主',true],
  ['no-match',{title:'敦煌唐代绢本供养人衣纹图像的断代考释',discipline:'美术史',
    direction:'敦煌供养人图像考据',completed_work:'比较衣纹样式与题记年代。',requirements:'材料与论证如何分章？'},'尚未确定',false]
]
async function main() {
  const browser = await chromium.launch({channel:'msedge',headless:true})
  try {
    const page = await browser.newPage({viewport:{width:1440,height:1000}})
    await page.route('**/*',route=> new URL(route.request().url()).origin === base ? route.continue() : route.abort())
    page.setDefaultTimeout(25000)
    const button = (root,name) => root.getByRole('button',{name,exact:true})
    const wait = suffix => page.waitForResponse(r=>new URL(r.url()).pathname.endsWith(suffix),{timeout:200000})
    page.on('pageerror', err=>console.error('page:',err.message))
    page.on('console', m=>{if(m.type()==='error') console.error(m.text().slice(0,280))})
    await page.goto(base+'/login')
    await page.getByPlaceholder('请输入用户名',{exact:true}).fill('acceptance_student')
    await page.getByPlaceholder('请输入密码',{exact:true}).fill('acceptance-only-password')
    await button(page.locator('.login-form'),'登录').click()
    for (const [name,fields,outcome,matched] of cases) {
      if(process.env.CHAPTER_TEST_CASE && process.env.CHAPTER_TEST_CASE!==name) continue
      for (const [label,key] of Object.entries({'论文题目':'title','所属专业':'discipline','研究方向':'direction',
        '研究内容与关键技术':'completed_work','论文结构问题':'requirements'}))
        await page.getByRole('textbox',{name:label,exact:true}).fill(fields[key])
      await page.locator('.el-select__wrapper').filter({has:page.getByRole('combobox',{name:'成果形式'})}).click()
      await page.getByRole('option',{name:outcome,exact:true}).click()
      const pp=wait('/advice/preview')
      const gp=wait('/advice/generate')
      await button(page,'生成结构建议').click()
      const reply=await (await pp).json()
      assert(reply.success,JSON.stringify(reply))
      const preview=reply.data, notes=(preview.reference_structures || []).flatMap(p=>p.notes)
      assert(preview.sources.every(s=>s.content_kind==='paper_reference'))
      if(matched) assert(notes.length && preview.sources.some(s=>/^第\d+章 .+ · PDF 第\d+页$/.test(s.section)),JSON.stringify(preview.automatic_references))
      else assert(!preview.sources.length && !preview.automatic_references.papers.length)
      if(name==='monitor') assert(preview.automatic_references.papers.every(p =>
        p.checks.some(c=>c.status==='supported' && /温室|大棚/.test(c.matched_term || ''))))
      const response=await (await gp).json()
      assert(response.success,JSON.stringify(response))
      const r=response.data, ui=page.locator('.writing-advice .advice-content')
      await ui.locator('.numbered-outline > li').first().waitFor()
      assert.equal(await ui.locator('.numbered-outline > li').count(),r.advice.outline.length)
      assert(r.advice.outline.slice(0,-1).every(c=>c.children.length && c.children.every(s=>s.children.length)))
      assert(r.advice.outline.at(-1).children.length && r.advice.outline.at(-1).children.every(s=>s.children.length===0))
      if(name==='ops') assert.equal(await ui.getByRole('region',{name:'分章位置核对'}).count(),0)
      const checked=[]
      if(matched) {
        for(const e of r.advice.evidence) {
          const s=r.sources.find(x=>x.citation_id===e.citation_id)
          if(!/^第\d+章 .+ · PDF 第\d+页$/.test(s.section)) continue
          const index=r.advice.outline.findIndex(c=>c.evidence_ids?.includes(e.id))
          if(index<0) continue
          const link=button(ui.locator('.numbered-outline > li').nth(index),'查看引用原文')
          await link.click()
          const dlg=page.getByRole('dialog',{name:'本次原文摘录'})
          const passage=dlg.locator('.chapter-passage').filter({has:page.getByText(e.quote,{exact:true})}).filter({has:page.getByText(s.section,{exact:true})})
          assert.equal(await passage.locator('pre').textContent(),e.quote)
          const original=wait('/knowledge/citations/'+e.citation_id)
          await button(passage,'查看原片段').click()
          const data=(await (await original).json()).data
          assert(data.sha256===s.sha256 && data.resource_id===s.resource_id && data.excerpt.includes(e.quote))
          const drawer=page.locator('.el-drawer:visible').filter({has:page.locator('.excerpt-body')}).last()
          assert.equal(await drawer.locator('.excerpt-body pre').textContent(),data.excerpt)
          await page.screenshot({path:path.join(out,name+'-source.png')})
          await drawer.locator('.el-drawer__close-btn').click()
          await drawer.waitFor({state:'hidden'})
          checked.push({id:e.citation_id,section:s.section})
        }
        assert(checked.length)
      } else assert(!r.advice.evidence.length)
      await ui.locator('.numbered-outline').scrollIntoViewIfNeeded()
      await page.screenshot({path:path.join(out,name+'-outline.png')})
      const record={name,references:preview.automatic_references.papers.map(p=>p.title),notes,checked,
        layout:r.chapter_layout,chapters:r.advice.outline.map(c=>c.title),advice:r.advice}
      fs.writeFileSync(path.join(out,name+'.json'),JSON.stringify(record,null,2))
      console.log(name,JSON.stringify({checked,layout:r.chapter_layout,chapters:record.chapters}))
    }
  } finally { await browser.close() }
}
main().catch(e=>{console.error(e);process.exitCode=1})

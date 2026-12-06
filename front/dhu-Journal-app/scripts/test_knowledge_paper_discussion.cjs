const assert = require('node:assert/strict')
const path = require('node:path')
const fs = require('node:fs/promises')
const { chromium } = require('playwright')
const papers = [
  {id:'dhu-master-2025-shenzijian',title:'基于预训练模型的运维指标预测及异常发现研究', fifth:'智能运维系统设计与实现'},
  {id:'dhu-master-2025-wangyicong',title:'挖掘潜在对象和自支持原型的小样本语义分割方法研究', fifth:'织物疵点分割系统'}]
const compact = s => s.replace(/\s/g,'')
async function main(){
  const { WORKSPACE_LIVE_BASE:base, WORKSPACE_LIVE_OUTPUT:output } = process.env
  assert.match(base,/^http:\/\/127\.0\.0\.1:\d+$/)
  assert.equal((await fetch(base+'/acceptance/workspace-health').then(r=>r.json())).mode,'isolated_real_workspace')
  const browser = await chromium.launch({channel:'msedge',headless:true})
  try {
    const page = await browser.newPage({viewport:{width:1560,height:1000}})
    page.setDefaultTimeout(25000)
    const errors=[], evidence=[]
    page.on('pageerror',e=>errors.push(e.message))
    await page.goto(base+'/login')
    await page.getByPlaceholder('请输入用户名',{exact:true}).fill('acceptance_student')
    await page.getByPlaceholder('请输入密码',{exact:true}).fill('acceptance-only-password')
    await page.locator('.login-form').getByRole('button',{name:'登录',exact:true}).click()
    await page.getByRole('heading',{name:'学位论文',exact:true}).waitFor()
    await page.goto(base+'/knowledge?category=templates&kind=excellent_paper')
    const panel=page.getByRole('complementary',{name:'论文助手'}), ask='这篇论文的章节是怎么安排的？'
    const chat=()=>page.waitForResponse(r=>new URL(r.url()).pathname==='/api/agent/chat' && r.request().method()==='POST')
    for(const [i,p] of papers.entries()){
      await page.getByRole('textbox',{name:'搜索知识库'}).fill(p.title)
      await page.getByRole('button',{name:'搜索资料',exact:true}).click()
      await page.getByRole('button',{name:p.title,exact:true}).click()
      const opened=page.getByRole('region',{name:'当前参考论文'})
      await opened.getByRole('heading',{name:p.title,exact:true}).waitFor()
      if(i===0) await opened.getByRole('button',{name:'询问这篇论文'}).click()
      await panel.getByText('页面论文：'+p.title,{exact:true}).waitFor()
      const pending=chat()
      await panel.getByRole('textbox',{name:'给论文助手发消息'}).fill(ask)
      await panel.getByRole('button',{name:'发送消息'}).click()
      const r=await pending,b=await r.json()
      assert.equal(b.success,true,JSON.stringify(b).slice(0,350))
      assert.equal(b.routed_by,'knowledge_paper_read')
      assert.equal(b.read_only_reference,true)
      assert.equal(b.knowledge_paper.resource_id,p.id)
      assert.ok(b.answer.includes(p.title) && b.answer.includes('第5章 '+p.fifth))
      assert.ok(!b.answer.includes(papers[1-i].fifth) && !b.answer.includes(papers[1-i].title))
      const sources=b.tool_result.evidence_sources
      assert.ok(sources.length>0 && sources.every(s=>s.resource_id===p.id && s.sha256===b.knowledge_paper.sha256))
      const quoted=b.answer.match(/原文（[^）]+）：“([^”]+)”/)
      assert.ok(quoted)
      const sourcesBox=panel.locator('details.evidence-sources').last()
      await sourcesBox.locator('summary').click()
      const sourceResponse=page.waitForResponse(r=>new URL(r.url()).pathname.endsWith('/citations/'+sources[0].citation_id))
      await sourcesBox.getByRole('button',{name:'查看引用原文'}).first().click()
      const cited=(await (await sourceResponse).json()).data
      const drawer=page.getByRole('dialog',{name:'论文原文片段'})
      await drawer.getByRole('heading',{name:p.title,exact:true}).waitFor()
      assert.equal(cited.resource_id,p.id);assert.equal(cited.sha256,b.knowledge_paper.sha256)
      assert.ok(compact(await drawer.locator('pre').innerText()).includes(compact(quoted[1].replace(/…$/,''))))
      await page.keyboard.press('Escape'); await drawer.waitFor({state:'hidden'})
      evidence.push({title:p.title,resource_id:p.id,fifth:p.fifth,chapters:(b.answer.match(/^第\d+章 /gm)||[]).length,citations:sources.length,checked:sources[0].citation_id,version:cited.sha256})
      await opened.getByRole('button',{name:'返回资料列表'}).click()
      assert.equal(await panel.getByRole('button',{name:'查看本篇章节安排'}).count(),0)
    }
    assert.deepEqual(errors,[])
    assert.equal(await panel.locator('.message-row.user').filter({hasText:ask}).count(),2)
    const ctx={area:'知识库',phase:'解读参考论文',knowledge_paper:{resource_id:papers[0].id,sha256:evidence[1].version}}
    const post=workspace=>page.request.post(base+'/api/agent/chat',{multipart:{message:ask,page_context:JSON.stringify({workspace})}})
    const swapped=await (await post(ctx)).json()
    assert.equal(swapped.success,false)
    assert.equal(swapped.read_only_reference,true)
    assert.deepEqual(swapped.tool_result.evidence_sources,[])
    assert.ok(papers.every(p=>!swapped.answer.includes(p.fifth)))
    assert.equal((await post({...ctx,batch_result_id:1})).status(),400)
    assert.equal((await post({...ctx,knowledge_paper:{...ctx.knowledge_paper,sha256:'invalid'}})).status(),400)
    await fs.writeFile(path.join(output,'paper-switch.json'),JSON.stringify(evidence,null,2))
  } finally { await browser.close() }
}
main().catch(e=>{console.error(e);process.exitCode=1})

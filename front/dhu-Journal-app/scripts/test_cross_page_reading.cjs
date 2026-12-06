const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const {chromium} = require('playwright')

async function main() {
  const {WORKSPACE_LIVE_BASE:base, WORKSPACE_LIVE_OUTPUT:out, REPORT_RUN:run, ADVICE_VERSION:version} = process.env
  assert.match(base, /^http:\/\/127\.0\.0\.1:\d+$/)
  assert.equal((await fetch(base+'/acceptance/health').then(r=>r.json())).mode, 'isolated_real_agent_acceptance')
  const browser = await chromium.launch({channel:'msedge',headless:true})
  const records = [], errors = []
  try {
    const page = await browser.newPage({viewport:{width:1550,height:970}})
    page.setDefaultTimeout(18000)
    page.on('pageerror', e => errors.push(e.message))
    const panel = page.getByRole('complementary',{name:'论文助手',exact:true})
    const paper='基于预训练模型的运维指标预测及异常发现研究'
    const title='基于时序预测的运维指标异常检测'
    const question='这份的依据是什么？'
    const button=(name, root=page)=>root.getByRole('button',{name,exact:true})
    async function ask(expected) {
      await panel.getByRole('textbox',{name:'给论文助手发消息'}).fill(question)
      const pending=page.waitForResponse(r=>r.request().method()==='POST' && new URL(r.url()).pathname==='/api/agent/chat',{timeout:65000})
      await button('发送消息',panel).click()
      const response=await pending
      assert.equal(response.status(),200)
      const b=await response.json()
      assert.equal(b.routed_by,expected, JSON.stringify([b.status,b.answer]))
      assert.equal(b.read_only_reference,true)
      await panel.getByText(b.answer.split('\n')[0],{exact:false}).last().waitFor()
      records.push({route:b.routed_by,success:b.success,version:b.advice_focus?.version,paper:b.knowledge_paper?.resource_id,
        report:b.report_run,answer:b.answer,citations:(b.tool_result?.evidence_sources||[]).map(s=>[s.resource_id,s.citation_id])})
      return b
    }
    await page.goto(base+'/login')
    await page.getByPlaceholder('请输入用户名',{exact:true}).fill('acceptance_student')
    await page.getByPlaceholder('请输入密码',{exact:true}).fill('acceptance-only-password')
    await button('登录',page.locator('.login-form')).click()
    await button('建议历史').click()
    await button('查看建议 '+title).click()
    await button('询问这份建议').click()
    const a=await ask('writing_advice_read')
    assert.equal(a.advice_focus?.version,version)
    assert.ok(a.success && a.answer.includes('第5章 实验分析与对比评估') && a.answer.includes('本章引用：《面向极端事件的时间序列预测算法研究》'))
    await page.getByRole('menuitem',{name:'知识库',exact:true}).click()
    await page.getByRole('textbox',{name:'搜索知识库'}).fill(paper)
    await button('搜索资料').click()
    await button(paper).click()
    const opened=page.getByRole('region',{name:'当前参考论文'})
    await opened.getByRole('heading',{name:paper,exact:true}).waitFor()
    await button('询问这篇论文',opened).click()
    const k=await ask('knowledge_paper_read')
    assert.equal(k.knowledge_paper.resource_id,'dhu-master-2025-shenzijian')
    assert.ok(k.answer.includes(paper) && !k.answer.includes(version.slice(0,8)))
    const sources=k.tool_result.evidence_sources
    assert.ok(sources.length && sources.every(s=>s.resource_id===k.knowledge_paper.resource_id && s.sha256===k.knowledge_paper.sha256))
    const box=panel.locator('details.evidence-sources').last()
    await box.locator('summary').click()
    const data=page.waitForResponse(r=>new URL(r.url()).pathname.endsWith('/citations/'+sources[0].citation_id))
    await box.getByRole('button',{name:'查看引用原文'}).first().click()
    const original=(await (await data).json()).data
    assert.equal(original.resource_id,k.knowledge_paper.resource_id)
    assert.equal(original.sha256,k.knowledge_paper.sha256)
    const drawer=page.getByRole('dialog',{name:'论文原文片段'})
    const quote=k.answer.match(/原文（[^）]+）：“([^”]+)”/)[1].replace(/…$/,'')
    assert.ok((await drawer.locator('pre').innerText()).replace(/\s/g,'').includes(quote.replace(/\s/g,'')))
    await page.keyboard.press('Escape')
    await drawer.waitFor({state:'hidden'})
    await page.getByRole('menuitem',{name:'学位论文',exact:true}).click()
    await button('检测历史',page.getByRole('navigation',{name:'学位论文功能'})).click()
    const row=page.locator('.history-table .el-table__row').filter({hasText:run.slice(0,8)})
      .filter({has:page.getByText('格式检测',{exact:true})})
    await button('查看结果',row).click()
    await button('询问本轮报告',page.getByRole('dialog',{name:'检测轮次详情'})).click()
    const r=await ask('single_report_read')
    assert.equal(r.report_run,run)
    assert.ok(r.answer.includes('检测范围：标题。') && r.answer.includes('未通过 2 项') && !r.answer.includes(paper))
    assert.deepEqual(errors,[])
  } finally {
    await fs.writeFile(path.join(out,'answers.json'),JSON.stringify(records,null,2))
    await browser.close()
  }
}
main().catch(e=>{console.error(e);process.exitCode=1})

// Real 1001 page acceptance. No mocks, regeneration, automatic resubmission or draft edits.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const { chromium } = require('playwright')
const base = 'http://127.0.0.1:5173'
const out = path.resolve(process.argv[2])
const args = process.argv.slice(3)
const compact = s => s.replace(/\s/g, '')
async function main() {
  const sourceDir = process.env.SEMANTIC_SAMPLE_DIR ? path.resolve(process.env.SEMANTIC_SAMPLE_DIR) : out
  await fs.mkdir(out,{recursive:true})
  const sources = JSON.parse(await fs.readFile(path.join(sourceDir, 'sources.json'), 'utf8'))
  const browser = await chromium.launch({ channel: 'msedge', headless: true })
  const page = await browser.newPage({ viewport:{width:1580,height:1080} })
  page.setDefaultTimeout(18000)
  const detector = page.getByRole('region', {name:'单篇论文检测', exact:true})
  const history = page.locator('.writing-advice-history:visible')
  const file = (name, payload) => fs.writeFile(path.join(out, name), JSON.stringify(payload,null,2), 'utf8')
  let expectedAdvice = await fs.readFile(path.join(sourceDir,'saved-advice.json'),'utf8').then(s=>JSON.parse(s).id).catch(()=>undefined)
  if (sourceDir !== out) assert.match(expectedAdvice || '', /^[a-f0-9]{32}$/)
  const posts = []
  page.on('request', req => {
    if (req.method() === 'POST' && new URL(req.url()).pathname === '/api/paper-checks/runs') posts.push(req.postDataJSON())
  })
  async function openSource() {
    await page.goto(base+'/degree-papers?role=student&view=writing')
    await page.getByRole('button',{name:'建议历史',exact:true}).click()
    const matched = history.locator('.history-title:visible').filter({hasText:/运维/}).first()
    await matched.waitFor()
    const promise = page.waitForResponse(r=>r.request().method()==='GET' && /\/advice\/history\/[a-f0-9]{32}$/.test(new URL(r.url()).pathname))
    await matched.click()
    const detail = (await (await promise).json()).data
    if (expectedAdvice) assert.equal(detail.id,expectedAdvice)
    expectedAdvice = detail.id
    console.log('建议:',detail.fields.title,detail.id)
    await history.getByRole('button',{name:'用于论文检测',exact:true}).click()
    await detector.locator('.writing-origin-summary').waitFor()
  }
  async function readReport(key, result) {
    const block = page.locator('.structure-result:visible .revision-overview')
    await block.waitFor()
    for (const summary of await block.locator('details > summary').all()) await summary.click()
    const review = result.result.data.semantic_review
    const rows = []
    assert.equal(await block.locator('blockquote').count(),0)
    for (const finding of review?.findings || []) {
      const quotes = []
      for (const e of finding.evidence) {
        const exact = sources[key].paragraphs[e.paragraph-1]
        quotes.push({paragraph:e.paragraph,section:e.section,text:e.text,verified:exact === e.text})
      }
      rows.push({axis:finding.axis,topic:finding.topic,status:finding.status,reason:finding.reason,quotes})
    }
    await block.screenshot({path:path.join(out,key+'-expanded.png'),animations:'disabled'})
    const works = rows.filter(r=>r.axis==='arrangement'), goal = rows.find(r=>r.axis==='validation')
    const platform = works.find(r=>r.quotes.some(q=>q.paragraph===11) && /平台|告警|系统|功能/.test(r.topic))
    const method = works.find(r=>r!==platform && r.quotes.some(q=>q.paragraph===7))
    const positive = key==='measured'
    const outcome = {run:result.record.id,adviceId:result.record.writingOrigin.adviceId,state:review?.state,
      rows,allQuotesVerified:rows.length>=3 && rows.filter(r => r.status !== 'uncertain').every(r=>r.quotes.length && r.quotes.every(q=>q.verified)),
      separateWorks:!!method && !!platform, acceptsMerge:platform?.status==='supported' && /不必|合并/.test(platform.reason),
      goalCorrect:goal?.status===(positive?'supported':'gap') && [3,14].every(n=>goal.quotes.some(q=>q.paragraph===n)),
      onlyExpectedGap:rows.filter(r=>r.status==='gap').length===(positive?0:1)}
    await file(key+'-page.json',outcome)
    console.log(JSON.stringify(outcome))
    return outcome
  }
  try {
    assert.ok(process.env.ACCEPTANCE_STUDENT_PASSWORD)
    await page.goto(base+'/login')
    await page.getByPlaceholder('请输入用户名',{exact:true}).fill('1001')
    await page.getByPlaceholder('请输入密码',{exact:true}).fill(process.env.ACCEPTANCE_STUDENT_PASSWORD)
    await page.locator('.login-form').getByRole('button',{name:'登录',exact:true}).click()
    await page.waitForURL(u=>u.pathname!=='/login')
    if (args.includes('--make-advice')) {
      await page.goto(base+'/degree-papers?role=student&view=writing')
      const fields = {'论文题目':'基于时序预测的运维指标异常检测','所属专业':'计算机科学与技术',
        '研究方向':'时间序列预测与运维异常检测','研究内容与关键技术':'本研究利用服务器 CPU 利用率、内存占用率和请求延迟训练时序预测模型，按残差阈值检测异常，目标是降低误报；实现告警去重、历史回查和工单确认平台。',
        '论文结构问题':'算法与基线的对比实验、告警平台的功能验证分别放在哪里更清楚？'}
      for (const [label,value] of Object.entries(fields)) await page.getByRole('textbox',{name:label,exact:true}).fill(value)
      const select = page.locator('.el-select').filter({has:page.getByRole('combobox',{name:'成果形式'})})
      if (!(await select.innerText()).includes('算法与应用结合')) {
        await select.locator('.el-select__wrapper').click()
        await page.getByRole('option',{name:'算法与应用结合',exact:true}).click()
      }
      await fs.writeFile(path.join(out,'advice-generation-started.json'),JSON.stringify({title:fields['论文题目']}),{flag:'wx'})
      const generated = page.waitForResponse(r=>r.url().endsWith('/advice/generate') && r.request().method()==='POST',{timeout:300000})
      await page.getByRole('button',{name:'生成结构建议',exact:true}).click()
      const body = await (await generated).json()
      assert.ok(body.success,JSON.stringify({code:body.code,message:body.message}))
      const saved = page.waitForResponse(r=>r.url().endsWith('/advice/history') && r.request().method()==='POST')
      await page.getByRole('button',{name:'保存建议',exact:true}).click()
      const res = await (await saved).json()
      assert.ok(res.success && res.data.id,'建议尚未确认保存')
      expectedAdvice = res.data.id
      await file('saved-advice.json',{id:expectedAdvice,title:fields['论文题目'],chapters:body.data.advice.outline.map(c=>c.title)})
      console.log('已保存本次生成的建议:',expectedAdvice)
    }
    let passed = true
    for (const key of ['measured','missing']) {
      await openSource()
      if (!args.includes('--submit')) return
      const paper = sources[key]
      await detector.locator('input[type=file]').setInputFiles(path.join(sourceDir,paper.file))
      const link = detector.getByRole('checkbox',{name:'将此建议关联到本次检测',exact:true})
      if (!await link.isChecked()) await detector.locator('label.writing-link-confirm').click()
      assert.ok(await link.isChecked())
      const modes = detector.locator('.check-modes .el-checkbox')
      for (const label of await modes.all()) {
        const input = label.locator('input')
        if ((await input.isChecked()) !== (await label.innerText()).includes('结构合理性')) await label.click()
      }
      assert.equal(await detector.getByRole('checkbox',{name:/AI\s*评审/}).count(),0)
      assert.equal(await detector.getByText(/AI\s*评审/).count(),0)
      const start = detector.locator('.check-action button.el-button--primary')
      assert.match(await start.innerText(),/结构/)
      // An existing intent marker requires read-only recovery, never a second model call.
      await fs.writeFile(path.join(out,key+'-submitted.json'),JSON.stringify({adviceId:expectedAdvice}),{flag:'wx'})
      const pending = page.waitForResponse(r=>r.request().method()==='POST' && new URL(r.url()).pathname==='/api/paper-checks/runs',{timeout:180000})
      await start.click()
      const res = await pending
      const req = res.request().postDataJSON(), body = await res.json()
      assert.equal(req.writing_advice_id,expectedAdvice); assert.equal(req.kind,'structure');assert.equal(req.semantic_review,true)
      assert.ok(body.data?.record?.id, JSON.stringify({status:res.status(),message:body.message}))
      const record = body.data.record
      await file(key+'-receipt.json',{id:record.id,fileId:req.file_id,requestId:req.request_id,adviceId:record.writingOrigin?.adviceId})
      assert.equal(record.writingOrigin.adviceId,expectedAdvice)
      const outcome = await readReport(key,body.data)
      passed &&= !!(outcome.separateWorks && outcome.acceptsMerge && outcome.goalCorrect && outcome.onlyExpectedGap && outcome.allQuotesVerified)
    }
    assert.equal(posts.length,2)
    assert.equal(passed,true,'至少一项验收未通过，参见实际页面结果。')
  } catch (err) {
    await page.screenshot({path:path.join(out,'browser-state.png'),animations:'disabled'}).catch(()=>{})
    console.error((await page.locator('body').innerText()).slice(-1250))
    throw err
  } finally { await browser.close() }
}
main().catch(err=>{console.error(err.message);process.exitCode=1})

const assert = require('node:assert/strict')
const path = require('node:path')
const fs = require('node:fs/promises')
const { chromium } = require('playwright')

async function main() {
  const { WORKSPACE_LIVE_BASE: base, WORKSPACE_LIVE_OUTPUT: output, WORKSPACE_LIVE_PAPER: paper } = process.env
  assert.match(base, /^http:\/\/127\.0\.0\.1:\d+$/)
  assert.equal((await fetch(base + '/acceptance/workspace-health').then(r => r.json())).mode, 'isolated_real_workspace')
  const browser = await chromium.launch({ channel:'msedge', headless:true })
  try {
    const page = await browser.newPage({viewport:{width:1580,height:1000}})
    page.setDefaultTimeout(30000)
    const errors = [], evidence = []
    let submissions = 0
    page.on('pageerror', e => errors.push(e.message))
    page.on('request', r => { if(r.method() === 'POST' && new URL(r.url()).pathname === '/api/paper-checks/runs') submissions++ })
    await page.goto(base + '/login')
    await page.getByPlaceholder('请输入用户名', {exact:true}).fill('acceptance_student')
    await page.getByPlaceholder('请输入密码', {exact:true}).fill('acceptance-only-password')
    await page.locator('.login-form').getByRole('button', {name:'登录',exact:true}).click()
    const nav = page.getByRole('navigation', {name:'学位论文功能'})
    await nav.getByRole('button', {name:'论文检测', exact:true}).click()
    const view = page.getByRole('region', {name:'单篇论文检测'})
    await view.locator('input[type=file]').setInputFiles(paper)
    for (const label of ['术语检测','数值一致性']) await view.getByText(label,{exact:true}).click()
    async function scope(labels) {
      await view.getByRole('button',{name:/^格式配置/}).click()
      const dialog = page.getByRole('dialog',{name:'格式检测范围'})
      for (const label of labels) await dialog.getByText(label,{exact:true}).click()
      await dialog.getByRole('button',{name:'完成',exact:true}).click()
    }
    async function run() {
      const result = page.waitForResponse(r => new URL(r.url()).pathname === '/api/paper-checks/runs' && r.request().method() === 'POST',{timeout:220000})
      await view.getByRole('button',{name:'开始综合检测'}).click()
      const body = await (await result).json()
      assert.equal(body.success,true)
      const checks = body.data.checks
      assert.deepEqual(checks.map(x => x.record.kind),['format','terms','numeric'])
      assert.ok(checks.every(x => x.result?.success))
      await view.getByRole('button',{name:'询问本轮报告'}).waitFor()
      return checks
    }
    await scope(['全选检测范围','标题'])
    const first = await run()
    await view.getByText('检测配置',{exact:true}).click()
    await scope(['标题','表格'])
    const second = await run()
    assert.equal(first[0].record.fileId,second[0].record.fileId)
    assert.notEqual(first[0].record.id,second[0].record.id)
    assert.deepEqual(first[0].record.modules,['Title'])
    assert.deepEqual(second[0].record.modules,['Table'])
    const panel = page.getByRole('complementary',{name:'论文助手'})
    async function ask(saved, firstRound) {
      const id = saved.record.id
      const response = page.waitForResponse(r => r.request().method() === 'POST' && new URL(r.url()).pathname === '/api/agent/chat')
      await panel.getByRole('textbox',{name:'给论文助手发消息'}).fill('这次有哪些问题？')
      await panel.getByRole('button',{name:'发送消息'}).click()
      const body = await (await response).json()
      assert.equal(body.routed_by,'single_report_read', JSON.stringify({status:body.status, route:body.routed_by}))
      assert.equal(body.success,true)
      assert.equal(body.read_only_reference,true)
      assert.equal(body.report_run,id)
      assert.ok(body.answer.includes('轮次 ' + id.slice(0,8)))
      if (saved.record.kind === 'format') {
        assert.ok(body.answer.includes('检测范围：' + (firstRound ? '标题' : '表格') + '。'))
        assert.ok(body.answer.includes('未通过 ' + saved.record.failed + ' 项'))
      } else if (saved.record.kind === 'terms') {
        assert.ok(body.answer.includes('本轮识别 ' + saved.record.total + ' 个候选术语'))
      } else {
        assert.ok(body.answer.includes('已配对 ' + saved.result.data.comparison.summary.matched + ' 项'))
        assert.ok(body.answer.includes('不计为一致'))
      }
      await panel.getByText(new RegExp('轮次 ' + id.slice(0,8))).last().waitFor()
      evidence.push({id,kind:saved.record.kind,total:saved.record.total,failed:saved.record.failed,source:firstRound?'first-history':'second-current'})
    }
    await view.getByRole('button',{name:'询问本轮报告'}).click()
    await ask(second[0],false)
    await nav.getByRole('button',{name:'检测历史',exact:true}).click()
    for (const saved of first) {
      const labels = {format:'格式检测',terms:'术语检测',numeric:'数值一致性'}
      const row = page.locator('.history-table .el-table__row').filter({hasText:saved.record.id.slice(0,8)}).filter({has:page.getByText(labels[saved.record.kind],{exact:true})})
      await row.getByRole('button',{name:'查看结果'}).click()
      await page.getByRole('dialog',{name:'检测轮次详情'}).getByRole('button',{name:'询问本轮报告'}).click()
      await ask(saved,true)
      if(saved.record.kind === 'format') await page.screenshot({path:path.join(output,'first-format-report.png'),animations:'disabled'})
      await page.getByRole('button',{name:'退出本轮解读'}).click()
    }
    assert.equal(submissions,2)
    assert.deepEqual(errors,[])
    await fs.writeFile(path.join(output,'rounds.json'), JSON.stringify({submissions,evidence},null,2))
  } finally {await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1})

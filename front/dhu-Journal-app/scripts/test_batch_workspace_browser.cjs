// Synthetic HTTP acceptance only. No production DB, detector, real paper or model calls.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const { chromium } = require('playwright')
const base = process.env.DEGREE_UI_BASE_URL || 'http://127.0.0.1:5178'
const output = path.resolve(__dirname, '../../../backend/temp/batch_workspace_ui_20261115')
const papers = Array.from({ length: 12 }, (_, index) => ({ filename: `2026${String(index + 1).padStart(3, '0')}_人工学生${index + 1}_论文.docx`,
  student_id: `2026${String(index + 1).padStart(3, '0')}`, student_name: `人工学生${index + 1}`, path: `/synthetic/import/${index}.docx` }))
function job(id, status = 'completed', complete = true) {
  return { id, status, can_discuss: true, directory_path: `人工验收批次-${id}`, output_path: `/synthetic/batch-${id}`, total_papers: 12,
    processed: complete ? 12 : 2, passed: complete ? 11 : 2, failed: complete ? 1 : 0, pass_threshold: 70,
    created_at: '2026-11-15T08:30:00', started_at: '2026-11-15T08:31:00', completed_at: complete ? '2026-11-15T08:35:00' : null,
    papers: papers.map((paper, index) => ({ id: id * 100 + index, batch_job_id: id, ...paper,
      original_filename: paper.filename, original_path: '/synthetic/original.docx', report_path: complete && index !== 2 ? '/synthetic/report.txt' : null,
      annotated_path: complete && index !== 2 ? '/synthetic/annotation.docx' : null,
      check_status: complete ? index === 2 ? 'failed' : 'completed' : 'pending',
      ...(id === 99 ? {structure_check:{status:complete ? (index === 2 ? 'failed' : 'completed') : 'pending'}} : {}),
      ...(id === 99 && complete && index !== 2 ? { term_check: { status: 'completed', total_terms: 2, new_count: 0, similar_count: 1 } } : {}),
      review_status: complete ? index === 1 ? 'needs_revision' : index === 2 || index === 3 ? 'pending' : 'reviewed' : 'pending',
      pass_rate: complete ? index === 1 ? 0 : index === 2 || index === 3 ? null : 75 : null,
      error_message: complete && index === 2 ? '人工验收：文件读取失败。' : null, created_at: '2026-11-15T08:30:00', completed_at: complete ? '2026-11-15T08:35:00' : null })) }
}

async function main() {
  await fs.mkdir(output, { recursive: true })
  const browser = await chromium.launch({ headless: true, channel: 'msedge' }), results = []
  try {
    for (const width of [1440, 1024, 390, 320]) {
      const context = await browser.newContext({ viewport: { width, height: 960 } }), page = await context.newPage()
      const errors = [], unexpected = [], external = [], starts = [], uploads = [], downloads = [], scans = []
      let complete = false, stopped = false, progressFailure = false, abortStart = false, uploadFailure = false, listFailure = false
      const stops = []
      let progressFlight = 0, maxProgressFlight = 0
      const saved = Array.from({ length: 14 }, (_, index) => job(index + 1))
      const resolveJob = id => id === 99 ? job(99, stopped ? 'cancelled' : complete ? 'completed' : 'running', complete) : saved.find(item => item.id === id)
      const current = () => saved.some(item => item.id === 99) ? [resolveJob(99), ...saved.filter(item => item.id !== 99)] : saved
      page.on('pageerror', failure => errors.push(failure.message))
      await context.addInitScript(() => localStorage.setItem('user', JSON.stringify({ id: 731, username: '批量界面验收', role: 'secretary' })))
      await page.route('**/*', async route => {
        const request = route.request(), url = new URL(request.url())
        if (!['127.0.0.1', 'localhost'].includes(url.hostname)) { external.push(url.href); return route.abort() }
        if (!url.pathname.startsWith('/api/')) return route.continue()
        const reply = json => route.fulfill({ json })
        if (url.pathname === '/api/agent/conversations') return reply({ success: true, data: { active_id: 'batch-ui', conversations: [], messages: [], paper_tasks: [] } })
        if (url.pathname === '/api/agent/current-file') return reply({ success: true, data: { current_file: null } })
        if (url.pathname === '/api/agent/preferences') return reply({ success: true, data: {} })
        if (url.pathname === '/api/knowledge/resources') return reply({ success: true, data: { items: [], total: 0 } })
        if (url.pathname === '/api/operator/batch/jobs') return reply(listFailure ? { success: false, message: '人工验收：历史服务暂不可用' } : { success: true, data: { jobs: current().map(({ papers, ...row }) => row) } })
        if (url.pathname === '/api/operator/directories/scan') { scans.push(request.postDataJSON()); return reply({ success: true, files: papers.slice(0, 2), total: 2, message: '扫描完成' }) }
        if (url.pathname === '/api/operator/batch/upload-and-check') {
          uploads.push(request.postDataBuffer().toString('utf8'))
          return reply(uploadFailure ? { success: false, message: '人工验收：上传失败，原清单保留' } : { success: true, data: { batch_id: null, files: papers, temp_dir: '/synthetic/import', total: 12 } })
        }
        if (url.pathname === '/api/operator/batch/start-from-upload') {
          starts.push(request.postDataJSON())
          if (abortStart) { saved.unshift(job(100, 'running', false)); return route.abort('failed') }
          saved.unshift(job(99, 'running', false))
          return reply({ success: true, batch_id: 99, total_papers: 12, output_dir: '/synthetic/batch-99', message: '已提交' })
        }
        const progressMatch = url.pathname.match(/^\/api\/operator\/batch\/jobs\/(\d+)\/progress$/)
        if (progressMatch) {
          progressFlight++; maxProgressFlight = Math.max(progressFlight, maxProgressFlight)
          await new Promise(resolve => setTimeout(resolve, 80))
          const row = resolveJob(Number(progressMatch[1]))
          progressFlight--
          return reply(progressFailure ? { success: false, message: '人工进度错误' } : { success: true, progress: { ...row, batch_id: row.id, progress_percent: complete ? 100 : 16.7, current_paper: complete ? null : papers[2].filename } })
        }
        const detailMatch = url.pathname.match(/^\/api\/operator\/batch\/jobs\/(\d+)$/)
        if (url.pathname === '/api/operator/batch/jobs/99/cancel' && request.method() === 'POST') { stops.push(99); stopped = true; return reply({ success: true }) }
        if (detailMatch && request.method() === 'GET') return reply({ success: true, data: { job: resolveJob(Number(detailMatch[1])) } })
        if (url.pathname === '/api/operator/batch/papers/9900' && request.method() === 'GET') return reply({success:true,paper:{
          id:9900,batch_job_id:99,details_json:{structure_check:{status:'completed',data:{state:'consistent',
          summary:{toc_count:1,heading_count:1,matched_count:1},issues:[],warnings:[],reasonableness:{state:'no_obvious_issue',findings:[],chapters:[{title:'第一章 人工批次报告',roles:[]}]}}}}}})
        if (/^\/api\/operator\/batch\/papers\/\d+\/open-report$/.test(url.pathname)) {
          downloads.push(url.pathname)
          return route.fulfill({ status: 404, json: { success: false, message: '人工验收：原报告不存在' } })
        }
        if (/^\/api\/operator\/batch\/export-excel\/\d+$/.test(url.pathname)) {
          downloads.push(url.pathname)
          return route.fulfill({ contentType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', body: 'Synthetic workbook; download UI only' })
        }
        unexpected.push({ path: url.pathname, method: request.method() }); return reply({ success: false, message: 'Unexpected API' })
      })
      try {
        await page.goto(base + '/degree-papers?role=secretary&view=batch', { waitUntil: 'networkidle' })
        await page.getByRole('group', { name: '批量检测类型', exact: true }).waitFor()
        assert.equal(await page.getByRole('button', { name: '开始批量检测', exact: true }).isDisabled(), true)
        const selectFiles = async () => page.locator('.batch-setup input[type=file]:not([webkitdirectory])').setInputFiles([
          ...papers.map(paper => ({ name: paper.filename, mimeType: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', buffer: Buffer.from('Artificial paper bytes; upload mocked') })),
          { name: 'invalid.docx', mimeType: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', buffer: Buffer.from('Artificial invalid filename') },
          { name: 'readme.pdf', mimeType: 'application/pdf', buffer: Buffer.from('Artificial unsupported file') },
        ])
        await selectFiles()
        await page.getByText('未加入清单 · 2 个文件', { exact: true }).waitFor()
        assert.equal(uploads.length, 1)
        assert.ok(!uploads[0].includes('readme.pdf'))
        assert.equal(starts.length, 0, 'upload must not auto-start a batch')
        assert.equal(await page.locator('.batch-queue .el-table__row').count(), 10)
        await page.locator('.queue-pagination .btn-next').click()
        await page.locator('.batch-queue').getByText(papers[11].filename, { exact: true }).waitFor()
        assert.equal(await page.locator('.batch-queue .el-table__row').count(), 2)
        await page.getByRole('textbox', { name: '搜索待检测论文', exact: true }).fill('人工学生12')
        assert.equal(await page.locator('.batch-queue .el-table__row').count(), 1)
        await page.getByRole('textbox', { name: '搜索待检测论文', exact: true }).fill('')
        uploadFailure = true; await selectFiles()
        await page.getByText('人工验收：上传失败，原清单保留', { exact: true }).waitFor()
        assert.equal(await page.locator('.batch-queue .el-table__row').count(), 10)
        uploadFailure = false
        const thresholdInput = page.getByRole('spinbutton', { name: '批次自动审核阈值', exact: true })
        await thresholdInput.fill('70'); await thresholdInput.press('Tab')
        const setupGrid = await page.locator('.batch-setup').evaluate(element => getComputedStyle(element).gridTemplateColumns.split(' ').length)
        if (width === 1440) assert.equal(setupGrid, 2)
        if (width <= 390) assert.equal(setupGrid, 1)
        assert.equal(await page.getByRole('heading',{name:'学位论文',exact:true}).count(),0)
        await page.getByRole('button',{name:/格式配置/}).click()
        const options = page.getByRole('dialog',{name:'格式检测范围'})
        await options.getByText('全选格式模块',{exact:true}).click()
        for (const label of ['公式','图片']) await options.getByText(label,{exact:true}).click()
        await options.getByRole('button',{name:'完成'}).click()
        const modes = page.getByRole('group',{name:'批量检测类型'})
        await modes.getByText('术语检测',{exact:true}).click()
        await modes.getByText('结构合理性',{exact:true}).click()
        assert.equal(await modes.getByText('数值一致性').count(),0)
        if (width === 1440) {
          const queue = await page.locator('.batch-queue').boundingBox()
          const submit = await page.getByRole('button', { name: '开始批量检测', exact: true }).boundingBox()
          assert.ok(queue.x + queue.width <= submit.x && submit.y < queue.y + queue.height, 'long import queues should not push the submit button below the settings pane')
        }
        await page.screenshot({ path: path.join(output, `batch-import-${width}.png`), animations: 'disabled' })
        await page.getByRole('button', { name: '开始批量检测', exact: true }).click()
        await page.getByRole('button', { name: '本清单已提交', exact: true }).waitFor()
        await page.locator('.batch-progress').getByText('2 / 12 篇', { exact: true }).waitFor()
        assert.equal(starts.length, 1)
        assert.equal(starts[0].pass_threshold, 70)
        assert.deepEqual(starts[0].modules.slice().sort(), ['Figure', 'Formula'])
        assert.equal(starts[0].check_terms, true)
        assert.equal(starts[0].check_structure, true)
        assert.equal(starts[0].files.length, 12)
        assert.equal(await page.getByRole('button', { name: '本清单已提交', exact: true }).isDisabled(), true)
        await page.locator('.batch-progress').scrollIntoViewIfNeeded()
        await page.screenshot({ path: path.join(output, `batch-progress-${width}.png`), animations: 'disabled' })
        progressFailure = true
        await page.getByRole('button', { name: '刷新原批次进度', exact: true }).click()
        await page.getByText('进度暂未更新，批次可能仍在后台执行。可刷新原批次进度，不会重新启动检测。', { exact: true }).waitFor()
        assert.equal(starts.length, 1)
        progressFailure = false; complete = true
        await page.getByRole('button', { name: '刷新原批次进度', exact: true }).click()
        const activeResults = page.locator('.active-results')
        await activeResults.getByRole('heading', { name: '批次 #99 · 论文检测结果', exact: true }).waitFor()
        await activeResults.getByText('1 篇检测完成但未返回有效通过率，未计入达到或低于阈值的数量。', { exact: true }).waitFor()
        assert.equal(await activeResults.locator('.batch-statistics strong').nth(1).textContent(), '9')
        assert.equal(await activeResults.locator('.batch-statistics > div').filter({ hasText: '术语已完成' }).locator('strong').textContent(), '11')
        await activeResults.locator('.rate:visible').filter({ hasText: /^0\.0%$/ }).waitFor()
        await activeResults.locator('.batch-results').scrollIntoViewIfNeeded()
        await page.screenshot({ path: path.join(output, `batch-results-${width}.png`), animations: 'disabled' })
        await activeResults.getByRole('textbox', { name: '搜索批次论文', exact: true }).fill('人工学生1_')
        assert.equal(await activeResults.locator('.batch-paper-table .el-table__row:visible, .mobile-paper-list article:visible').count(), 1)
        await activeResults.getByRole('button',{name:'查看结构报告',exact:true}).click()
        const structureDialog = page.getByRole('dialog',{name:/人工学生1_论文.docx · 结构合理性/})
        await structureDialog.getByText('第一章 人工批次报告',{exact:true}).waitFor()
        await page.keyboard.press('Escape')
        await structureDialog.waitFor({state:'hidden'})
        assert.equal(starts.length,1)
        await activeResults.getByRole('button', { name: '报告', exact: true }).click()
        await page.getByText('该批次文件已不可用，不会替换成其他报告。', { exact: true }).waitFor()
        await page.getByText('该批次文件已不可用，不会替换成其他报告。', { exact: true }).waitFor({ state: 'hidden' })
        const downloaded = page.waitForEvent('download')
        await activeResults.getByRole('button', { name: '导出批次 Excel', exact: true }).click()
        assert.equal((await downloaded).suggestedFilename(), '批次-99-检测汇总.xlsx')
        await page.getByRole('navigation', { name: '学位论文功能' }).getByRole('button', { name: '检测历史', exact: true }).click()
        await page.getByRole('region', { name: '批次检测历史', exact: true }).waitFor()
        await page.locator('.batch-history-table').getByText('批次 #99', { exact: true }).waitFor()
        await page.locator('.history-pagination .btn-next').click()
        assert.equal(await page.locator('.batch-history-table .el-table__row').count(), 5)
        await page.getByRole('textbox', { name: '搜索批次历史', exact: true }).fill('人工验收批次-1')
        await page.locator('.batch-history-table').getByText('批次 #1', { exact: true }).waitFor()
        await page.locator('.batch-history-table .el-table__row').filter({ hasText: '人工验收批次-1' }).first().getByRole('button', { name: '查看结果', exact: true }).click()
        const dialog = page.getByRole('region', {name:'打开的批次结果'})
        await dialog.locator('.batch-results').waitFor()
        await dialog.locator('.el-loading-mask').waitFor({ state: 'hidden' })
        assert.equal(await dialog.getByRole('button', {name:'返回批次列表'}).isVisible(), true)
        assert.equal(starts.length, 1)
        await page.screenshot({ path: path.join(output, `batch-history-detail-${width}.png`), animations: 'disabled' })
        await dialog.getByRole('button', {name:'返回批次列表'}).click(); await dialog.waitFor({state:'hidden'})
        await page.getByRole('textbox', { name: '搜索批次历史', exact: true }).fill('')
        listFailure = true; await page.getByRole('button', { name: '刷新批次历史', exact: true }).click()
        await page.getByText('人工验收：历史服务暂不可用', { exact: true }).waitFor()
        listFailure = false; await page.getByRole('button', { name: '刷新批次历史', exact: true }).click()
        await page.getByText('人工验收：历史服务暂不可用', { exact: true }).waitFor({ state: 'hidden' })
        await page.reload({ waitUntil: 'networkidle' })
        await page.locator('.batch-history-table').getByText('批次 #99', { exact: true }).waitFor()
        assert.equal(starts.length, 1, 'history refresh never restarts a detector')
        await page.getByRole('button', { name: '新建批次', exact: true }).click()
        await page.getByText('服务器本机目录', { exact: true }).click()
        await page.getByRole('textbox', { name: '论文目录路径', exact: true }).fill('C:\\人工验收目录')
        await page.getByRole('button', { name: '扫描目录', exact: true }).click()
        await page.locator('.batch-queue').getByText(papers[0].filename, { exact: true }).waitFor()
        assert.equal(scans.length, 1); assert.equal(starts.length, 1)
        await page.getByRole('textbox', { name: '论文目录路径', exact: true }).fill('C:\\另一个验收目录')
        await page.getByText('目录路径已更改，请重新扫描后再开始检测。', { exact: true }).waitFor()
        assert.equal(await page.getByRole('button', { name: '开始批量检测', exact: true }).isDisabled(), true)
        await selectFiles()
        await page.getByText('未加入清单 · 2 个文件', { exact: true }).waitFor()
        abortStart = true
        await page.getByRole('button', { name: '开始批量检测', exact: true }).click()
        await page.getByText('未确认批次是否创建，请核对批次历史；不会自动重复启动。', { exact: true }).waitFor()
        assert.equal(starts.length, 2)
        assert.equal(await page.getByRole('button', { name: '开始批量检测', exact: true }).isDisabled(), true)
        await page.getByRole('button', { name: '核对批次历史', exact: true }).click()
        await page.locator('.batch-history-table').getByText('批次 #100', { exact: true }).waitFor()
        assert.equal(starts.length, 2)
        complete = false
        await page.getByRole('button', { name: '刷新批次历史', exact: true }).click()
        await page.getByRole('button', { name: '批次 99 更多操作', exact: true }).click()
        await page.getByRole('menuitem', { name: '查询原批次进度', exact: true }).click()
        await page.getByRole('button', { name: '停止后续检测', exact: true }).click()
        await page.locator('.el-message-box').getByRole('button', { name: '停止后续检测', exact: true }).click()
        await page.getByText('已请求停止后续论文。正在执行的单篇检测可能仍需结束，已有结果不会回滚。', { exact: true }).waitFor()
        assert.equal(stops.length, 1); assert.equal(starts.length, 2)
        await page.getByRole('button', { name: '批次 99 更多操作', exact: true }).click()
        assert.equal(await page.getByRole('menuitem', { name: '删除批次', exact: true }).isDisabled(), true)
        await page.keyboard.press('Escape')
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
        await page.getByRole('button', { name: '打开论文助手', exact: true }).click()
        await page.locator('.agent-panel').waitFor()
        await page.locator('.agent-panel').getByRole('button', { name: '关闭助手', exact: true }).click()
        assert.equal(maxProgressFlight, 1)
        assert.deepEqual(errors, []); assert.deepEqual(unexpected, []); assert.deepEqual(external, [])
        results.push({ width, passed: true, explicit_starts: starts.length, scans: scans.length, downloads: downloads.length, fixture_only: true })
      } catch (failure) { await page.screenshot({ path: path.join(output, `failure-${width}.png`), animations: 'disabled' }); throw failure }
      finally { await context.close() }
    }
  } finally { await browser.close() }
  await fs.writeFile(path.join(output, 'acceptance.json'), JSON.stringify({ results, note: 'Synthetic HTTP only. Does not validate detector accuracy or production authorization.' }, null, 2))
  console.log(JSON.stringify({ results, output }))
}
main().catch(failure => { console.error(failure); process.exitCode = 1 })

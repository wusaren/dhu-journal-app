// Simulated HTTP only: never sends a model or detector request.
const assert = require('node:assert/strict')
const { chromium } = require('playwright')

const conversationId = 'a'.repeat(32)
const taskId = 'b'.repeat(32)
const user = { id: 1, username: '离线测试', role: 'student' }

async function verifyLiveActivity(browser, base, width, height) {
  const page = await browser.newPage({ viewport: { width, height }, reducedMotion: 'reduce' })
  let finishReply, requestId, activityReads = 0, chatWrites = 0, recoveryReads = 0
  const replyReady = new Promise(resolve => { finishReply = resolve })
  let activity = null
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  await page.addInitScript(value => localStorage.setItem('user', JSON.stringify(value)), user)
  await page.route('**/*', async route => {
    const url = new URL(route.request().url())
    if (url.origin !== base) return route.abort()
    if (!url.pathname.startsWith('/api/')) return route.continue()
    let data = {}
    if (url.pathname.endsWith('/me')) data = { user }
    else if (url.pathname.endsWith('/agent/current-file')) data = { current_file: null }
    else if (url.pathname.endsWith('/agent/conversations')) data = { active_id: conversationId,
      conversations: [{ id: conversationId, title: '进度验收' }], messages: [], paper_tasks: [] }
    else if (url.pathname.endsWith('/paper-tasks')) data = { paper_tasks: [], selected_paper_task_id: null }
    else if (url.pathname.endsWith('/paper-format/files')) data = []
    else if (url.pathname.endsWith('/agent/chat')) {
      chatWrites++
      requestId = route.request().postData()?.match(/name="request_id"\r?\n\r?\n([a-f0-9]{32})/)?.[1]
      await replyReady
      return route.fulfill({ json: { success: true, role: 'student', role_name: '学生用户', conversation_id: conversationId,
        status: 'completed', intent: 'format_check', answer: '格式检查已完成。',
        execution: { kind: 'paper_check', state: 'completed', checks: ['format_check'], target: { file_id: 8, title: '进度测试稿' } },
        recovery: { source: 'tool_journal' }, task_id: taskId, result_binding: { file_id: 8, runs: { format_check: taskId } },
        tool_statuses: [{ action: 'format_check', status: 'succeeded' }],
        tool_result: { file_id: 8, format_check: { success: true, data: { report_filename: 'saved.txt' } } } } })
    } else if (url.pathname.endsWith('/activity')) {
      activityReads++
      assert.ok(requestId)
      assert.equal(url.pathname, '/api/agent/requests/' + requestId + '/activity')
      assert.equal(url.searchParams.get('conversation_id'), conversationId)
      return route.fulfill({ status: activity ? 200 : 404, json: { success: Boolean(activity), data: activity } })
    } else if (url.pathname.includes('/agent/requests/')) recoveryReads++
    return route.fulfill({ json: { success: true, data } })
  })
  try {
    await page.goto(base + '/preliminary-review', { waitUntil: 'networkidle' })
    const panel = page.locator('.agent-panel')
    const notRegistered = page.waitForResponse(response => response.url().endsWith('/activity?conversation_id=' + conversationId) && response.status() === 404)
    await panel.locator('textarea').fill('只查论文格式')
    await panel.getByRole('button', { name: '发送消息', exact: true }).click()
    const row = panel.locator('.message-row.agent')
    const progress = row.locator('.request-activity')
    await progress.getByText('正在提交请求', { exact: true }).waitFor()
    await notRegistered
    activity = { phase: 'processing_request', pending: true, operations: [] }
    await progress.getByText('正在理解和处理请求', { exact: true }).waitFor()
    activity = { phase: 'checking', pending: true, operations: [{ action: 'format_check', status: 'running' }],
      execution: { kind: 'paper_check', state: 'running', checks: ['format_check'], target: { file_id: 8, title: '进度测试稿' } } }
    await progress.getByText('正在执行检测计划', { exact: true }).waitFor()
    await progress.getByText('执行格式检查', { exact: true }).waitFor()
    await progress.getByText('执行中', { exact: true }).waitFor()
    await row.locator('.execution-summary').getByText('进度测试稿', { exact: true }).waitFor()
    activity = { ...activity, phase: 'results_recorded', operations: [{ action: 'format_check', status: 'succeeded' }],
      execution: { ...activity.execution, state: 'completed' } }
    await progress.getByText('检测结果已记录，正在整理回复', { exact: true }).waitFor()
    const bounds = await progress.boundingBox()
    assert.ok(bounds && bounds.x >= 0 && bounds.x + bounds.width <= width)
    finishReply()
    await row.getByText('格式检查已完成。', { exact: true }).waitFor()
    await row.getByRole('button', { name: '原检测报告', exact: true }).waitFor()
    assert.equal(await row.count(), 1)
    assert.equal(await progress.count(), 0)
    const finalReads = activityReads
    await page.waitForTimeout(1250)
    assert.deepEqual([chatWrites, recoveryReads, activityReads], [1, 0, finalReads])
    assert.deepEqual(errors, [])
    console.log(`PASS ${width}px: progress phases update in one message; polling stops on reply`)
  } finally {
    finishReply()
    await page.close()
  }
}

async function verify(browser, base, width, height) {
  const page = await browser.newPage({ viewport: { width, height }, reducedMotion: 'reduce' })
  let chatCount = 0, progressCount = 0
  const confirmationId = 'scope-' + 'c'.repeat(32)
  let waitingReply, proposal, resolved
  const scopeWrites = []
  const choice = width > 500 ? 'accept' : 'withdraw'
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  await page.addInitScript(value => localStorage.setItem('user', JSON.stringify(value)), user)
  await page.route('**/*', async route => {
    const url = new URL(route.request().url())
    if (url.origin !== base) return route.abort()
    if (!url.pathname.startsWith('/api/')) return route.continue()
    let data = {}
    const response = { role: 'student', role_name: '学生用户', conversation_id: conversationId, success: true }
    if (url.pathname.endsWith('/me')) data = { user }
    else if (url.pathname.endsWith('/agent/current-file')) data = { current_file: null }
    else if (url.pathname.endsWith('/agent/conversations')) data = { active_id: conversationId,
      conversations: [{ id: conversationId, title: '诊断用例' }],
      messages: [
        ...(waitingReply ? [{ speaker: 'agent', body: waitingReply, request_id: 'word-input', at: 1759999999 }] : []),
        ...(proposal ? [{ speaker: 'agent', body: proposal, request_id: taskId, at: 1760000000 }] : []),
        ...(resolved ? [{ speaker: 'agent', body: resolved, request_id: confirmationId, at: 1760000001 }] : [])
      ], paper_tasks: [], selected_paper_task_id: null, scope_confirmation_id: proposal && !resolved ? confirmationId : null }
    else if (url.pathname.endsWith('/paper-tasks')) data = { paper_tasks: [], selected_paper_task_id: null }
    else if (url.pathname.endsWith('/paper-format/files')) data = []
    else if (url.pathname.endsWith('/agent/chat')) {
      ++chatCount
      if (chatCount === 1) waitingReply = Object.assign(response, { status: 'awaiting_input', intent: 'clarification',
        answer: '请上传传感器实验稿的 Word 文件，我只检查术语。',
        pending_task: { task_kind: 'paper_check', requested_checks: ['term_check'], missing_slots: ['file'] },
        execution: { kind: 'paper_check', state: 'awaiting_input', checks: ['term_check'], target: {} },
        execution_trace: [{ action: 'ask_user' }, { action: 'ask_user', source: 'model_final_decision' }],
        plan: { steps: ['等待论文'] }, execution_diagnostic: { code: 'needs_input', next_action: 'provide_input' } })
      else if (chatCount === 2) Object.assign(response, { status: 'unavailable', intent: 'unknown', success: false,
        answer: '本轮没有取得回复。', execution_diagnostic: { code: 'model_setup', next_action: 'check_service' } })
      else if (chatCount === 3) Object.assign(response, { status: 'uncertain', intent: 'format_check', success: false, answer: '回复中断。',
        execution_diagnostic: { code: 'outcomes_recorded', next_action: 'check_progress' },
        execution_trace: [{ action: 'format_check', status: 'uncertain', success: false }],
        tool_statuses: [{ action: 'format_check', status: 'succeeded' }] })
      else if (chatCount === 4) Object.assign(response, { status: 'completed', intent: 'format_check', answer: '检测已完成，模型未能生成有效说明。',
        task_id: taskId, reply_error_code: 'invalid_agent_decision',
        execution_diagnostic: { code: 'result_restored', next_action: 'view_result' },
        recovery: { source: 'tool_journal' }, result_binding: { file_id: 8, runs: { format_check: taskId } },
        tool_result: { file_id: 8, format_check: { success: true, data: { report_filename: 'saved.txt' } } } })
      else proposal = Object.assign(response, { status: 'awaiting_input', intent: 'clarification', answer: '检查范围变更待确认。',
        scope_confirmation_id: confirmationId,
        execution: { kind: 'paper_check', state: 'awaiting_confirmation', checks: ['format_check'],
          confirmation_id: confirmationId, proposed_checks: ['term_check'], target: { file_id: 9, title: '改范围测试稿' } } })
      return route.fulfill({ json: response })
    } else if (url.pathname.endsWith('/scope-confirmation')) {
      assert.equal(url.pathname, '/api/agent/conversations/' + conversationId + '/scope-confirmation')
      const body = route.request().postDataJSON()
      scopeWrites.push(body)
      assert.deepEqual(body, { confirmation_id: confirmationId, action: choice })
      resolved = { ...response, routed_by: 'scope_confirmation', status: 'completed', scope_confirmation_id: null,
        intent: choice === 'accept' ? 'term_check' : 'clarification', request_id: confirmationId,
        answer: choice === 'accept' ? '术语检查已完成。' : '已撤回范围变更。原待办和附件均保留，未启动检测。',
        ...(choice === 'accept' ? { execution: { kind: 'paper_check', state: 'completed', checks: ['term_check'],
          target: { file_id: 9, title: '改范围测试稿' } } } : {}) }
      return route.fulfill({ json: resolved })
    } else if (url.pathname.includes('/agent/requests/')) {
      ++progressCount
      return route.fulfill({ json: { ...response, status: 'completed', intent: 'format_check', answer: '原结果已恢复。',
        execution_diagnostic: { code: 'result_restored', next_action: 'view_result' },
        recovery: { source: 'tool_journal' }, result_binding: { file_id: 7, runs: { format_check: taskId } },
        tool_result: { file_id: 7, format_check: { success: true, data: { report_filename: 'record.txt' } } } } })
    }
    return route.fulfill({ json: { success: true, data } })
  })
  try {
    await page.goto(base + '/preliminary-review', { waitUntil: 'networkidle' })
    const panel = page.locator('.agent-panel')
    const send = panel.getByRole('button', { name: '发送消息', exact: true })
    const sendText = async text => {
      await panel.locator('textarea').fill(text)
      await send.click()
    }
    await sendText('传感器实验稿只查术语，稍后补附件')
    const waiting = panel.locator('.message-row.agent').first()
    await waiting.getByText('请上传传感器实验稿的 Word 文件，我只检查术语。', { exact: true }).waitFor()
    await waiting.locator('.execution-summary').getByText('术语检查', { exact: true }).waitFor()
    await waiting.locator('.execution-summary').getByText('待上传 Word', { exact: true }).waitFor()
    assert.equal(await waiting.locator('.operation-record, .execution-diagnostic, .execution-summary dl').count(), 0)
    assert.equal(await panel.getByRole('region', { name: '补充当前任务' }).count(), 0)
    await panel.locator('input[type="file"]').setInputFiles({ name: '传感器实验.docx',
      mimeType: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', buffer: Buffer.from('synthetic') })
    await panel.getByText('已就绪，可发送', { exact: true }).waitFor()
    assert.equal(chatCount, 1, 'adding an attachment does not auto-submit')
    await panel.locator('.selected-files .el-tag__close').click()
    assert.equal(await panel.getByRole('button', { name: '查看进度', exact: true }).count(), 0)
    await sendText('发起另一轮')
    await panel.getByText('模型配置或账户异常', { exact: true }).waitFor()
    assert.equal(await panel.getByRole('button', { name: '查看进度', exact: true }).count(), 0)
    await sendText('继续检查')
    await panel.getByText('执行结果已有记录', { exact: true }).waitFor()
    const operation = panel.locator('.operation-record').last()
    await operation.locator('summary').click()
    assert.equal(await operation.getByText('成功', { exact: true }).count(), 1)
    assert.equal(await panel.getByRole('button', { name: '重试发送', exact: true }).count(), 0)
    await panel.getByRole('button', { name: '查看进度', exact: true }).click()
    await panel.getByText('已恢复原检测结果', { exact: true }).waitFor()
    await panel.getByRole('button', { name: '原检测报告', exact: true }).waitFor()
    assert.deepEqual([chatCount, progressCount], [3, 1])
    assert.equal(await panel.getByRole('button', { name: '查看进度', exact: true }).count(), 0)
    await sendText('检查下一篇的格式')
    const saved = panel.locator('.message-row.agent').last()
    await saved.getByText('已恢复原检测结果', { exact: true }).waitFor()
    await saved.getByRole('button', { name: '原检测报告', exact: true }).waitFor()
    assert.equal(await saved.getByRole('button', { name: '查看进度', exact: true }).count(), 0)
    assert.deepEqual([chatCount, progressCount], [4, 1])
    const bounds = await panel.locator('.execution-diagnostic').last().boundingBox()
    assert.ok(bounds && bounds.x >= 0 && bounds.x + bounds.width <= width)
    await sendText('改成只查术语')
    const confirmation = panel.locator('.message-row.agent').last()
    const summary = confirmation.locator('.execution-summary')
    await summary.getByText('待确认 · 尚未执行', { exact: true }).waitFor()
    for (const label of ['改范围测试稿', '原待办范围', '格式检查', '本轮拟改为', '术语检查']) {
      await summary.getByText(label, { exact: true }).waitFor()
    }
    assert.equal(await confirmation.getByRole('button', { name: '原检测报告', exact: true }).count(), 0)
    const summaryBounds = await summary.boundingBox()
    assert.ok(summaryBounds && summaryBounds.x >= 0 && summaryBounds.x + summaryBounds.width <= width)
    await page.reload({ waitUntil: 'networkidle' })
    await waiting.getByText('待上传 Word', { exact: true }).waitFor()
    assert.equal(await waiting.locator('.operation-record').count(), 0)
    const approve = panel.getByRole('button', { name: '按新范围继续', exact: true })
    const withdraw = panel.getByRole('button', { name: '撤回范围变更', exact: true })
    await approve.waitFor()
    await withdraw.waitFor()
    for (const button of [approve, withdraw]) {
      const rect = await button.boundingBox()
      assert.ok(rect && rect.x >= 0 && rect.x + rect.width <= width)
    }
    await panel.locator('textarea').fill('未发送的草稿')
    await (choice === 'accept' ? approve : withdraw).click()
    await panel.getByText(resolved?.answer || (choice === 'accept' ? '术语检查已完成。' : '已撤回范围变更。原待办和附件均保留，未启动检测。'), { exact: true }).waitFor()
    assert.equal(await panel.locator('textarea').inputValue(), '未发送的草稿')
    assert.equal(await approve.count(), 0)
    assert.equal(await withdraw.count(), 0)
    await page.reload({ waitUntil: 'networkidle' })
    await panel.getByText('范围变更提议', { exact: true }).waitFor()
    assert.equal(await approve.count(), 0)
    assert.equal(scopeWrites.length, 1)
    assert.deepEqual([chatCount, progressCount], [5, 1])
    assert.deepEqual(errors, [])
    console.log(`PASS ${width}px: clear Word prompt, preserved progress recovery and scope ${choice} across refresh`)
  } finally {
    await page.close()
  }
}

async function verifyBatch(browser, base) {
  const page = await browser.newPage({ viewport: { width: 390, height: 820 }, reducedMotion: 'reduce' })
  const launchId = 'lost-batch-start', exportId = 'lost-batch-export'
  const jobId = 'c'.repeat(32), token = 'd'.repeat(64)
  const report = '/api/agent/batches/42/reports/' + token + '/word'
  const batchUser = { ...user, role: 'secretary' }
  const reads = [], writes = [], errors = []
  const replies = new Map()
  const job = { kind: 'batch_format', job_id: jobId, batch_id: 42, status: 'completed', processed: 2, total: 2, failed: 1 }
  const resumePath = '/api/agent/jobs/' + jobId + '/resume'
  let liveJob = job
  const batchExecution = () => ({ kind: 'batch_format',
    state: liveJob.status === 'completed' ? 'partial' : liveJob.status, target: { job_id: jobId, batch_id: 42 } })
  page.on('pageerror', error => errors.push(error.message))
  await page.addInitScript(value => {
    localStorage.setItem('user', JSON.stringify(value))
    window.open = url => { window.openedReport = url }
  }, batchUser)
  await page.route('**/*', async route => {
    const request = route.request()
    const url = new URL(request.url())
    if (url.origin !== base) return route.abort()
    if (!url.pathname.startsWith('/api/')) return route.continue()
    if (url.pathname.endsWith('/agent/chat') || url.pathname.includes('/agent/jobs/') && request.method() !== 'GET') {
      writes.push(url.pathname)
      if (url.pathname === resumePath && liveJob.can_resume) {
        liveJob = job
        return route.fulfill({ json: { success: true, data: liveJob, execution: batchExecution() } })
      }
      return route.abort()
    }
    let data = {}
    const response = { role: 'secretary', role_name: '教务秘书', conversation_id: conversationId, success: true,
      conversation_context_applied: true, status: 'completed' }
    if (url.pathname.endsWith('/me')) data = { user: batchUser }
    else if (url.pathname.endsWith('/agent/current-file')) data = { current_file: null }
    else if (url.pathname.endsWith('/agent/conversations')) {
      const messages = [launchId, exportId].flatMap((id, index) => {
        const at = 1760000000 + index * 2
        return [{ request_id: id, at, speaker: 'user', body: { text: index ? '导出报告' : '批量检查格式' } },
          ...(replies.has(id) ? [{ request_id: id, at: at + 1, speaker: 'agent', body: replies.get(id) }] : [])]
      })
      data = { active_id: conversationId, conversations: [{ id: conversationId, title: '批次恢复' }], messages, paper_tasks: [] }
    } else if (url.pathname.endsWith('/paper-tasks')) data = { paper_tasks: [], selected_paper_task_id: null }
    else if (url.pathname.endsWith('/paper-format/files')) data = []
    else if (url.pathname.endsWith('/agent/jobs/' + jobId)) {
      return route.fulfill({ json: { success: true, data: liveJob, execution: batchExecution() } })
    }
    else if (url.pathname.includes('/agent/requests/')) {
      const id = url.pathname.split('/').pop()
      reads.push(id)
      const body = id === launchId ? { ...response, intent: 'background_work', answer: '已找回原批次记录。',
        execution_diagnostic: { code: 'batch_restored', next_action: 'check_progress' },
        tool_result: { background_job: job, batch_reference: { batch_id: 42 } } }
        : { ...response, intent: 'batch_report', answer: '原报告已恢复。',
          execution_diagnostic: { code: 'batch_report_restored', next_action: 'view_result' },
          tool_result: { batch_reference: { batch_id: 42 }, batch_artifacts: [{ label: '批量分析报告 Word', url: report },
            { label: '批量汇总 Excel', url: report.replace(/word$/, 'excel') }] } }
      replies.set(id, body)
      return route.fulfill({ json: body })
    }
    return route.fulfill({ json: { success: true, data } })
  })
  try {
    await page.goto(base + '/preliminary-review', { waitUntil: 'networkidle' })
    const panel = page.locator('.agent-panel')
    const progress = panel.getByRole('button', { name: '查看进度', exact: true })
    await progress.first().click()
    await panel.getByText('已找回原批次', { exact: true }).waitFor()
    await panel.getByText('2 / 2 篇已处理，执行失败 1 篇', { exact: true }).waitFor()
    await progress.click()
    await panel.getByText('已恢复原批量报告', { exact: true }).waitFor()
    await page.reload({ waitUntil: 'networkidle' })
    const reportButton = panel.getByRole('button', { name: '批量分析报告 Word', exact: true })
    await reportButton.click()
    assert.equal(await page.evaluate(() => window.openedReport), report)
    assert.equal(await panel.getByRole('button', { name: '批量汇总 Excel', exact: true }).count(), 1)
    assert.equal(await panel.getByRole('button', { name: '查看批次进度', exact: true }).count(), 1)
    assert.deepEqual(reads, [launchId, exportId])
    assert.deepEqual(writes, [])
    const work = panel.getByRole('region', { name: '后台任务' })
    liveJob = { ...job, status: 'interrupted', processed: 1, can_resume: true, remaining: 1 }
    await work.getByRole('button', { name: '查询进度', exact: true }).click()
    await work.getByText('执行已中断', { exact: true }).waitFor()
    await work.getByText('待完成 1 篇', { exact: true }).waitFor()
    const resume = work.getByRole('button', { name: '续做未完成论文', exact: true })
    await resume.click()
    const dialog = page.getByRole('dialog', { name: '确认继续原批次' })
    await dialog.getByRole('button', { name: '取消', exact: true }).click()
    assert.deepEqual(writes, [])
    await resume.click()
    await dialog.getByRole('button', { name: '确认继续', exact: true }).click()
    await work.getByText('部分完成', { exact: true }).waitFor()
    assert.deepEqual(writes, [resumePath])
    assert.equal(await reportButton.count(), 1)
    assert.deepEqual(errors, [])
    console.log('PASS 390px: batch and reports survive reload; resume requires one explicit confirmation')
  } finally {
    await page.close()
  }
}

async function verifyPdfRecovery(browser, base) {
  const page = await browser.newPage({ viewport: { width: 390, height: 820 }, reducedMotion: 'reduce' })
  const userInfo = { ...user, role: 'secretary' }
  const jobId = 'f'.repeat(32), requestId = 'lost-pdf-reply'
  const jobPath = '/api/agent/jobs/' + jobId, artifact = jobPath + '/metadata'
  let job = { job_id: jobId, kind: 'pdf_extract', status: 'recovery_required', files: ['paper.pdf'], can_recover_pdf: true }
  const pdfExecution = () => ({ kind: 'pdf_extract', state: job.status === 'completed' ? 'completed' : 'unconfirmed',
    target: { job_id: jobId, title: 'paper.pdf' } })
  let savedReply
  const writes = [], errors = []
  page.on('pageerror', error => errors.push(error.message))
  await page.addInitScript(value => {
    localStorage.setItem('user', JSON.stringify(value))
    window.open = url => { window.openedReport = url }
  }, userInfo)
  await page.route('**/*', async route => {
    const url = new URL(route.request().url())
    if (url.origin !== base) return route.abort()
    if (!url.pathname.startsWith('/api/')) return route.continue()
    if (route.request().method() === 'POST') {
      writes.push(url.pathname)
      if (url.pathname !== jobPath + '/recover-pdf') return route.abort()
      job = { ...job, status: 'completed', can_recover_pdf: false,
        result: { artifacts: [{ label: '论文信息 JSON', url: artifact }] } }
      return route.fulfill({ json: { success: true, data: job, execution: pdfExecution() } })
    }
    let data = {}
    if (url.pathname.endsWith('/me')) data = { user: userInfo }
    else if (url.pathname.endsWith('/agent/current-file')) data = { current_file: null }
    else if (url.pathname.endsWith('/agent/conversations')) {
      const messages = [{ request_id: requestId, at: 1760000000, speaker: 'user', body: { text: '提取 PDF 论文信息' } }]
      if (savedReply) messages.push({ request_id: requestId, at: 1760000001, speaker: 'agent', body: savedReply })
      data = { active_id: conversationId, conversations: [{ id: conversationId, title: 'PDF 提取恢复' }], messages, paper_tasks: [] }
    } else if (url.pathname.endsWith('/paper-tasks')) data = { paper_tasks: [] }
    else if (url.pathname.endsWith('/agent/requests/' + requestId)) {
      savedReply = { success: true, role: 'secretary', conversation_id: conversationId, conversation_context_applied: true,
        intent: 'background_work', status: 'completed', answer: '已找回原 PDF 提取任务。',
        execution: pdfExecution(),
        tool_result: { background_job: { ...job, result: undefined } },
        execution_diagnostic: { code: 'pdf_job_restored', next_action: 'check_progress' } }
      return route.fulfill({ json: savedReply })
    } else if (url.pathname === jobPath) {
      return route.fulfill({ json: { success: true, data: job, execution: pdfExecution() } })
    }
    else if (url.pathname.endsWith('/paper-format/files')) data = []
    return route.fulfill({ json: { success: true, data } })
  })
  try {
    await page.goto(base + '/preliminary-review', { waitUntil: 'networkidle' })
    const panel = page.locator('.agent-panel')
    await panel.getByRole('button', { name: '查看进度', exact: true }).click()
    await panel.getByText('已找回原提取记录', { exact: true }).waitFor()
    const work = panel.getByRole('region', { name: '后台任务' })
    await work.getByText('状态待确认', { exact: true }).waitFor()
    assert.deepEqual(writes, [])
    await work.getByRole('button', { name: '查询原提取任务', exact: true }).click()
    const download = work.getByRole('button', { name: '论文信息 JSON', exact: true })
    await download.waitFor()
    await page.reload({ waitUntil: 'networkidle' })
    await download.click()
    assert.equal(await page.evaluate(() => window.openedReport), artifact)
    assert.deepEqual(writes, [jobPath + '/recover-pdf'])
    assert.deepEqual(errors, [])
    console.log('PASS 390px: PDF recovery queries the original job and reloads its saved JSON')
  } finally {
    await page.close()
  }
}

async function verifyTaskAttachment(browser, base) {
  const page = await browser.newPage({ viewport: { width: 390, height: 850 }, reducedMotion: 'reduce' })
  const taskA = { task_id: 'a1b2c3d4', label: '光谱分析', checks: ['format_check'], missing_slots: ['file'], status: 'awaiting_input' }
  const taskB = { task_id: 'b1c2d3e4', label: '传感器实验', checks: ['term_check'], missing_slots: ['file'], status: 'awaiting_input' }
  const word = (id, title) => ({ file_id: id, title, file_type: 'docx', selection_source: 'format_check' })
  let tasks = [taskA, taskB], selectedTask = null, currentFile = word(9, taskB.label)
  const writes = [], errors = []
  page.on('pageerror', error => errors.push(error.message))
  await page.addInitScript(value => localStorage.setItem('user', JSON.stringify(value)), user)
  await page.route('**/*', async route => {
    const request = route.request()
    const url = new URL(request.url())
    if (url.origin !== base) return route.abort()
    if (!url.pathname.startsWith('/api/')) return route.continue()
    let data = {}
    const taskData = () => ({ paper_tasks: tasks, selected_paper_task_id: selectedTask })
    if (url.pathname.endsWith('/me')) data = { user }
    else if (url.pathname.endsWith('/agent/current-file')) {
      if (request.method() === 'PUT') {
        writes.push(['select-file', request.postDataJSON()])
        currentFile = word(8, taskA.label)
      }
      data = { current_file: currentFile }
    } else if (url.pathname.endsWith('/agent/conversations')) data = { active_id: conversationId,
      conversations: [{ id: conversationId, title: '任务续做' }], messages: [], ...taskData() }
    else if (url.pathname.endsWith('/paper-task-selection')) {
      writes.push(['select-task', request.postDataJSON()])
      selectedTask = taskA.task_id
      currentFile = null
      data = taskData()
    } else if (url.pathname.endsWith('/agent/files')) data = { items: [
      { id: 8, title: taskA.label, file_type: 'docx', selection_source: 'format_check', available: true }
    ] }
    else if (url.pathname.endsWith('/paper-format/files')) data = []
    else if (url.pathname.endsWith('/agent/chat')) {
      const form = Object.fromEntries([...request.postData().matchAll(/name="([^"]+)"\r?\n\r?\n([^\r\n]*)/g)]
        .map(match => [match[1], match[2]]))
      writes.push(['chat', { selection: JSON.parse(form.file_selection), task: form.paper_task_id }])
      const resume = Boolean(form.paper_task_id)
      if (resume) { tasks = [taskB]; selectedTask = null; currentFile = null }
      return route.fulfill({ json: { success: true, conversation_id: conversationId, ...taskData(),
        answer: resume ? '光谱分析的格式检查已完成。' : '你要继续哪项论文待办？',
        intent: resume ? 'format_check' : 'clarification', status: resume ? 'completed' : 'awaiting_input' } })
    }
    return route.fulfill({ json: { success: true, data } })
  })
  try {
    await page.goto(base + '/preliminary-review', { waitUntil: 'networkidle' })
    const panel = page.locator('.agent-panel')
    const send = panel.getByRole('button', { name: '发送消息', exact: true })
    await panel.locator('textarea').fill('继续刚才那个')
    await send.click()
    await panel.getByText('你要继续哪项论文待办？', { exact: true }).waitFor()
    assert.deepEqual(writes, [['chat', { selection: { file_id: 9, source: 'format_check', usage: 'context' }, task: undefined }]])
    assert.equal(await panel.locator('.message-row.user .message-paper').count(), 0)
    await panel.getByRole('button', { name: '继续 光谱分析', exact: true }).click()
    await panel.getByRole('button', { name: '已有论文', exact: true }).click()
    const picker = page.getByRole('dialog', { name: '选择已有论文', exact: true })
    await picker.getByRole('button', { name: '选择', exact: true }).click()
    await picker.waitFor({ state: 'hidden' })
    assert.deepEqual(writes.slice(1), [
      ['select-task', { task_id: taskA.task_id }],
      ['select-file', { file_id: 8, source: 'format_check', paper_task_id: taskA.task_id }]
    ])
    await page.reload({ waitUntil: 'networkidle' })
    await send.click()
    await panel.getByText('光谱分析的格式检查已完成。', { exact: true }).waitFor()
    assert.deepEqual(writes[3], ['chat', { selection: { file_id: 8, source: 'format_check', usage: 'context' }, task: taskA.task_id }])
    assert.equal(await panel.getByRole('button', { name: '继续 传感器实验', exact: true }).count(), 1)
    assert.deepEqual(errors, [])
    console.log('PASS 390px: composer context is not an attachment; explicitly staged task and paper survive refresh')
  } finally {
    await page.close()
  }
}

async function main() {
  const { createServer } = await import('vite')
  const server = await createServer({ server: { host: '127.0.0.1', port: 5177 } })
  let browser
  try {
    await server.listen()
    const base = `http://127.0.0.1:${server.httpServer.address().port}`
    browser = await chromium.launch({ headless: true, channel: 'msedge' })
    await verify(browser, base, 1440, 900)
    await verify(browser, base, 320, 690)
    await verifyLiveActivity(browser, base, 1440, 900)
    await verifyLiveActivity(browser, base, 320, 690)
    await verifyBatch(browser, base)
    await verifyPdfRecovery(browser, base)
    await verifyTaskAttachment(browser, base)
  } finally {
    if (browser) await browser.close()
    await server.close()
  }
}

main().catch(error => { console.error(error); process.exitCode = 1 })

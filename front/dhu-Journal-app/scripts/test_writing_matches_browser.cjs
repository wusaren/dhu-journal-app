// Artificial delayed/error responses for the matching UI; no real catalog or paid calls.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const { chromium } = require('playwright')
const base = process.env.DEGREE_UI_BASE_URL || 'http://127.0.0.1:5180'
const output = path.resolve(__dirname, '../../../backend/temp/writing_matches_ui_20261115')
const blank = () => ({ title: '', discipline: '', direction: '', stage: 'proposal', requirements: '' })
const payload = () => ({ status: 'matched', model_used: false, embedding_used: false, detector_linked: false, requirements_saved: false, clause_query_limited: false, available_sources: 1,
  groups: { standards: { items: [], total: 0, page: 1, page_size: 4 }, papers: { total: 1, page: 1, page_size: 4,
    items: [{ resource: { id: 'artificial', title: '<script>window.unsafeMatch = true</script>人工目录', kind: 'excellent_paper', kind_name: '专业优秀论文', category: 'templates', source: '人工资料', version: '', sha256: 'a'.repeat(64), file_type: 'CAJ', paper: { author: '人工作者' } },
      reasons: [{ input_label: '研究主题', source_label: '题名', text: '人工匹配依据', matched_terms: ['人工'] }], excerpts: [] }] } } })
async function main() {
  await fs.mkdir(output, { recursive: true })
  const browser = await chromium.launch({ headless: true, channel: 'msedge' }), results = []
  try {
    for (const width of [1440, 1100, 390, 320]) {
      const context = await browser.newContext({ viewport: { width, height: 1000 } }), page = await context.newPage()
      page.setDefaultTimeout(15000)
      const errors = [], unexpected = [], submissions = []
      let mode = 'error', detailMode = 'version', release, started
      const hold = new Promise(resolve => { release = resolve }), seen = new Promise(resolve => { started = resolve })
      page.on('pageerror', error => errors.push(error.message))
      await context.addInitScript(() => localStorage.setItem('user', JSON.stringify({ id: 971, username: '资料匹配验收', role: 'student' })))
      await page.route('**/*', async route => {
        const request = route.request(), url = new URL(request.url()), reply = (json, status = 200) => route.fulfill({ json, status })
        if (!['localhost', '127.0.0.1'].includes(url.hostname)) { unexpected.push(url.href); return route.abort() }
        if (!url.pathname.startsWith('/api/')) return route.continue()
        if (url.pathname === '/api/writing-requirements/draft' && request.method() === 'GET') return reply({ success: true, data: { revision: 0, fields: blank(), attachment: null, updatedAt: null } })
        if (url.pathname === '/api/writing-requirements/matches') {
          submissions.push(request.postDataJSON())
          if (mode === 'error') return reply({ success: false, message: '人工匹配服务暂不可用' }, 400)
          if (mode === 'hold') { started(); await hold }
          const result = payload()
          if (mode === 'details') { result.status = 'needs_details'; result.groups.papers.items = []; result.groups.papers.total = 0 }
          return reply({ success: true, data: result })
        }
        if (url.pathname === '/api/knowledge/resources') return reply({ success: true, data: { items: [], total: 0 } })
        if (url.pathname === '/api/knowledge/resources/artificial') {
          assert.equal(url.searchParams.get('expected_sha256'), 'a'.repeat(64))
          if (detailMode === 'removed') return reply({ success: false, message: '人工资料已移除' }, 404)
          const resource = { ...payload().groups.papers.items[0].resource, file_type: 'TXT' }
          if (detailMode === 'version') resource.sha256 = 'b'.repeat(64)
          if (detailMode === 'id') resource.id = 'same-title-different-id'
          return reply({ success: true, data: { resource, kind: 'text', text: '<script>window.unsafePreview = true</script>人工正文', truncated: false } })
        }
        if (url.pathname === '/api/agent/conversations') return reply({ success: true, data: { conversations: [], messages: [], paper_tasks: [] } })
        if (url.pathname === '/api/agent/current-file') return reply({ success: true, data: { current_file: null } })
        if (url.pathname === '/api/agent/preferences') return reply({ success: true, data: {} })
        unexpected.push({ path: url.pathname, method: request.method() }); return reply({ success: false })
      })
      try {
        await page.goto(base + '/degree-papers?role=student&view=writing', { waitUntil: 'networkidle' })
        const matches = page.getByRole('region', { name: '写作参考资料匹配', exact: true })
        const button = matches.getByRole('button', { name: '匹配参考资料', exact: true }), title = page.getByRole('textbox', { name: '论文题目或研究主题', exact: true })
        assert.equal(await button.isDisabled(), true)
        await title.fill('原主题')
        await button.click(); await matches.getByText('人工匹配服务暂不可用', { exact: true }).waitFor()
        assert.equal(await title.inputValue(), '原主题')
        mode = 'hold'; await matches.getByRole('button', { name: '重试', exact: true }).click(); await seen
        await title.fill('修改后的主题')
        await matches.getByText('需求或匹配方式已修改，请重新匹配。', { exact: true }).waitFor()
        release()
        await button.locator('.is-loading').waitFor({ state: 'hidden' })
        await page.waitForFunction(() => !document.querySelector('.writing-matches .el-button.is-loading'))
        assert.equal(await matches.locator('.matched-groups').count(), 0)
        assert.equal(submissions[1].fields.title, '原主题', 'Each request must use an immutable form snapshot')
        mode = 'ok'; await button.click()
        await matches.getByText('人工匹配依据', { exact: true }).waitFor()
        assert.equal(await page.evaluate(() => window.unsafeMatch), undefined)
        assert.equal(await matches.getByRole('link', { name: '查看资料', exact: true }).getAttribute('target'), '_blank')
        await matches.locator('.matched-terms').getByText('人工', { exact: true }).waitFor()
        const detail = page.locator('.paper-reference-detail')
        for (detailMode of ['version', 'id', 'removed']) {
          await matches.getByRole('button', { name: '查看详情', exact: true }).click()
          await detail.getByText(detailMode === 'removed' ? '人工资料已移除' : '资料版本或编号与本次选择不一致，请重新匹配或刷新目录。', { exact: true }).waitFor()
          assert.equal(await detail.locator('.paper-text').count(), 0)
          assert.equal(await detail.getByRole('link', { name: '下载原件', exact: true }).count(), 0)
          await detail.getByRole('button', { name: '关闭', exact: true }).click(); await detail.waitFor({ state: 'hidden' })
        }
        detailMode = 'ok'
        await matches.getByRole('button', { name: '查看详情', exact: true }).click()
        await detail.locator('.paper-text').waitFor()
        assert.ok((await detail.locator('.paper-text').innerText()).includes('<script>'))
        assert.equal(await page.evaluate(() => window.unsafePreview), undefined)
        assert.equal(new URL(await detail.getByRole('link', { name: '下载原件', exact: true }).getAttribute('href'), base).searchParams.get('expected_sha256'), 'a'.repeat(64))
        assert.equal(await title.inputValue(), '修改后的主题')
        await detail.getByRole('button', { name: '关闭', exact: true }).click(); await detail.waitFor({ state: 'hidden' })
        await title.fill('论文'); mode = 'details'; await button.click()
        await matches.getByText('请补充更具体的主题、专业或写作需求。', { exact: true }).waitFor()
        await title.fill('')
        await matches.getByText('需求已清空，原匹配结果已隐藏。', { exact: true }).waitFor()
        assert.equal(await button.isDisabled(), true)
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
        assert.equal(await page.getByRole('button', { name: '获取写作建议', exact: true }).isDisabled(), true)
        assert.deepEqual(errors, []); assert.deepEqual(unexpected, [])
        results.push({ width, passed: true, explicit_submit_only: true, error_retry: true, in_flight_edit_marks_stale: true,
          changed_version_blocked: true, wrong_id_blocked: true, removed_resource_no_fallback: true,
          preview_preserves_draft: true, no_implicit_save: true, safe_text: true })
      } catch (error) { await page.screenshot({ path: path.join(output, `failure-${width}.png`), animations: 'disabled' }); throw error }
      finally { release(); await context.close() }
    }
    await fs.writeFile(path.join(output, 'acceptance.json'), JSON.stringify({ results, synthetic_http: true, model_calls: 0 }, null, 2))
    console.log(JSON.stringify({ results, output }))
  } finally { await browser.close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })

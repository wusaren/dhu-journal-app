// Synthetic API responses only. No model, detector or business DB requests.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const { chromium } = require('playwright')
const base = process.env.AGENT_UI_BASE_URL || 'http://127.0.0.1:5176'
const output = path.resolve(__dirname, '../../../backend/temp/agent_batch_ui_20261024')
const wordUrl = '/api/agent/batches/12/reports/' + 'a'.repeat(64) + '/word'
const excelUrl = wordUrl.replace('/word', '/excel')

async function main() {
  await fs.mkdir(output, { recursive: true })
  const browser = await chromium.launch({ headless: true, channel: 'msedge' })
  const results = []
  try {
    for (const viewport of [{ width: 1440, height: 900 }, { width: 390, height: 844 }, { width: 320, height: 640 }]) {
      const page = await browser.newPage({ viewport })
      const errors = [], sent = []
      await page.addInitScript(() => {
        localStorage.setItem('user', JSON.stringify({ id: 1, username: '秘书演示账号', role: 'secretary' }))
        window.__opened = []
        window.open = url => { window.__opened.push(url); return null }
      })
      page.on('pageerror', e => errors.push(e.message))
      await page.route('**/*', async route => {
        const request = route.request(); const url = new URL(request.url())
        if (!['localhost', '127.0.0.1'].includes(url.hostname)) return route.abort()
        if (!url.pathname.startsWith('/api/')) return route.continue()
        if (url.pathname.endsWith('/agent/current-file')) return route.fulfill({ json: { success: true, data: { current_file: null } } })
        if (url.pathname.endsWith('/agent/chat')) {
          sent.push(request.postData() || '')
          const common = { success: true, role: 'secretary', role_name: '教务秘书', routed_by: 'ui_fixture', confidence: 0 }
          if (sent.length === 1) return route.fulfill({ json: { ...common, intent: 'clarification', status: 'awaiting_input',
            answer: '请选择已有批次，本轮不重新检测。', execution_trace: [{ action: 'list_batches', success: true }],
            tool_result: { missing_slots: ['batch_id'], batch_choices: [{ batch_id: 12, status: 'completed', declared_total: 3 }] } } })
          return route.fulfill({ json: { ...common, intent: 'batch_report', status: 'completed', answer: '批次结果已读取，报告已生成，没有重新检测。',
            execution_trace: [{ action: 'get_batch_analysis', success: true }, { action: 'export_batch_report', success: true }],
            tool_result: { batch_reference: { batch_id: 12 }, batch_artifacts: [{ label: '批量分析报告 Word', url: wordUrl }, { label: '批量汇总 Excel', url: excelUrl }],
              batch_analysis: { batch_id: 12, counts: { records: 3, completed: 2, threshold_passed: 1, needs_revision: 1, failed: 1 },
                details_coverage: { readable: 1, completed: 2 }, papers: [{ paper_id: 7, filename: '人工样例论文.docx', outcome: '需修改',
                  actions: [{ label: '检测报告', url: '/api/agent/batches/12/papers/7/report' }] }] },
              evidence_sources: [{ kind: 'batch_records', batch_id: 12, snapshot_sha256: 'a'.repeat(64) }] } } })
        }
        return route.fulfill({ json: { success: true, data: [], total: 0 } })
      })
      try {
        await page.goto(base, { waitUntil: 'networkidle' })
        const panel = page.locator('.agent-panel'); const input = panel.locator('textarea')
        await input.fill('帮我生成已有批次的分析报告'); await input.press('Enter')
        await panel.getByRole('button', { name: '批次 #12', exact: true }).click()
        await panel.getByRole('button', { name: '批量分析报告 Word', exact: true }).waitFor()
        assert.ok(sent[1].includes('选择批次 #12'))
        assert.equal(await panel.getByRole('button', { name: '批次 #12', exact: true }).isDisabled(), true)
        assert.ok((await panel.locator('.message-cards').textContent()).includes('达到阈值 1 篇，需修改 1 篇，执行失败 1 篇'))
        await panel.locator('.operation-record').last().locator('summary').click()
        assert.ok((await panel.locator('.operation-record').last().textContent()).includes('读取批次检测结果'))
        await panel.getByRole('button', { name: '批量分析报告 Word', exact: true }).click()
        await panel.getByRole('button', { name: '批量汇总 Excel', exact: true }).click()
        await panel.locator('.batch-paper-records summary').click()
        await panel.getByRole('button', { name: '检测报告', exact: true }).click()
        assert.deepEqual(await page.evaluate(() => window.__opened), [wordUrl, excelUrl, '/api/agent/batches/12/papers/7/report'])
        await panel.locator('.evidence-sources summary').click()
        assert.ok((await panel.locator('.evidence-sources').textContent()).includes('批次 #12'))
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
        const composer = await panel.locator('.composer').boundingBox()
        assert.ok(composer && composer.y >= 0 && composer.y + composer.height <= viewport.height + 1)
        assert.deepEqual(errors, [])
        await page.screenshot({ path: path.join(output, `batch-${viewport.width}.png`), fullPage: true })
        results.push({ viewport, passed: true, requests: sent.length })
        console.log('PASS batch UI ' + viewport.width)
      } catch (e) {
        await page.screenshot({ path: path.join(output, `failure-${viewport.width}.png`), fullPage: true }).catch(() => {})
        results.push({ viewport, passed: false, error: e.stack }); throw e
      } finally { await page.close() }
    }
  } finally {
    await fs.writeFile(path.join(output, 'evaluation.json'), JSON.stringify({ mode: 'synthetic_api_ui', results }, null, 2))
    await browser.close()
  }
}
main().catch(e => { console.error(e); process.exitCode = 1 })

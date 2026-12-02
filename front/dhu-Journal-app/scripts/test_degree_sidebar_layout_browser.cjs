// Synthetic layout regression. No real accounts or API calls.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const { chromium } = require('playwright')
const { snapshot } = require('./fixtures/paper_check_history.cjs')

const base = process.env.DEGREE_UI_BASE_URL || 'http://127.0.0.1:5178'
const output = path.resolve(__dirname, '../../../backend/temp/degree_sidebar_layout_ui')
const historyItems = Array.from({ length: 20 }, (_, index) =>
  snapshot({ file_id: index + 1, kind: 'format', modules: ['Formula'] },
    { summary: { total_checks: 1, passed_checks: 1, failed_checks: 0 }, results: { Formula: { checks: { '公式': { ok: true } } } } },
    index + 1, { title: '历史验收稿 ' + (index + 1) }).record)
const tabs = [['写作指导', '.writing-layout'], ['论文检测', '.thesis-detector'], ['检测历史', '.check-history']]

async function measure(page, selector) {
  return page.locator(selector).evaluate(node => {
    const workspace = node.closest('.degree-workspace')
    const scroll = workspace.closest('.content')
    const heading = workspace.querySelector('.workspace-heading')
    const content = node.getBoundingClientRect(), parent = workspace.getBoundingClientRect()
    const left = content.left - parent.left, right = parent.right - content.right
    return {
      left, right, width: content.width, contentX: content.left,
      heading: parseFloat(getComputedStyle(heading).paddingInlineStart),
      headingTop: heading.getBoundingClientRect().top,
      tabs: parseFloat(getComputedStyle(workspace.querySelector('.workspace-tabs')).paddingInlineStart),
      overflow: workspace.scrollWidth > workspace.clientWidth + 1,
      scrollNeeded: scroll.scrollHeight > scroll.clientHeight + 1,
    }
  })
}

function assertAligned(layout, width) {
  assert.ok(Math.abs(layout.left - layout.right) <= 1, JSON.stringify({ width, layout }))
  assert.ok(Math.abs(layout.left - layout.heading) <= 1 && Math.abs(layout.left - layout.tabs) <= 1)
  assert.equal(layout.overflow, false)
}

async function compareTabs(page, width, state) {
  const nav = page.getByRole('navigation', { name: '学位论文功能' })
  const layouts = []
  for (const [title, selector] of tabs) {
    await nav.getByRole('button', { name: title, exact: true }).click()
    await page.locator(selector).waitFor()
    if (selector === '.check-history') await page.getByText('共 20 条检测记录', { exact: true }).waitFor()
    const layout = await measure(page, selector)
    assertAligned(layout, width)
    layouts.push(layout)
    if (state === 'closed') {
      await page.mouse.move(0, 0)
      await page.screenshot({ path: path.join(output, selector.slice(1) + '-closed-' + width + '.png'), animations: 'disabled' })
    }
  }
  for (const property of ['contentX', 'width', 'headingTop']) {
    const values = layouts.map(layout => layout[property])
    assert.ok(Math.max(...values) - Math.min(...values) <= 1, JSON.stringify({ width, state, property, values }))
  }
  if (width >= 1440 && state === 'closed') {
    assert.equal(layouts[1].scrollNeeded, false)
    assert.equal(layouts[2].scrollNeeded, true)
  }
  return layouts[0]
}

async function main() {
  await fs.mkdir(output, { recursive: true })
  const browser = await chromium.launch({ headless: true, channel: 'msedge' })
  try {
    for (const width of [1920, 1440, 390]) {
      const context = await browser.newContext({ viewport: { width, height: 900 } })
      const page = await context.newPage()
      const errors = []
      page.on('pageerror', error => errors.push(error.message))
      await context.addInitScript(() => localStorage.setItem('user', JSON.stringify({ id: 735, username: '布局验收', role: 'student' })))
      await page.route('**/*', route => {
        const url = new URL(route.request().url())
        if (url.origin !== new URL(base).origin) return route.abort()
        if (!url.pathname.startsWith('/api/')) return route.continue()
        const data = {
          '/api/writing-requirements/draft': { revision: 0, fields: {}, attachment: null, updatedAt: null },
          '/api/knowledge/resources': { items: [], total: 0 },
          '/api/agent/current-file': { current_file: null },
          '/api/agent/conversations': { conversations: [], messages: [], paper_tasks: [] },
          '/api/paper-checks/runs': { items: historyItems, total: historyItems.length, page: 1, pageSize: 20 },
        }[url.pathname] || {}
        return route.fulfill({ json: { success: true, data } })
      })
      try {
        await page.goto(base + '/degree-papers?role=student&view=writing')
        await page.locator('.writing-layout').waitFor()
        await page.getByRole('button', { name: '打开论文助手', exact: true }).click()
        const agent = page.locator('#agent-sidebar')
        await agent.waitFor()
        const open = width >= 1440 ? await compareTabs(page, width, 'open') : await measure(page, '.writing-layout')
        assertAligned(open, width)
        await agent.getByRole('button', { name: '收起助手', exact: true }).click()
        await page.locator('.agent-rail').waitFor()
        const collapsed = await compareTabs(page, width, 'collapsed')
        await page.getByRole('button', { name: '展开论文助手', exact: true }).click()
        await agent.getByRole('button', { name: '关闭助手', exact: true }).click()
        await agent.waitFor({ state: 'hidden' })
        await page.locator('.agent-rail').waitFor({ state: 'hidden' })
        const closed = await compareTabs(page, width, 'closed')
        if (width === 1920) assert.ok(closed.width === 1440 && closed.left > 24)
        if (width >= 1440) assert.ok(collapsed.width > open.width)
        else assert.ok(Math.abs(closed.width - open.width) <= 1, 'mobile overlay must not resize the workspace')
        assert.deepEqual(errors, [])
      } finally {
        await context.close()
      }
    }
  } finally {
    await browser.close()
  }
  console.log('PASS writing, detection and history keep their alignment while switching tabs and toggling the assistant.')
}

main().catch(error => { console.error(error); process.exitCode = 1 })

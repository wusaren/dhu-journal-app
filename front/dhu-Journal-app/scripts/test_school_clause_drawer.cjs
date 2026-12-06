// Component acceptance: real UI, isolated Vite server, synthetic local citation response.
const assert = require('node:assert/strict')
const path = require('node:path')
const { chromium } = require('playwright')
const root = path.resolve(__dirname, '..')
const source = { resource_id: 'school-test', sha256: 'a'.repeat(64), citation_id: 'K012345abcdef',
  title: '人工学校规范', section: '图题位置', version: '测试版本', quote: '图题置于图下。' }
const entry = 'virtual:school-clause-test'
const code = `
import { createApp, h } from 'vue'
import ElementPlus from 'element-plus'
import 'element-plus/dist/index.css'
import Details from '/src/components/FormatCheckDetails.vue'
import { normalizeFormatResult } from '/src/api/formatResultUi.ts'
const model = normalizeFormatResult({summary:{total_checks:1, passed_checks:0, failed_checks:1},
  results:{Figure:{checks:{position:{label:'图题位置', rule_id:'test',ok:false,messages:['图题在上方。']}},
  details:{school_rule:{rule_id:'test',sources:[${JSON.stringify(source)}]}}}}},['Figure'],[{id:'Figure',label:'图片'}])
createApp({render:()=>h(Details,{model})}).use(ElementPlus).mount('#app')
`
async function main() {
  const { createServer } = await import('vite')
  const server = await createServer({ root, cacheDir: path.join(root, '../../backend/temp/school-clause-vite'),
    server: { host: '127.0.0.1', port: 0, open: false },
    plugins: [{ name:'school-clause-acceptance', resolveId(id) { if (id === entry) return '\0' + entry },
      load(id) { if (id === '\0' + entry) return code } }] })
  let browser
  try {
    await server.listen()
    const url = 'http://127.0.0.1:' + server.httpServer.address().port
    browser = await chromium.launch({ channel:'msedge' })
    for (const width of [1440, 390]) {
      const page = await browser.newPage({ viewport: {width,height:900} })
      let reads = 0
      await page.route('**/__school-clause', route => route.fulfill({contentType:'text/html',
        body:'<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><main id="app"></main><script type="module" src="/@id/virtual:school-clause-test"></script>'}))
      await page.route('**/api/knowledge/citations/**', route => {
        reads++
        return route.fulfill({json:{success:true,data:{...source, source:'人工资料',excerpt:'完整测试条款。'}}})
      })
      await page.goto(url + '/__school-clause')
      await page.getByRole('button',{name:'查看图片的图题位置详情'}).click()
      await page.getByText(source.quote,{exact:true}).waitFor()
      await page.getByRole('button',{name:'查看完整条款'}).click()
      await page.getByText('完整测试条款。',{exact:true}).waitFor()
      assert.equal(reads,1)
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth > innerWidth),false)
      await page.close()
      console.log('PASS clause snapshot and full excerpt at width', width)
    }
  } finally { if (browser) await browser.close(); await server.close() }
}
main().catch(e=>{console.error(e);process.exitCode=1})

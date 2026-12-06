const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const ts = require('typescript')
const source = fs.readFileSync(path.resolve(__dirname,'../src/api/structureReportOverview.ts'),'utf8')
const {outputText} = ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2020}})
const ui = {}
vm.runInNewContext(outputText,{exports:ui})
for (const [input,number,title] of [['第三章 平台实现','第三章','平台实现'],['3. 实验','3','实验'],['2.1 指标','','2.1 指标'],['附录 A','','附录 A']]) {
  const row = ui.chapterLabel(input)
  assert.equal(row.number,number); assert.equal(row.title,title)
}
const groups = ui.groupStructureRules({
  issues:[{code:'number_mismatch',toc:'2.1 方法',body:'2.2 方法',paragraph:10},{code:'number_mismatch',toc:'3.1 实验',body:'3.2 实验',paragraph:20}],
  reasonableness:{findings:[{code:'unreadable',message:'无法识别'}, {code:'partial',message:'部分未检查'},
    {code:'level_jump',title:'3.2.1 小节',message:'上级标题缺失'}]},
  content_alignment:{chapters:[{state:'supported',title:'绪论',message:''},{state:'review',title:'方法',message:'内容待核对'}]},
})
assert.equal(groups.length,3)
assert.equal(groups[0].label,'编号不一致')
assert.equal(groups[0].entries.length,2)
assert.match(groups[0].entries[0].detail,/2.1 方法.*2.2 方法/)
assert.equal(groups[0].entries[1].location,'正文第 20 段')
assert.equal(groups[2].entries[0].location,'方法')
console.log('目录章号与原题、同类差异分组和覆盖限制检查通过。')

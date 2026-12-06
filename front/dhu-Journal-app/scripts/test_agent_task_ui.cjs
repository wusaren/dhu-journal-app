const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const ts = require('typescript')
const compiled = ts.transpileModule(fs.readFileSync(path.resolve(__dirname, '../src/api/agentTaskUi.ts'), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 }
})
const exportsObject = {}
vm.runInNewContext(compiled.outputText, { exports: exportsObject })
const { taskClarification, resumeTaskText, wordCheckInputStatus } = exportsObject
const options = [
  { intent: 'format_check', label: '格式检查', message: '只检查格式' },
  { intent: 'term_check', label: '术语检查', message: '只检查术语' },
  { intent: 'paper_check', label: '综合检查', message: '模糊旧文案' }
]
const response = (kind, slots, extra = {}) => ({ status: 'awaiting_input', intent: 'clarification',
  turn_state: { kind }, clarification: { missing_slots: slots }, tool_result: { clarification_options: options }, ...extra })
let count = 0
const test = (name, run) => { run(); count++; console.log('PASS ' + name) }
test('unknown check shows options only for the current missing type', () => {
  assert.equal(taskClarification(response('check', ['file', 'task_type'])).options.length, 3)
  assert.equal(taskClarification(response('check', ['file'])).options.length, 0)
})
test('PDF never inherits three check options even from polluted historic responses', () => {
  const task = taskClarification(response('work', ['file', 'task_type'], { clarification: {
    task_kind: 'work', work_action: 'start_pdf_extract', missing_slots: ['file', 'task_type'] } }))
  assert.equal(task.options.length, 0)
  assert.equal(task.slots.join(','), 'file')
  assert.equal(task.fileType, 'pdf')
  assert.match(resumeTaskText(task), /PDF/)
})
test('batch, result, statistics and knowledge questions do not get check choices', () => {
  for (const kind of ['batch', 'result_followup', 'other', 'conversation']) {
    assert.equal(taskClarification(response(kind, ['task_type'])).options.length, 0)
  }
})
test('completed responses cannot resurrect an old pending task panel', () => {
  assert.equal(taskClarification({ ...response('check', ['file', 'task_type']), status: 'completed' }), null)
})
test('known check resumes its agreed scope without making the user type another sentence', () => {
  const task = taskClarification(response('check', ['file'], { clarification: {
    task_kind: 'paper_check', requested_checks: ['format_check'], missing_slots: ['file'] } }))
  assert.match(resumeTaskText(task), /只检查格式/)
  assert.equal(task.title, '格式检查')
})
test('a known Word check missing only its file gets one precise status', () => {
  const waiting = taskClarification(response('check', ['file'], { clarification: {
    task_kind: 'paper_check', requested_checks: ['term_check'], missing_slots: ['file'] } }))
  const status = wordCheckInputStatus(waiting)
  assert.equal(status.title, '术语检查')
  assert.equal(status.label, '待上传 Word')
  assert.equal(wordCheckInputStatus({ ...waiting, slots: ['file', 'task_type'] }), undefined)
  assert.equal(wordCheckInputStatus({ ...waiting, fileType: 'pdf' }), undefined)
  assert.equal(wordCheckInputStatus(taskClarification(response('result_followup', ['check_result']))), undefined)
})
test('comprehensive choice is explicit, not the old ambiguous question', () => {
  assert.equal(resumeTaskText(taskClarification(response('check', ['task_type'])), options[2]), '同时检查这篇论文的格式和术语。')
})
test('English pending tasks retain the profile and do not offer unsupported term choices', () => {
  const task = taskClarification(response('check', ['file', 'task_type'], {
    pending_task: { format_profile: 'english_journal' },
    turn_state: { kind: 'check', format_profile: 'english_journal' }
  }))
  assert.equal(task.formatProfile, 'english_journal')
  assert.deepEqual(Array.from(task.options, option => option.intent), ['format_check'])
  assert.match(resumeTaskText(task, options[0]), /英文期刊/)
})
test('English resume text never silently converts a confirmed term task to format', () => {
  const task = taskClarification(response('check', ['file'], { clarification: {
    task_kind: 'paper_check', requested_checks: ['term_check'], missing_slots: ['file'] },
    turn_state: { kind: 'check', format_profile: 'english_journal' }
  }))
  assert.match(resumeTaskText(task), /术语/)
  assert.doesNotMatch(resumeTaskText(task), /只检查格式/)
})
test('upload for structure and numeric resumes just those checks', () => {
  const task = taskClarification(response('check', ['file'], { clarification: {
    task_kind: 'paper_check', requested_checks: ['structure_check', 'numeric_check'], missing_slots: ['file'] } }))
  assert.equal(wordCheckInputStatus(task).title, '结构合理性检测、数值一致性检测')
  assert.match(resumeTaskText(task), /结构合理性检测、数值一致性检测/)
  assert.doesNotMatch(resumeTaskText(task), /格式|术语/)
})
console.log('Passed ' + count + ' task UI unit cases.')

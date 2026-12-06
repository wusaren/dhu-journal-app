import type { AgentChatResponse, AgentExecution } from './agentService'

export const executionStateLabel: Record<AgentExecution['state'], string> = {
  not_started: '尚未执行', awaiting_input: '待补充信息', awaiting_confirmation: '待确认 · 尚未执行',
  submitting: '正在提交', submitted: '已提交 · 未确认完成', running: '执行中', completed: '已完成',
  partial: '部分完成', failed: '执行失败', unconfirmed: '状态待确认',
  stopping: '正在停止', cancelled: '已停止', interrupted: '执行已中断'
}

const checkLabels: Record<string, string> = { format_check: '格式检查', term_check: '术语检查', structure_check: '结构合理性检测', numeric_check: '数值一致性检测' }
export function checkScopeLabel(checks?: string[]) {
  return (checks || []).map(check => checkLabels[check]).filter(Boolean).join('、') || '未确定'
}

export interface TaskOption { intent: string; label: string; message: string }
export interface TaskClarification {
  kind: 'check' | 'work' | 'other'; title: string; slots: string[]
  fileType: 'docx' | 'pdf'; workAction?: string; options: TaskOption[]; checks: string[]
  formatProfile?: 'master_thesis' | 'english_journal'
}

type ClarificationInput = Pick<AgentChatResponse, 'status' | 'intent' | 'clarification' | 'pending_task' | 'tool_result' | 'turn_state'>

export function taskClarification(response: ClarificationInput | null): TaskClarification | null {
  if (!response || (response.status !== 'awaiting_input' && !(response.intent === 'clarification' && !response.status))) return null
  const pending = response.clarification || response.pending_task || {}
  const slots: string[] = pending.missing_slots || response.tool_result?.missing_slots || []
  if (!slots.length || slots.includes('task_selection')) return null
  const turn = response.turn_state
  const workAction = turn?.work_action || pending.work_action
  const work = turn?.kind === 'work' || pending.task_kind === 'work' || !!workAction
  const check = !work && (turn?.kind === 'check' || pending.task_kind === 'paper_check'
    || (!turn && slots.includes('task_type')))
  const formatProfile = turn?.format_profile || pending.format_profile
  const options = check && slots.includes('task_type') && Array.isArray(response.tool_result?.clarification_options)
    ? response.tool_result.clarification_options.filter((item: TaskOption) => item.intent === 'paper_check' || Object.hasOwn(checkLabels, item.intent)) : []
  const checks = pending.requested_checks || []
  return { kind: work ? 'work' : check ? 'check' : 'other',
    title: workAction === 'start_pdf_extract' ? 'PDF信息提取' : workAction === 'start_batch_format' ? '批量格式检测'
      : check ? checks.length ? checkScopeLabel(checks) : '论文检查' : '当前任务',
    slots: work || !check ? slots.filter(slot => slot !== 'task_type') : slots,
    fileType: workAction === 'start_pdf_extract' || response.tool_result?.required_file_type === 'pdf' ? 'pdf' : 'docx',
    workAction, options: formatProfile === 'english_journal' ? options.filter((item: TaskOption) => item.intent === 'format_check') : options,
    checks, formatProfile }
}

export function wordCheckInputStatus(task: TaskClarification | null) {
  if (task?.kind !== 'check' || task.fileType !== 'docx' || !task.checks.length
      || task.slots.length !== 1 || task.slots[0] !== 'file') return undefined
  return { title: task.title, label: '待上传 Word' }
}

export function resumeTaskText(task: TaskClarification, choice?: TaskOption): string {
  if (task.formatProfile === 'english_journal' && task.kind === 'check'
      && (choice?.intent === 'format_check' || (task.checks.length === 1 && task.checks[0] === 'format_check')))
    return '请按英文期刊模板检查这篇DOCX的格式，继续前文任务。'
  if (choice) return choice.intent === 'paper_check' ? '同时检查这篇论文的格式和术语。' : choice.message
  if (task.workAction === 'start_pdf_extract') return '论文已补充，请继续刚才的PDF论文信息提取任务。'
  if (task.workAction === 'start_batch_format') return '论文已补充，请继续刚才的批量格式检测任务。'
  if (task.kind === 'check') {
    if (task.checks.some(key => key === 'structure_check' || key === 'numeric_check'))
      return '论文已补充，请按前文要求执行：' + checkScopeLabel(task.checks) + '。'
    if (task.checks.length === 2) return '论文已补充，请按前文要求检查格式和术语。'
    if (task.checks[0] === 'format_check') return '论文已补充，请按前文要求只检查格式。'
    if (task.checks[0] === 'term_check') return '论文已补充，请按前文要求只检查术语。'
  }
  return '资料已补充，请继续刚才的任务。'
}

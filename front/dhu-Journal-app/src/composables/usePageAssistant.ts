import { computed, onScopeDispose, shallowRef, watch } from 'vue'
import { useRoute } from 'vue-router'
import { authService } from '@/api/authService'
import { paperCheckLabels, type PaperCheckRun } from '@/api/paperCheckHistoryService'

export interface WorkspaceSnapshot {
  area: '写作指导' | '论文检测' | '检测历史' | '批量检测' | '知识库' | '期刊论文'
  phase: string
  selection: string[]
  paper?: string
  paper_state?: 'local_selected' | 'saved' | 'none'
  start_available?: boolean
  report_run?: string
  advice_id?: string
  batch_result_id?: number
  knowledge_paper?: { resource_id: string; sha256: string }
  batch_queue?: { filenames: string[]; total: number; formats: string[]; terms: boolean; structure?: boolean; threshold: number | null; submitted_id: number | null }
}
export interface WorkspaceHint {
  snapshot: WorkspaceSnapshot
  message: string
  adviceReceipt?: string
  adviceNavigation?: {
    chapters: { number: number; title: string; hasPassages: boolean }[]
    open: (version: string, chapter: number) => boolean
  }
  command?: { label: string; run: () => void }
}
const current = shallowRef<{ source: symbol; owner: string; path: string; hint: WorkspaceHint } | null>(null)
export const assistantOpenRequest = shallowRef(0)
export function requestPageAssistant() { assistantOpenRequest.value++ }

export function savedReportHint(area: '检测历史' | '论文检测', record: PaperCheckRun): WorkspaceHint {
  return { snapshot: { area, phase: area === '检测历史' && record.kind === 'structure' ? '解读结构报告' : '解读本轮报告',
    selection: [paperCheckLabels[record.kind], '轮次 ' + record.id.slice(0, 8)], paper: record.title, report_run: record.id },
    message: record.kind === 'structure' ? '可询问参照论文的用途、相关章节或本轮整体判断。' : '仅解读当前轮次的已存明细，不会重新检测。' }
}

// A hidden pane must not overwrite the visible one when an async request finishes.
export function usePageAssistantSource(read: () => WorkspaceHint | null) {
  const source = Symbol(), path = useRoute().path
  const account = authService.getCurrentUserFromStorage()
  const owner = String(account?.id ?? account?.username ?? '')
  const clear = () => { if (current.value?.source === source) current.value = null }
  // Do not track the shared slot: only changes in the page's own inputs publish a hint.
  const hint = computed(read)
  const stop = watch(hint, value => {
    if (value && owner) current.value = { source, owner, path, hint: value }
    else clear()
  }, { immediate: true })
  onScopeDispose(() => { stop(); clear() })
}

export function usePageAssistant(owner: () => string) {
  const route = useRoute()
  return computed(() => {
    const row = current.value
    return row && row.owner === owner() && row.path === route.path ? row.hint : null
  })
}

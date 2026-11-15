import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

export const thesisModules = [
  { id: 'Title', label: '标题', scope: '题名、作者与单位' },
  { id: 'Abstract', label: '中文摘要', scope: '结构与段落格式' },
  { id: 'English_Abstract', label: '英文摘要', scope: '字体与段落格式' },
  { id: 'Keywords', label: '关键词', scope: '分隔与排版' },
  { id: 'Content', label: '正文', scope: '字体、行距与缩进' },
  { id: 'TOC', label: '目录', scope: '目录、图录与表录' },
  { id: 'Formula', label: '公式', scope: '公式编号与格式' },
  { id: 'Figure', label: '图片', scope: '图题与编号' },
  { id: 'Table', label: '表格', scope: '表题与编号' },
  { id: 'References', label: '参考文献', scope: '文献结构与格式' },
]

export interface WritingDraft {
  title: string; discipline: string; direction: string; stage: string; requirements: string
  attachmentName: string; savedAt: string
}
export interface ThesisCheckRecord {
  id: string; fileId: number; title: string; kind: 'format' | 'terms'; createdAt: string
  modules: string[]; total: number | null; passed?: number | null; failed?: number | null
  reportUrl?: string; annotatedUrl?: string; incomplete?: boolean
}
const emptyDraft = (): WritingDraft => ({ title: '', discipline: '', direction: '', stage: 'proposal', requirements: '', attachmentName: '', savedAt: '' })
const storageKey = (owner: string, kind: string) => `thesis-workspace:v1:${owner}:${kind}`
const draftSignature = (draft: WritingDraft) => JSON.stringify([draft.title, draft.discipline, draft.direction, draft.stage, draft.requirements, draft.attachmentName])
function read(key: string): unknown {
  try { return JSON.parse(localStorage.getItem(key) || 'null') } catch { return null }
}

export const useDegreeWorkspace = defineStore('degree-workspace', () => {
  const owner = ref(''), draft = ref<WritingDraft>(emptyDraft()), history = ref<ThesisCheckRecord[]>([])
  const savedSignature = ref(draftSignature(emptyDraft()))
  const draftDirty = computed(() => draftSignature(draft.value) !== savedSignature.value)
  function activate(account: string) {
    if (owner.value === account) return
    owner.value = account
    const saved = read(storageKey(account, 'draft'))
    draft.value = emptyDraft()
    if (saved && typeof saved === 'object') {
      for (const key of Object.keys(draft.value) as (keyof WritingDraft)[]) {
        const value = (saved as Record<string, unknown>)[key]
        if (typeof value === 'string') draft.value[key] = value.slice(0, 4000)
      }
    }
    savedSignature.value = draftSignature(draft.value)
    const rows = read(storageKey(account, 'history'))
    history.value = Array.isArray(rows) ? rows.filter(row => row && typeof row.id === 'string'
      && Number.isInteger(row.fileId) && typeof row.title === 'string' && typeof row.createdAt === 'string'
      && ['format', 'terms'].includes(row.kind) && Array.isArray(row.modules)).slice(0, 30) : []
  }
  function saveDraft() {
    const saved = { ...draft.value, savedAt: new Date().toISOString() }
    localStorage.setItem(storageKey(owner.value, 'draft'), JSON.stringify(saved))
    draft.value.savedAt = saved.savedAt
    savedSignature.value = draftSignature(draft.value)
  }
  function clearDraft() {
    localStorage.removeItem(storageKey(owner.value, 'draft'))
    draft.value = emptyDraft()
    savedSignature.value = draftSignature(draft.value)
  }
  function remember(record: ThesisCheckRecord) {
    history.value = [record, ...history.value].slice(0, 30)
    try { localStorage.setItem(storageKey(owner.value, 'history'), JSON.stringify(history.value)) }
    catch { return false }
    return true
  }
  return { owner, draft, draftDirty, history, activate, saveDraft, clearDraft, remember }
})

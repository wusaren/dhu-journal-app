import type { SavedCheck } from '../../api/paperCheckHistoryService'
import { isCheckReference, paperCheckKinds } from '../../api/degreeWorkflowUi'

export interface CheckBookmark { schemaVersion: 1; requestId: string; createdAt: string }
export interface RecoveryIndex { items: CheckBookmark[]; invalid: number }
const requestPattern = /^[A-Za-z0-9_-]{8,64}$/
const ownerPattern = /^[1-9][0-9]{0,15}$/
const profile = 'master_thesis'
export function checkRecoveryPrefix(owner: string) {
  if (!ownerPattern.test(owner)) throw new Error('当前账号无法建立检测恢复记录，请重新登录。')
  return `thesis-check-recovery:v1:${owner}:${profile}:`
}
function bookmark(value: unknown): value is CheckBookmark {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false
  const item = value as Record<string, unknown>
  return Object.keys(item).sort().join(',') === 'createdAt,requestId,schemaVersion' && item.schemaVersion === 1
    && typeof item.requestId === 'string' && requestPattern.test(item.requestId)
    && typeof item.createdAt === 'string' && item.createdAt.length <= 40 && Number.isFinite(Date.parse(item.createdAt))
}
function readEntry(key: string, prefix: string, storage: Storage): CheckBookmark | null {
  try {
    const raw = storage.getItem(key)
    if (!raw || raw.length > 512) return null
    const item: unknown = JSON.parse(raw)
    return bookmark(item) && key === prefix + item.requestId ? item : null
  } catch { return null }
}
export function readCheckRecovery(owner: string, storage: Storage = localStorage): RecoveryIndex {
  const prefix = checkRecoveryPrefix(owner), items: CheckBookmark[] = []
  let invalid = 0
  for (let index = 0; index < storage.length; index++) {
    const key = storage.key(index)
    if (!key?.startsWith(prefix)) continue
    const item = readEntry(key, prefix, storage)
    if (item) items.push(item); else invalid++
  }
  items.sort((a, b) => a.createdAt.localeCompare(b.createdAt) || a.requestId.localeCompare(b.requestId))
  return { items, invalid }
}
export function rememberCheckRequest(owner: string, requestId: string, storage: Storage = localStorage): CheckBookmark {
  if (!requestPattern.test(requestId)) throw new Error('检测请求编号不正确。')
  const prefix = checkRecoveryPrefix(owner), index = readCheckRecovery(owner, storage)
  const prior = index.items.find(item => item.requestId === requestId)
  if (prior) return prior
  if (index.invalid || index.items.length >= 20) throw new Error('请先核对或清理已有的检测恢复记录。')
  const item: CheckBookmark = { schemaVersion: 1, requestId, createdAt: new Date().toISOString() }
  const encoded = JSON.stringify(item), key = prefix + requestId
  storage.setItem(key, encoded)
  if (storage.getItem(key) !== encoded) throw new Error('浏览器未能保存检测恢复记录。')
  return item
}
export function forgetCheckRequest(owner: string, requestId: string, storage: Storage = localStorage) {
  if (!requestPattern.test(requestId)) throw new Error('检测请求编号不正确。')
  const key = checkRecoveryPrefix(owner) + requestId
  storage.removeItem(key)
  if (storage.getItem(key) !== null) throw new Error('本机恢复记录尚未清除。')
}
export function clearInvalidCheckRecovery(owner: string, storage: Storage = localStorage) {
  const prefix = checkRecoveryPrefix(owner), keys: string[] = []
  for (let index = 0; index < storage.length; index++) {
    const key = storage.key(index)
    if (key?.startsWith(prefix) && !readEntry(key, prefix, storage)) keys.push(key)
  }
  for (const key of keys) storage.removeItem(key)
}

export function checkRecoveryState(saved: SavedCheck, requestId: string): 'settled' | 'pending' {
  if (!saved || saved.requestId !== requestId) throw new Error('原请求编号未核对一致，未显示其他检测结果。')
  if (saved.checkKind === 'combined') {
    const parts = saved.checks
    const requested = saved.requestedKinds ?? ['format', 'terms']
    if (!Array.isArray(requested) || requested.length < 2 || requested.length > paperCheckKinds.length
      || new Set(requested).size !== requested.length || requested.some(kind => !paperCheckKinds.includes(kind))
      || !Array.isArray(parts) || parts.length > requested.length || (parts[0]?.record?.id ?? null) !== (saved.record?.id ?? null)
      || new Set(parts.map(part => part.record?.kind)).size !== parts.length
      || parts.some(part => !part.record || !requested.includes(part.record.kind) || part.record.fileId !== saved.record?.fileId ||
        part.record.id.split('-')[0] !== saved.record?.id.split('-')[0])) throw new Error('综合检测的结果与原请求不一致。')
    const unsettled = parts.some(part => checkRecoveryState({ ...part, requestId }, requestId) === 'pending')
    if (unsettled || !['completed', 'partial', 'failed', 'blocked'].includes(saved.status || '')
      || (saved.status === 'completed' && parts.length !== requested.length)) return 'pending'
    return 'settled'
  }
  const row = saved.record
  if (!row) return saved.accepted === false && ['blocked', 'failed'].includes(saved.status || '') ? 'settled' : 'pending'
  if (!isCheckReference(row.id) || row.serverRunId !== row.id || row.source !== 'workspace' || row.formatProfile !== profile
    || !Number.isInteger(row.fileId) || row.fileId < 1 || !row.id.endsWith(`-${row.fileId}-${row.kind}`)
    || typeof row.title !== 'string' || row.title.length > 500 || !paperCheckKinds.includes(row.kind)
    || !['completed', 'partial', 'failed', 'running', 'uncertain'].includes(row.status)) {
    throw new Error('原请求返回的轮次或论文类型不一致，未替换为其他结果。')
  }
  if (row.status === 'running' || row.status === 'uncertain') return 'pending'
  if (row.status !== 'failed' && (!saved.result?.success || !saved.result.data || typeof saved.result.data !== 'object')) return 'pending'
  return 'settled'
}

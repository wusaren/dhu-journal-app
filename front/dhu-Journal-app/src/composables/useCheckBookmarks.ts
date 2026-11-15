import { onMounted, onUnmounted, ref } from 'vue'
import { checkRecoveryPrefix, readCheckRecovery, type CheckBookmark } from '@/features/degree/checkRecovery'

export function useCheckBookmarks(getOwner: () => string | number | null | undefined, onAccountChanged: () => void) {
  const bookmarks = ref<CheckBookmark[]>([])
  const invalidRecovery = ref(0)
  const recoveryError = ref('')
  let alive = true
  const recoveryOwner = (() => {
    try { return String(getOwner() || '') }
    catch { return '' }
  })()

  function sameAccount() {
    try { return alive && String(getOwner() || '') === recoveryOwner }
    catch { return false }
  }

  function reloadRecovery() {
    if (!sameAccount() || !recoveryOwner) return
    try {
      const index = readCheckRecovery(recoveryOwner)
      bookmarks.value = index.items
      invalidRecovery.value = index.invalid
      recoveryError.value = ''
    }
    catch { recoveryError.value = '浏览器恢复记录暂不可读取，请先核对检测历史；本页不会提交新的检测。' }
  }

  function storageChanged(event: StorageEvent) {
    if (!sameAccount()) {
      bookmarks.value = []
      recoveryError.value = '登录账号已变化，请刷新页面。'
      onAccountChanged()
      return
    }
    if (recoveryOwner && (event.key === null || event.key?.startsWith(checkRecoveryPrefix(recoveryOwner)))) reloadRecovery()
  }

  onMounted(() => window.addEventListener('storage', storageChanged))
  onUnmounted(() => {
    alive = false
    window.removeEventListener('storage', storageChanged)
  })
  return { recoveryOwner, bookmarks, invalidRecovery, recoveryError, sameAccount, reloadRecovery }
}

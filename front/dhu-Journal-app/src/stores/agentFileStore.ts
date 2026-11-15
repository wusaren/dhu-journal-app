import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { agentService, type AgentFileReference, type AgentFileSource } from '@/api/agentService'

export const useAgentFileStore = defineStore('agent-files', () => {
  const currentFile = ref<AgentFileReference | null>(null)
  const selecting = ref(false)
  const requestInFlight = ref(false)
  const initialized = ref(false)
  const listRevision = ref(0)
  const selectionRevision = ref(0)
  const busy = computed(() => selecting.value || requestInFlight.value)
  let contextVersion = 0

  function reset() {
    contextVersion++
    currentFile.value = null
    initialized.value = false
  }

  async function refresh() {
    const version = contextVersion
    try {
      const response = await agentService.getCurrentFile()
      if (!response.success) throw new Error('无法确认当前论文')
      if (version === contextVersion) currentFile.value = response.data?.current_file || null
    } finally {
      if (version === contextVersion) initialized.value = true
    }
  }

  async function select(fileId: number | null, source: AgentFileSource = 'format_check', paperTaskId?: string) {
    if (busy.value) throw new Error('请等待当前操作完成后再切换论文')
    selecting.value = true
    const version = ++contextVersion
    try {
      const response = fileId === null ? await agentService.clearFile() : await agentService.selectFile(fileId, source, paperTaskId)
      if (!response.success) throw new Error('论文选择未成功，请重试')
      if (version === contextVersion) {
        currentFile.value = response.data.current_file
        initialized.value = true
        selectionRevision.value++
      }
    } finally {
      selecting.value = false
    }
  }

  function filesChanged() {
    listRevision.value++
  }

  return { currentFile, selecting, requestInFlight, initialized, listRevision, selectionRevision, busy, reset, refresh, select, filesChanged }
})

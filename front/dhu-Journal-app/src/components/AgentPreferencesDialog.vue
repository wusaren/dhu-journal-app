<template>
  <el-dialog v-model="visible" title="答复偏好" width="min(420px, calc(100vw - 32px))" append-to-body
    :close-on-click-modal="!saving" :close-on-press-escape="!saving" :show-close="!saving">
    <div v-loading="loading" class="preference-body">
      <el-alert v-if="error" :title="error" type="error" :closable="false" />
      <label class="preference-row">
        <span><strong>结果解读先列三项建议</strong><small>{{ draft !== saved ? '待确认' : saved ? '已保存' : '默认关闭' }}</small></span>
        <el-switch v-model="draft" :disabled="loading || saving || !loaded" aria-label="结果解读先列三项建议" />
      </label>
    </div>
    <template #footer>
      <el-button :disabled="saving" @click="visible = false">取消</el-button>
      <el-button :type="draft ? 'primary' : 'danger'" :disabled="!loaded || loading || draft === saved"
        :loading="saving" @click="save">
        {{ saved && !draft ? '移除偏好' : '保存偏好' }}
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { onUnmounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { agentService, type AgentPreferenceProposal } from '@/api/agentService'

const visible = ref(false)
const loaded = ref(false)
const loading = ref(false)
const saving = ref(false)
const saved = ref(false)
const draft = ref(false)
const error = ref('')
let generation = 0

const open = async (proposal?: AgentPreferenceProposal) => {
  if (saving.value) return
  const current = ++generation
  visible.value = true
  loaded.value = false
  loading.value = true
  error.value = ''
  try {
    const response = await agentService.getAnswerPreference()
    if (current !== generation || !visible.value) return
    saved.value = response.data.result_style === 'priority_three'
    draft.value = proposal ? proposal === 'enable_priority_three' : saved.value
    loaded.value = true
  } catch (failure: any) {
    if (current === generation) error.value = failure?.message || '无法加载答复偏好'
  } finally {
    if (current === generation) loading.value = false
  }
}

const save = async () => {
  if (saving.value || !loaded.value || draft.value === saved.value) return
  saving.value = true
  error.value = ''
  try {
    const response = draft.value ? await agentService.saveAnswerPreference('priority_three') : await agentService.clearAnswerPreference()
    saved.value = response.data.result_style === 'priority_three'
    ElMessage.success(saved.value ? '答复偏好已保存' : '答复偏好已移除')
    visible.value = false
  } catch (failure: any) {
    error.value = failure?.message || '无法更新答复偏好'
  } finally {
    saving.value = false
  }
}

onUnmounted(() => { ++generation })
defineExpose({ open })
</script>

<style scoped>
.preference-body { min-height: 54px; }
.preference-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 8px 0; }
.preference-row span { min-width: 0; display: grid; gap: 4px; }
.preference-row strong { color: #344054; font-size: 14px; font-weight: 600; }
.preference-row small { color: #667085; font-size: 12px; }
</style>

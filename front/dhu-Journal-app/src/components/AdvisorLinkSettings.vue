<template>
  <section class="advisor-settings" aria-label="师生关联">
    <header><div><h2>师生关联</h2><span>学生自主确认 · 学位论文检测历史</span></div><el-tooltip content="重新读取关联"><el-button :icon="Refresh" :loading="busy" aria-label="重新读取师生关联" @click="load" /></el-tooltip></header>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <div v-if="state" class="current-advisor"><el-icon><School /></el-icon><div><span>当前导师账号</span><strong>{{ state.advisor?.username || '尚未关联' }}</strong><small v-if="state.advisor && !state.advisor.available">账号已不可用，可解除或更换关联</small></div></div>
    <el-form label-position="top" @submit.prevent="save">
      <el-form-item label="导师账号"><el-input v-model="username" maxlength="50" autocomplete="off" placeholder="填写已注册的完整账号" aria-label="导师账号" :disabled="busy || !state" /></el-form-item>
      <el-checkbox v-model="consent" :disabled="busy || !state" class="sharing-consent" aria-label="同意共享检测历史">同意向该账号共享本人已有及后续的学位论文检测历史、结果、检测报告与批注文档</el-checkbox>
      <p class="sharing-scope">不共享聊天、写作需求和写作建议；解除或更换关联后，原账号不能再通过此关联查询或下载。已下载的文件无法收回。</p>
      <div class="advisor-actions"><el-button type="primary" :icon="Link" :loading="busy" :disabled="!state || !username.trim() || !consent" native-type="submit">{{ state?.advisor ? '确认更换关联' : '确认关联' }}</el-button><el-button v-if="state?.advisor" :icon="Delete" :disabled="busy" @click="remove">解除关联</el-button></div>
    </el-form>
  </section>
</template>

<script setup lang="ts">
import { onMounted, onUnmounted, ref, shallowRef } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Delete, Link, Refresh, School } from '@element-plus/icons-vue'
import { authService } from '@/api/authService'
import { supervisionService, type AdvisorState } from '@/api/supervisionService'

const state = shallowRef<AdvisorState | null>(null)
const username = ref(''), consent = ref(false), error = ref(''), busy = ref(false)
const owner = authService.getCurrentUserFromStorage()?.id
let alive = true
const sameOwner = () => alive && owner === authService.getCurrentUserFromStorage()?.id
function apply(value: AdvisorState) {
  state.value = value
  username.value = value.advisor?.available ? value.advisor.username : ''
  consent.value = false
}
async function load() {
  if (busy.value || !sameOwner()) return
  busy.value = true; error.value = ''; state.value = null
  try {
    const response = await supervisionService.advisor()
    if (!sameOwner()) return
    if (!response.success || !response.data || response.data.accountId !== owner) throw new Error(response.message || '关联暂不可读取')
    apply(response.data)
  } catch (failure: any) { if (sameOwner()) error.value = failure.message || '关联加载失败，请重新读取' }
  finally { if (sameOwner()) busy.value = false }
}
async function save() {
  if (busy.value || !state.value || !consent.value || !username.value.trim() || !sameOwner()) return
  const current = state.value
  const target = username.value.trim()
  if (current.advisor && current.advisor.username !== target) {
    try { await ElMessageBox.confirm('确认后，原导师的此项共享权限立即解除，新账号可查看已有及后续检测记录和报告。', '更换导师关联', { confirmButtonText: '确认更换', cancelButtonText: '保留原关联', closeOnClickModal: false }) }
    catch { return }
  }
  if (!sameOwner() || busy.value || state.value !== current) return
  busy.value = true; error.value = ''
  try {
    const response = await supervisionService.link(current.accountId, target, current.revision)
    if (!sameOwner()) return
    if (!response.success || !response.data) throw new Error(response.message || '关联结果尚未确认')
    apply(response.data); ElMessage.success('导师关联已保存')
  } catch (failure: any) {
    if (sameOwner()) { state.value = null; consent.value = false; error.value = `${failure.message || '关联结果尚未确认'}，请重新读取后再操作。` }
  } finally { if (sameOwner()) busy.value = false }
}
async function remove() {
  if (busy.value || !state.value?.advisor || !sameOwner()) return
  const current = state.value
  try { await ElMessageBox.confirm('解除后，原导师不能再通过此关联查询或下载你的检测记录。你的论文和检测历史不会删除。', '解除导师关联', { confirmButtonText: '确认解除', cancelButtonText: '保留关联', type: 'warning', closeOnClickModal: false }) }
  catch { return }
  if (!sameOwner() || busy.value || state.value !== current) return
  busy.value = true; error.value = ''
  try {
    const response = await supervisionService.unlink(current.accountId, current.revision)
    if (!sameOwner()) return
    if (!response.success || !response.data) throw new Error(response.message || '解除结果尚未确认')
    apply(response.data); ElMessage.success('导师关联已解除')
  } catch (failure: any) {
    if (sameOwner()) { state.value = null; consent.value = false; error.value = `${failure.message || '解除结果尚未确认'}，请重新读取后再操作。` }
  } finally { if (sameOwner()) busy.value = false }
}
onMounted(load)
onUnmounted(() => { alive = false })
</script>

<style scoped>
.advisor-settings { max-width: 800px; margin: 36px 0; padding: 28px 0; border-top: 1px solid #e5e9ec; color: #3e4b55; }
header { display: flex; align-items: center; justify-content: space-between; gap: 16px; margin-bottom: 24px; }
h2 { margin: 0 0 7px; font-size: 20px; font-weight: 600; } header span, .current-advisor span { color: #8a969f; font-size: 12px; }
.current-advisor { display: flex; align-items: center; gap: 14px; padding: 20px 0; }
.current-advisor > .el-icon { font-size: 22px; color: #7b8d88; }.current-advisor > div { display: flex; flex-direction: column; gap: 7px; }
.current-advisor strong { font-size: 15px; font-weight: 500; overflow-wrap: anywhere; }.current-advisor small { color: #a37b4f; }
.advisor-settings :deep(.el-form-item) { max-width: 420px; margin: 14px 0 20px; }
.sharing-consent { height: auto; align-items: flex-start; white-space: normal; }
.sharing-consent :deep(.el-checkbox__input) { margin-top: 3px; }.sharing-consent :deep(.el-checkbox__label) { white-space: normal; line-height: 1.8; }
.sharing-scope { margin: 12px 0 22px; color: #8a969f; font-size: 12px; line-height: 1.8; }
.advisor-actions { display: flex; gap: 10px; flex-wrap: wrap; }.advisor-actions .el-button { margin: 0; }
</style>

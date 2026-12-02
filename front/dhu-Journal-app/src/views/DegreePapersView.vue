<template>
  <div class="degree-workspace">
    <header class="workspace-heading">
      <div><div class="workspace-breadcrumb">论文工作台 <span>/</span> 学位论文</div><h1>学位论文</h1></div>
      <div class="role-switch" role="tablist" aria-label="学位论文业务视角">
        <button v-for="item in roles" :key="item.id" role="tab" aria-controls="degree-role-panel" :aria-selected="role === item.id" :class="{ active: role === item.id }" :disabled="busy" @click="selectRole(item.id)"><el-icon><component :is="item.icon" /></el-icon>{{ item.name }}</button>
      </div>
    </header>
    <nav class="workspace-tabs" aria-label="学位论文功能">
      <button v-for="item in tabs" :key="item.id" :class="{ active: tab === item.id }" :aria-current="tab === item.id ? 'page' : undefined" :disabled="busy" @click="selectTab(item.id)"><el-icon><component :is="item.icon" /></el-icon>{{ item.name }}</button>
    </nav>

    <main id="degree-role-panel" class="degree-body" role="tabpanel" aria-label="学位论文工作区">
      <section v-show="role === 'student' && tab === 'writing'" class="writing-layout">
        <WritingRequirementsPane ref="writingPane" :active="role === 'student' && tab === 'writing'" :logged-in="loggedIn" @dirty="writingDirty = $event" @busy="busy = $event" @start-check="startFromWriting" @check-history="openHistory" />
        <PaperReferenceBrowser :active="role === 'student' && tab === 'writing'" :logged-in="loggedIn" />
      </section>

      <ThesisDetectionPane v-show="tab === 'check'" v-if="role !== 'secretary'" ref="detector" :active="tab === 'check'" :supervisor="role === 'supervisor'" :numeric-entry="route.query.view === 'numbers'" :writing-context="writingContext" @history="openHistory" @writing="selectTab('writing')" @clear-writing="writingContext = null" @restore-writing="writingContext = $event" @busy="busy = $event" />

      <ThesisCheckHistory v-if="tab === 'history'" :supervisor="role === 'supervisor'" :reference="route.query.run" :action-busy="busy" @new-check="startNewCheck" @open-detail="openHistory" @close-detail="closeHistoryDetail" @recheck="prepareRecheck" @writing-advice="openWritingAdvice" />

      <SupervisorStudentHistory v-if="role === 'supervisor' && tab === 'students'" />

      <section v-if="role === 'secretary'" class="secretary-section">
        <OperatorView embedded :view="tab === 'batch-history' ? 'history' : 'batch'" @busy="busy = $event" @history="selectTab('batch-history')" @new-batch="selectTab('batch')" />
      </section>
    </main>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Clock, DocumentChecked, Files, FolderOpened, Reading, School, User } from '@element-plus/icons-vue'
import { authService } from '@/api/authService'
import { useDegreeWorkspace } from '@/stores/degreeWorkspace'
import ThesisDetectionPane from '@/components/ThesisDetectionPane.vue'
import ThesisCheckHistory from '@/components/ThesisCheckHistory.vue'
import SupervisorStudentHistory from '@/components/SupervisorStudentHistory.vue'
import WritingRequirementsPane from '@/components/WritingRequirementsPane.vue'
import PaperReferenceBrowser from '@/components/PaperReferenceBrowser.vue'
import OperatorView from './OperatorView.vue'
import type { WritingCheckContext } from '@/api/degreeWorkflowUi'
import type { PaperCheckRun } from '@/api/paperCheckHistoryService'

type Persona = 'student' | 'supervisor' | 'secretary'
const route = useRoute(), router = useRouter(), workspace = useDegreeWorkspace()
const account = authService.getCurrentUserFromStorage(), loggedIn = !!account
workspace.activate(String(account?.id ?? 'guest'))
const roles = [{ id: 'student' as const, name: '学生', icon: User }, { id: 'supervisor' as const, name: '导师', icon: School }, { id: 'secretary' as const, name: '教务秘书', icon: Files }]
const role = computed<Persona>(() => roles.some(item => item.id === route.query.role) ? route.query.role as Persona : 'student')
const tabs = computed(() => role.value === 'student' ? [
  { id: 'writing', name: '写作指导', icon: Reading }, { id: 'check', name: '论文检测', icon: DocumentChecked }, { id: 'history', name: '检测历史', icon: Clock },
] : role.value === 'supervisor' ? [
  { id: 'check', name: '论文检测', icon: DocumentChecked }, { id: 'history', name: '我的检测历史', icon: Clock }, { id: 'students', name: '学生检测历史', icon: User },
] : [{ id: 'batch', name: '批量检测', icon: FolderOpened }, { id: 'batch-history', name: '检测历史', icon: Clock }])
const tab = computed(() => {
  const view = role.value !== 'secretary' && route.query.view === 'numbers' ? 'check' : route.query.view
  return tabs.value.some(item => item.id === view) ? String(view) : tabs.value[0]?.id || 'check'
})
const busy = ref(false), writingDirty = ref(false)
const detector = ref<InstanceType<typeof ThesisDetectionPane>>(), writingContext = ref<WritingCheckContext | null>(null)
const writingPane = ref<InstanceType<typeof WritingRequirementsPane>>()
function selectRole(value: Persona) { if (!busy.value) void router.push({ path: '/degree-papers', query: { role: value } }) }
function selectTab(value: string) { if (!busy.value) void router.push({ path: '/degree-papers', query: { role: role.value, view: value } }) }
async function startFromWriting(context: WritingCheckContext | null) {
  if (busy.value || role.value !== 'student' || !await detector.value?.prepareNewCheck()) return
  writingContext.value = context
  selectTab('check')
}
async function startNewCheck() {
  if (busy.value || !await detector.value?.prepareNewCheck()) return
  writingContext.value = null; selectTab('check')
}
function openHistory(reference?: string) {
  if (!busy.value) void router.push({ path: '/degree-papers', query: { role: role.value, view: 'history', ...(reference ? { run: reference } : {}) } })
}
function closeHistoryDetail() {
  if (route.query.run != null) { const query = { ...route.query }; delete query.run; void router.replace({ path: route.path, query }) }
}
async function prepareRecheck(row: PaperCheckRun) {
  if (busy.value || !await detector.value?.prepareRecheck(row)) return
  writingContext.value = row.writingOrigin && role.value === 'student' ? { ...row.writingOrigin.fields, advice: row.writingOrigin } : null
  selectTab('check')
}
async function openWritingAdvice(id: string) {
  if (busy.value || role.value !== 'student') return
  await router.push({ path: '/degree-papers', query: { role: 'student', view: 'writing' } })
  await nextTick(); writingPane.value?.openHistory(id)
}
onBeforeRouteLeave(async () => {
  if (busy.value) { ElMessage.warning('操作仍在执行，请等待本次结果'); return false }
  if (!writingDirty.value) return
  try { await ElMessageBox.confirm('写作需求尚未保存到当前账号。确定暂不保存并离开吗？', '写作需求未保存', { confirmButtonText: '暂不保存并离开', cancelButtonText: '返回继续编辑', type: 'warning' }) }
  catch { return false }
})
onBeforeRouteUpdate(() => { if (busy.value) { ElMessage.warning('操作仍在执行，请等待本次结果'); return false } })
function warnUnsaved(event: BeforeUnloadEvent) { if (writingDirty.value) { event.preventDefault(); event.returnValue = '' } }
onMounted(() => window.addEventListener('beforeunload', warnUnsaved))
onUnmounted(() => window.removeEventListener('beforeunload', warnUnsaved))
</script>

<style scoped>
.history-incomplete { display: block; color: #ae945c; font-size: 10px; margin-top: 4px; }
.degree-workspace { min-height: 100%; color: #303b43; background: #fff; container-type: inline-size; --workspace-gutter: 24px; }
h1, h2, h3, p { margin: 0; }
.workspace-heading { display: flex; align-items: center; justify-content: space-between; gap: 14px; padding: 15px 24px 11px; }
.workspace-breadcrumb { font-size: 13px; color: #67727b; margin-bottom: 3px; }.workspace-breadcrumb span { margin: 0 6px; color: #9ba3ab; }
.workspace-heading h1 { font-size: 26px; font-weight: 600; line-height: 1.4; }
.role-switch { display: flex; padding: 4px; background: #f2f4f6; border: 1px solid #eceff1; border-radius: 6px; flex-shrink: 0; }
.role-switch button { display: flex; justify-content: center; align-items: center; gap: 6px; width: 112px; height: 38px; padding: 0 6px; font-size: 15px; color: #5f6973; border: 0; border-radius: 4px; white-space: nowrap; }
.role-switch button.active { background: #fff; color: #833145; box-shadow: 0 1px 4px #27313c0d; font-weight: 600; }.role-switch .el-icon { font-size: 16px; }
.workspace-tabs { display: flex; padding: 0 24px; gap: 24px; border-bottom: 1px solid #e6e9ed; overflow-x: auto; }
.workspace-tabs button { display: flex; flex-shrink: 0; align-items: center; gap: 7px; height: 42px; padding: 0 1px; border: 0; border-bottom: 2px solid transparent; border-radius: 0; background: transparent; color: #606a73; white-space: nowrap; font-size: 15px; }
.workspace-tabs button.active { border-bottom-color: #8b3547; color: #803447; font-weight: 600; }.tab-count { background: #f2e9ec; border-radius: 4px; padding: 1px 6px; font-size: 10px; }
.degree-body { padding: 16px 24px 24px; }
.writing-layout { display: grid; grid-template-columns: minmax(0, 1fr) minmax(260px, 31%); }
.writing-main { padding-right: 38px; min-width: 0; }.writing-references { border-left: 1px solid #e8ecef; padding-left: 30px; min-width: 0; }
.section-heading { display: flex; justify-content: space-between; align-items: center; gap: 16px; margin-bottom: 26px; }.section-heading h2 { font-size: 21px; font-weight: 600; line-height: 1.4; margin-bottom: 7px; }.section-meta { color: #9099a1; font-size: 12px; }
.writing-form :deep(.el-form-item) { margin-bottom: 22px; }.writing-form :deep(.el-form-item__label) { font-size: 12px; color: #5f6973; margin-bottom: 7px; }.writing-form :deep(.el-input__wrapper), .writing-form :deep(.el-select__wrapper) { min-height: 38px; box-shadow: 0 0 0 1px #e0e4e8 inset; }.writing-form :deep(.el-textarea__inner) { padding: 12px; box-shadow: 0 0 0 1px #e0e4e8 inset; line-height: 1.8; font-size: 13px; min-height: 142px; }.writing-form :deep(.el-select) { width: 100%; }.form-columns { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 20px; }
.writing-actions { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-top: 26px; padding-top: 22px; border-top: 1px solid #eceef0; }.writing-actions > .el-button + .el-button { margin-left: 0; }.draft-status { color: #9ba2aa; font-size: 11px; margin-left: auto; }
.draft-status.dirty { color: #ac8b57; }.saved-draft-time { text-align: right; font-size: 11px; color: #a5aeb4; margin-top: 12px; }.reference-empty > span { font-size: 11px; line-height: 1.8; overflow-wrap: anywhere; }.requirement-attachment { flex-wrap: wrap; }.requirement-attachment > span { min-width: 100px; }
.requirement-attachment { display: flex; gap: 8px; align-items: center; background: #f6f8f9; padding: 6px 10px; border-radius: 5px; font-size: 12px; }.requirement-attachment > span { flex: 1; min-width: 0; overflow-wrap: anywhere; }.requirement-attachment small { font-size: 10px; color: #a28c76; }
.reference-heading { display: flex; align-items: center; gap: 8px; margin-top: 5px; }.reference-heading h3 { font-size: 14px; font-weight: 600; }.reference-heading > .el-icon { color: #5b867c; font-size: 18px; }.reference-count { margin-left: auto; font-size: 12px; color: #9aa2a9; }.reference-meta { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; margin: 13px 0 6px; color: #9ca4ac; font-size: 11px; }.reference-meta :deep(.el-tag) { font-size: 10px; height: 20px; border-color: #e3e7eb; color: #949ca3; }
.reference-list { list-style: none; margin: 0; padding: 0; }.reference-list li { display: flex; gap: 12px; padding: 21px 0; border-bottom: 1px solid #edf0f2; }.paper-marker { width: 38px; height: 48px; display: flex; flex: 0 0 38px; align-items: center; justify-content: center; gap: 3px; flex-direction: column; border: 1px solid #dce4e1; border-radius: 4px; background: #f4f8f6; color: #6f9386; }.paper-marker .el-icon { font-size: 18px; }.paper-marker small { font-size: 8px; }.reference-copy { display: flex; flex-direction: column; gap: 7px; min-width: 0; }.reference-copy > a { font-size: 12px; color: #52616b; line-height: 1.7; font-weight: 500; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }.reference-copy > a:hover { color: #843447; }.reference-copy > span, .reference-copy > small { color: #9ca5ad; font-size: 10px; }
.all-references { display: flex; justify-content: space-between; align-items: center; font-size: 12px; font-weight: 400; padding: 20px 0; color: #7b878f; }.recommendation-state { display: flex; gap: 12px; align-items: center; border-top: 1px solid #e9ecef; padding-top: 23px; margin-top: 3px; color: #b2a3a9; }.recommendation-state > .el-icon { font-size: 20px; }.recommendation-state > div { display: flex; flex-direction: column; gap: 7px; }.recommendation-state strong { font-size: 12px; font-weight: 500; color: #85909a; }.recommendation-state span { font-size: 11px; color: #afb4ba; }.reference-empty { display: flex; flex-direction: column; align-items: center; gap: 13px; padding: 45px 10px; color: #9ca7af; text-align: center; }.reference-empty .el-icon { font-size: 28px; color: #bec8cd; }.reference-empty strong { font-size: 12px; font-weight: 400; }.reference-loading { padding: 30px 0; }
.history-toolbar { display: flex; gap: 12px; margin-bottom: 22px; }.history-toolbar > .el-input { max-width: 380px; }.history-toolbar > .el-select { width: 145px; }.history-paper { display: flex; gap: 9px; align-items: center; }.history-paper .el-icon { color: #94a3ae; flex-shrink: 0; }.kind-label { display: inline-block; font-size: 11px; color: #607e72; background: #edf5f0; border-radius: 4px; padding: 2px 8px; }.kind-label.terms { color: #807299; background: #f3f0f8; }.history-empty { display: flex; flex-direction: column; gap: 15px; align-items: center; padding: 65px 15px; line-height: 1.5; }.history-empty > .el-icon { font-size: 34px; color: #c6cfd5; }.history-empty strong { font-size: 13px; font-weight: 400; color: #8997a2; }.history-empty > span { color: #acb4bc; font-size: 12px; }
@media (max-width: 1150px) { .workspace-heading { padding: 23px 26px; }.workspace-tabs { padding: 0 26px; }.degree-body { padding: 26px; }.writing-layout { grid-template-columns: minmax(0, 1fr) minmax(230px, 31%); }.writing-main { padding-right: 24px; }.writing-references { padding-left: 22px; }.role-switch button { width: 96px; } }
@media (max-width: 900px) { .writing-layout { grid-template-columns: 1fr; }.writing-main { padding-right: 0; }.writing-references { border-left: 0; border-top: 1px solid #e5e9ec; margin-top: 32px; padding: 25px 0 0; }.reference-list { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 24px; }.degree-batch :deep(.el-col-12) { max-width: 100%; flex-basis: 100%; }.degree-batch :deep(.config-section) { margin-bottom: 22px; }.workspace-heading { gap: 12px; }.role-switch button { width: 86px; } }
@media (max-width: 600px) { .workspace-heading { align-items: stretch; flex-direction: column; padding: 21px 18px 17px; gap: 19px; }.workspace-heading h1 { font-size: 23px; }.workspace-breadcrumb { margin-bottom: 7px; }.role-switch { width: 100%; box-sizing: border-box; }.role-switch button { flex: 1; width: auto; }.workspace-tabs { gap: 24px; padding: 0 18px; }.workspace-tabs button { font-size: 12px; }.degree-body { padding: 23px 18px 32px; }.section-heading h2 { font-size: 18px; }.section-heading { margin-bottom: 22px; }.section-heading .el-button { padding: 8px 10px; font-size: 12px; }.form-columns { grid-template-columns: 1fr; gap: 0; }.writing-actions { gap: 8px; }.draft-status { width: 100%; margin: 3px 0 0; }.reference-list { grid-template-columns: 1fr; }.history-toolbar { flex-wrap: wrap; }.history-toolbar > .el-input { width: 100%; }.history-empty { padding: 50px 10px; }.degree-batch :deep(.folder-picker-row) { flex-wrap: wrap; }.degree-batch :deep(.action-buttons .el-button) { margin: 0; }.degree-batch :deep(.threshold-row) { flex-wrap: wrap; } }
@container (max-width: 760px) { .writing-layout { grid-template-columns: minmax(0, 1fr); }.writing-main { padding-right: 0; }.writing-references { border-left: 0; border-top: 1px solid #e5e9ec; margin-top: 32px; padding: 25px 0 0; } }
@container (max-width: 600px) { .workspace-heading { align-items: stretch; flex-direction: column; gap: 18px; }.role-switch { width: 100%; box-sizing: border-box; }.role-switch button { flex: 1; width: auto; }.workspace-tabs { gap: 22px; } }
@media (max-width: 1150px) {
  .degree-workspace { --workspace-gutter: 18px; }
  .workspace-heading { padding: 14px 18px 10px; }
  .workspace-tabs { padding-inline: 18px; }
  .degree-body { padding: 14px 18px 22px; }
}
@media (max-width: 600px) {
  .degree-workspace { --workspace-gutter: 12px; }
  .workspace-heading { padding: 10px 12px 8px; }
  .workspace-tabs { gap: 16px; padding-inline: 12px; }
  .workspace-tabs button { font-size: 14px; }
  .degree-body { padding: 12px 12px 18px; }
}
@container (max-width: 600px) { .workspace-heading { gap: 8px; } }
.degree-workspace > :is(.workspace-heading, .workspace-tabs, .degree-body) {
  padding-inline: max(var(--workspace-gutter), (100% - 1440px) / 2);
}
</style>

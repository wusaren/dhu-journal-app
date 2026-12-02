<template>
  <div class="writing-main" :aria-busy="busy">
    <header class="writing-heading">
      <div><h2>写作需求</h2><span>论文结构梳理</span></div>
      <div class="writing-heading-actions">
        <el-button :icon="Document" :disabled="!loggedIn || busy || adviceBusy" @click="outlineGuide?.openDraft()">继续上次提纲</el-button>
        <el-button :icon="Clock" :disabled="!loggedIn || busy || adviceBusy" @click="openHistory()">建议历史</el-button>
        <el-button :icon="Upload" :disabled="!ready || busy || conflict" @click="input?.click()">{{ attachment ? '更换附件' : '上传需求附件' }}</el-button>
      </div>
    </header>
    <input ref="input" type="file" accept=".docx,.pdf,.txt,.md" hidden @change="chooseFile" />
    <div v-if="loadError" class="draft-notice" role="alert"><span>{{ loadError }}</span><el-button text :icon="Refresh" :loading="busy" @click="reload">重新加载</el-button></div>
    <div v-if="conflict" class="draft-notice" role="alert"><span>已保存版本有更新，当前输入未被覆盖。</span><el-button text :icon="Refresh" :disabled="busy" @click="reload">重新加载已保存版本</el-button></div>
    <div v-if="legacyAvailable" class="legacy-draft"><div><strong>发现旧版本机草稿</strong><span>{{ legacy.title || '未命名主题' }}<template v-if="legacy.attachmentName"> · {{ legacy.attachmentName }}（未上传）</template></span></div><el-button text :icon="DocumentCopy" :disabled="!ready || busy || conflict" @click="importLegacy">载入本机草稿</el-button></div>
    <el-form label-position="top" :disabled="busy" class="writing-form" @submit.prevent="save">
      <el-form-item label="论文题目 / 拟研究主题"><el-input v-model="fields.title" maxlength="200" placeholder="填写你的论文题目或拟研究主题" aria-label="论文题目或研究主题" /></el-form-item>
      <div class="form-columns"><el-form-item label="所属专业"><el-input v-model="fields.discipline" maxlength="100" placeholder="如：计算机科学与技术" aria-label="所属专业" /></el-form-item><el-form-item label="研究方向"><el-input v-model="fields.direction" maxlength="150" placeholder="填写具体研究方向" aria-label="研究方向" /></el-form-item></div>
      <div class="form-columns">
        <el-form-item label="预期成果形式"><el-select :model-value="fields.outcome_type || 'unspecified'" aria-label="预期成果形式" @update:model-value="fields.outcome_type = $event"><el-option v-for="(label, value) in researchOutcomeLabels" :key="value" :label="label" :value="value" /></el-select></el-form-item>
      </div>
      <el-form-item label="已完成的工作"><el-input v-model="fields.completed_work" type="textarea" :rows="4" maxlength="3000" show-word-limit resize="vertical" placeholder="例如：已完成指标采集、预测模型、告警平台和离线对比实验" aria-label="已完成的工作" /></el-form-item>
      <el-form-item>
        <template #label>希望梳理的结构问题 <span class="form-optional">选填</span></template>
        <el-input v-model="fields.requirements" type="textarea" :rows="3" maxlength="3000" show-word-limit resize="vertical" placeholder="补充想重点梳理的问题，例如：算法设计和平台实现是否应分章？" aria-label="希望梳理的结构问题" />
      </el-form-item>
      <div v-if="attachment" class="requirement-attachment">
        <el-icon class="attachment-icon"><Document /></el-icon><div class="attachment-copy"><strong>{{ attachment.filename }}</strong><span>{{ (attachment.byteSize / 1024).toFixed(1) }} KB · 已上传并解析 {{ attachment.textLength.toLocaleString() }} 字</span></div>
        <div class="attachment-actions"><el-button text :icon="View" :disabled="conflict" @click="preview">查看内容</el-button><el-tooltip content="下载原附件"><el-button tag="a" text :icon="Download" :href="writing.downloadUrl" aria-label="下载需求原附件" /></el-tooltip><el-tooltip content="移除附件"><el-button text :icon="Delete" :disabled="conflict" aria-label="移除需求附件" @click="removeAttachment" /></el-tooltip></div>
      </div>
      <div v-if="busy" class="operation-status" role="status"><el-icon class="is-loading"><Loading /></el-icon>{{ operation }}</div>
      <div class="writing-actions"><el-button type="primary" :icon="MagicStick" :disabled="!canAdvise" :loading="adviceBusy" native-type="button" @click="advicePanel?.open()">生成结构建议</el-button><el-button :icon="Check" native-type="submit" :disabled="!canSave">保存需求</el-button><el-button :icon="Delete" :disabled="!ready || busy || conflict || !hasDraft" @click="clear">清空需求</el-button><el-button :icon="ArrowRight" :disabled="!loggedIn || !ready || busy || adviceBusy || conflict" native-type="button" @click="startCheck">进入论文检测</el-button><span class="draft-status" :class="{ dirty }" aria-live="polite">{{ dirty ? '更改未保存' : savedAt ? '已保存至当前账号' : '未保存' }}</span></div>
      <div v-if="savedAt" class="saved-draft-time">上次保存 {{ new Date(savedAt).toLocaleString('zh-CN', { hour12: false }) }}</div>
    </el-form>
    <PaperWritingGuide v-if="active && loggedIn" ref="outlineGuide" v-model="outlineOpen" :target="null" />
    <WritingAdvicePanel ref="advicePanel" :fields="fields" :disabled="!loggedIn || !ready || busy || conflict" @busy="adviceBusy = $event" @start-check="startCheck" @history="openHistory" @use-advice="useSavedAdvice" />
    <WritingAdviceHistory v-model="historyOpen" :initial-id="historyId" @deleted="advicePanel?.historyDeleted($event)" @use-advice="useAdvice" @check-history="openCheckHistory" />
    <el-dialog v-model="previewOpen" title="需求附件内容" class="writing-preview" width="min(760px, calc(100vw - 32px))" :close-on-click-modal="false">
      <div class="preview-heading"><strong>{{ attachment?.filename }}</strong><span>原文提取 {{ attachment?.textLength.toLocaleString() }} 字</span></div>
      <el-input v-model="previewText" type="textarea" :rows="12" maxlength="100000" resize="vertical" aria-label="附件解析内容" />
      <div class="preview-count" :class="{ over: previewText.length > 3000 }">{{ previewText.length.toLocaleString() }} / 3,000 字<template v-if="previewText.length > 3000"> · 需精简后才能填入需求</template></div>
      <template #footer><el-button @click="previewOpen = false">关闭</el-button><el-button type="primary" :icon="Check" :disabled="!previewText.trim() || previewText.length > 3000" @click="applyText">填入结构问题</el-button></template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { ArrowRight, Check, Clock, Delete, Document, DocumentCopy, Download, Loading, MagicStick, Refresh, Upload, View } from '@element-plus/icons-vue'
import { writingRequirementsService as writing, emptyWritingFields, researchOutcomeLabels, writingFieldsSignature as signature, type SavedWritingAdvice, type SavedWritingDraft, type WritingFields, type WritingAttachment } from '@/api/writingRequirementsService'
import { useDegreeWorkspace } from '@/stores/degreeWorkspace'
import WritingAdvicePanel from '@/components/WritingAdvicePanel.vue'
import WritingAdviceHistory from '@/components/WritingAdviceHistory.vue'
import PaperWritingGuide from '@/components/PaperWritingGuide.vue'
import { savedAdviceCheckContext, writingCheckSnapshot, type WritingCheckContext } from '@/api/degreeWorkflowUi'
const props = defineProps<{ active: boolean; loggedIn: boolean }>()
const emit = defineEmits<{ busy: [value: boolean]; dirty: [value: boolean]; startCheck: [context: WritingCheckContext | null]; checkHistory: [reference: string] }>()
const workspace = useDegreeWorkspace(), legacy = { ...workspace.draft }
const legacyAvailable = ref(!!(legacy.title || legacy.requirements || legacy.attachmentName || legacy.savedAt))
const fields = ref<WritingFields>(emptyWritingFields()), baseline = ref(signature(emptyWritingFields()))
const attachment = ref<WritingAttachment | null>(null), version = ref(0), savedAt = ref<string | null>(null)
const ready = ref(false), busy = ref(false), conflict = ref(false), loadError = ref(''), operation = ref('')
const advicePanel = ref<InstanceType<typeof WritingAdvicePanel>>(), adviceBusy = ref(false)
const outlineGuide = ref<InstanceType<typeof PaperWritingGuide>>(), outlineOpen = ref(false)
const historyOpen = ref(false), historyId = ref('')
function openHistory(id = '') { if (!props.loggedIn || adviceBusy.value) return; historyId.value = id; historyOpen.value = true }
watch(() => props.active && props.loggedIn, value => { if (!value) outlineOpen.value = false })
function useAdvice(advice: SavedWritingAdvice) {
  if (!props.loggedIn || busy.value || adviceBusy.value) return
  historyOpen.value = false
  emit('startCheck', savedAdviceCheckContext(advice))
}
async function useSavedAdvice(id: string) {
  if (!props.loggedIn || busy.value || adviceBusy.value) return
  let saved: SavedWritingAdvice | undefined
  await work('正在核对已保存建议…', async () => { saved = check(await writing.savedAdvice(id)) })
  if (saved) useAdvice(saved)
}
function openCheckHistory(reference: string) { historyOpen.value = false; emit('checkHistory', reference) }
defineExpose({ openHistory })
const input = ref<HTMLInputElement>(), previewOpen = ref(false), previewText = ref('')
const dirty = computed(() => signature(fields.value) !== baseline.value)
const hasDraft = computed(() => !!attachment.value || signature(fields.value) !== signature(emptyWritingFields()))
const hasWritingInput = computed(() => [fields.value.title, fields.value.direction, fields.value.completed_work, fields.value.requirements].some(value => value?.trim()))
const canSave = computed(() => ready.value && !busy.value && !conflict.value && dirty.value && hasWritingInput.value)
const canAdvise = computed(() => props.loggedIn && ready.value && !busy.value && !conflict.value && !adviceBusy.value && hasWritingInput.value)
watch(() => busy.value || adviceBusy.value, value => emit('busy', value), { flush: 'sync' })
watch(dirty, value => emit('dirty', value), { flush: 'sync' })
watch(() => props.active, active => { if (active && !ready.value && !busy.value) void load() }, { immediate: true })
function startCheck() {
  if (!props.loggedIn || !ready.value || busy.value || adviceBusy.value || conflict.value) return
  emit('startCheck', writingCheckSnapshot(fields.value))
}

function receive(data: SavedWritingDraft, replaceFields = false) {
  version.value = data.revision; attachment.value = data.attachment; savedAt.value = data.updatedAt
  baseline.value = signature(data.fields)
  if (replaceFields) fields.value = { ...data.fields }
  if (data.cleanupWarning) ElMessage.warning(data.cleanupWarning)
}
function check<T>(response: { success: boolean; data?: T; code?: string; message?: string } | undefined): T {
  if (!response?.success || !response.data) {
    if (response?.code === 'draft_conflict') conflict.value = true
    throw new Error(response?.message || '请求未确认完成，请重新加载已保存版本核对。')
  }
  return response.data
}
async function work(label: string, action: () => Promise<void>) {
  if (busy.value) return
  busy.value = true; operation.value = label
  try { await action() } catch (error: any) { ElMessage.error(error.message || '操作未完成，请重试') }
  finally { busy.value = false; operation.value = '' }
}
async function confirm(message: string, title: string, button: string) {
  try { await ElMessageBox.confirm(message, title, { confirmButtonText: button, cancelButtonText: '返回', type: 'warning' }); return true }
  catch { return false }
}
async function load() {
  if (!props.loggedIn) { loadError.value = '请先登录后保存写作需求。'; return }
  await work('正在加载已保存需求…', async () => {
    try { receive(check(await writing.get()), true); ready.value = true; conflict.value = false; loadError.value = '' }
    catch (error: any) { loadError.value = error.message || '草稿暂未加载'; throw error }
  })
}
async function reload() {
  if (dirty.value && !await confirm('重新加载将替换当前未保存的输入，旧版本机备份仍保留。', '重新加载需求', '重新加载')) return
  await load()
}
async function save() {
  if (!canSave.value) return
  await work('正在保存需求…', async () => { receive(check(await writing.save(version.value, { ...fields.value })), true); ElMessage.success('写作需求已保存至当前账号') })
}
async function chooseFile(event: Event) {
  const element = event.target as HTMLInputElement, file = element.files?.[0]; element.value = ''
  if (!file || !ready.value || conflict.value || busy.value) return
  if (/\.doc$/i.test(file.name)) { ElMessage.warning('旧版 DOC 请另存为 DOCX 后上传'); return }
  if (!file.size || file.size > 20 * 1024 * 1024 || file.name.startsWith('~$') || !/\.(docx|pdf|txt|md)$/i.test(file.name)) { ElMessage.warning('请选择非空、不超过 20 MB 的 DOCX、TXT/MD 或文字型 PDF'); return }
  if (attachment.value && !await confirm('成功解析新附件后才会替换当前附件，已填写的需求不会改变。', '更换需求附件', '更换附件')) return
  await work('正在上传并解析附件…', async () => { receive(check(await writing.upload(version.value, file))); ElMessage.success('附件已上传并解析，已填写需求未改变') })
}
async function preview() {
  if (!attachment.value || busy.value) return
  await work('正在读取附件内容…', async () => {
    const data = check(await writing.text())
    if (data.id !== attachment.value?.id) { conflict.value = true; throw new Error('附件已在其他页面更新，请重新加载。') }
    previewText.value = data.text; previewOpen.value = true
  })
}
async function applyText() {
  if (!previewText.value.trim() || previewText.value.length > 3000) return
  if (fields.value.requirements && fields.value.requirements !== previewText.value && !await confirm('将替换当前结构问题，附件原件不变。', '填入结构问题', '替换文字')) return
  fields.value.requirements = previewText.value; previewOpen.value = false
}
async function removeAttachment() {
  if (!await confirm('移除当前账号的需求附件和解析内容，已填写的需求文字保留。', '移除需求附件', '移除附件')) return
  await work('正在移除附件…', async () => { receive(check(await writing.removeAttachment(version.value))); ElMessage.success('需求附件已移除') })
}
async function clear() {
  if (!await confirm('清空当前账号已保存的写作需求、附件及当前输入，不影响检测历史和旧版本机备份。', '清空写作需求', '清空需求')) return
  await work('正在清空需求…', async () => { receive(check(await writing.clear(version.value)), true); ElMessage.success('写作需求已清空') })
}
async function importLegacy() {
  if (dirty.value || hasDraft.value) {
    if (!await confirm('载入旧本机草稿将替换当前表单文字，服务器上的版本和附件暂不改变。', '载入本机草稿', '载入草稿')) return
  }
  fields.value = { title: legacy.title.slice(0, 200), discipline: legacy.discipline.slice(0, 100), direction: legacy.direction.slice(0, 150), requirements: legacy.requirements.slice(0, 3000) }
  legacyAvailable.value = false
}
</script>

<style scoped>
.writing-main { min-width: 0; padding-right: 20px; }
.writing-heading { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 14px; }
.writing-heading h2 { margin: 0 0 3px; font-size: 23px; font-weight: 600; }.writing-heading > div > span { font-size: 14px; color: #65727c; }
.writing-form :deep(.el-form-item) { margin-bottom: 12px; }.writing-form :deep(.el-form-item__label) { font-size: 15px; color: #4c5862; margin-bottom: 4px; }.writing-form :deep(.el-input__wrapper), .writing-form :deep(.el-select__wrapper) { min-height: 36px; font-size: 15px; }.writing-form :deep(.el-textarea__inner) { padding: 8px 10px 20px; line-height: 1.55; font-size: 15px; }.writing-form :deep(.el-select) { width: 100%; }
.form-columns { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.form-optional { margin-left: 4px; color: #697680; font-size: 13px; }
.writing-actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-top: 14px; padding-top: 12px; border-top: 1px solid #eceef0; }.writing-actions > .el-button + .el-button { margin-left: 0; }.draft-status { color: #5e6e64; font-size: 13px; margin-left: auto; }.draft-status.dirty { color: #8a6323; }.saved-draft-time { text-align: right; font-size: 13px; color: #65727c; margin-top: 8px; }
.requirement-attachment { display: flex; gap: 10px; align-items: center; padding: 14px 0; border-top: 1px solid #e8ecef; border-bottom: 1px solid #e8ecef; }.attachment-icon { font-size: 22px; color: #78968b; }.attachment-copy { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 6px; }.attachment-copy strong { font-size: 12px; font-weight: 500; overflow-wrap: anywhere; }.attachment-copy span { font-size: 11px; color: #7a8992; }.attachment-actions { display: flex; align-items: center; gap: 2px; }.attachment-actions .el-button + .el-button { margin-left: 0; }.attachment-actions .el-button { padding: 6px; }
.draft-notice, .legacy-draft { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px; padding: 12px 0; margin-bottom: 18px; border-bottom: 1px solid #eadfca; color: #8c6b34; font-size: 12px; line-height: 1.7; }.legacy-draft { color: #718089; border-color: #e5e9ec; }.legacy-draft > div { display: flex; flex-direction: column; gap: 4px; min-width: 0; }.legacy-draft strong { font-weight: 500; }.legacy-draft span { overflow-wrap: anywhere; font-size: 11px; }.operation-status { display: flex; gap: 8px; align-items: center; color: #7b8790; font-size: 12px; padding-top: 15px; }
.preview-heading { display: flex; flex-wrap: wrap; gap: 12px; justify-content: space-between; margin-bottom: 16px; font-size: 12px; overflow-wrap: anywhere; }.preview-heading strong { font-weight: 500; }.preview-heading span, .preview-count { color: #849099; }.preview-count { text-align: right; font-size: 12px; margin-top: 10px; }.preview-count.over { color: #a66a37; }
.writing-heading-actions { display: flex; gap: 8px; flex-wrap: wrap; justify-content: flex-end; }.writing-heading-actions .el-button { margin: 0; }
@media (max-width: 1150px) { .writing-main { padding-right: 16px; } }
@media (max-width: 900px) { .writing-main { padding-right: 0; } }
@media (max-width: 600px) { .writing-heading { align-items: flex-start; flex-wrap: wrap; }.writing-heading h2 { font-size: 21px; }.writing-heading .el-button { padding: 8px 10px; }.form-columns { grid-template-columns: 1fr; gap: 0; }.draft-status { width: 100%; margin: 3px 0 0; }.requirement-attachment { flex-wrap: wrap; }.attachment-actions { width: 100%; justify-content: flex-end; } }
@container (max-width: 760px) { .writing-main { padding-right: 0; } }
@container (max-width: 500px) { .form-columns { grid-template-columns: minmax(0, 1fr); gap: 0; }.draft-status { width: 100%; margin: 3px 0 0; }.requirement-attachment { flex-wrap: wrap; }.attachment-actions { width: 100%; justify-content: flex-end; } }
</style>

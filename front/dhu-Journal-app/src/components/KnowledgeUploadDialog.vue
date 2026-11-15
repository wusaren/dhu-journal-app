<template>
  <el-dialog :model-value="modelValue" title="添加知识资料" class="knowledge-upload-dialog" width="min(560px, calc(100vw - 24px))" :close-on-click-modal="false" :close-on-press-escape="!saving" :show-close="!saving" :before-close="requestClose" append-to-body @update:model-value="emit('update:modelValue', $event)">
    <el-form label-position="top" class="upload-form" :disabled="saving || uncertain" @submit.prevent="save">
      <div class="form-pair"><el-form-item label="分类" required><el-select v-model="form.category" aria-label="上传资料分类" @change="changeCategory"><el-option v-for="group in categories" :key="group.id" :label="group.name" :value="group.id" /></el-select></el-form-item><el-form-item label="类型" required><el-select v-model="form.kind" aria-label="上传资料类型"><el-option v-for="item in availableKinds" :key="item.id" :label="item.name" :value="item.id" /></el-select></el-form-item></div>
      <el-form-item label="资料文件" required><div class="file-picker"><el-button :icon="Upload" @click="fileInput?.click()">{{ file ? '更换文件' : '选择文件' }}</el-button><span class="upload-limit">PDF / DOCX / XLSX / CSV / JSON / TXT / MD · 最大 20 MB</span></div><input ref="fileInput" type="file" accept=".pdf,.docx,.xlsx,.csv,.json,.txt,.md" hidden :disabled="saving || uncertain" @change="chooseFile" /><div v-if="file" class="selected-file"><el-icon><Document /></el-icon><span>{{ file.name }}</span><small>{{ file.size < 1024 ? `${file.size} B` : `${(file.size / 1024).toFixed(1)} KB` }}</small><el-tooltip content="移除已选文件"><el-button text :icon="Delete" aria-label="移除已选知识资料文件" @click="removeFile" /></el-tooltip></div></el-form-item>
      <el-form-item label="资料名称" required><el-input v-model="form.title" maxlength="200" placeholder="资料名称" aria-label="资料名称" /></el-form-item>
      <div class="form-pair"><el-form-item label="来源 / 发布单位" required><el-input v-model="form.source" maxlength="300" placeholder="学校、学院或文件发布单位" aria-label="资料来源" /></el-form-item><el-form-item label="版本 / 年份"><el-input v-model="form.version" maxlength="80" placeholder="例如：2026版" aria-label="资料版本" /></el-form-item></div>
      <el-form-item label="资料说明"><el-input v-model="form.description" maxlength="2000" type="textarea" :rows="2" placeholder="适用专业、资料范围等" aria-label="资料说明" /></el-form-item>
      <el-checkbox v-model="form.shared">对其他已登录用户共享</el-checkbox>
    </el-form>
    <div v-if="saveError" class="upload-error" role="alert"><span>{{ saveError }}</span><el-button v-if="uncertain" text :icon="Refresh" @click="review">核对目录</el-button></div>
    <template #footer><el-button :disabled="saving" @click="requestClose()">取消</el-button><el-button type="primary" :icon="Plus" :loading="saving" :disabled="uncertain" @click="save">添加资料</el-button></template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Delete, Document, Plus, Refresh, Upload } from '@element-plus/icons-vue'
import { knowledgeService, type KnowledgeCategory, type KnowledgeResource } from '@/api/knowledgeService'

interface KnowledgeUploadFields { category: string; kind: string; title: string; source: string; version: string; description: string; shared: boolean }
const props = defineProps<{ modelValue: boolean; category: string; kind: string; categories: KnowledgeCategory[] }>()
const emit = defineEmits<{ 'update:modelValue': [value: boolean]; busy: [value: boolean]; dirty: [value: boolean]; created: [resource: KnowledgeResource]; review: [fields: KnowledgeUploadFields] }>()
const empty = (): KnowledgeUploadFields => ({ category: 'templates', kind: '', title: '', source: '', version: '', description: '', shared: false })
const form = ref(empty()), file = ref<File>(), fileInput = ref<HTMLInputElement>(), saving = ref(false), saveError = ref(''), uncertain = ref(false)
const availableKinds = computed(() => props.categories.find(group => group.id === form.value.category)?.kinds || [])
const baseline = ref(''), autoTitle = ref('')
const signature = () => JSON.stringify([form.value.category, form.value.kind, form.value.title, form.value.source, form.value.version, form.value.description, form.value.shared, file.value?.name, file.value?.size, file.value?.lastModified])
const dirty = computed(() => props.modelValue && signature() !== baseline.value)
watch(dirty, value => emit('dirty', value), { flush: 'sync' })
watch(saving, value => emit('busy', value), { flush: 'sync' })
watch(() => props.modelValue, open => {
  if (!open) return
  const category = props.categories.find(group => group.id === props.category) || props.categories[0]
  form.value = { ...empty(), category: category?.id || 'templates', kind: category?.kinds.some(item => item.id === props.kind) ? props.kind : category?.kinds[0]?.id || '' }
  file.value = undefined; saveError.value = ''; uncertain.value = false; autoTitle.value = ''
  baseline.value = signature()
}, { immediate: true })
function changeCategory() { form.value.kind = availableKinds.value[0]?.id || '' }
function chooseFile(event: Event) {
  const input = event.target as HTMLInputElement, selected = input.files?.[0]; input.value = ''
  if (!selected || saving.value || uncertain.value) return
  if (/\.doc$/i.test(selected.name)) { ElMessage.warning('旧版 DOC 请另存为 DOCX 后上传'); return }
  if (!selected.size || selected.size > 20 * 1024 * 1024 || selected.name.startsWith('~$') || !/\.(pdf|docx|xlsx|csv|json|txt|md)$/i.test(selected.name)) { ElMessage.warning('请选择非空、不超过 20 MB 的 PDF、DOCX、XLSX、CSV、JSON、TXT 或 MD 文件'); return }
  const title = selected.name.replace(/\.[^.]+$/, '').slice(0, 200)
  if (!form.value.title || form.value.title === autoTitle.value) form.value.title = title
  autoTitle.value = title; file.value = selected; saveError.value = ''
}
function removeFile() { file.value = undefined; if (form.value.title === autoTitle.value) form.value.title = ''; autoTitle.value = ''; saveError.value = '' }
async function requestClose(done?: () => void) {
  if (saving.value) return
  if (dirty.value || uncertain.value) {
    try { await ElMessageBox.confirm(uncertain.value ? '提交结果尚未确认，资料可能已保存。关闭后请先核对目录，不要直接重复添加。' : '尚未添加的资料信息和所选文件将被放弃。', uncertain.value ? '提交结果待核对' : '放弃添加资料', { confirmButtonText: uncertain.value ? '关闭窗口' : '放弃并关闭', cancelButtonText: uncertain.value ? '留在窗口' : '继续填写', type: 'warning' }) }
    catch { return }
  }
  if (done) done(); else emit('update:modelValue', false)
}
function review() { emit('review', { ...form.value }); emit('update:modelValue', false) }
async function save() {
  if (saving.value || uncertain.value) return
  const selected = file.value, snapshot = { ...form.value, title: form.value.title.trim(), source: form.value.source.trim() }
  if (!selected || !snapshot.title || !snapshot.source || !availableKinds.value.some(item => item.id === snapshot.kind)) { saveError.value = '请选择文件，并填写资料名称、来源和有效类型。'; return }
  const data = new FormData(); for (const [key, value] of Object.entries(snapshot)) data.append(key, String(value)); data.append('file', selected)
  saving.value = true; saveError.value = ''
  try {
    const response = await knowledgeService.upload(data)
    if (response && !response.success) { saveError.value = response.message || '资料未添加，请检查填写内容。'; return }
    if (!response?.data?.id) throw new Error('Upload result unconfirmed')
    saving.value = false; emit('dirty', false); emit('update:modelValue', false)
    ElMessage.success(response.data.shared ? '资料已添加并共享给已登录用户' : '资料已添加，仅自己可见')
    emit('created', response.data)
  } catch {
    uncertain.value = true; saveError.value = '提交结果未确认，请先核对目录，避免重复添加。'
  } finally { saving.value = false }
}
</script>

<style scoped>
.upload-form :deep(.el-select) { width: 100%; }.form-pair { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 12px; }.file-picker { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; }.upload-limit { font-size: 11px; color: #8a969d; line-height: 1.8; }.selected-file { display: flex; align-items: center; gap: 8px; width: 100%; min-width: 0; margin-top: 12px; border-top: 1px solid #e8ecef; padding-top: 10px; }.selected-file > span { flex: 1; min-width: 0; overflow-wrap: anywhere; font-size: 12px; }.selected-file > .el-icon { color: #78998e; flex-shrink: 0; }.selected-file small { color: #8a969d; white-space: nowrap; }.selected-file > .el-button { flex-shrink: 0; }.upload-error { display: flex; align-items: flex-start; flex-direction: column; gap: 6px; margin-top: 14px; color: #a05c61; font-size: 12px; line-height: 1.8; }
@media (max-width: 600px) { .form-pair { grid-template-columns: minmax(0, 1fr); gap: 0; } }
</style>

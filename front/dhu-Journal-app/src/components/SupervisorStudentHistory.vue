<template>
  <section class="supervisor-students" aria-label="导师查看学生历史">
    <template v-if="!selected">
      <header><h2>学生检测历史</h2><span>学位论文 · 只读</span></header>
      <el-form class="student-search" @submit.prevent="search">
        <el-input v-model="query" maxlength="50" clearable :prefix-icon="Search" placeholder="输入完整学生账号" aria-label="学生账号" :disabled="loading" />
        <el-button type="primary" :icon="Search" native-type="submit" :loading="loading" :disabled="!query.trim()">查询</el-button>
      </el-form>
      <el-alert v-if="error" :title="error" type="warning" :closable="false" />
      <article v-if="student" class="student-result" aria-label="学生查询结果">
        <div class="student-overview"><strong>{{ student.username }}</strong><span class="run-count">{{ student.summary.runCount }} 条记录 · 格式 {{ student.summary.formatRunCount }} · 术语 {{ student.summary.termRunCount }}</span><small v-if="student.summary.latestRun">最近检测 · {{ savedPaperTime(student.summary.latestRun.createdAt) }}</small></div>
        <div class="student-overview"><span class="format-state" :data-state="student.summary.latestFormatRun?.status">{{ latestFormatOverview(student.summary).state }}</span><template v-if="student.summary.latestFormatRun"><strong class="latest-paper">{{ student.summary.latestFormatRun.title }}</strong><small>{{ latestFormatOverview(student.summary).detail }}</small></template></div>
        <div class="student-actions"><el-button link type="primary" :icon="Document" @click="open(student)">查看检测记录</el-button><el-button v-if="student.summary.latestFormatRun?.kind === 'format' && isCheckReference(student.summary.latestFormatRun.id)" link :icon="DocumentChecked" @click="open(student, student.summary.latestFormatRun.id)">查看最近格式</el-button></div>
      </article>
    </template>
    <template v-else>
      <div class="student-breadcrumb"><el-button text :icon="ArrowLeft" @click="back">返回查询</el-button><strong>{{ selected.username }}</strong><el-tag type="info" effect="plain">只读</el-tag></div>
      <ThesisCheckHistory :key="selected.id" :student="selected" :reference="reference" @open-detail="reference = $event" @close-detail="reference = undefined" />
    </template>
  </section>
</template>

<script setup lang="ts">
import { onUnmounted, ref, shallowRef, watch } from 'vue'
import { ArrowLeft, Document, DocumentChecked, Search } from '@element-plus/icons-vue'
import { authService } from '@/api/authService'
import { supervisionService, type StudentLookup } from '@/api/supervisionService'
import { latestFormatOverview } from '@/features/degree/supervisionOverview'
import { savedPaperTime } from '@/api/paperFileService'
import { isCheckReference } from '@/api/degreeWorkflowUi'
import ThesisCheckHistory from './ThesisCheckHistory.vue'

const student = shallowRef<StudentLookup | null>(null), selected = shallowRef<StudentLookup | null>(null)
const reference = ref<string>(), query = ref(''), loading = ref(false), error = ref('')
const owner = authService.getCurrentUserFromStorage()?.id
let alive = true
const sameOwner = () => alive && owner != null && owner === authService.getCurrentUserFromStorage()?.id
watch(query, () => { student.value = null; error.value = '' })
async function search() {
  const username = query.value.trim()
  if (!sameOwner() || !username || loading.value) return
  loading.value = true; error.value = ''; student.value = null
  try {
    const response = await supervisionService.lookupStudent(username)
    if (!sameOwner() || username !== query.value.trim()) return
    if (!response.success || !response.data) {
      error.value = response.message || '学生检测历史查询失败'
      return
    }
    student.value = response.data
  } catch (failure: unknown) {
    if (sameOwner()) error.value = failure instanceof Error ? failure.message : '学生检测历史查询失败'
  } finally { if (sameOwner()) loading.value = false }
}
function open(student: StudentLookup, run?: string) {
  if (!sameOwner() || run != null && !isCheckReference(run)) return
  reference.value = run; selected.value = student
}
function back() { selected.value = null; reference.value = undefined; void search() }
onUnmounted(() => { alive = false })
</script>

<style scoped>
.supervisor-students { color: #3e4b55; min-width: 0; } header { display: flex; align-items: baseline; flex-wrap: wrap; gap: 7px 15px; margin-bottom: 20px; }
h2 { margin: 0; font-size: 21px; font-weight: 600; } header span { font-size: 13px; color: #687680; }
.student-search { display: flex; gap: 10px; margin-bottom: 16px; }.student-search .el-input { max-width: 380px; min-width: 0; }.student-search .el-button { flex-shrink: 0; }
.student-result { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) auto; gap: 12px 18px; padding: 12px 0; border-block: 1px solid #e6ebee; }
.student-breadcrumb { display: flex; flex-wrap: wrap; align-items: center; gap: 14px; padding-bottom: 14px; margin-bottom: 18px; border-bottom: 1px solid #e6ebee; }
.student-breadcrumb .el-button { padding-left: 0; }.student-breadcrumb strong { font-size: 14px; font-weight: 500; overflow-wrap: anywhere; }
.student-overview { display: flex; flex-direction: column; gap: 6px; padding: 8px 0; line-height: 1.7; }
.student-overview strong { font-size: 15px; font-weight: 600; overflow-wrap: anywhere; }.student-overview small { color: #687680; font-size: 12px; }
.run-count { font-size: 13px; color: #526f66; font-variant-numeric: tabular-nums; }.latest-paper { color: #566971; }
.format-state { color: #73848c; font-size: 12px; }.format-state[data-state=completed] { color: #4e8876; }.format-state[data-state=partial], .format-state[data-state=uncertain] { color: #a48047; }.format-state[data-state=failed] { color: #ab655d; }
.student-actions { display: flex; flex-wrap: wrap; align-content: flex-start; gap: 8px 14px; padding-top: 8px; }.student-actions .el-button { margin: 0; }
@media (max-width: 720px) { .student-result { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }.student-actions { grid-column: 1 / -1; padding-top: 0; } }
@media (max-width: 600px) { h2 { font-size: 18px; }.student-breadcrumb { gap: 10px; } }
</style>

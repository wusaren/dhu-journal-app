<template>
  <section class="supervisor-students" aria-label="导师查看学生历史">
    <template v-if="!selected">
      <header><div><h2>学生检测历史</h2><span>已关联学生 · 只读记录</span></div><el-tooltip content="刷新学生列表"><el-button :icon="Refresh" :loading="loading" aria-label="刷新关联学生" @click="load" /></el-tooltip></header>
      <el-form class="student-search" @submit.prevent="search"><el-input v-model="query" maxlength="50" clearable :prefix-icon="Search" placeholder="搜索已关联学生账号" aria-label="搜索已关联学生" @clear="search" /><el-button :icon="Search" native-type="submit" :disabled="loading">查询</el-button></el-form>
      <el-alert v-if="error" :title="error" type="error" :closable="false" />
      <div class="student-count" aria-live="polite">共 {{ total }} 位已关联学生</div>
      <el-table v-loading="loading" :data="students" row-key="id">
        <el-table-column prop="username" label="学生账号" min-width="200" />
        <el-table-column label="共享范围" min-width="190"><span>学位论文检测历史与报告</span></el-table-column>
        <el-table-column label="操作" width="150"><template #default="{ row }"><el-button link type="primary" :icon="Document" @click="open(row)">查看检测记录</el-button></template></el-table-column>
        <template #empty><div class="empty-students"><el-icon><User /></el-icon><strong>{{ error ? '学生列表暂不可用' : '暂无匹配的已关联学生' }}</strong><el-button v-if="error" text :icon="Refresh" @click="load">重新读取</el-button></div></template>
      </el-table>
      <el-pagination v-if="total" v-model:current-page="page" :total="total" :page-size="20" :pager-count="5" layout="prev, pager, next" @current-change="load" />
    </template>
    <template v-else>
      <div class="student-breadcrumb"><el-button text :icon="ArrowLeft" @click="back">学生列表</el-button><strong>{{ selected.username }}</strong><el-tag type="info" effect="plain">只读共享</el-tag></div>
      <ThesisCheckHistory :key="selected.id" :student="selected" :reference="reference" @open-detail="reference = $event" @close-detail="reference = undefined" />
    </template>
  </section>
</template>

<script setup lang="ts">
import { onMounted, onUnmounted, ref, shallowRef } from 'vue'
import { ArrowLeft, Document, Refresh, Search, User } from '@element-plus/icons-vue'
import { authService } from '@/api/authService'
import { supervisionService, type LinkedStudent } from '@/api/supervisionService'
import ThesisCheckHistory from './ThesisCheckHistory.vue'

const students = ref<LinkedStudent[]>([]), selected = shallowRef<LinkedStudent | null>(null)
const reference = ref<string>(), query = ref(''), page = ref(1), total = ref(0), loading = ref(false), error = ref('')
const owner = authService.getCurrentUserFromStorage()?.id
let alive = true, generation = 0
const sameOwner = () => alive && owner === authService.getCurrentUserFromStorage()?.id
async function load() {
  if (!sameOwner()) return
  const request = ++generation
  loading.value = true; error.value = ''
  try {
    const response = await supervisionService.students({ q: query.value.trim(), page: page.value, page_size: 20 })
    if (!sameOwner() || request !== generation) return
    if (!response.success || !response.data) throw new Error(response.message || '学生列表读取失败')
    students.value = response.data.items; total.value = response.data.total
  } catch (failure: any) {
    if (sameOwner() && request === generation) { students.value = []; total.value = 0; error.value = failure.message || '学生列表读取失败' }
  } finally { if (sameOwner() && request === generation) loading.value = false }
}
function search() { page.value = 1; void load() }
function open(student: LinkedStudent) { if (sameOwner()) { reference.value = undefined; selected.value = student } }
function back() { selected.value = null; reference.value = undefined; void load() }
onMounted(load)
onUnmounted(() => { alive = false; generation++ })
</script>

<style scoped>
.supervisor-students { color: #3e4b55; min-width: 0; } header { display: flex; align-items: center; justify-content: space-between; gap: 15px; margin-bottom: 26px; }
h2 { margin: 0 0 7px; font-size: 21px; font-weight: 600; } header span, .student-count { font-size: 12px; color: #8d99a2; }
.student-search { display: flex; gap: 10px; margin-bottom: 18px; }.student-search .el-input { max-width: 380px; }.student-count { margin: 20px 0 12px; }
.empty-students { display: flex; flex-direction: column; align-items: center; gap: 16px; padding: 55px 16px; }.empty-students .el-icon { font-size: 30px; color: #bec9cf; }.empty-students strong { font-weight: 400; font-size: 13px; color: #8d99a2; }
.el-pagination { margin-top: 22px; justify-content: flex-end; }.student-breadcrumb { display: flex; flex-wrap: wrap; align-items: center; gap: 14px; padding-bottom: 22px; margin-bottom: 26px; border-bottom: 1px solid #e6ebee; }
.student-breadcrumb .el-button { padding-left: 0; }.student-breadcrumb strong { font-size: 14px; font-weight: 500; overflow-wrap: anywhere; }
@media (max-width: 600px) { h2 { font-size: 18px; }.student-search .el-input { min-width: 0; }.student-breadcrumb { gap: 10px; } }
</style>

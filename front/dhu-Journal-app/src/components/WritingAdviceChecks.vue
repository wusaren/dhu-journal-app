<template>
  <section class="advice-checks" aria-label="写作建议关联检测">
    <header><span>{{ total }} 条关联检测</span><el-tooltip content="刷新关联检测"><el-button :icon="Refresh" aria-label="刷新关联检测" :loading="loading" @click="load" /></el-tooltip></header>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-table v-loading="loading" :data="items" row-key="id" class="linked-check-table">
      <el-table-column label="检测论文" min-width="200"><template #default="{ row }"><strong>{{ row.title }}</strong><small>#{{ row.fileId }} · 轮次 {{ row.id.slice(0, 8) }}</small></template></el-table-column>
      <el-table-column label="检测类型" width="100"><template #default="{ row }">{{ row.kind === 'format' ? '格式检测' : '术语检测' }}</template></el-table-column>
      <el-table-column label="时间与状态" width="170"><template #default="{ row }"><span>{{ adviceTime(row.createdAt) }}</span><small>{{ states[row.status] || '状态待核对' }}</small></template></el-table-column>
      <el-table-column label="操作" width="110" fixed="right"><template #default="{ row }"><el-button text :icon="View" @click="emit('open', row.id)">查看本轮</el-button></template></el-table-column>
      <template #empty><div class="checks-empty"><span>{{ error ? '关联检测暂未加载' : '暂无关联检测' }}</span><el-button v-if="error" text :icon="Refresh" @click="load">重试</el-button></div></template>
    </el-table>
    <div v-loading="loading" class="mobile-linked-checks"><article v-for="row in items" :key="row.id"><h3>{{ row.title }}</h3><div class="mobile-check-meta"><span>{{ row.kind === 'format' ? '格式检测' : '术语检测' }} · {{ states[row.status] || '状态待核对' }}</span><span>{{ adviceTime(row.createdAt) }}</span><span>#{{ row.fileId }} · 轮次 {{ row.id.slice(0, 8) }}</span></div><el-button text :icon="View" @click="emit('open', row.id)">查看本轮</el-button></article><div v-if="!items.length && !loading" class="checks-empty"><span>{{ error ? '关联检测暂未加载' : '暂无关联检测' }}</span><el-button v-if="error" text :icon="Refresh" @click="load">重试</el-button></div></div>
    <el-pagination v-if="total" :current-page="page" :page-size="10" :total="total" :pager-count="5" layout="prev, pager, next" @current-change="changePage" />
  </section>
</template>

<script setup lang="ts">
import { onUnmounted, ref, watch } from 'vue'
import { Refresh, View } from '@element-plus/icons-vue'
import { paperCheckHistoryService, type PaperCheckRun } from '@/api/paperCheckHistoryService'
import { adviceTime } from '@/api/writingAdviceUi'
const props = defineProps<{ adviceId: string }>()
const emit = defineEmits<{ open: [reference: string] }>()
const items = ref<PaperCheckRun[]>([]), total = ref(0), page = ref(1), loading = ref(false), error = ref('')
const states: Record<string, string> = { completed: '检测完成', partial: '部分项目未完成', running: '尚未取得结果', failed: '检测失败', uncertain: '执行状态待核对' }
let ticket = 0, alive = true
async function load() {
  const current = ++ticket
  loading.value = true; error.value = ''
  try {
    const response = await paperCheckHistoryService.list({ writing_advice_id: props.adviceId, page: page.value, page_size: 10, format_profile: 'master_thesis' })
    if (current !== ticket || !alive) return
    if (!response.success || !response.data) throw new Error(response.message || '关联检测暂未加载。')
    items.value = response.data.items; total.value = response.data.total
    if (page.value > 1 && !items.value.length && total.value <= (page.value - 1) * 10) { page.value = Math.max(1, Math.ceil(total.value / 10)); void load() }
  } catch (failure: any) { if (current === ticket && alive) { items.value = []; total.value = 0; error.value = failure.message || '关联检测暂未加载。' } }
  finally { if (current === ticket && alive) loading.value = false }
}
function changePage(value: number) { page.value = value; void load() }
watch(() => props.adviceId, () => { page.value = 1; items.value = []; total.value = 0; void load() }, { immediate: true })
onUnmounted(() => { alive = false; ticket++ })
</script>

<style scoped>
.advice-checks { min-width: 0; padding-top: 14px; }.advice-checks header { display: flex; justify-content: space-between; gap: 12px; align-items: center; margin-bottom: 16px; }.advice-checks header > span { color: #86969f; font-size: 12px; }.advice-checks header .el-button { height: 30px; width: 30px; padding: 0; }.advice-checks strong { display: block; color: #526872; font-size: 13px; font-weight: 500; line-height: 1.8; overflow-wrap: anywhere; }.advice-checks small { display: block; color: #8d9ba3; font-size: 11px; line-height: 1.8; margin-top: 5px; }.advice-checks :deep(.cell) { font-size: 12px; }.advice-checks .el-pagination { margin-top: 24px; justify-content: flex-end; }.checks-empty { display: flex; padding: 32px 12px; gap: 12px; flex-direction: column; align-items: center; font-size: 12px; color: #8d9ba3; }
.mobile-linked-checks { display: none; }.mobile-linked-checks article { border-top: 1px solid #e6ecef; padding: 18px 0; }.mobile-linked-checks h3 { margin: 0 0 12px; font-size: 13px; font-weight: 500; color: #536872; line-height: 1.8; overflow-wrap: anywhere; }.mobile-check-meta { display: flex; flex-direction: column; gap: 7px; font-size: 11px; color: #86969f; line-height: 1.8; }.mobile-linked-checks article .el-button { margin-top: 12px; font-size: 12px; padding: 0; }
@media (max-width: 600px) { .linked-check-table { display: none; }.mobile-linked-checks { display: block; } }
</style>

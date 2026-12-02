<template>
  <section class="check-recovery" aria-label="检测请求恢复">
    <header><h3>{{ rows.length ? '待核对的检测请求' : '检测恢复记录' }}</h3><span v-if="rows.length">{{ rows.length }} 项</span></header>
    <p v-if="storageError" class="recovery-status" role="alert">{{ storageError }}</p>
    <p v-if="status && rows.length" class="recovery-status" role="status">{{ status }}</p>
    <div v-for="item in rows" :key="item.requestId" class="recovery-row"><div><strong>请求 {{ item.requestId.slice(0, 8) }}</strong><small>{{ recoveryTime(item.createdAt) }}</small></div><div class="recovery-actions"><el-button :icon="Refresh" :loading="busy && activeRequest === item.requestId" :disabled="busy" @click="emit('query', item.requestId)">{{ rows.length === 1 || activeRequest === item.requestId ? '查询原请求' : '查询此请求' }}</el-button><el-tooltip content="只移除本机提示，不取消服务器检测"><el-button :icon="Close" :disabled="busy" :aria-label="`移除本机恢复记录 ${item.requestId.slice(0, 8)}`" @click="emit('forget', item.requestId)" /></el-tooltip></div></div>
    <div v-if="invalid" class="invalid-recovery"><span>{{ invalid }} 条本机恢复记录格式异常</span><el-button text :icon="Delete" :disabled="busy" @click="emit('clearInvalid')">清理无效记录</el-button></div>
    <el-button v-if="storageError" text :icon="Refresh" :disabled="busy" @click="emit('reload')">重新读取恢复记录</el-button>
  </section>
</template>

<script setup lang="ts">
import { Close, Delete, Refresh } from '@element-plus/icons-vue'
import type { CheckBookmark } from '@/features/degree/checkRecovery'
defineProps<{ rows: CheckBookmark[]; invalid: number; storageError: string; status: string; busy: boolean; activeRequest: string }>()
const emit = defineEmits<{ query: [id: string]; forget: [id: string]; clearInvalid: []; reload: [] }>()
const recoveryTime = (value: string) => value ? new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }) : '当前页面请求'
</script>

<style scoped>
.recovery-status { margin: 12px 0; color: #8b6d3e; font-size: 12px; line-height: 1.9; white-space: pre-wrap; overflow-wrap: anywhere; }
.check-recovery { margin: 20px 0; border-top: 1px solid #e5e9ec; border-bottom: 1px solid #e5e9ec; padding: 16px 0; }.check-recovery header { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 10px; }.check-recovery h3 { margin: 0; font-size: 13px; font-weight: 500; color: #77694e; }.check-recovery header > span { font-size: 11px; color: #8c969f; }.recovery-row { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; padding: 12px 0; }.recovery-row > div:first-child { display: flex; flex-direction: column; gap: 7px; }.recovery-row strong { font-size: 12px; font-weight: 500; color: #637782; }.recovery-row small { font-size: 11px; color: #8b979f; }.recovery-actions { display: flex; gap: 7px; }.recovery-actions .el-button { margin: 0; height: 32px; font-size: 12px; }.invalid-recovery { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; font-size: 12px; color: #967b4a; }
</style>

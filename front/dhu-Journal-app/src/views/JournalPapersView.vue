<template>
  <div class="journal-workspace"><header class="journal-heading"><div><span>论文工作台 / 期刊论文</span><h1>期刊论文</h1></div><span class="journal-scope">期刊编辑与规范性检测</span></header>
    <nav class="journal-tabs" aria-label="期刊论文功能"><button v-for="item in tabs" :key="item.id" :class="{ active: view === item.id }" :aria-current="view === item.id ? 'page' : undefined" @click="select(item.id)"><el-icon><component :is="item.icon" /></el-icon>{{ item.name }}</button></nav>
    <div class="journal-body"><template v-if="loggedIn"><PaperManagementView v-if="view === 'papers'" /><JournalManagementView v-else-if="view === 'journals'" /><EnglishJournalReviewView v-else-if="view === 'english'" /><NumericConsistencyView v-else-if="view === 'numbers'" /></template><el-empty v-else description="登录后查看期刊论文"><el-button type="primary" @click="router.push('/login')">登录</el-button></el-empty></div>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Collection, DataAnalysis, Document, DocumentChecked } from '@element-plus/icons-vue'
import { authService } from '@/api/authService'
import PaperManagementView from './PaperManagementView.vue'
import JournalManagementView from './JournalManagementView.vue'
import EnglishJournalReviewView from './EnglishJournalReviewView.vue'
import NumericConsistencyView from './NumericConsistencyView.vue'
import { usePageAssistantSource } from '@/composables/usePageAssistant'
const route = useRoute(), router = useRouter(), loggedIn = authService.isLoggedIn()
const tabs = [{ id: 'papers', name: '论文管理', icon: Document }, { id: 'journals', name: '期刊管理与提取', icon: Collection },
  { id: 'english', name: '英文规范性检测', icon: DocumentChecked }, { id: 'numbers', name: '数值一致性', icon: DataAnalysis }]
const view = computed(() => tabs.some(item => item.id === route.query.view) ? String(route.query.view) : 'papers')
const select = (value: string) => router.push({ path: '/journal-papers', query: { view: value } })
usePageAssistantSource(() => ({
  snapshot: { area: '期刊论文', phase: tabs.find(t => t.id === view.value)!.name, selection: [] },
  message: view.value === 'english' ? '这里使用英文期刊格式规则，原稿请选择 DOCX。'
    : view.value === 'numbers' ? '可核对论文中的数值；未找到可比较项不表示结果一致。'
    : view.value === 'journals' ? '可在此选择期刊、核对 PDF 原件和提取范围。' : '选择论文记录可以查看其来源和已保存的信息。'
}))
</script>

<style scoped>
.journal-tabs button { background: transparent; }
.journal-workspace { min-height: 100%; background: #fff; color: #303b43; }.journal-heading { display: flex; align-items: center; justify-content: space-between; gap: 20px; padding: 26px 34px 23px; }.journal-heading > div > span, .journal-scope { color: #929ba4; font-size: 11px; }.journal-heading h1 { font-size: 26px; font-weight: 600; margin: 12px 0 0; line-height: 1.4; }.journal-tabs { display: flex; gap: 28px; padding: 0 34px; border-bottom: 1px solid #e6e9ed; overflow-x: auto; }.journal-tabs button { display: flex; align-items: center; gap: 8px; height: 47px; padding: 0 1px; white-space: nowrap; border: 0; border-radius: 0; border-bottom: 2px solid transparent; font-size: 13px; color: #7b848d; }.journal-tabs button.active { color: #803447; border-bottom-color: #8b3547; font-weight: 600; }.journal-body { padding: 20px; }.journal-body :deep(.el-card) { border-radius: 5px; box-shadow: none; }.journal-body :deep(.page-title) { font-size: 20px; }.journal-body :deep(.el-table) { max-width: 100%; }
@media (max-width: 600px) { .journal-heading { padding: 22px 18px; }.journal-heading h1 { font-size: 23px; }.journal-scope { display: none; }.journal-tabs { padding: 0 18px; gap: 24px; }.journal-tabs button { font-size: 12px; }.journal-body { padding: 14px 10px; } }
</style>

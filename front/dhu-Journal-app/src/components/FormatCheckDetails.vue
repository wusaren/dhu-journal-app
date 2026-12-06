<template>
  <el-config-provider :locale="zhCn">
  <section class="format-check-details" aria-label="格式检查明细">
    <header class="detail-heading"><h3>检查明细</h3><span>{{ model.counts.failed }} 个未通过检查项 · {{ model.diagnosticCount }} 条未通过说明</span><small v-if="model.unresolvedModules">另有 {{ model.unresolvedModules }} 个模块结果待核对</small></header>
    <div v-if="model.templateHash" class="template-source">检测时模板快照 <code :title="model.templateHash">{{ model.templateHash.slice(0, 12) }}</code></div>
    <div class="details-layout">
      <nav class="module-navigation" aria-label="结果模块筛选"><button :class="{ active: moduleId === '' }" :aria-pressed="moduleId === ''" @click="moduleId = ''"><span>全部模块</span><small>{{ model.modules.length }}</small></button>
        <button v-for="module in model.modules" :key="module.id" :class="{ active: moduleId === module.id }" :aria-pressed="moduleId === module.id" @click="moduleId = module.id"><span>{{ module.label }}</span><small :class="module.state">{{ module.state === 'failed' ? `${module.rows.filter(row => row.state === 'failed').length} 未通过` : stateLabels[module.state] }}</small></button>
      </nav>
      <div class="details-main">
        <div class="detail-toolbar"><el-select v-model="moduleId" class="mobile-module-select" placeholder="全部模块" aria-label="结果模块"><el-option label="全部模块" value="" /><el-option v-for="module in model.modules" :key="module.id" :label="module.label" :value="module.id" /></el-select>
          <el-input v-model="query" :prefix-icon="Search" placeholder="搜索检查项或说明" clearable maxlength="200" aria-label="搜索格式检查明细" />
          <el-tooltip content="重置筛选"><el-button :icon="Refresh" aria-label="重置明细筛选" @click="resetFilters" /></el-tooltip>
        </div>
        <div class="result-filters">
          <el-radio-group v-model="status" class="status-filter" aria-label="检查结果状态" size="small"><el-radio-button v-for="option in states" :key="option.id" :value="option.id">{{ option.label }} <span class="filter-count">{{ statusCount(option.id) }}</span></el-radio-button></el-radio-group>
          <div v-if="filteredRows.length > pageSize" class="detail-pagination"><el-pagination v-model:current-page="page" :page-size="pageSize" :total="filteredRows.length" :pager-count="5" layout="prev, pager, next" small /></div>
        </div>
        <details v-if="notices.length" class="module-notices"><summary>待核对模块 · {{ notices.length }} 项</summary><div v-for="module in notices" :key="module.id"><el-icon><Warning /></el-icon><p><strong>{{ module.label }} · 待核对</strong><span>{{ module.notice }}</span><span v-for="line in module.summary" :key="line">{{ line }}</span></p></div></details>
        <div v-if="pageRows.length" class="check-list" role="list" aria-label="检查项列表">
          <div class="check-list-header" aria-hidden="true"><span>检查项</span><span>判定</span><span>检测说明</span><span /></div>
          <article v-for="row in pageRows" :key="row.id" class="check-row" role="listitem" :data-state="row.state">
            <div class="check-label"><strong>{{ row.label }}</strong><small>{{ row.moduleLabel }}</small></div>
            <span class="check-state" :class="row.state">{{ stateLabels[row.state] }}</span>
            <div class="check-description"><p>{{ row.messages[0] || emptyMessage(row.state) }}</p><small v-if="row.messages.length > 1">{{ row.messages.length }} 条说明</small></div>
            <el-tooltip content="查看完整说明"><el-button text :icon="View" class="open-check" :aria-label="`查看${row.moduleLabel}的${row.label}详情`" @click="opened = row" /></el-tooltip>
          </article>
        </div>
        <el-empty v-else :image-size="62" :description="query ? '没有匹配的检查项' : status === 'failed' ? '当前筛选范围没有未通过检查项' : '当前筛选范围没有检查项'"><el-button text type="primary" :icon="Refresh" @click="resetFilters">查看全部</el-button></el-empty>
      </div>
    </div>
    <el-drawer :model-value="!!opened" :title="opened ? `${opened.moduleLabel} · ${opened.label}` : '检查项详情'" size="min(640px, 100vw)" class="format-check-drawer" append-to-body @close="opened = null">
      <div v-if="opened" class="check-drawer-body"><span class="check-state" :class="opened.state">{{ stateLabels[opened.state] }}</span>
        <section><h4>检测说明 <small>{{ opened.messages.length }} 条</small></h4><ol v-if="opened.messages.length"><li v-for="(message, index) in opened.messages" :key="index">{{ message }}</li></ol><p v-else class="missing-field">{{ emptyMessage(opened.state) }}</p></section>
        <section v-if="opened.actual.length"><h4>实际值</h4><pre v-for="(value, index) in opened.actual" :key="index">{{ value }}</pre></section>
        <section><h4>规则要求</h4><pre v-for="(value, index) in opened.expected" :key="index">{{ value }}</pre><p v-if="!opened.expected.length" class="missing-field">检测器未单独返回规则要求，请结合检测说明核对。</p></section>
        <section v-if="opened.sources.length"><h4>检测时采用的学校条款</h4>
          <div v-for="source in opened.sources" :key="source.citation_id" class="rule-source">
            <strong>{{ source.title }}</strong><small>{{ source.section }} · {{ source.version }}</small>
            <blockquote>{{ source.quote }}</blockquote>
            <el-button text type="primary" :icon="Document" @click="citation = source">查看完整条款</el-button>
          </div>
        </section>
        <section><h4>修改建议</h4><pre v-for="(value, index) in opened.suggestions" :key="index">{{ value }}</pre><p v-if="!opened.suggestions.length" class="missing-field">本项未单独返回修改建议。</p></section>
        <div v-if="model.templateHash" class="drawer-source">检测时模板快照 <code>{{ model.templateHash }}</code></div>
      </div>
    </el-drawer>
    <KnowledgeExcerpt v-if="citation" :model-value="true" :citation-id="citation.citation_id" :expected-sha256="citation.sha256" :expected-resource-id="citation.resource_id" @update:model-value="value => { if (!value) citation = null }" />
  </section>
  </el-config-provider>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Document, Refresh, Search, View, Warning } from '@element-plus/icons-vue'
import KnowledgeExcerpt from './KnowledgeExcerpt.vue'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import { formatRowMatches, type FormatCheckRow, type FormatCheckState, type FormatResultDetails, type FormatRuleSource } from '@/api/formatResultUi'

const props = defineProps<{ model: FormatResultDetails }>()
type FilterState = FormatCheckState | 'all'
const stateLabels: Record<FormatCheckState, string> = { passed: '通过', failed: '未通过', unconfirmed: '待核对', skipped: '已跳过' }
const states: { id: FilterState; label: string }[] = [{ id: 'all', label: '全部' }, { id: 'failed', label: '未通过' },
  { id: 'passed', label: '通过' }, { id: 'unconfirmed', label: '待核对' }, { id: 'skipped', label: '已跳过' }]
const moduleId = ref(''), query = ref(''), page = ref(1), opened = ref<FormatCheckRow | null>(null)
const citation = ref<FormatRuleSource | null>(null)
const status = ref<FilterState>(props.model.counts.failed ? 'failed' : props.model.counts.unconfirmed ? 'unconfirmed' : 'all')
const moduleRows = computed(() => props.model.rows.filter(row => (!moduleId.value || row.moduleId === moduleId.value) && formatRowMatches(row, query.value)))
const statusCount = (value: FilterState) => moduleRows.value.filter(row => value === 'all' || row.state === value).length
const filteredRows = computed(() => moduleRows.value.filter(row => status.value === 'all' || row.state === status.value)
  .sort((a, b) => ({ failed: 0, unconfirmed: 1, skipped: 2, passed: 3 }[a.state] - { failed: 0, unconfirmed: 1, skipped: 2, passed: 3 }[b.state])))
const pageSize = 8
const pageRows = computed(() => filteredRows.value.slice((page.value - 1) * pageSize, page.value * pageSize))
const notices = computed(() => props.model.modules.filter(module => module.notice && (!moduleId.value || module.id === moduleId.value)))
watch([moduleId, query, status], () => { page.value = 1 })
function resetFilters() { moduleId.value = ''; query.value = ''; status.value = 'all'; page.value = 1 }
function emptyMessage(value: FormatCheckState) {
  return value === 'failed' ? '检测器标记未通过，但未返回具体说明。' : value === 'passed' ? '该检查项通过，未返回额外说明。'
    : value === 'skipped' ? '该检查项已跳过，不能按已通过处理。' : '该检查项未返回有效判定，请核对原报告。'
}
</script>

<style scoped>
.rule-source + .rule-source { margin-top: 14px; }
.rule-source strong, .rule-source small { display: block; line-height: 1.6; }
.rule-source small { color: #626e78; }
.rule-source blockquote { margin: 6px 0; border-left: 2px solid #75968a; padding-left: 10px; line-height: 1.7; }
.format-check-details { margin-top: 12px; border-top: 1px solid #e5e9ec; padding-top: 10px; container-type: inline-size; }
.detail-heading > small { width: 100%; font-size: 11px; color: #af955b; }
.detail-heading { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 10px; margin-bottom: 12px; }.detail-heading h3 { font-size: 15px; font-weight: 600; margin: 0; }.detail-heading > span { color: #8a949d; font-size: 11px; }.template-source { display: flex; gap: 7px; align-items: center; font-size: 11px; color: #919ba3; margin-bottom: 20px; }.template-source code { color: #738079; background: #f3f6f4; padding: 2px 5px; border-radius: 3px; }
.details-layout { display: grid; grid-template-columns: 145px minmax(0, 1fr); gap: 24px; margin-top: 20px; }.module-navigation { border-right: 1px solid #e8ecef; padding-right: 14px; }.module-navigation button { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 10px; width: 100%; min-height: 37px; border: 0; border-radius: 4px; background: transparent; color: #77818b; font-size: 12px; margin-bottom: 4px; text-align: left; }.module-navigation button.active { background: #f6edf0; color: #8b3547; }.module-navigation small { font-size: 10px; color: #9ba2a9; white-space: nowrap; }.module-navigation small.failed { color: #b26958; }.module-navigation small.unconfirmed { color: #ae8d4c; }.details-main { min-width: 0; }
.detail-toolbar { display: flex; gap: 8px; margin-bottom: 14px; }.detail-toolbar > .el-input { flex: 1; }.detail-toolbar > .el-button { margin-left: 0; }.mobile-module-select { display: none; }.status-filter { display: flex; flex-wrap: wrap; margin-bottom: 20px; gap: 6px 0; }.status-filter :deep(.el-radio-button__inner) { padding: 7px 9px; font-size: 11px; box-shadow: none; }.filter-count { margin-left: 3px; opacity: .65; font-variant-numeric: tabular-nums; }
.module-notices { padding: 12px; border-left: 2px solid #c7a666; background: #fcf9f1; margin-bottom: 16px; }.module-notices > div { display: flex; gap: 8px; align-items: flex-start; }.module-notices > div + div { margin-top: 12px; }.module-notices .el-icon { color: #b99b5b; margin-top: 3px; flex-shrink: 0; }.module-notices p { margin: 0; font-size: 12px; line-height: 1.7; overflow-wrap: anywhere; }.module-notices strong { display: block; color: #8f7b52; font-weight: 500; }.module-notices p > span { display: block; color: #9b8c6f; }
.check-list-header, .check-row { display: grid; grid-template-columns: minmax(95px, .75fr) 74px minmax(120px, 1.6fr) 30px; gap: 12px; align-items: start; }.check-list-header { font-size: 11px; padding: 10px 0; color: #a1a8ae; border-bottom: 1px solid #e6eaee; }.check-row { padding: 17px 0; border-bottom: 1px solid #edf0f2; }.check-label { min-width: 0; display: flex; flex-direction: column; gap: 6px; }.check-label strong { font-size: 12px; line-height: 1.7; font-weight: 500; color: #53606c; overflow-wrap: anywhere; }.check-label small { color: #a0a8af; font-size: 10px; }.check-state { display: inline-block; width: fit-content; font-size: 10px; line-height: 20px; padding: 0 7px; border-radius: 4px; white-space: nowrap; }.check-state.failed { color: #ad6253; background: #fbefea; }.check-state.passed { color: #5e8575; background: #edf5f0; }.check-state.unconfirmed { color: #a38b53; background: #fbf5e8; }.check-state.skipped { color: #9199a0; background: #f1f3f5; }.check-description { min-width: 0; }.check-description p { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; overflow-wrap: anywhere; margin: 0; font-size: 12px; color: #79848e; line-height: 1.8; }.check-description small { font-size: 10px; color: #a2a9af; display: block; margin-top: 6px; }.open-check { width: 30px; height: 26px; padding: 0; margin: 0; }.detail-pagination { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; margin-top: 17px; }.detail-pagination > span { font-size: 11px; color: #9ca5ae; }
.check-drawer-body { color: #56636d; }.check-drawer-body section { padding: 23px 0; border-bottom: 1px solid #e9edf0; }.check-drawer-body h4 { font-size: 13px; font-weight: 600; color: #45535f; margin: 0 0 16px; }.check-drawer-body h4 small { margin-left: 8px; font-size: 10px; font-weight: 400; color: #9ca6ae; }.check-drawer-body ol { padding-left: 22px; margin: 0; }.check-drawer-body li { padding-left: 4px; font-size: 13px; line-height: 1.9; overflow-wrap: anywhere; white-space: pre-wrap; }.check-drawer-body li + li { margin-top: 10px; }.check-drawer-body pre { margin: 8px 0; font-family: inherit; font-size: 13px; line-height: 1.9; white-space: pre-wrap; overflow-wrap: anywhere; }.missing-field { color: #9da6af; font-size: 12px; margin: 0; line-height: 1.8; }.drawer-source { margin-top: 24px; color: #9ca6ae; font-size: 11px; line-height: 1.8; }.drawer-source code { display: block; overflow-wrap: anywhere; }
@container (max-width: 700px) { .details-layout { grid-template-columns: 1fr; gap: 0; }.module-navigation { display: none; }.mobile-module-select { display: block; width: 130px; flex-shrink: 0; } }
@container (max-width: 420px) { .detail-toolbar { flex-wrap: wrap; }.mobile-module-select { width: 100%; flex-basis: 100%; }.check-list-header { display: none; }.check-row { grid-template-columns: minmax(0, 1fr) auto 30px; gap: 10px; }.check-state { grid-column: 2; grid-row: 1; }.open-check { grid-column: 3; grid-row: 1; }.check-description { grid-column: 1 / -1; grid-row: 2; }.check-description p { -webkit-line-clamp: 3; }.status-filter :deep(.el-radio-button__inner) { padding: 7px; }.detail-heading { align-items: flex-start; flex-direction: column; } }
.module-notices summary { cursor: pointer; color: #705624; font-size: 13px; }
.module-notices[open] summary { margin-bottom: 8px; }
.detail-heading { margin-bottom: 4px; gap: 4px 8px; }
.detail-heading > span { color: #5f6c73; font-size: 12px; }
.template-source { margin-bottom: 7px; color: #637078; }
.details-layout { margin-top: 8px; gap: 16px; }
.module-navigation button { cursor: pointer; color: #53616d; padding-block: 7px; min-height: 34px; }
.module-navigation button:hover:not(.active) { background: #f4f6f8; }
.module-navigation small { color: #65737e; }
.detail-toolbar { margin-bottom: 6px; }
.result-filters { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 4px 12px; margin-bottom: 6px; }
.status-filter, .detail-pagination { margin: 0; }
.module-notices { padding: 6px 9px; margin-bottom: 6px; }
.check-list-header { color: #66727c; padding-block: 8px; }
.check-row { padding-block: 11px; }
.check-label { gap: 3px; }
.check-label small, .check-description small { color: #626e78; }
.check-description p { color: #52616e; }
.check-description small { margin-top: 2px; }
</style>

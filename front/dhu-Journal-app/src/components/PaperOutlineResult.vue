<template>
  <section class="outline-result" aria-label="本地写作提纲">
    <header class="outline-heading"><h3>本地写作提纲</h3>
      <div class="outline-actions"><el-button :icon="Download" size="small" @click="downloadWritingOutline(outline)">下载提纲</el-button>
        <el-button v-if="adopted.length" :icon="Download" size="small" type="primary" plain @click="downloadWritingOutline(outline, adopted)">下载含建议版</el-button>
      </div>
    </header>
    <p class="outline-topic"><strong>{{ outline.subject }}</strong><span>{{ researchOutcomeLabels[outline.outcome_type] }}</span></p>
    <p class="outline-note">参考章节只用于借鉴组织方式；材料和结论以你的研究为准。</p>
    <PaperOutlineRefinement v-model:adopted="adopted" :outline="outline" @source="emit('source', $event)" />
    <ol class="outline-chapters">
      <li v-for="chapter in outline.chapters" :key="chapter.kind">
        <h4>{{ chapter.title }}</h4>
        <ul><li v-for="point in chapter.points" :key="point">{{ point }}</li></ul>
        <p class="outline-note"><strong>待准备材料：</strong>{{ chapter.materials.join('；') }}</p>
        <div v-if="adoptedFor(chapter.kind).length" class="outline-adopted">
          <h5>已选用的写法建议</h5>
          <ul><li v-for="item in adoptedFor(chapter.kind)" :key="outlineSuggestionKey(item)">
            <span>{{ item.text }}</span>
            <div class="outline-sources">
              <el-button text :icon="View" @click="emit('source', item.citation_id)">{{ sourceLocation(item.citation_id) || '核对原文' }}</el-button>
              <el-tooltip content="撤回建议"><el-button text :icon="Close" :aria-label="`撤回建议：${item.text}`" @click="revoke(item)" /></el-tooltip>
            </div>
          </li></ul>
        </div>
        <div v-if="chapter.citation_ids.length" class="outline-sources"><span>章节参考</span>
          <el-button v-for="row in sourcesFor(chapter.citation_ids)" :key="row.citation_id" text :icon="View" @click="emit('source', row.citation_id)">{{ row.title }} · {{ row.location }}</el-button>
        </div>
        <span v-else class="outline-note">通用建议，无关联参考章节</span>
      </li>
    </ol>
    <div v-if="outline.unassigned_ids.length" class="outline-sources"><span>仅作写法对照</span>
      <el-button v-for="row in sourcesFor(outline.unassigned_ids)" :key="row.citation_id" text :icon="View" @click="emit('source', row.citation_id)">{{ row.title }} · {{ row.location }}</el-button>
    </div>
  </section>
</template>

<script setup lang="ts">
import { Close, Download, View } from '@element-plus/icons-vue'
import type { OutlineSuggestion, PaperWritingOutline } from '@/api/paperReferenceService'
import { downloadWritingOutline, outlineSuggestionKey } from '@/api/writingAdviceUi'
import { researchOutcomeLabels } from '@/api/writingRequirementsService'
import PaperOutlineRefinement from './PaperOutlineRefinement.vue'

const props = defineProps<{ outline: PaperWritingOutline }>()
const emit = defineEmits<{ source: [id: string] }>()
const adopted = defineModel<OutlineSuggestion[]>('adopted', { required: true })
function adoptedFor(kind: string) { return adopted.value.filter(row => row.chapter === kind) }
function sourceLocation(id: string) { return props.outline.sources.find(row => row.citation_id === id)?.location }
function revoke(item: OutlineSuggestion) { adopted.value = adopted.value.filter(row => outlineSuggestionKey(row) !== outlineSuggestionKey(item)) }
function sourcesFor(ids: string[]) { return props.outline.sources.filter(row => ids.includes(row.citation_id)) }
</script>

<style scoped>
.outline-result { border-top: 1px solid #dce7e9; padding-top: 12px; min-width: 0; scroll-margin-block: 12px; }
.outline-heading, .outline-topic, .outline-sources, .outline-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 5px 10px; }
.outline-actions .el-button { margin: 0; }
.outline-heading { justify-content: space-between; }
.outline-heading h3 { margin: 0; font-size: 17px; }
.outline-topic, .outline-note { margin: 5px 0; }
.outline-topic span, .outline-note, .outline-sources > span { color: #526770; }
.outline-chapters { padding-inline-start: 22px; }
.outline-chapters > li { padding: 7px 0 9px; border-bottom: 1px solid #edf1f3; }
.outline-chapters h4 { margin: 0 0 4px; font-size: 15px; }
.outline-chapters ul { padding-inline-start: 20px; }
.outline-adopted h5 { margin: 8px 0 4px; color: #36594f; font-size: 14px; }
.outline-adopted ul { margin: 0 0 5px; }
.outline-adopted li { padding-bottom: 4px; overflow-wrap: anywhere; }
.outline-sources .el-button { max-width: 100%; height: auto; margin: 0; white-space: normal; text-align: left; line-height: 1.5; }
</style>

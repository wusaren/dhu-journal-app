<template>
  <section class="reviewed-reference" aria-label="本地论文核对">
    <h4 v-if="!compact">参考论文</h4>
    <ReferencePaperRow :title="reference.title" :resource-id="reference.resource_id" :sha256="reference.sha256" :citation-id="firstSource" :show-actions="structure" @structure="guideOpen = true">
      <template #scope><el-tag v-if="!structure || reference.status !== 'direct'" :type="reference.status === 'direct' ? 'success' : 'warning'" effect="plain">{{ reference.status === 'direct' ? '直接参考' : '仅可借鉴' }}</el-tag></template>
    </ReferencePaperRow>
    <div v-if="reference.work_sections?.length" class="work-sections">
      <strong>与研究内容对应的章节</strong>
      <ul>
        <li v-for="row in reference.work_sections" :key="row.citation_id">
          <div><span>{{ row.aspect }} · {{ row.title }}</span><small>{{ workReadingNote(row.aspect) }}</small></div>
          <small v-if="structure">{{ row.location }}</small>
          <el-button v-else text :icon="View" @click="showExcerpt(row.citation_id)">{{ row.location }}</el-button>
        </li>
      </ul>
    </div>
    <el-button v-if="!structure && firstSource" text :icon="View" @click="showExcerpt(firstSource)">查看出处</el-button>
    <PaperWritingGuide v-if="guideOpen" v-model="guideOpen" :target="target" title="论文结构" read-only />
    <KnowledgeExcerpt v-model="excerptOpen" :citation-id="excerptId" :expected-sha256="reference.sha256" :expected-resource-id="reference.resource_id" />
  </section>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { View } from '@element-plus/icons-vue'
import { workReadingNote } from '@/api/writingAdviceUi'
import type { ReviewedWritingReference, WritingFields } from '@/api/writingRequirementsService'
import type { WritingGuideTarget } from '@/api/paperReferenceService'
import PaperWritingGuide from './PaperWritingGuide.vue'
import ReferencePaperRow from './ReferencePaperRow.vue'
import KnowledgeExcerpt from './KnowledgeExcerpt.vue'

const props = defineProps<{ reference: ReviewedWritingReference; compact?: boolean; structure?: boolean; fields?: WritingFields }>()
const guideOpen = ref(false)
const target = computed<WritingGuideTarget>(() => ({
  resource_id: props.reference.resource_id, sha256: props.reference.sha256, evidence_status: props.reference.status,
  outcome_type: props.fields?.outcome_type,
}))
const firstSource = computed(() => props.reference.checks.find(row => row.status === 'supported' && row.citation_id)?.citation_id)
const excerptOpen = ref(false), excerptId = ref('')
function showExcerpt(id: string) { excerptId.value = id; excerptOpen.value = true }
</script>

<style scoped>
.reviewed-reference { min-width: 0; border-block: 1px solid #e5ebed; padding-block: 12px; margin-block: 12px; overflow-wrap: anywhere; }
.reviewed-reference h4 { font-size: 15px; margin: 0 0 8px; }
li { display: flex; align-items: center; flex-wrap: wrap; justify-content: space-between; gap: 4px 10px; }
li > div { flex: 1 1 220px; min-width: 0; }
.reviewed-reference p, small { color: #556971; font-size: 13px; line-height: 1.6; }
ul { margin: 0; padding: 0; list-style: none; }
li { border-top: 1px solid #edf0f2; padding-block: 5px; }
small { display: block; }
.work-sections { margin-top: 10px; }
.work-sections > strong { display: block; margin-bottom: 4px; color: #34544d; font-size: 14px; }
</style>

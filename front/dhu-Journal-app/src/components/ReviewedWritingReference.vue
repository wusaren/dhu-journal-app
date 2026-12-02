<template>
  <section class="reviewed-reference" aria-label="本地论文核对">
    <h4 v-if="!compact">本地论文核对</h4>
    <div class="reference-title">
      <strong>{{ reference.title }}</strong>
      <el-tag :type="reference.status === 'direct' ? 'success' : 'warning'" effect="plain">{{ reference.status === 'direct' ? '直接参考' : '仅可借鉴' }}</el-tag>
    </div>
    <div v-if="reference.work_sections?.length" class="work-sections">
      <strong>与你已完成工作对应的章节</strong>
      <ul>
        <li v-for="row in reference.work_sections" :key="row.citation_id">
          <div><span>{{ row.aspect }} · {{ row.title }}</span><small>{{ workReadingNote(row.aspect) }}</small></div>
          <el-button text :icon="View" @click="showExcerpt(row.citation_id)">{{ row.location }}</el-button>
        </li>
      </ul>
    </div>
    <p>{{ evidenceDecisionLabels[reference.reason] }}</p>
    <ul>
      <li v-for="(item, index) in reference.checks" :key="index">
        <div><span>{{ evidenceModeLabels[item.mode] }} · {{ item.condition }}</span><small>{{ evidenceCheckLabel(item) }}<template v-if="item.matched_term"> · 命中词：{{ item.matched_term }}</template></small></div>
        <el-button v-if="item.citation_id" text :icon="View" @click="showExcerpt(item.citation_id)">查看出处</el-button>
      </li>
    </ul>
    <slot />
    <KnowledgeExcerpt v-model="excerptOpen" :citation-id="excerptId" :expected-sha256="reference.sha256" :expected-resource-id="reference.resource_id" />
  </section>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { View } from '@element-plus/icons-vue'
import { evidenceCheckLabel, evidenceDecisionLabels, evidenceModeLabels, workReadingNote } from '@/api/writingAdviceUi'
import type { ReviewedWritingReference } from '@/api/writingRequirementsService'
import KnowledgeExcerpt from './KnowledgeExcerpt.vue'

defineProps<{ reference: ReviewedWritingReference; compact?: boolean }>()
const excerptOpen = ref(false), excerptId = ref('')
function showExcerpt(id: string) { excerptId.value = id; excerptOpen.value = true }
</script>

<style scoped>
.reviewed-reference { min-width: 0; border-block: 1px solid #e5ebed; padding-block: 12px; margin-block: 12px; overflow-wrap: anywhere; }
.reviewed-reference h4 { font-size: 15px; margin: 0 0 8px; }
.reference-title, li { display: flex; align-items: center; flex-wrap: wrap; justify-content: space-between; gap: 4px 10px; }
.reference-title strong, li > div { flex: 1 1 220px; min-width: 0; }
.reviewed-reference p, small { color: #556971; font-size: 13px; line-height: 1.6; }
ul { margin: 0; padding: 0; list-style: none; }
li { border-top: 1px solid #edf0f2; padding-block: 5px; }
small { display: block; }
.work-sections { margin-top: 10px; }
.work-sections > strong { display: block; margin-bottom: 4px; color: #34544d; font-size: 14px; }
</style>

<template>
  <section class="automatic-references" aria-label="参照论文">
    <h4>参考论文 · {{ references.papers.length }} 篇</h4>
    <p v-if="references.status === 'no_match'">按本次需求核对后，没有找到足够的正文依据来推荐论文。</p>
    <p v-else-if="references.status === 'unavailable'">本地论文检索暂不可用，未附上未经核对的论文。</p>
    <p v-else>系统按原文筛选论文。结果中关联的摘录可回看出处。</p>
    <ReviewedWritingReference v-for="paper in references.papers" :key="paper.resource_id" :reference="paper" compact>
      <el-tag v-if="usedPaperIds?.includes(paper.resource_id)" type="success" effect="plain">已用于写作建议</el-tag>
      <el-tag v-else-if="usedPaperIds" type="info" effect="plain">供补充参考</el-tag>
      <el-button text :icon="Reading" @click="showGuide(paper)">写法参考</el-button>
    </ReviewedWritingReference>
    <PaperWritingGuide v-model="guideOpen" :target="target" />
  </section>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { Reading } from '@element-plus/icons-vue'
import type { AutomaticWritingReferences, ReviewedWritingReference as LocalReference, WritingFields } from '@/api/writingRequirementsService'
import type { WritingGuideTarget } from '@/api/paperReferenceService'
import ReviewedWritingReference from './ReviewedWritingReference.vue'
import PaperWritingGuide from './PaperWritingGuide.vue'

const props = defineProps<{ references: AutomaticWritingReferences; fields?: WritingFields; usedPaperIds?: string[] }>()
const guideOpen = ref(false), target = ref<WritingGuideTarget | null>(null)
function showGuide(paper: LocalReference) {
  const fields = props.fields
  const subject = fields?.title.trim() || fields?.direction.trim()
  target.value = { resource_id: paper.resource_id, sha256: paper.sha256, evidence_status: paper.status,
    outcome_type: fields?.outcome_type, outline_subject: subject, section_focus: fields?.direction.trim() || undefined }
  guideOpen.value = true
}
</script>

<style scoped>
.automatic-references { min-width: 0; border-top: 1px solid #e5ebed; padding-top: 14px; margin-top: 20px; }
h4 { font-size: 16px; margin: 0 0 8px; }
p { color: #556971; font-size: 14px; line-height: 1.65; margin: 0 0 10px; }
</style>

<template>
  <section class="automatic-references" aria-label="参照论文">
    <h4>参考论文 · {{ references.papers.length }} 篇</h4>
    <p v-if="references.status === 'no_match'">按本次需求核对后，没有找到足够的正文依据来推荐论文。</p>
    <p v-else-if="references.status === 'unavailable'">本地论文检索暂不可用，未附上未经核对的论文。</p>
    <ReviewedWritingReference v-for="paper in references.papers" :key="paper.resource_id" :reference="paper" :fields="fields" structure compact />
  </section>
</template>

<script setup lang="ts">
import type { AutomaticWritingReferences, WritingFields } from '@/api/writingRequirementsService'
import ReviewedWritingReference from './ReviewedWritingReference.vue'

defineProps<{ references: AutomaticWritingReferences; fields?: WritingFields }>()
</script>

<style scoped>
.automatic-references { min-width: 0; border-top: 1px solid #e5ebed; padding-top: 14px; margin-top: 20px; }
h4 { font-size: 16px; margin: 0 0 8px; }
p { color: #556971; font-size: 14px; line-height: 1.65; margin: 0 0 10px; }
</style>

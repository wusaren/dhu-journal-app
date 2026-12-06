<template>
  <div class="reference-title">
    <span class="paper-title">{{ title }}</span>
    <div class="reference-actions">
      <slot name="scope" />
      <template v-if="showActions">
        <el-button text :icon="Reading" @click="emit('structure')">查看论文结构</el-button>
        <PaperOriginalActions icons-only :resource-id="resourceId" :title="title" :expected-sha256="sha256" :citation-id="citationId" />
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import { Reading } from '@element-plus/icons-vue'
import PaperOriginalActions from './PaperOriginalActions.vue'
defineProps<{ title: string; resourceId: string; sha256?: string; citationId?: string; showActions?: boolean }>()
const emit = defineEmits<{ structure: [] }>()
</script>

<style scoped>
.reference-title { display:flex; flex-wrap:wrap; align-items:center; gap:4px 14px; }
.paper-title { flex:1 1 215px; min-width:0; overflow-wrap:anywhere; font-size:15px; font-weight:400; line-height:1.55; }
.reference-actions { display:flex; flex-wrap:wrap; align-items:center; gap:3px 6px; max-width:100%; }
</style>

<template>
  <span class="paper-original-actions">
    <small v-if="notice" role="status">{{ notice }}</small>
    <template v-else-if="digest && current">
      <template v-if="current.reference_pdf?.downloadable === false">
        <el-tooltip content="预览摘录" :disabled="!iconsOnly"><el-button text :circle="iconsOnly" :icon="Reading" :aria-label="'预览摘录：' + title" @click="showExcerpt = true"><template v-if="!iconsOnly">预览摘录</template></el-button></el-tooltip>
        <small>原件未开放下载</small>
      </template>
      <template v-else>
        <el-tooltip content="预览 PDF" :disabled="!iconsOnly" :show-after="300">
          <el-button text :circle="iconsOnly" tag="a" :href="url('inline')" target="_blank" rel="noopener noreferrer" :icon="View" :aria-label="'预览 PDF：' + title"><template v-if="!iconsOnly">预览 PDF</template></el-button>
        </el-tooltip>
        <el-tooltip content="下载 PDF" :disabled="!iconsOnly" :show-after="300">
          <el-button text :circle="iconsOnly" tag="a" :href="url()" :icon="Download" :aria-label="'下载 PDF：' + title"><template v-if="!iconsOnly">下载 PDF</template></el-button>
        </el-tooltip>
      </template>
      <KnowledgeExcerpt v-if="showExcerpt && citationId" v-model="showExcerpt" :citation-id="citationId" :expected-resource-id="resourceId" :expected-sha256="digest" />
      <PaperWritingGuide v-else-if="showExcerpt" v-model="showExcerpt" :target="{resource_id: resourceId, sha256: digest}" title="论文目录与摘录" read-only />
    </template>
  </span>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Download, Reading, View } from '@element-plus/icons-vue'
import { knowledgeService, type KnowledgeResource } from '@/api/knowledgeService'
import KnowledgeExcerpt from './KnowledgeExcerpt.vue'
import PaperWritingGuide from './PaperWritingGuide.vue'

const props = defineProps<{ resourceId: string; title: string; resource?: KnowledgeResource; expectedSha256?: string; citationId?: string; iconsOnly?: boolean }>()
const loaded = ref<KnowledgeResource>(), failed = ref(false), showExcerpt = ref(false)
const current = computed(() => props.resource || loaded.value)
const digest = computed(() => current.value?.reference_pdf?.sha256 ||
  (current.value?.file_type === 'PDF' ? current.value.sha256 : undefined))
const notice = computed(() => failed.value ? '无法读取原件信息' : !current.value ? '正在核对原件…' :
  !digest.value ? '未收录 PDF 原件' : props.expectedSha256 && digest.value !== props.expectedSha256 ? '收录版本已变更' : '')
const url = (display?: 'inline') => knowledgeService.downloadUrl(props.resourceId, digest.value, current.value?.reference_pdf ? 'PDF' : undefined, display)

watch(() => [props.resourceId, props.resource, props.expectedSha256] as const, async ([id, resource], _, onCleanup) => {
  let active = true
  onCleanup(() => { active = false })
  loaded.value = undefined; failed.value = false; showExcerpt.value = false
  if (resource) return
  try {
    const response = await knowledgeService.preview(id, { limit: 1 })
    if (!active) return
    if (!response.success || response.data?.resource.id !== id) failed.value = true
    else loaded.value = response.data.resource
  } catch { if (active) failed.value = true }
}, { immediate: true })
</script>

<style scoped>
.paper-original-actions { display: inline-flex; align-items: center; gap: 3px 6px; flex-wrap: wrap; }
.paper-original-actions :deep(.el-button) { margin: 0; padding-inline: 6px; }
small { color: #69747b; }
</style>

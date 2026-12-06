<template>
  <el-drawer v-model="visible" :title="detail?.content_kind === 'paper_reference' ? '论文原文片段' : '规范条款'" size="min(680px, 100vw)" append-to-body>
    <div v-loading="loading" class="excerpt-body">
      <el-alert v-if="error" :title="error" type="error" :closable="false" />
      <el-button v-if="error" text :icon="Refresh" :disabled="loading" @click="load">重新读取条款</el-button>
      <template v-if="detail">
        <h3>{{ detail.title }}</h3>
        <dl><div><dt>章节</dt><dd>{{ detail.section }}</dd></div><div><dt>来源</dt><dd>{{ detail.source }}</dd></div><div><dt>版本</dt><dd>{{ detail.version }}</dd></div></dl>
        <pre>{{ detail.excerpt }}</pre>
        <footer><code>[{{ detail.citation_id }}]</code><small v-if="detail.downloadable === false">原件未开放下载</small><el-button v-else :icon="Download" @click="download">下载原件</el-button></footer>
      </template>
    </div>
  </el-drawer>
</template>

<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { Download, Refresh } from '@element-plus/icons-vue'
import { knowledgeService, type KnowledgeExcerpt } from '@/api/knowledgeService'

const props = defineProps<{ modelValue: boolean; citationId: string; expectedSha256?: string; expectedResourceId?: string }>()
const emit = defineEmits<{ (event: 'update:modelValue', value: boolean): void }>()
const visible = computed({ get: () => props.modelValue, set: value => emit('update:modelValue', value) })
const detail = ref<KnowledgeExcerpt | null>(null), loading = ref(false), error = ref('')
let sequence = 0
async function load() {
  const current = ++sequence
  detail.value = null; error.value = ''; loading.value = true
  const id = props.citationId, expected = props.expectedSha256, resource = props.expectedResourceId
  if (!props.modelValue) { loading.value = false; return }
  try {
    const response = await knowledgeService.excerpt(id, expected)
    if (!response.success) throw new Error(response.message || '原条款不可用或版本已变化，不会替换为其他来源。')
    if (!response.data || response.data.citation_id !== id || (expected && response.data.sha256 !== expected) || (resource && response.data.resource_id !== resource))
      throw new Error('原条款不可用或版本已变化，不会替换为其他来源。')
    if (current === sequence) detail.value = response.data
  } catch (failure: any) { if (current === sequence) error.value = failure.message || '条款不存在或版本已更新' }
  finally { if (current === sequence) loading.value = false }
}
watch(() => [props.modelValue, props.citationId, props.expectedSha256, props.expectedResourceId], load, { immediate: true })
onUnmounted(() => { sequence++ })
const download = () => {
  if (detail.value) window.open(knowledgeService.downloadUrl(detail.value.resource_id, detail.value.sha256, detail.value.file_type), '_blank', 'noopener,noreferrer')
}
</script>

<style scoped>
.excerpt-body { min-height: 180px; color: #303133; }
h3 { font-size: 18px; line-height: 1.6; margin: 0 0 18px; overflow-wrap: anywhere; }
dl { margin: 0; font-size: 13px; }
dl > div { display: grid; grid-template-columns: 65px minmax(0, 1fr); gap: 12px; padding: 6px 0; }
dt { color: #909399; } dd { margin: 0; overflow-wrap: anywhere; }
pre { white-space: pre-wrap; overflow-wrap: anywhere; font-family: inherit; font-size: 14px; line-height: 1.9; margin: 20px 0; }
footer { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px; }
code { color: #909399; font-size: 11px; }
</style>

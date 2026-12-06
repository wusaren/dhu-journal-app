<template>
  <section v-if="paper && modelValue" aria-label="当前参考论文" class="paper-preview-frame">
    <header><el-button text :icon="ArrowLeft" @click="close">返回资料列表</el-button>
      <el-button :icon="ChatDotRound" @click="$emit('ask')">询问这篇论文</el-button></header>
    <h2>{{ title }}</h2>
    <slot />
  </section>
  <el-drawer v-else-if="!paper" :model-value="modelValue" :title="title" size="min(740px, 100vw)" append-to-body
    :before-close="beforeClose" @update:model-value="$emit('update:modelValue', $event)" @closed="$emit('closed')"><slot /></el-drawer>
</template>
<script setup lang="ts">
import { ArrowLeft, ChatDotRound } from '@element-plus/icons-vue'
const props = defineProps<{ modelValue: boolean; paper: boolean; title: string; beforeClose: (done: () => void) => void }>()
const emit = defineEmits<{ 'update:modelValue': [value:boolean]; closed: []; ask: [] }>()
function close() { props.beforeClose(() => { emit('update:modelValue', false); emit('closed') }) }
</script>
<style scoped>
.paper-preview-frame { min-width: 0; }
.paper-preview-frame header { display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap; }
.paper-preview-frame h2 { font-size:20px; line-height:1.55; margin:16px 0; overflow-wrap:anywhere; }
</style>

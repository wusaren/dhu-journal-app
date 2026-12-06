<template>
  <section class="workspace-hint" aria-label="当前页面提示">
    <button class="context-toggle" type="button" :aria-expanded="expanded" aria-controls="assistant-context-detail" @click="expanded = !expanded">
      <el-icon aria-hidden="true"><Connection /></el-icon>
      <strong>{{ hint.snapshot.area }}</strong>
      <span class="phase">{{ hint.snapshot.phase }}</span>
      <el-icon aria-hidden="true" :class="{ expanded }"><ArrowDown /></el-icon>
    </button>
    <div class="context-summary" aria-live="polite" aria-atomic="true">
      <span v-if="hint.snapshot.paper" :class="{ clipped: !expanded }" :title="hint.snapshot.paper">页面论文：{{ hint.snapshot.paper }}</span>
      <span v-if="!bound && selection" :class="{ clipped: !expanded }" :title="selection">{{ selection }}</span>
    </div>
    <div v-show="expanded" id="assistant-context-detail" class="context-detail">
      <p v-if="bound && selection">{{ selection }}</p>
      <p>{{ hint.message }}</p>
    </div>
    <div v-if="bound || hint.command" class="context-commands">
      <el-button v-if="hint.snapshot.knowledge_paper" text :icon="View" :disabled="disabled"
        @click="emit('ask', '这篇论文的章节是怎么安排的？')">查看本篇章节安排</el-button>
      <el-button v-if="hint.snapshot.batch_result_id" text :icon="View" :disabled="disabled"
        @click="emit('ask', '哪几篇没达到阈值，具体是哪些项没通过？')">查看未达标论文与原因</el-button>
      <el-button v-if="hint.snapshot.advice_id" text :icon="View" :disabled="disabled"
        @click="emit('ask', '这份写作建议实际引用了哪些论文？')">查看本版引用</el-button>
      <el-button v-if="hint.snapshot.report_run" text :icon="View" :disabled="disabled"
        @click="emit('ask', hint.snapshot.report_run.endsWith('-structure') ? '这份报告的参照论文分别能参考什么？' : '这次有哪些问题？')">{{ hint.snapshot.report_run.endsWith('-structure') ? '解释本轮参照依据' : '查看本轮问题' }}</el-button>
      <el-button v-if="hint.command" text :icon="ArrowRight" :disabled="disabled" @click="hint.command.run()">{{ hint.command.label }}</el-button>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { ArrowDown, ArrowRight, Connection, View } from '@element-plus/icons-vue'
import type { WorkspaceHint } from '@/composables/usePageAssistant'
const props = defineProps<{ hint: WorkspaceHint; disabled: boolean }>()
const emit = defineEmits<{ ask: [question: string] }>()
const expanded = ref(false)
const selection = computed(() => props.hint.snapshot.selection.join(' · '))
const bound = computed(() => !!(props.hint.snapshot.advice_id || props.hint.snapshot.report_run || props.hint.snapshot.batch_result_id || props.hint.snapshot.knowledge_paper))
</script>

<style scoped>
.workspace-hint { flex: 0 1 auto; min-height: 32px; max-height: 26%; overflow: auto; padding: 4px 14px 6px; border-bottom: 1px solid #dce5e2; background: #f3f7f5; color: #344e47; font-size: 13px; }
.context-toggle { display: grid; grid-template-columns: auto auto minmax(0, 1fr) auto; align-items: center; gap: 7px; width: 100%; min-height: 30px; padding: 0; border: none; background: transparent; color: inherit; font: inherit; cursor: pointer; text-align: left; }
.phase { text-align: right; color: #4e6a60; overflow-wrap: anywhere; }
.expanded { transform: rotate(180deg); }
.context-summary, .context-detail { line-height: 1.5; overflow-wrap: anywhere; }
.context-summary > span { display: block; }
.clipped { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.context-detail p { margin: 4px 0; }
.context-commands { display: flex; flex-wrap: wrap; gap: 2px 8px; }
.context-commands .el-button { height: auto; min-height: 26px; margin: 0; padding: 2px 0; color: #733d4b; white-space: normal; text-align: left; }
.context-toggle:focus-visible { outline: 2px solid #804656; outline-offset: -2px; }
</style>

<template>
  <section class="evidence-results" aria-label="核对结果">
    <header class="results-heading"><h3>核对结果</h3><div class="result-tags">
      <el-tag type="info" effect="plain">{{ result.retrieval_mode === 'local_hybrid' ? '本地语义 + 关键词' : '本地关键词' }}</el-tag>
      <el-tag :type="tags[result.status]" effect="plain">{{ result.status === 'no_match' ? '未找到' : evidenceCandidateLabels[result.status] }}</el-tag>
      <slot name="actions" />
    </div></header>
    <p v-if="!result.candidates.length" class="notice">本次未检索到可核对的归档论文。</p>
    <p v-else-if="result.status === 'no_match'" class="notice">本次检索到的候选论文均未达到推荐条件。</p>
    <p v-if="result.recall_terms_limited" class="notice">召回使用部分核对词；逐项核对仍包含全部已确认条件。</p>
    <p v-if="result.fallback_reason && result.fallback_reason !== 'disabled'" class="notice">本地语义索引未就绪，本次使用关键词。</p>
    <el-radio-group v-if="comparison" v-model="resultView" class="result-view" size="small" aria-label="核对结果视图">
      <el-radio-button value="comparison">按条件对比</el-radio-button><el-radio-button value="papers">逐篇查看</el-radio-button>
    </el-radio-group>
    <WritingEvidenceComparison v-if="resultView === 'comparison' && comparison" :papers="result.candidates" :rows="comparison"
      :can-advise="!!canAdvise" :can-guide="canGuide" :busy="!!disabled" @source="(paper, id) => emit('source', paper, id)" @advice="emit('advice', $event)" @guide="emit('guide', $event)" />
    <template v-else>
      <div v-for="paper in result.candidates" :key="paper.resource_id" class="evidence-paper">
        <div class="evidence-paper-title"><strong>{{ paper.title }}</strong><div class="result-tags">
          <el-tag v-if="paper.recall_source === 'semantic'" type="info" size="small" effect="plain">语义候选</el-tag>
          <el-tag :type="tags[paper.status]" size="small" effect="plain">{{ evidenceCandidateLabels[paper.status] }}</el-tag>
        </div></div>
        <p v-if="paper.reason" class="notice">{{ decisionLabels[paper.reason] }}</p>
        <p v-else-if="paper.unlinked_required" class="notice">必需条件分别有命中，但未找到能把它们关联起来的原文。</p>
        <ul class="evidence-checks"><li v-for="(item, index) in paper.checks" :key="index">
          <div><span>{{ modes[item.mode] }} · {{ item.condition }}</span><small>{{ checkLabel(item) }}<template v-if="item.matched_term"> · 命中词：{{ item.matched_term }}</template></small></div>
          <el-button v-if="item.citation_id" text :icon="View" @click="emit('source', paper, item.citation_id)">{{ item.section || '查看原文' }}</el-button>
        </li></ul>
        <div v-if="canGuide || (paper.advice_token && canAdvise)" class="reference-actions">
          <el-button v-if="canGuide" :icon="Reading" :disabled="disabled" :aria-label="`查看${paper.title}的写法参考`" @click="emit('guide', paper)">写法参考</el-button>
          <el-button v-if="paper.advice_token && canAdvise" :icon="MagicStick" :disabled="disabled" @click="emit('advice', paper.advice_token)">结合此论文生成建议</el-button>
        </div>
      </div>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { MagicStick, Reading, View } from '@element-plus/icons-vue'
import type { EvidenceCandidate, WritingEvidenceResult } from '@/api/writingRequirementsService'
import { compareEvidenceConditions, evidenceCandidateLabels, evidenceCandidateTags as tags, evidenceCheckLabel as checkLabel,
  evidenceDecisionLabels as decisionLabels, evidenceModeLabels as modes } from '@/api/writingAdviceUi'
import WritingEvidenceComparison from './WritingEvidenceComparison.vue'

const props = defineProps<{ result: WritingEvidenceResult; canAdvise?: boolean; canGuide?: boolean; disabled?: boolean }>()
const emit = defineEmits<{ source: [paper: EvidenceCandidate, citationId: string]; advice: [token: string]; guide: [paper: EvidenceCandidate] }>()
const resultView = ref<'comparison' | 'papers'>('comparison')
const comparison = computed(() => compareEvidenceConditions(props.result.candidates))
</script>

<style scoped>
.evidence-results { min-width: 0; border-top: 1px solid #d8e2e8; padding-top: 10px; }
.results-heading, .result-tags, .evidence-paper-title { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.results-heading, .evidence-paper-title { justify-content: space-between; }
.results-heading h3 { margin: 0; color: #293b43; font-size: 16px; }
.result-tags { gap: 5px; }
.result-tags .el-button { margin: 0; }
.notice, .evidence-checks small { color: #556971; }
.notice { line-height: 1.6; margin-block: 8px; }
.result-view { margin-block: 8px 2px; }
.evidence-paper { border-bottom: 1px solid #e4e9ec; padding-block: 9px; }
.evidence-paper-title strong { flex: 1 1 220px; min-width: 0; overflow-wrap: anywhere; }
.evidence-checks { list-style: none; padding: 0; margin: 7px 0 0; }
.evidence-checks li { border-top: 1px solid #f0f3f5; padding-block: 5px; }
.evidence-checks li div { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 4px 10px; overflow-wrap: anywhere; }
.evidence-checks .el-button { height: auto; padding: 4px 0; max-width: 100%; white-space: normal; text-align: left; overflow-wrap: anywhere; }
.reference-actions { display: flex; flex-wrap: wrap; gap: 8px; }
.reference-actions .el-button { margin: 0; }
</style>

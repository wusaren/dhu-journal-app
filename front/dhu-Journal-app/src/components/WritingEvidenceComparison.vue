<template>
  <div class="comparison-scroll" role="region" aria-label="候选论文条件对照" tabindex="0">
    <table :style="{ '--paper-count': papers.length }">
      <colgroup><col class="condition-column" /><col v-for="paper in papers" :key="paper.resource_id" /></colgroup>
      <thead>
        <tr>
          <th scope="col" class="condition">核对条件</th>
          <th v-for="paper in papers" :key="paper.resource_id" scope="col">
            <strong class="paper-title">{{ paper.title }}</strong>
            <el-tag :type="evidenceCandidateTags[paper.status]" size="small" effect="plain">{{ evidenceCandidateLabels[paper.status] }}</el-tag>
            <small v-if="paper.reason">{{ evidenceDecisionLabels[paper.reason] }}</small>
            <el-button v-if="canGuide" text size="small" :icon="Reading" :disabled="busy"
              :aria-label="`查看${paper.title}的写法参考`" @click="emit('guide', paper)">写法参考</el-button>
          </th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="(row, index) in rows" :key="index">
          <th scope="row" class="condition"><small>{{ index + 1 }} · {{ evidenceModeLabels[row.mode] }}</small>{{ row.condition }}</th>
          <td v-for="{ paper, check } in row.cells" :key="paper.resource_id">
            <span class="check-status" :data-status="check.status">{{ evidenceCheckLabel(check) }}</span>
            <small v-if="check.matched_term">命中词：{{ check.matched_term }}</small>
            <el-button v-if="check.citation_id" text size="small" :icon="View"
              :aria-label="`查看${paper.title}中「${row.condition}」的出处`"
              @click="emit('source', paper, check.citation_id)">查看出处</el-button>
          </td>
        </tr>
      </tbody>
      <tfoot v-if="canAdvise && papers.some(paper => paper.advice_token)">
        <tr>
          <th scope="row" class="condition">写作建议</th>
          <td v-for="paper in papers" :key="paper.resource_id">
            <el-button v-if="paper.advice_token" size="small" :icon="MagicStick" :disabled="busy"
              :aria-label="`结合${paper.title}生成建议`" @click="emit('advice', paper.advice_token)">结合此论文</el-button>
          </td>
        </tr>
      </tfoot>
    </table>
  </div>
</template>

<script setup lang="ts">
import { MagicStick, Reading, View } from '@element-plus/icons-vue'
import type { EvidenceCandidate } from '@/api/writingRequirementsService'
import { evidenceCandidateLabels, evidenceCandidateTags, evidenceCheckLabel, evidenceDecisionLabels, evidenceModeLabels,
  type EvidenceComparisonRow } from '@/api/writingAdviceUi'

defineProps<{ papers: EvidenceCandidate[]; rows: EvidenceComparisonRow[]; canAdvise: boolean; canGuide?: boolean; busy: boolean }>()
const emit = defineEmits<{ source: [paper: EvidenceCandidate, citationId: string]; advice: [token: string]; guide: [paper: EvidenceCandidate] }>()
</script>

<style scoped>
.comparison-scroll { width: 100%; max-width: 100%; overflow-x: auto; overscroll-behavior-inline: contain; margin-block: 10px; }
.comparison-scroll:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: 2px; }
table { --condition-width: 166px; width: 100%; min-width: calc(var(--condition-width) + 150px * var(--paper-count));
  table-layout: fixed; border-collapse: separate; border-spacing: 0; text-align: left; line-height: 1.5; }
.condition-column { width: var(--condition-width); }
th, td { vertical-align: top; padding: 8px 10px; border: solid #dce6e9; border-width: 0 1px 1px 0; overflow-wrap: anywhere; }
thead th { border-top-width: 1px; background: #f3f7f8; }
.condition { position: sticky; inset-inline-start: 0; z-index: 1; background: #f3f7f8; border-inline-start-width: 1px; }
.paper-title { display: block; margin-bottom: 5px; }
small { display: block; font-size: 12px; font-weight: 400; color: #556971; margin-block: 3px; }
.check-status { display: block; font-size: 13px; color: #556971; }
.check-status[data-status="supported"] { color: #216048; font-weight: 600; }
.check-status[data-status="background_only"] { color: #785a22; }
.check-status[data-status="excluded_match"] { color: #a2393c; font-weight: 600; }
td .el-button.is-text, th .el-button.is-text { padding-inline: 0; }
@media (max-width: 600px) { table { --condition-width: 114px; } th, td { padding-inline: 7px; } }
</style>

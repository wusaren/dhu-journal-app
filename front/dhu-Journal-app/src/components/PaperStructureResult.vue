<template>
  <section class="structure-result" aria-label="论文结构合理性报告">
    <section aria-label="论文结构">
      <h3><span>01</span>论文结构</h3>
      <ol v-if="chapters.length" class="chapter-index">
        <li v-for="(c,i) in (allChapters ? chapters : chapters.slice(0,8))" :key="i"><span v-if="c.number" class="chapter-number">{{ c.number }}</span><span>{{ c.title }}</span></li>
      </ol>
      <p v-else class="muted">未识别到一级章节，请核对原稿的标题样式。</p>
      <el-button v-if="chapters.length > 8" link :aria-expanded="allChapters" @click="allChapters = !allChapters">{{ allChapters ? '收起' : '展开其余 ' + (chapters.length - 8) + ' 章' }}</el-button>
      <small v-if="data.reasonableness?.chapters_truncated">本轮仅保存前 60 个一级标题。</small>
    </section>
    <section aria-label="规则检查结果">
      <h3><span>02</span>规则检查结果</h3>
      <p class="rule-conclusion">{{ comparison }}</p>
      <details v-for="group in ruleGroups" :key="group.label" class="rule-group">
        <summary>{{ group.label }} <span class="count">{{ group.entries.length }} 处</span></summary>
        <ul><li v-for="(row,i) in group.entries" :key="i"><span v-if="row.location" class="issue-location">{{ row.location }}</span>{{ row.detail }}</li></ul>
      </details>
      <details v-if="limits.length" class="limits"><summary>检查范围与限制</summary><ul><li v-for="w in limits" :key="w">{{ w }}</li></ul></details>
    </section>
    <section class="revision-overview" aria-label="结构问题与修改建议">
      <h3><span>03</span>结构问题与修改建议</h3>
      <p v-if="overview.conclusion" class="report-verdict">{{ overview.conclusion }}</p>
      <ol v-else class="revision-list">
        <li v-for="(issue,i) in overview.revisions" :key="i">
          <small>{{ issue.location }}</small>
          <h4>{{ issue.title }}</h4>
          <p><span class="action-label">建议</span>{{ issue.action }}</p>
          <details><summary>判断说明</summary><p>{{ issue.reason }}</p></details>
        </li>
      </ol>
      <p v-for="note in overview.mergeNotes" :key="note" class="muted">{{ note }}</p>
      <small v-for="note in overview.limitations" :key="note">{{ note }}</small>
    </section>
    <section aria-label="相关优秀论文">
      <h3><span>04</span>相关优秀论文</h3>
      <p v-if="!data.knowledge_structure?.references.length" class="muted">{{ data.knowledge_structure?.message || '本轮未记录参照论文。' }}</p>
      <template v-else>
        <article v-for="paper in data.knowledge_structure.references" :key="paper.resource_id" class="reference-paper">
          <ReferencePaperRow :title="paper.title" :resource-id="paper.resource_id" :sha256="paper.sha256" :citation-id="paper.chapters[0]?.citation_id" show-actions @structure="selectedPaper = paper">
            <template #scope><small v-if="paper.scope_label">{{ paper.scope_label }}</small></template>
          </ReferencePaperRow>
        </article>
        <details class="limits"><summary>参照范围说明</summary><p>{{ data.knowledge_structure.message }}</p><p v-for="finding in data.knowledge_structure.findings" :key="finding">{{ finding }}</p></details>
      </template>
      <el-dialog :model-value="!!selectedPaper" title="论文结构" width="min(700px, 94vw)" append-to-body destroy-on-close @update:model-value="selectedPaper = null">
        <div v-if="selectedPaper" class="reference-outline">
          <h4>{{ selectedPaper.title }}</h4>
          <p>{{ selectedPaper.scope_label }}<template v-if="selectedPaper.basis"> · {{ selectedPaper.basis }}</template></p>
          <ol><li v-for="chapter in selectedPaper.chapters" :key="chapter.chapter">
            第 {{ chapter.chapter }} 章 {{ chapter.title }} <small>{{ chapter.location }}</small>
            <ul v-if="chapter.sections?.length"><li v-for="section in chapter.sections" :key="section.title">{{ section.title }} <small>{{ section.location }}</small></li></ul>
          </li></ol>
          <p v-if="selectedPaper.reading_tip">本稿「{{ selectedPaper.reading_tip.student_heading }}」可对照「{{ selectedPaper.reading_tip.title }}」。{{ selectedPaper.reading_tip.note }}
            <el-button text @click="excerpt = { id: selectedPaper.reading_tip.citation_id, paper: selectedPaper.resource_id, sha: selectedPaper.sha256 }">查看参考论文出处</el-button>
          </p>
        </div>
      </el-dialog>
      <KnowledgeExcerpt v-if="excerpt" :model-value="true" :citation-id="excerpt.id" :expected-resource-id="excerpt.paper" :expected-sha256="excerpt.sha" @update:model-value="excerpt = null" />
    </section>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import ReferencePaperRow from './ReferencePaperRow.vue'
import KnowledgeExcerpt from './KnowledgeExcerpt.vue'
import { chapterLabel, groupStructureRules, structureReportOverview } from '@/api/structureReportOverview'
const excerpt = ref<{ id: string; paper: string; sha?: string } | null>(null)
const allChapters = ref(false)
const props = defineProps<{ data: {
  semantic_review?: { state: string; paragraph_count: number; linked_advice: boolean; findings: Array<{
    axis: 'arrangement' | 'validation'; topic: string; status: string; label: string; reason: string; evidence: Array<{ id: string; paragraph: number; chapter: string; section: string; text: string }>
  }> }
  state: 'consistent' | 'mismatch' | 'needs_review'
  summary: { toc_count: number; heading_count: number; matched_count: number; mismatch_count: number; review_count?: number }
  warnings: string[]; issues: { code: string; toc?: string; body?: string; paragraph?: number }[]; truncated: boolean
  numbering?: { automatic_checked: number; unverified: number }
  knowledge_structure?: {
    state: 'aligned' | 'review' | 'insufficient'; message: string; findings: string[]
    references: { resource_id: string; sha256?: string; title: string; basis: string; scope_label?: string;
      reading_tip?: { student_heading: string; reference_chapter: number; title: string; note: string; citation_id: string } | null; chapters: {
      chapter: number; title: string; location: string; citation_id?: string; sections?: { title: string; location: string }[]
    }[] }[]
  }
  reasonableness?: {
    state: 'no_obvious_issue' | 'review' | 'unreadable'
    chapters: { title: string; roles: string[] }[]; chapters_truncated: boolean
    findings: { code?: string; message: string; title?: string; paragraph?: number; related_title?: string; related_paragraph?: number }[]
    manual_headings?: { title: string; paragraph: number }[]; manual_heading_count?: number
  }
  content_alignment?: {
    state: AlignmentState | 'unavailable'; summary: Record<AlignmentState, number>;
    omitted: number; document_truncated: boolean;
    coverage?: { chapter_title: number; subheadings: number; unclassified: number };
    unclassified_chapters?: { title: string; paragraph: number }[];
    partial_count?: number;
    chapters: { title: string; paragraph: number; state: AlignmentState; message: string;
      expected_roles: string[]; sampled_paragraphs: number; sample_limited: boolean;
      role_source?: 'chapter_title' | 'subheadings'; supported_roles?: string[];
      role_checks?: RoleCheck[]; evidence: BodyEvidence[] }[]
  }
} }>()
type AlignmentState = 'supported' | 'review' | 'insufficient'
type RoleReason = 'supported' | 'no_sample' | 'limited_sample' | 'no_cues' | 'weak_cues'
type BodyEvidence = { paragraph: number; role: string; cues: string[]; excerpt: string; section_title?: string }
type RoleCheck = { role: string; reason: RoleReason; sampled_paragraphs: number; evidence: BodyEvidence[];
  sections: { title: string; paragraph: number }[]; section_count: number }
type Paper = NonNullable<typeof props.data.knowledge_structure>['references'][number]
const selectedPaper = ref<Paper | null>(null)
const chapters = computed(() => (props.data.reasonableness?.chapters ?? []).map(c => chapterLabel(c.title)))
const ruleGroups = computed(() => groupStructureRules(props.data))
const limits = computed(() => [...new Set([...(props.data.warnings ?? []),
  ...(props.data.reasonableness?.findings.filter(f => f.code === 'partial' || f.code === 'unreadable').map(f => f.message) ?? []),
  ...(props.data.numbering?.unverified ? [props.data.numbering.unverified + ' 个自动编号未核对。'] : []),
  ...(props.data.truncated ? ['仅列出本轮已保存的差异明细。'] : []),
])])
const comparison = computed(() => !props.data.summary.toc_count ? '未识别到可对照的目录，无法核对目录编号。' :
  props.data.state === 'consistent' ? '目录与正文标题一致。' : props.data.state === 'mismatch' ?
    '目录与正文存在差异。' : '目录与正文的对应关系尚未完全确认。')
watch(() => props.data, () => { allChapters.value = false; selectedPaper.value = null; excerpt.value = null })
const overview = computed(() => structureReportOverview(props.data))
</script>

<style scoped>
.structure-result { min-width:0; color:#304451; line-height:1.55; }
.structure-result > section { padding:15px 0; border-bottom:1px solid #e0e6e9; }
.structure-result > section:first-child { padding-top:2px; }
.structure-result h3 { display:flex; align-items:baseline; gap:10px; margin:0 0 10px; font-size:16px; }
.structure-result h3 > span { color:#875564; font-size:12px; font-variant-numeric:tabular-nums; }
.structure-result p, .structure-result li, .reference-outline { font-size:14px; overflow-wrap:anywhere; }
.structure-result p { margin:4px 0; }
.structure-result small, .muted, .reference-outline small { color:#61717a; }
.chapter-index { display:grid; list-style:none; border-inline-start:2px solid #dbe4e3; margin:0; padding:0 0 0 14px; }
.chapter-index li { display:flex; gap:14px; align-items:baseline; padding:3px 0; }
.chapter-number { min-width:4em; color:#627580; font-variant-numeric:tabular-nums; }
.structure-result summary { cursor:pointer; padding:5px 0; font-size:14px; }
.rule-group { border-bottom:1px solid #e8edef; }
.rule-group .count { color:#765361; font-size:12px; margin-inline-start:6px; white-space:nowrap; }
.structure-result ul { margin:3px 0 8px; padding-left:1.4em; }
.issue-location { color:#586a73; margin-inline-end:8px; }
.limits, .revision-list details { color:#5b6b74; }
.revision-list { list-style:none; margin:0; padding:0; }
.revision-list > li { border-inline-start:2px solid #a26d78; padding-inline-start:12px; margin:6px 0 10px; }
.revision-list h4 { margin:1px 0; font-size:15px; }
.action-label { color:#6f4652; font-weight:600; margin-inline-end:6px; }
.revision-list details p { max-width:76ch; }
.reference-paper { border-block-start:1px solid #e5ebed; padding-block:9px; }
.reference-outline h4 { margin:0; font-size:16px; font-weight:400; }
.reference-outline ol { list-style:none; padding:0; }
.reference-outline ol > li { padding:5px 0; border-bottom:1px solid #e8edef; }
</style>

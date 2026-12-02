<template>
  <section class="structure-result" aria-label="论文结构">
    <section v-if="data.knowledge_structure" aria-label="整体结构">
      <h3>整体结构 · 知识库参照</h3>
      <p>{{ data.knowledge_structure.message }}</p>
      <ul v-if="data.knowledge_structure.findings.length" class="structure-findings">
        <li v-for="finding in data.knowledge_structure.findings" :key="finding">{{ finding }}</li>
      </ul>
      <details v-for="paper in data.knowledge_structure.references" :key="paper.resource_id">
        <summary>{{ paper.title }} · {{ paper.basis }}</summary>
        <ul><li v-for="chapter in paper.chapters" :key="chapter.chapter">第 {{ chapter.chapter }} 章 {{ chapter.title }} · {{ chapter.location }}</li></ul>
      </details>
      <h4>其他结构检查</h4>
    </section>
    <template v-if="data.reasonableness">
      <div class="structure-summary">
        <el-tag :type="data.reasonableness.state === 'no_obvious_issue' ? 'success' : 'warning'">{{ labels[data.reasonableness.state] }}</el-tag>
        <span v-if="data.reasonableness.findings.length">复核线索 {{ data.reasonableness.findings.length }} 项</span>
      </div>
      <ul v-if="data.reasonableness.findings.length" class="structure-findings">
        <li v-for="(item, index) in data.reasonableness.findings" :key="index">
          {{ item.message }}
          <small v-if="item.title">{{ item.title }} · 第 {{ item.paragraph }} 段</small>
          <small v-if="item.related_title">相关标题：{{ item.related_title }} · 第 {{ item.related_paragraph }} 段</small>
        </li>
      </ul>
      <details v-if="data.reasonableness.manual_headings?.length" class="alignment-details" open>
        <summary>疑似未设置标题样式 · {{ data.reasonableness.manual_heading_count }} 处</summary>
        <el-table :data="data.reasonableness.manual_headings">
          <el-table-column label="疑似章标题" prop="title" min-width="180" />
          <el-table-column label="正文位置" min-width="96"><template #default="{ row }">第 {{ row.paragraph }} 段</template></el-table-column>
        </el-table>
        <p v-if="(data.reasonableness.manual_heading_count ?? 0) > data.reasonableness.manual_headings.length">仅显示前 20 处。</p>
      </details>
      <details v-if="data.reasonableness.chapters.length">
        <summary>识别到的章节</summary>
        <el-table :data="data.reasonableness.chapters">
          <el-table-column label="一级标题" prop="title" min-width="170" />
          <el-table-column label="推定职能" min-width="140"><template #default="{ row }">{{ row.roles.join('、') || '未归类' }}</template></el-table-column>
        </el-table>
        <p v-if="data.reasonableness.chapters_truncated">仅展示前 60 个一级标题。</p>
      </details>
    </template>
    <details v-if="data.content_alignment" class="alignment-details" :open="data.content_alignment.state === 'review'">
      <summary>标题与正文匹配 <span v-if="data.content_alignment.summary.review">· {{ data.content_alignment.summary.review }} 章待复核</span></summary>
      <p v-if="data.content_alignment.coverage" class="coverage-summary">
        按章标题 {{ data.content_alignment.coverage.chapter_title }} 章 · 按小节标题补充 {{ data.content_alignment.coverage.subheadings }} 章 · 未能归类 {{ data.content_alignment.coverage.unclassified }} 章
      </p>
      <p v-if="!data.content_alignment.chapters.length">未找到可用于匹配正文的章标题或小节标题。</p>
      <template v-else>
        <p class="structure-summary">找到对应线索 {{ data.content_alignment.summary.supported }} 章 · 建议复核 {{ data.content_alignment.summary.review }} 章<span v-if="data.content_alignment.partial_count">· 部分有依据 {{ data.content_alignment.partial_count }} 章</span>· 证据不足 {{ data.content_alignment.summary.insufficient - (data.content_alignment.partial_count ?? 0) }} 章</p>
        <ul class="alignment-chapters">
          <li v-for="chapter in data.content_alignment.chapters" :key="chapter.paragraph">
            <div class="structure-summary">
              <strong>{{ chapter.title }}</strong>
              <el-tag :type="chapter.state === 'supported' ? 'success' : chapter.state === 'review' ? 'warning' : 'info'" effect="light" size="small">
                {{ chapter.state === 'insufficient' && chapter.supported_roles?.length ? '部分有依据' : alignmentLabels[chapter.state] }}
              </el-tag>
            </div>
            <p>{{ chapter.role_source === 'subheadings' ? '小节线索' : '章标题线索' }}：{{ chapter.expected_roles.join('、') }} · 抽查 {{ chapter.sampled_paragraphs }} 段</p>
            <p v-if="!chapter.role_checks?.length && chapter.supported_roles?.length && chapter.state === 'insufficient'">已找到依据：{{ chapter.supported_roles.join('、') }}</p>
            <p>{{ chapter.message }}</p>
            <small v-if="chapter.sample_limited">本章仅抽查部分正文。</small>
            <div v-if="chapter.role_checks?.length" class="role-checks">
              <details v-for="role in chapter.role_checks" :key="role.role">
                <summary><span class="role-title">
                  {{ role.role }}
                  <el-tag :type="role.reason === 'supported' ? 'success' : 'info'" effect="plain" size="small">
                    {{ roleReasonLabels[role.reason] }}
                  </el-tag>
                </span></summary>
                <p>{{ roleReasonDetails[role.reason] }} 检查了 {{ role.sampled_paragraphs }} 个不同正文段落。</p>
                <ul v-if="role.sections.length" class="role-sections">
                  <li v-for="section in role.sections" :key="section.paragraph">{{ section.title }} · 第 {{ section.paragraph }} 段</li>
                  <li v-if="role.section_count > role.sections.length">另有 {{ role.section_count - role.sections.length }} 个相关小节</li>
                </ul>
                <blockquote v-for="hit in role.evidence" :key="hit.paragraph">
                  <small><template v-if="hit.section_title">{{ hit.section_title }} · </template>第 {{ hit.paragraph }} 段 · {{ hit.cues.join('、') }}</small>
                  {{ hit.excerpt }}
                </blockquote>
              </details>
            </div>
            <details v-if="chapter.evidence.length && (chapter.state === 'review' || !chapter.role_checks?.length)" :open="chapter.state === 'review'">
              <summary>查看正文依据</summary>
              <blockquote v-for="evidence in chapter.evidence" :key="evidence.paragraph">
                <small><template v-if="evidence.section_title">{{ evidence.section_title }} · </template>第 {{ evidence.paragraph }} 段 · {{ evidence.role }} · {{ evidence.cues.join('、') }}</small>
                {{ evidence.excerpt }}
              </blockquote>
            </details>
          </li>
        </ul>
      </template>
      <details v-if="data.content_alignment.unclassified_chapters?.length" class="unclassified-chapters">
        <summary>未纳入正文匹配的章节 · {{ data.content_alignment.coverage?.unclassified ?? data.content_alignment.unclassified_chapters.length }} 章</summary>
        <ul class="structure-findings">
          <li v-for="chapter in data.content_alignment.unclassified_chapters" :key="chapter.paragraph">
            {{ chapter.title }}<small>第 {{ chapter.paragraph }} 段</small>
          </li>
        </ul>
      </details>
      <p v-if="data.content_alignment.omitted || data.content_alignment.document_truncated">文档超过处理范围，未覆盖其余章节。</p>
    </details>
    <details :open="!data.reasonableness || data.state === 'mismatch' || Boolean(data.numbering?.unverified)">
    <summary>目录与正文对照</summary>
    <div class="toc-detail">
    <div class="structure-summary">
      <el-tag :type="data.state === 'consistent' ? 'success' : data.state === 'mismatch' ? 'danger' : 'warning'" effect="light">{{ stateLabel }}</el-tag>
      <span>目录 {{ data.summary.toc_count }} 条 · 正文标题 {{ data.summary.heading_count }} 条 · 已对应 {{ data.summary.matched_count }} 条</span>
      <span v-if="data.summary.mismatch_count">差异 {{ data.summary.mismatch_count }} 项</span>
      <span v-if="data.summary.review_count">待核实 {{ data.summary.review_count }} 项</span>
      <span v-if="data.numbering?.automatic_checked">自动编号已核对 {{ data.numbering.automatic_checked }} 条</span>
      <span v-if="data.numbering?.unverified">编号未核对 {{ data.numbering.unverified }} 条</span>
    </div>
    <el-alert v-for="warning in data.warnings" :key="warning" :title="warning" type="warning" :closable="false" />
    <el-table v-if="data.issues.length" :data="data.issues">
      <el-table-column label="问题" min-width="125"><template #default="{ row }">{{ issues[row.code] || row.code }}</template></el-table-column>
      <el-table-column label="目录" prop="toc" min-width="170"><template #default="{ row }">{{ row.toc || '—' }}</template></el-table-column>
      <el-table-column label="正文" min-width="170"><template #default="{ row }">{{ row.body || '—' }}<small v-if="row.paragraph">第 {{ row.paragraph }} 段</small></template></el-table-column>
    </el-table>
    <p v-if="data.truncated">仅显示前 120 项问题，汇总包含其余问题。</p>
    <p v-if="data.state === 'mismatch'">若使用自动目录，请在 Word 中更新整个目录后复检。</p>
    </div>
    </details>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'
const props = defineProps<{ data: {
  state: 'consistent' | 'mismatch' | 'needs_review'
  summary: { toc_count: number; heading_count: number; matched_count: number; mismatch_count: number; review_count?: number }
  warnings: string[]; issues: { code: string; toc?: string; body?: string; paragraph?: number }[]; truncated: boolean
  numbering?: { automatic_checked: number; unverified: number }
  knowledge_structure?: {
    state: 'aligned' | 'review' | 'insufficient'; message: string; findings: string[]
    references: { resource_id: string; title: string; basis: string; chapters: { chapter: number; title: string; location: string }[] }[]
  }
  reasonableness?: {
    state: 'no_obvious_issue' | 'review' | 'unreadable'
    chapters: { title: string; roles: string[] }[]; chapters_truncated: boolean
    findings: { message: string; title?: string; paragraph?: number; related_title?: string; related_paragraph?: number }[]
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
const roleReasonLabels: Record<RoleReason, string> = {
  supported: '有正文依据', no_sample: '无可用正文', limited_sample: '样本不足', no_cues: '未发现线索', weak_cues: '线索尚不足',
}
const roleReasonDetails: Record<RoleReason, string> = {
  supported: '不同段落中的线索可以相互印证。', no_sample: '本次未在对应范围抽到可用正文。',
  limited_sample: '对应范围内正文较短或重复，暂不能确认。',
  no_cues: '已读到正文，但未找到与此职能对应的线索。',
  weak_cues: '已有部分线索，但类型或来源不够多，暂不能确认。',
}
const labels = { no_obvious_issue: '未发现明显结构问题', review: '建议复核结构', unreadable: '结构未能确认' }
const alignmentLabels = { supported: '有对应线索', review: '建议人工复核', insufficient: '证据不足' }
const stateLabel = computed(() => ({ consistent: '目录与正文一致', mismatch: '发现目录差异', needs_review: '待核对' })[props.data.state])
const issues: Record<string, string> = {
  not_in_body: '正文缺少对应标题', not_in_toc: '目录缺项', ambiguous_match: '标题对应不明确',
  duplicate_toc: '目录条目重复', title_mismatch: '标题不一致', number_mismatch: '编号不一致',
  level_mismatch: '层级不一致', order_mismatch: '顺序不一致',
  body_heading_unstyled: '疑似未设标题样式', unconfirmed_body_heading: '正文标题待核对',
}
</script>

<style scoped>
.structure-result { display: grid; gap: 10px; }
.structure-summary { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; color: #52616a; font-size: 13px; }
.structure-result small { display: block; color: #687780; }
.structure-result p { margin: 0; color: #687780; font-size: 13px; }
.structure-result summary { cursor: pointer; padding-block: 6px; color: #425965; font-size: 14px; font-weight: 600; }
.toc-detail { display: grid; gap: 10px; }
.structure-findings { margin: 0; padding-left: 20px; line-height: 1.65; font-size: 14px; overflow-wrap: anywhere; }
.structure-findings li { margin-block: 4px; }
.alignment-details, .alignment-chapters > li, .unclassified-chapters { border-top: 1px solid #e3e8eb; }
.structure-result .coverage-summary { margin-bottom: 6px; line-height: 1.55; }
.alignment-chapters { list-style: none; padding: 0; margin: 6px 0 0; }
.alignment-chapters > li { padding-block: 10px; overflow-wrap: anywhere; }
.alignment-chapters strong { font-size: 14px; color: #314955; }
.alignment-chapters p { margin-top: 4px; line-height: 1.55; }
.alignment-chapters blockquote { margin: 4px 0 8px; border-left: 2px solid #b7c9c5; padding-left: 10px; color: #394e58; font-size: 13px; line-height: 1.65; }
.role-checks { margin-top: 8px; border-top: 1px solid #e3e8eb; }
.role-checks details + details { border-top: 1px solid #edf0f2; }
.role-title { display: inline-flex; align-items: baseline; flex-wrap: wrap; gap: 4px 8px; }
.role-sections { margin: 4px 0 6px; padding-left: 20px; color: #52616a; font-size: 13px; line-height: 1.55; }
</style>

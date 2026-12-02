import { researchOutcomeLabels, type EvidenceCandidate, type EvidenceCondition, type EvidenceConditionCheck, type EvidenceConditionKind,
  type EvidenceConditionMode, type EvidenceDecisionReason, type WritingAdviceResult, type WritingEvidenceResult } from './writingRequirementsService'
import type { OutlineSuggestion, PaperWritingOutline } from './paperReferenceService'

export const evidenceKindLabels: Record<EvidenceConditionKind, string> = { object: '对象 / 场景', method: '方法 / 数据', validation: '验证要求', other: '其他' }
export const evidenceModeLabels: Record<EvidenceConditionMode, string> = { required: '必须满足', preferred: '优先参考', excluded: '排除' }
export const evidenceCandidateLabels = { direct: '直接参考', borrow: '仅可借鉴', no_match: '未达推荐条件' }
export const evidenceCandidateTags = { direct: 'success', borrow: 'warning', no_match: 'info' } as const
const workReadingNotes: Record<string, string> = {
  模型训练: '可借鉴训练过程的叙述顺序。', 方法设计: '可借鉴从问题定义到方法说明的安排。',
  对比实验: '可借鉴基线、比较方案与结果的分节方式。', 消融实验: '可借鉴如何单列消融实验，与整体对比区分开。',
  系统实现: '可借鉴如何按功能和模块组织实现章节。', 接口与消息流: '可借鉴接口和模块间交互的写法。',
  部署与测试: '可借鉴如何安排部署或测试的说明。', 数据准备: '可借鉴如何交代数据来源与处理步骤。',
}
export const workReadingNote = (aspect: string) => workReadingNotes[aspect] || '可对照这一节组织相应工作。'
export const evidenceDecisionLabels: Record<EvidenceDecisionReason, string> = {
  linked_required: '必需条件均有可关联的原文依据。',
  excluded_term: '原文命中了你设置的排除项。',
  topic_unverified: '原文未核实研究主题条件。',
  required_unverified: '部分必需条件未核实，或只在背景中提及。',
  no_required_core: '没有设为必需的研究对象或方法，暂不判为直接参考。',
  core_not_co_located: '研究对象和方法分别有依据，但未在同一片段中同时出现。',
  required_not_linked: '研究对象或方法有依据，但未能与其余必需条件关联。',
}
export function evidenceCheckLabel(item: EvidenceConditionCheck) {
  if (item.status === 'excluded_match') return '原文命中排除项'
  if (item.status === 'supported') return '原文命中'
  if (item.status === 'background_only') return '仅见于背景'
  return item.mode === 'excluded' ? '未找到排除项依据' : '未核实'
}

export interface EvidenceComparisonRow {
  condition: string; mode: EvidenceConditionMode; cells: { paper: EvidenceCandidate; check: EvidenceConditionCheck }[]
}

export function compareEvidenceConditions(papers: EvidenceCandidate[]): EvidenceComparisonRow[] | null {
  const expected = papers[0]?.checks
  if (papers.length < 2 || !expected?.length || papers.some(paper => paper.checks.length !== expected.length)) return null
  // The backend preserves the confirmed order, including conditions with the same label.
  const rows: EvidenceComparisonRow[] = []
  for (const [index, { condition, mode }] of expected.entries()) {
    const cells: EvidenceComparisonRow['cells'] = []
    for (const paper of papers) {
      const check = paper.checks[index]
      if (!check || check.condition !== condition || check.mode !== mode) return null
      cells.push({ paper, check })
    }
    rows.push({ condition, mode, cells })
  }
  return rows
}

export interface WritingEvidenceRecord {
  subject: string; checkedAt: string; conditions: EvidenceCondition[]; result: WritingEvidenceResult
}

const inlineLiteral = (value: string) => value.replace(/[\r\n\t\u2028\u2029]+/g, ' ').replace(/&/g, '&amp;').replace(/</g, '&lt;')
  .replace(/>/g, '&gt;').replace(/[\\`*_\[\]()#|!~]/g, '\\$&')

export function writingEvidenceMarkdown({ subject, checkedAt, conditions, result }: WritingEvidenceRecord) {
  const literal = inlineLiteral
  const row = (...cells: string[]) => `| ${cells.map(literal).join(' | ')} |`
  const verdict = !result.candidates.length ? '本次未检索到可核对的归档论文。'
    : result.status === 'direct' ? '本次找到可直接参考的候选论文。'
      : result.status === 'borrow' ? '本次只找到可借鉴的候选论文。' : '本次候选论文均未达到推荐条件。'
  return ['# 参考论文核对记录', '', `研究主题：${literal(subject || '未填写')}`, `核对时间：${adviceTime(checkedAt)}`,
    `检索方式：${result.retrieval_mode === 'local_hybrid' ? '本地语义 + 关键词' : '本地关键词'}`,
    `候选论文：${result.candidates.length} 篇`, '', verdict,
    ...(result.recall_terms_limited ? ['召回使用部分核对词，逐项核对仍包含全部已确认条件。'] : []),
    '结论仅针对本次候选和所列条件，不是对全部论文的判断，也不是论文检测结论。', '',
    '## 已确认的核对条件', '', row('编号', '优先级', '类别', '条件', '核对词'), '| --- | --- | --- | --- | --- |',
    ...conditions.map((item, i) => row(String(i + 1), evidenceModeLabels[item.mode], evidenceKindLabels[item.kind], item.text, item.terms.join('、'))),
    '', '## 逐篇核对结果', '',
    ...(!result.candidates.length ? ['无候选论文。'] : result.candidates.flatMap((paper, i) => [
      `### ${i + 1}. ${literal(paper.title)}`, '', `判定：${evidenceCandidateLabels[paper.status]}`,
      ...(paper.reason ? [`原因：${evidenceDecisionLabels[paper.reason]}`] : []),
      `论文编号：${literal(paper.resource_id)}`, `来源文件 SHA-256：${literal(paper.sha256)}`, '',
      row('条件编号', '核对结果', '命中词', '原文位置', '引用编号'), '| --- | --- | --- | --- | --- |',
      ...paper.checks.map((item, j) => row(String(j + 1), evidenceCheckLabel(item), item.matched_term || '—', item.section || '—', item.citation_id || '—')),
      '',
    ])), '',
  ].join('\n')
}
export function adviceTime(value: string) { return new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) }
export function adviceHasCitations(result: WritingAdviceResult) {
  if (result.advice.schema_version != null) return !!result.advice.evidence?.length
  return [...result.advice.outline, ...result.advice.suggestions].some(item => item.citation_ids.length > 0)
}
export function outlineCompletionLabel(result: WritingAdviceResult, chapterIndex: number) {
  if (chapterIndex !== result.advice.outline.length - 1) return ''
  return result.outline_completion === 'closing_added' ? '系统补充'
    : result.outline_completion === 'closing_moved' ? '系统调整至末章' : ''
}
export function placementTitle(result: WritingAdviceResult, path: number[]) {
  type Node = { title: string; children?: Node[] }
  let nodes: Node[] | undefined = result.advice.outline
  let title = ''
  for (const index of path) {
    const node: Node | undefined = nodes?.[index - 1]
    if (!node) return ''
    title = node.title
    nodes = node.children
  }
  return title
}

export function writingAdviceMarkdown(result: WritingAdviceResult) {
  const { advice, sources, generated_at, fields, reviewed_reference: review } = result
  const hasPapers = sources.some(source => source.content_kind === 'paper_reference')
  const separated = advice.schema_version != null
  const literal = (text: string) => {
    const runs = text.match(/`+/g) || []
    const fence = '`'.repeat(Math.max(3, ...runs.map(run => run.length + 1)))
    return `${fence}text\n${text}\n${fence}`
  }
  const citation = (ids: string[]) => ids.length ? `${hasPapers ? '参考原文' : '参考条款'}：${ids.map(id => `[${id}]`).join('、')}` : '通用写作建议'
  const basis = (ids?: string[]) => '模型建议；' + (ids?.length ? '参考线索：' + ids.join('、') + '（不是原文证实）' : '无关联摘录')
  const evidenceLines = separated ? ['## 原文摘录', '摘录文字与所列资料片段一致，不代表模型建议的含义已经核验。',
    ...(advice.evidence?.length ? advice.evidence.flatMap(item => {
      const source = sources.find(row => row.citation_id === item.citation_id)
      return [`### ${item.id} · ${source?.content_kind === 'paper_reference' ? '参考论文' : '学校资料'}`, `来源：[${item.citation_id}] ${source?.title || '来源未找到'} · ${source?.section || ''}`, literal(item.quote)]
    }) : ['本次未选取可核对的原文摘录。'])] : ['旧版建议按段关联引用，未作逐字摘录校验。']
  const localEvidence = review ? ['## 本地论文核对', `${review.status === 'direct' ? '直接参考' : '仅可借鉴'}：${review.title}`,
    evidenceDecisionLabels[review.reason], '归档论文片段仅用于本地核对，未发给生成建议的模型。',
    ...review.checks.map(row => `- ${evidenceModeLabels[row.mode]} · ${row.condition}：${evidenceCheckLabel(row)}${row.matched_term ? ` · 命中词：${row.matched_term}` : ''}${row.citation_id ? ` · [${row.citation_id}] ${row.section || ''}` : ''}`),
    `来源文件 SHA-256：${review.sha256}`] : []
  const automatic = result.automatic_references
  const automaticEvidence = automatic ? ['## 本地参考论文',
    ...(automatic.papers.length ? ['论文由系统在本地筛选。实际用于建议的依据见原文摘录与关联编号。', ...automatic.papers.flatMap(paper => [
      `### ${evidenceCandidateLabels[paper.status]}：${inlineLiteral(paper.title)}`,
      ...(paper.work_sections || []).map(row => `- 已完成工作：${inlineLiteral(row.aspect)} → ${inlineLiteral(row.title)}（${inlineLiteral(row.location)}）。${workReadingNote(row.aspect)} [${inlineLiteral(row.citation_id)}]`),
      ...paper.checks.filter(row => row.status === 'supported' && row.citation_id).map(row =>
        `- ${inlineLiteral(row.condition)} · ${inlineLiteral(row.section || '')} · [${row.citation_id}]`),
    ])] : [automatic.status === 'unavailable' ? '本地论文检索暂不可用。' : '按本次需求核对后，没有找到足够的正文依据来推荐论文。'])] : []
  return ['# 论文写作建议', `生成时间：${generated_at}`, ...automaticEvidence, ...localEvidence,
    ...(fields ? ['## 生成时需求', `主题：${fields.title || fields.direction}`, `专业：${fields.discipline || '未填写'}`,
      `方向：${fields.direction || '未填写'}`, ...(fields.completed_work?.trim() ? ['已完成的工作：', literal(fields.completed_work)] : []),
      fields.requirements || '未填写具体需求'] : []),
    ...(fields?.outcome_type ? [`成果形式：${researchOutcomeLabels[fields.outcome_type]}`] : []),
    ...(review && !advice.evidence?.length ? [] : evidenceLines), '## 建议章节',
    ...(result.work_placements ? ['### 已完成工作的章节安排',
      ...result.work_placements.mapped.map(row => `- ${inlineLiteral(row.work)}：${row.path.join('.')} ${inlineLiteral(placementTitle(result, row.path))}`),
      ...result.work_placements.needs_review.map(work => `- 需核对位置：${inlineLiteral(work)}`)] : []),
    ...advice.outline.flatMap((chapter, i) => [`### ${chapter.children ? `${i + 1} ` : ''}${chapter.title}`,
      ...(chapter.children || []).flatMap((section, j) => [`#### ${i + 1}.${j + 1} ${section.title}`,
        ...section.children.map((heading, k) => `##### ${i + 1}.${j + 1}.${k + 1} ${heading.title}`)]),
      ...chapter.points.map(point => `- ${point}`),
      ...(outlineCompletionLabel(result, i) ? [outlineCompletionLabel(result, i)] : []),
      ...(result.outline_completion === 'closing_added' && i === advice.outline.length - 1 ? [] :
        [separated ? basis(chapter.evidence_ids) : citation(chapter.citation_ids)])]),
    '## 结构安排建议', ...advice.suggestions.flatMap(item => [`- ${item.text}`, separated ? basis(item.evidence_ids) : citation(item.citation_ids)]),
    '## 待确认的问题', ...advice.questions.map(question => `- ${question}`), separated ? '## 本次资料片段快照' : adviceHasCitations(result) ? '## 参考条款快照' : '## 本次提供的资料快照',
    ...sources.flatMap(source => [`### [${source.citation_id}] ${source.title}`, `${source.section} · ${source.source} · ${source.version}`,
      `${source.content_kind === 'paper_reference' ? '参考论文，非强制规范' : '学校资料'} · ${source.scope || ''}`, `来源文件 SHA-256：${source.sha256}`, separated ? literal(source.excerpt) : source.excerpt, source.excerpt_truncated ? '（保存的片段已截取，不包含未展示部分）' : '']),
    review ? '以上模型建议不是原文结论，不能当作本地核对结果。' : adviceHasCitations(result) ? '资料适用版本及优先关系尚未核验；生成建议不等于检测结论。' : sources.length ? '本次建议未引用所提供资料，内容为通用写作建议。' : '本次未检索到可引用规范，内容为通用写作建议。'].join('\n\n')
}
function downloadMarkdown(text: string, filename: string) {
  const url = URL.createObjectURL(new Blob([text], { type: 'text/markdown;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url; link.download = filename; link.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
export function downloadWritingAdvice(result: WritingAdviceResult) {
  downloadMarkdown(writingAdviceMarkdown(result), `论文写作建议${result.generation_id ? '-' + result.generation_id.slice(0, 8) : ''}.md`)
}
export function downloadWritingEvidence(record: WritingEvidenceRecord) {
  downloadMarkdown(writingEvidenceMarkdown(record), `参考论文核对记录-${record.checkedAt.slice(0, 19).replace(/[:T]/g, '-')}.md`)
}
export function outlineSuggestionKey(item: OutlineSuggestion) {
  return JSON.stringify([item.chapter, item.citation_id, item.text])
}

export function suggestionsForOutline(outline: PaperWritingOutline, suggestions: OutlineSuggestion[]) {
  const seen = new Set<string>()
  return suggestions.filter(row => {
    const key = outlineSuggestionKey(row)
    if (!row.text.trim() || seen.has(key) || !outline.chapters.some(chapter => chapter.kind === row.chapter && chapter.citation_ids.includes(row.citation_id))
      || !outline.sources.some(source => source.citation_id === row.citation_id && source.kind === row.chapter)) return false
    seen.add(key)
    return true
  })
}

export function writingOutlineMarkdown(outline: PaperWritingOutline, suggestions: OutlineSuggestion[] = []) {
  const literal = inlineLiteral
  const cite = (ids: string[]) => ids.map(id => `\`${literal(id)}\``).join('、')
  const chosen = suggestionsForOutline(outline, suggestions)
  const sources = new Map(outline.sources.map(row => [row.citation_id, row]))
  function additions(kind: string) {
    const lines = chosen.filter(item => item.chapter === kind).flatMap(item => {
      const source = sources.get(item.citation_id)
      if (!source) return []
      return [`- ${literal(item.text)}`, `  - 参考位置：${literal(source.title)} · ${literal(source.location)} · ${cite([item.citation_id])}`]
    })
    return lines.length ? ['', '### 已选用的写法建议', '', ...lines] : []
  }
  return ['# 本地写作提纲', '', `研究主题：${literal(outline.subject)}`, `预期成果：${researchOutcomeLabels[outline.outcome_type]}`,
    `参考论文：${literal(outline.paper.title)}`, `来源文件 SHA-256：${literal(outline.paper.sha256)}`, '',
    '以下为写作结构和材料提示。所选章节只作组织方式参考，不是本课题的研究结论。', '',
    ...outline.chapters.flatMap((chapter, index) => [`## ${index + 1}. ${literal(chapter.title)}`, '',
      ...chapter.points.map(point => `- ${literal(point)}`), '', ...chapter.materials.map(material => `待准备材料：${literal(material)}`),
      chapter.citation_ids.length ? `章节参考：${cite(chapter.citation_ids)}` : '通用建议，无关联参考章节。', ...additions(chapter.kind), '']),
    ...(outline.unassigned_ids.length ? ['仅作写法对照（未纳入建议章节）：' + cite(outline.unassigned_ids), ''] : []),
    '## 所选原论文章节', '', ...outline.sources.map(row => `- ${literal(row.title)} · ${literal(row.location)} · ${cite([row.citation_id])}`), ''].join('\n')
}
export function downloadWritingOutline(outline: PaperWritingOutline, suggestions: OutlineSuggestion[] = []) {
  const chosen = suggestionsForOutline(outline, suggestions)
  downloadMarkdown(writingOutlineMarkdown(outline, chosen), chosen.length ? '本地写作提纲-含选用建议.md' : '本地写作提纲.md')
}

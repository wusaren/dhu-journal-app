export type ReportPassage = { id: string; paragraph: number; chapter: string; section: string; text: string }
type WorkFinding = { axis: 'arrangement' | 'validation'; topic: string; status: string; reason: string; evidence: ReportPassage[] }
type RuleFinding = { code?: string; message: string; title?: string; paragraph?: number; related_title?: string }
type ReportSnapshot = {
  semantic_review?: { state: string; findings: WorkFinding[] }
  reasonableness?: { state: string; findings: RuleFinding[]; chapters: { title: string }[]; manual_headings?: { title: string; paragraph: number }[] }
  content_alignment?: { chapters: { title: string; state: string; message: string }[] }
  state: string
  issues: { code: string; toc?: string; body?: string; paragraph?: number }[]
}
type Revision = { title: string; location: string; reason: string; action: string }

export const tocIssueLabels: Record<string, string> = {
  not_in_body: '正文缺少对应标题', not_in_toc: '目录缺项', ambiguous_match: '标题对应不明确',
  duplicate_toc: '目录条目重复', title_mismatch: '标题不一致', number_mismatch: '编号不一致',
  level_mismatch: '层级不一致', order_mismatch: '顺序不一致',
  body_heading_unstyled: '疑似未设标题样式', unconfirmed_body_heading: '正文标题待核对',
}

const chapterIssueLabels: Record<string,string> = {
  manual_chapter_headings:'章标题样式待核对', level_jump:'章节层级跳级', number_parent_mismatch:'小节与上级编号不一致',
  duplicate_heading_number:'同级标题编号重复', no_top_level:'未识别到一级标题', not_located:'章节作用待核对',
  no_core:'研究主体章节待核对', intro_order:'绪论顺序待核对', conclusion_order:'结论顺序待核对',
  references_order:'参考文献位置待核对', empty_chapter:'章节可能缺少正文',
}

export function chapterLabel(title: string) {
  const match = title.trim().match(/^(第\s*[一二三四五六七八九十百〇零两\d]+\s*章|[1-9]\d?(?=\s|、|[.．](?!\d)))[\s、.．:：]*(\S.*)$/)
  return match ? {number:match[1], title:match[2]} : {number:'', title}
}

export function groupStructureRules(data: ReportSnapshot) {
  const groups = new Map<string, {label:string; entries:{location:string; detail:string}[]}>()
  const add = (label:string, location:string, detail:string) => {
    const group = groups.get(label) ?? {label, entries:[]}
    group.entries.push({location,detail}); groups.set(label,group)
  }
  for (const i of data.issues) {
    add(tocIssueLabels[i.code] || '目录条目待核对', i.paragraph ? '正文第 ' + i.paragraph + ' 段' : '',
      [i.toc && '目录：' + i.toc, i.body && '正文：' + i.body].filter(Boolean).join('；'))
  }
  for (const f of data.reasonableness?.findings ?? []) {
    if (f.code === 'partial' || f.code === 'unreadable') continue
    const label = chapterIssueLabels[f.code ?? ''] || '章节组织待核对'
    if (f.code === 'manual_chapter_headings' && data.reasonableness?.manual_headings?.length) {
      for (const h of data.reasonableness.manual_headings) add(label, h.title, '正文第 ' + h.paragraph + ' 段')
    } else add(label, f.title ?? '', f.message + (f.related_title ? ' 相关标题：' + f.related_title : ''))
  }
  for (const c of data.content_alignment?.chapters ?? []) if (c.state === 'review') add('标题与正文待复核', c.title, c.message)
  return [...groups.values()]
}

export function structureReportOverview(data: ReportSnapshot) {
  const revisions: Revision[] = []
  const semantic = data.semantic_review?.findings ?? []
  for (const item of semantic.filter(row => row.status === 'gap')) {
    const locations = [...new Set(item.evidence.map(p => p.chapter || p.section).filter(Boolean))]
    revisions.push({
      title: item.axis === 'validation' ? '研究目标“' + item.topic + '”缺少直接验证' : '“' + item.topic + '”的工作与验证需要对应',
      location: locations.join('、') || item.topic,
      reason: item.reason.replace(/P(\d+)\s*[-–—]\s*P?(\d+)/g, '第 $1 至 $2 段')
        .replace(/段P(\d+)/g, '段（第 $1 段）').replace(/P(\d+)/g, '第 $1 段'),
      action: item.axis === 'validation'
        ? '在结果章节标出对应指标或对照结果；若尚未验证，收窄目标表述。'
        : '标明工作说明和验证结果分别写在哪里。同章已写清楚的，不必拆章。',
    })
  }
  const reviewed = data.semantic_review?.state === 'reviewed'
  const hasSupport = semantic.some(row => row.status === 'supported')
  const conclusion = revisions.length ? '' : !data.semantic_review ? '本轮未记录基于正文的结构建议。' :
    reviewed && hasSupport ? '在本轮可核对的内容中，未发现明显结构问题。' : '本轮可核对的依据不足，暂不能给出明确的结构建议。'
  const limitations = semantic.some(row => row.status === 'uncertain') ? ['部分工作未取得足够依据，不作为结构问题。'] : []
  const mergeNotes = semantic.filter(row => row.axis === 'arrangement' && row.status === 'supported' && /不必为此另设一章/.test(row.reason)).map(row => row.reason)
  return { revisions, conclusion, mergeNotes, limitations }
}

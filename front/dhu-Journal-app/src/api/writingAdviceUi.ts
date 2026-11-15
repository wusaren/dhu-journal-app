import type { WritingAdviceResult } from './writingRequirementsService'

export const writingStageLabels: Record<string, string> = { proposal: '选题 / 开题', literature: '文献调研', draft: '论文初稿', revision: '修改与定稿' }
export function adviceTime(value: string) { return new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) }
export function adviceHasCitations(result: WritingAdviceResult) {
  return [...result.advice.outline, ...result.advice.suggestions].some(item => item.citation_ids.length > 0)
}
export function writingAdviceMarkdown(result: WritingAdviceResult) {
  const { advice, sources, generated_at, fields } = result
  const citation = (ids: string[]) => ids.length ? `参考条款：${ids.map(id => `[${id}]`).join('、')}` : '通用写作建议'
  return ['# 论文写作建议', `生成时间：${generated_at}`,
    ...(fields ? ['## 生成时需求', `主题：${fields.title || fields.direction}`, `专业：${fields.discipline || '未填写'}`,
      `方向：${fields.direction || '未填写'}`, `阶段：${writingStageLabels[fields.stage] || fields.stage}`, fields.requirements || '未填写具体需求'] : []),
    advice.summary, '## 建议章节',
    ...advice.outline.flatMap(chapter => [`### ${chapter.title}`, ...chapter.points.map(point => `- ${point}`), citation(chapter.citation_ids)]),
    '## 写作要点', ...advice.suggestions.flatMap(item => [`- ${item.text}`, citation(item.citation_ids)]),
    '## 待明确的问题', ...advice.questions.map(question => `- ${question}`), adviceHasCitations(result) ? '## 参考条款快照' : '## 本次提供的资料快照',
    ...sources.flatMap(source => [`### [${source.citation_id}] ${source.title}`, `${source.section} · ${source.source} · ${source.version}`,
      `来源文件 SHA-256：${source.sha256}`, source.excerpt, source.excerpt_truncated ? '（保存的片段已截取，不包含未展示部分）' : '']),
    adviceHasCitations(result) ? '资料适用版本及优先关系尚未核验；生成建议不等于检测结论。' : sources.length ? '本次建议未引用所提供资料，内容为通用写作建议。' : '本次未检索到可引用规范，内容为通用写作建议。'].join('\n\n')
}
export function downloadWritingAdvice(result: WritingAdviceResult) {
  const url = URL.createObjectURL(new Blob([writingAdviceMarkdown(result)], { type: 'text/markdown;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url; link.download = `论文写作建议${result.generation_id ? '-' + result.generation_id.slice(0, 8) : ''}.md`; link.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

import apiClient from './axios'

export interface SavedWordPaper {
  id: number; fileId: number; title: string; fileType: string; formatProfile: 'master_thesis' | 'english_journal'
  submitDate: string | null; createdAt: string | null; updatedAt: string | null; checkStatus: string | null
  totalChecks: number | null; passedChecks: number | null; failedChecks: number | null; passRate: number | null
  available: boolean; unavailableReason: string; byteSize: number | null
}
export function wordResultLabel(paper: SavedWordPaper) {
  if (paper.checkStatus === 'completed') return '已保存格式结果'
  if (paper.checkStatus === 'failed') return '格式执行失败'
  return paper.checkStatus === 'pending' ? '暂无格式结果' : '格式状态未记录'
}
export function savedPaperTime(value: string | null) {
  if (!value || Number.isNaN(new Date(value).getTime())) return '--'
  return new Date(value).toLocaleString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })
}
export function wordFileError(file: File) {
  if (!/\.docx$/i.test(file.name)) return '请选择 DOCX 论文原稿'
  if (file.name.startsWith('~$')) return '不能上传 Word 临时文件，请选择论文原稿'
  if (file.size === 0) return '论文文件为空，请重新选择'
  if (file.size > 10 * 1024 * 1024) return '论文文件不能超过 10 MB'
  return ''
}
export const paperFileService = {
  list(query: { q: string; status: string; page: number; page_size: number; format_profile: 'master_thesis' | 'english_journal' }) {
    return apiClient.get('/paper-checks/files', { params: query }) as unknown as Promise<{
      success: boolean; message?: string; data?: { items: SavedWordPaper[]; total: number; page: number; pageSize: number; scope: string }
    }>
  },
}

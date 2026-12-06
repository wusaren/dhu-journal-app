import apiClient from './axios'

export interface FileInfo { filename: string; student_id: string; student_name: string; path: string }
export interface BatchTermCheck { language?: string; status: 'pending' | 'completed' | 'failed'; total_terms?: number; new_count?: number; similar_count?: number;
  candidate_terms?: string[]; new_terms?: string[]; similar_pairs?: { term1: string; term2: string }[]; warnings?: string[]; message?: string }
export interface PaperCheckResult {
  id: number; batch_job_id?: number; student_id: string; student_name: string; original_filename: string
  original_path: string | null; annotated_path: string | null; report_path: string | null
  check_status: string; review_status: string; pass_rate: number | null; error_message: string | null
  created_at: string | null; completed_at: string | null
  term_check?: BatchTermCheck | null
  structure_check?: { status: 'pending' | 'completed' | 'partial' | 'failed' } | null
}
export interface BatchJob {
  id: number; directory_path: string; output_path: string; total_papers: number; processed: number
  passed: number; failed: number; status: string; pass_threshold: number
  started_at: string | null; completed_at: string | null; created_at: string | null
}
export interface BatchJobDetail extends BatchJob { papers: PaperCheckResult[]; can_discuss?: boolean }
export interface BatchProgress {
  batch_id: number; status: string; total_papers: number; processed: number; passed: number; failed: number
  progress_percent: number; current_paper: string | null; started_at: string | null; completed_at: string | null
}
export interface BatchSummary {
  batch_id: number; total_papers: number; processed: number; passed: number; failed: number
  reviewed_count: number; needs_revision_count: number; pending_count: number; avg_pass_rate: number
  status: string; pass_threshold: number
}
export interface ApiResponse<T = unknown> { success: boolean; data?: T; message?: string }
export interface StartBatchData { batch_id: number; total_papers: number; output_dir: string }
export interface UploadBatchData { batch_id: number | null; files: FileInfo[]; temp_dir: string; total: number }
export type ScanResponse = ApiResponse & { files?: FileInfo[]; total?: number }
export type ProgressResponse = ApiResponse & { progress?: BatchProgress }

// The shared interceptor unwraps AxiosResponse; preserve the existing server envelopes.
const body = <T>(request: Promise<unknown>) => request as Promise<T>
export const operatorService = {
  scanDirectory(directoryPath: string) {
    return body<ScanResponse>(apiClient.post('/operator/directories/scan', { directory_path: directoryPath }))
  },
  startBatchCheck(directoryPath: string, passThreshold = 85, modules?: string[], checkTerms = false, expectedFilenames?: string[], checkStructure = false) {
    return body<ApiResponse<StartBatchData>>(apiClient.post('/operator/batch/start', {
      directory_path: directoryPath, pass_threshold: passThreshold, modules, check_terms: checkTerms, expected_filenames: expectedFilenames, check_structure: checkStructure,
    }))
  },
  getBatchJobs(limit = 50) {
    return body<ApiResponse<{ jobs: BatchJob[] }>>(apiClient.get('/operator/batch/jobs', { params: { limit } }))
  },
  getBatchJobDetail(jobId: number) {
    return body<ApiResponse<{ job: BatchJobDetail }>>(apiClient.get(`/operator/batch/jobs/${jobId}`))
  },
  getBatchProgress(jobId: number) {
    return body<ProgressResponse>(apiClient.get(`/operator/batch/jobs/${jobId}/progress`))
  },
  cancelBatchJob(jobId: number) {
    return body<ApiResponse>(apiClient.post(`/operator/batch/jobs/${jobId}/cancel`))
  },
  exportBatchExcel(batchId: number) {
    return body<Blob>(apiClient.get(`/operator/batch/export-excel/${batchId}`, { responseType: 'blob' }))
  },
  getBatchSummary(batchId: number) {
    return body<ApiResponse & { summary?: BatchSummary }>(apiClient.get(`/operator/batch/summary/${batchId}`))
  },
  getPaperDetail(paperId: number) {
    return body<ApiResponse & { paper?: { id: number; batch_job_id: number; details_json?: { structure_check?: { data?: Record<string, unknown>; message?: string } } } }>(apiClient.get(`/operator/batch/papers/${paperId}`))
  },
  getExcelDownloadUrl(batchId: number) { return `/api/operator/batch/export-excel/${batchId}` },
  deleteBatchJob(jobId: number) {
    return body<ApiResponse>(apiClient.delete(`/operator/batch/jobs/${jobId}`))
  },
  openBatchFolder(jobId: number) {
    return body<ApiResponse<{ folder_path: string }>>(apiClient.get(`/operator/batch/jobs/${jobId}/open-folder`))
  },
  uploadFolder(files: FileList | File[]) {
    const form = new FormData()
    form.append('auto_start', 'false')
    Array.from(files).forEach(file => form.append('files', file))
    return body<ApiResponse<UploadBatchData>>(apiClient.post('/operator/batch/upload-and-check', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
    }))
  },
  async startBatchCheckFromUpload(files: FileInfo[], tempDir: string, passThreshold = 85, modules?: string[], checkTerms = false, checkStructure = false) {
    const response = await body<ApiResponse<StartBatchData> & Partial<StartBatchData>>(apiClient.post('/operator/batch/start-from-upload', {
      files, temp_dir: tempDir, pass_threshold: passThreshold, modules, check_terms: checkTerms, check_structure: checkStructure,
    }))
    // This older endpoint returns the start result at the root, unlike /batch/start.
    if (!response.data && typeof response.batch_id === 'number' && typeof response.total_papers === 'number')
      response.data = { batch_id: response.batch_id, total_papers: response.total_papers, output_dir: response.output_dir || '' }
    return response
  },
}

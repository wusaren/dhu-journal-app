import apiClient from './axios'

let activeConversation: string | undefined
const contextHeaders = () => activeConversation ? { 'X-Agent-Conversation': activeConversation } : {}

export type AgentPreferenceProposal = 'enable_priority_three' | 'clear_priority_three'
export type AgentScopeAction = 'accept' | 'withdraw'
export type AgentResultStyle = 'priority_three'
interface AgentAnswerPreferenceResponse {
  success: boolean
  data: { result_style: AgentResultStyle | null }
}

export interface AgentFileReference {
  file_id: number
  title: string
  file_name?: string
  source?: string
  file_type?: 'docx' | 'pdf'
  selection_source?: AgentFileSource
  catalog?: AgentFileCatalog
  page_start?: number
  page_end?: number
  format_profile?: 'master_thesis' | 'english_journal'
}

export type AgentFileSource = 'format_check' | 'pdf_upload' | 'pdf_paper'
export type AgentFileCatalog = 'masters' | 'english' | 'journals' | 'originals'
export interface AgentExistingFile { id: number; title: string; submitDate: string; file_name: string
  file_type: 'docx' | 'pdf'; selection_source: AgentFileSource; catalog?: AgentFileCatalog
  page_start?: number; page_end?: number; available?: boolean; unavailable_reason?: string }

export interface AgentFileSelection {
  file_id: number | null
  source?: AgentFileSource
  usage?: 'context'
}

export interface AgentPendingTask { goal?: string; task_kind?: string; work_action?: string
  missing_slots?: string[]; requested_checks?: string[]; format_profile?: 'master_thesis' | 'english_journal' }

export interface AgentPaperTask {
  task_id: string
  title: string | null
  goal: string
  label: string
  checks: string[]
  missing_slots: string[]
  file_id: number | null
  status: string
  format_profile?: AgentPendingTask['format_profile']
}

export interface AgentPaperTaskData {
  paper_tasks: AgentPaperTask[]
  selected_paper_task_id: string | null
  scope_confirmation_id?: string | null
}

interface AgentFileContextResponse {
  success: boolean
  data: { current_file: AgentFileReference | null }
}

export interface AgentChatResponse {
  success: boolean
  role: string
  role_name: string
  intent: string
  confidence: number
  routed_by: string
  answer: string
  tool_result?: Record<string, any>
  route_trace?: string | null
  status?: string
  file_received?: boolean
  plan?: { goal?: string; steps?: string[] }
  execution_trace?: Record<string, any>[]
  task_id?: string
  request_id?: string
  related_request_id?: string
  tool_statuses?: { action: string; status: string }[]
  replayed?: boolean
  conversation_id?: string
  conversation_context_applied?: boolean
  read_only_reference?: boolean
  advice_focus?: { version: string; chapters: number[]; displayed_chapters?: number[] }
  execution_diagnostic?: AgentExecutionDiagnostic
  execution?: AgentExecution
  pending_task?: AgentPendingTask | null
  clarification?: AgentPendingTask | null
  paper_tasks?: AgentPaperTask[]
  selected_paper_task_id?: string | null
  scope_confirmation_id?: string | null
  result_binding?: { file_id: number; runs: Record<string, string> }
  recovery?: { source: string; failed_checks: string[]; not_started_checks?: string[]; paper_task_id?: string | null }
  turn_state?: { kind: string; work_action?: string; format_profile?: 'master_thesis' | 'english_journal' }
}

export type AgentActivityPhase = 'submitting' | 'processing_request' | 'checking' | 'tool_running'
  | 'results_recorded' | 'tool_recorded' | 'background_recorded' | 'execution_unconfirmed' | 'receiving_reply'

export interface AgentRequestActivity {
  phase: AgentActivityPhase
  pending: boolean
  operations: { action: string; status: string }[]
  execution?: AgentExecution
}

export interface AgentExecution {
  kind: 'paper_check' | 'batch_format' | 'pdf_extract'
  state: 'not_started' | 'awaiting_input' | 'awaiting_confirmation' | 'submitting' | 'submitted'
    | 'running' | 'completed' | 'partial' | 'failed' | 'unconfirmed' | 'stopping' | 'cancelled' | 'interrupted'
  target: { file_id?: number; title?: string; paper_task_id?: string; job_id?: string; batch_id?: number }
  checks?: string[]
  proposed_checks?: string[]
  confirmation_id?: string
}

export interface AgentExecutionDiagnostic {
  code: string
  next_action: string
}

export interface AgentHistoryReference {
  conversation_id: string
  run_id: string
}

export interface AgentHistoryResult extends AgentHistoryReference {
  conversation_title: string
  title: string
  file_id: number
  updated_at: number
  checks: string[]
}

export interface AgentPageContext {
  workspace?: import('@/composables/usePageAssistant').WorkspaceSnapshot
  path: string
  name: string
  capability: string
  pdf_extraction_consent?: boolean
  format_profile?: 'master_thesis' | 'english_journal'
}

export interface AgentEvidenceSource {
  resource_id?: string
  citation_id?: string
  section?: string
  version?: string
  excerpt?: string
  batch_id?: number
  snapshot_sha256?: string
  tool?: string
  kind: string
  file_id?: number
  title?: string
  task_id?: string
  updated_at?: number | string
  path?: string
  sha256?: string
  action?: string
  artifact?: string
}

export interface AgentDetailPage {
  history_ref?: string
  external_reference?: AgentHistoryReference
  file_id: number
  title?: string
  section: string
  module: string
  offset: number
  limit: number
  next_offset: number | null
  total_items: number
  returned_count: number
  first_item: number
  last_item: number
  label: string
  counter: string
  display: string
  source: AgentEvidenceSource
}

export const agentService = {
  getAnswerPreference(): Promise<AgentAnswerPreferenceResponse> {
    return apiClient.get('/agent/preferences') as Promise<AgentAnswerPreferenceResponse>
  },
  saveAnswerPreference(resultStyle: AgentResultStyle): Promise<AgentAnswerPreferenceResponse> {
    return apiClient.put('/agent/preferences', { result_style: resultStyle }) as Promise<AgentAnswerPreferenceResponse>
  },
  clearAnswerPreference(): Promise<AgentAnswerPreferenceResponse> {
    return apiClient.delete('/agent/preferences') as Promise<AgentAnswerPreferenceResponse>
  },
  chat(message: string, files: File[] = [], pageContext?: AgentPageContext, requestId?: string,
       fileSelection?: AgentFileSelection, conversationId?: string, paperTaskId?: string,
       historyReference?: AgentHistoryReference): Promise<AgentChatResponse> {
    const formData = new FormData()
    formData.append('message', message)
    if (conversationId) formData.append('conversation_id', conversationId)
    if (paperTaskId) formData.append('paper_task_id', paperTaskId)
    if (requestId) formData.append('request_id', requestId)
    if (fileSelection) formData.append('file_selection', JSON.stringify(fileSelection))
    if (historyReference) formData.append('history_reference', JSON.stringify(historyReference))
    if (pageContext) {
      formData.append('page_context', JSON.stringify(pageContext))
    }
    files.forEach(file => formData.append('files', file))

    return apiClient.post('/agent/chat', formData, {
      headers: {
        'Content-Type': 'multipart/form-data'
      },
      timeout: 300000
    }) as Promise<AgentChatResponse>
  },
  getCurrentFile(): Promise<AgentFileContextResponse> {
    return apiClient.get('/agent/current-file', { headers: contextHeaders() }) as Promise<AgentFileContextResponse>
  },
  selectFile(fileId: number, source: AgentFileSource = 'format_check', paperTaskId?: string): Promise<AgentFileContextResponse> {
    return apiClient.put('/agent/current-file', { file_id: fileId, source, ...(paperTaskId ? { paper_task_id: paperTaskId } : {}) },
      { headers: contextHeaders() }) as Promise<AgentFileContextResponse>
  },
  listFiles(fileType: 'docx' | 'pdf', q = '', catalog?: AgentFileCatalog): Promise<{success: boolean; data: {items: AgentExistingFile[]; can_select_pdf: boolean; truncated: boolean}}> {
    return apiClient.get('/agent/files', { params: { file_type: fileType, q, catalog }, headers: contextHeaders() }) as any
  },
  referenceResults(conversationId: string, q = '', offset = 0): Promise<{success: boolean; data: {items: AgentHistoryResult[]; next_offset: number | null}}> {
    return apiClient.get(`/agent/conversations/${encodeURIComponent(conversationId)}/reference-results`, { params: { q, offset } }) as any
  },
  clearFile(): Promise<AgentFileContextResponse> {
    return apiClient.delete('/agent/current-file', { headers: contextHeaders() }) as Promise<AgentFileContextResponse>
  },
  getRequest(requestId: string): Promise<AgentChatResponse> {
    return apiClient.get(`/agent/requests/${encodeURIComponent(requestId)}`, {
      headers: contextHeaders(),
      validateStatus: status => (status >= 200 && status < 300) || status === 404
    }) as Promise<AgentChatResponse>
  },
  async getRequestActivity(requestId: string, conversationId: string, signal: AbortSignal): Promise<AgentRequestActivity | null> {
    const url = apiClient.getUri({
      url: `/agent/requests/${encodeURIComponent(requestId)}/activity`,
      params: { conversation_id: conversationId }
    })
    const response = await fetch(url, { credentials: 'include', cache: 'no-store', signal })
    if (!response.ok) return null
    const { data } = await response.json()
    return data && typeof data.pending === 'boolean' && Array.isArray(data.operations) ? data : null
  },
  async conversations(create = false): Promise<any> {
    const saved = sessionStorage.getItem('agent-active-conversation')
    let response: any
    try {
      response = create ? await apiClient.post('/agent/conversations', {})
        : await apiClient.get('/agent/conversations', { params: saved ? { active_id: saved } : {} })
    } catch (error) {
      if (!create && saved) {
        sessionStorage.removeItem('agent-active-conversation')
        response = await apiClient.get('/agent/conversations')
      } else throw error
    }
    if (response.data?.active_id) {
      activeConversation = response.data.active_id
      sessionStorage.setItem('agent-active-conversation', activeConversation || '')
    }
    return response
  },
  async activateConversation(id: string): Promise<any> {
    const response: any = await apiClient.post(`/agent/conversations/${encodeURIComponent(id)}/activate`, {})
    activeConversation = response.data.active_id
    sessionStorage.setItem('agent-active-conversation', activeConversation || '')
    return response
  },
  async deleteConversation(id: string): Promise<any> {
    const response: any = await apiClient.delete(`/agent/conversations/${encodeURIComponent(id)}`, { headers: contextHeaders() })
    activeConversation = response.data.active_id
    sessionStorage.setItem('agent-active-conversation', activeConversation || '')
    return response
  },
  getPaperTasks(id: string): Promise<{success: boolean; data: AgentPaperTaskData}> {
    return apiClient.get(`/agent/conversations/${encodeURIComponent(id)}/paper-tasks`) as any
  },
  resolveCheckScope(id: string, confirmationId: string, action: AgentScopeAction): Promise<AgentChatResponse | {success: false; message: string}> {
    return apiClient.post(`/agent/conversations/${encodeURIComponent(id)}/scope-confirmation`,
      { confirmation_id: confirmationId, action },
      { timeout: 300000, validateStatus: status => (status >= 200 && status < 300) || status === 409 || status === 400 }) as any
  },
  selectPaperTask(id: string, taskId: string | null): Promise<{success: boolean; data: AgentPaperTaskData}> {
    return apiClient.post(`/agent/conversations/${encodeURIComponent(id)}/paper-task-selection`, { task_id: taskId }) as any
  },
  cancelPaperTask(id: string, taskId: string): Promise<{success: boolean; data: AgentPaperTaskData}> {
    return apiClient.delete(`/agent/conversations/${encodeURIComponent(id)}/paper-tasks/${encodeURIComponent(taskId)}`) as any
  },
  getJob(id: string): Promise<any> {
    return apiClient.get(`/agent/jobs/${encodeURIComponent(id)}`) as Promise<any>
  },
  changeJob(id: string, action: 'cancel' | 'retry' | 'consent' | 'resume' | 'recover-pdf'): Promise<any> {
    return apiClient.post(`/agent/jobs/${encodeURIComponent(id)}/${action}`, {}) as Promise<any>
  }
}

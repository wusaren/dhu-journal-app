<template>
  <section class="agent-panel">
    <div class="panel-header">
      <div class="panel-heading">
        <el-icon class="assistant-mark"><ChatDotRound /></el-icon>
        <h3>论文助手</h3>
      </div>
      <div class="panel-controls">
        <span class="task-status" :class="{ 'is-pending': loading }" role="status">{{ taskStatus }}</span>
        <el-tooltip content="收起助手" placement="bottom" :disabled="!props.active" :show-after="350">
          <el-button text circle aria-label="收起助手" @click="emit('collapse')"><el-icon><DArrowRight /></el-icon></el-button>
        </el-tooltip>
        <el-tooltip content="关闭助手（保留对话）" placement="bottom" :disabled="!props.active" :show-after="350">
          <el-button text circle aria-label="关闭助手" @click="emit('close')"><el-icon><Close /></el-icon></el-button>
        </el-tooltip>
      </div>
    </div>

    <div class="conversation-toolbar">
      <el-select v-model="conversationId" size="small" aria-label="历史对话" :disabled="loading || historyLoading || paperTaskLoading" @change="switchConversation">
        <el-option v-for="conversation in conversations" :key="conversation.id" :label="conversation.title" :value="conversation.id" />
      </el-select>
      <el-tooltip content="新建对话" :show-after="350"><el-button circle text :disabled="loading || historyLoading || paperTaskLoading" aria-label="新建对话" @click="loadConversations(true)"><el-icon><Plus /></el-icon></el-button></el-tooltip>
      <el-tooltip content="答复偏好" :show-after="350"><el-button circle text aria-label="答复偏好" @click="preferencesDialog?.open()"><el-icon><Setting /></el-icon></el-button></el-tooltip>
      <el-tooltip content="删除当前对话" :show-after="350"><el-button circle text :disabled="loading || historyLoading || paperTaskLoading || !conversationId" aria-label="删除当前对话" @click="deleteConversation"><el-icon><Delete /></el-icon></el-button></el-tooltip>
    </div>
    <AssistantWorkspaceHint v-if="workspaceHint" :key="workspaceHint.snapshot.area" :hint="workspaceHint"
      :disabled="loading || historyLoading || paperTaskLoading" @ask="sendMessage" />
    <details v-if="paperTasks.length" class="paper-tasks" open>
      <summary><span>论文待办 <span class="paper-task-count">{{ paperTasks.length }}</span></span></summary>
      <ul aria-label="当前对话的论文待办">
        <li v-for="task in paperTasks" :key="task.task_id" :class="{ 'selected-task': selectedPaperTask?.task_id === task.task_id }">
          <div class="paper-task-label">
            <strong :title="paperTaskTitle(task)">{{ paperTaskTitle(task) }}</strong>
            <span>{{ paperTaskScope(task) }} · {{ paperTaskStatus(task) }}</span>
          </div>
          <el-button text size="small" :disabled="paperTaskControlsDisabled" :aria-label="`继续 ${paperTaskTitle(task)}`" @click="selectPaperTask(task)">
            <el-icon><ArrowRight /></el-icon>继续
          </el-button>
          <el-tooltip content="取消此待办" :show-after="350">
            <el-button text circle size="small" :disabled="paperTaskControlsDisabled" :aria-label="`取消待办 ${paperTaskTitle(task)}`" @click="cancelPaperTask(task)"><el-icon><Close /></el-icon></el-button>
          </el-tooltip>
        </li>
      </ul>
    </details>
    <div class="transcript">
    <div ref="messageList" class="message-list" role="log" aria-label="助手对话" @scroll="updateScrollPosition">
      <div v-if="messages.length === 0" class="empty-state">
        <div class="empty-icon">
          <el-icon><ChatDotRound /></el-icon>
        </div>
        <strong>{{ workspaceHint?.snapshot.advice_id ? '想了解这份建议的哪一章？' : workspaceHint?.snapshot.report_run ? '想核对这份报告的哪一项？' : workspaceHint ? '关于' + workspaceHint.snapshot.area + '，你想了解什么？' : '今天想处理哪篇论文？' }}</strong>
        <div class="quick-actions">
          <button v-for="prompt in quickPrompts" :key="prompt" @click="messageText = prompt; focusComposer()">
            {{ prompt }}<el-icon><ArrowRight /></el-icon>
          </button>
        </div>
      </div>

      <div
        v-for="item in messages"
        :key="item.id"
        class="message-row"
        :class="item.sender"
      >
        <div class="message-bubble">
          <div class="message-meta">
            <span>{{ item.sender === 'user' ? '你' : '论文助手' }}</span>
            <time>{{ item.time }}</time>
          </div>
          <div v-if="item.paper && !(item.execution?.kind === 'paper_check' && item.execution.target.title)" class="message-paper"><el-icon><Document /></el-icon><span>{{ item.paper.title }}<template v-if="item.paper.id"> · #{{ item.paper.id }}</template></span></div>
          <details v-if="item.files && item.files.length > 1" class="message-attachments">
            <summary><el-icon><Document /></el-icon>{{ item.files.length }} 份附件</summary>
            <ul><li v-for="(file, index) in item.files" :key="index">{{ file }}</li></ul>
          </details>
          <div v-if="item.batchId" class="message-paper"><el-icon><FolderOpened /></el-icon><span>批量检测批次 #{{ item.batchId }}</span></div>
          <div v-if="item.execution?.kind === 'paper_check' || item.inputStatus" class="execution-summary" aria-label="单篇检查状态">
            <div class="execution-summary-heading">
              <el-icon aria-hidden="true"><Document /></el-icon>
              <strong>{{ item.execution?.target.title || item.inputStatus?.title || '论文检查' }}</strong>
              <span v-if="item.inputStatus">{{ item.inputStatus.label }}</span>
              <span v-else-if="item.execution">{{ item.execution.confirmation_id && item.execution.confirmation_id !== scopeConfirmationId
                ? '范围变更提议' : executionStateLabel[item.execution.state] }}</span>
            </div>
            <dl v-if="item.execution && (!item.inputStatus || item.execution.target.title)">
              <div><dt>{{ item.execution.proposed_checks?.length ? '原待办范围' : '检查范围' }}</dt><dd>{{ checkScopeLabel(item.execution.checks) }}</dd></div>
              <div v-if="item.execution.proposed_checks?.length"><dt>本轮拟改为</dt><dd>{{ checkScopeLabel(item.execution.proposed_checks) }}</dd></div>
            </dl>
          </div>
          <div v-if="item.activity" class="request-activity">
            <div class="activity-heading" aria-live="polite">
              <el-icon class="activity-spinner" aria-hidden="true"><Refresh /></el-icon>
              <strong>{{ activityLabels[item.activity.phase] || activityLabels.processing_request }}</strong>
            </div>
            <ul v-if="item.activity.operations.length" aria-label="正在处理的操作">
              <li v-for="(operation, index) in item.activity.operations" :key="`${operation.action}-${index}`">
                <span>{{ operationLabels[operation.action] }}</span>
                <span :class="['activity-state', operation.status]">{{ operationStates[operation.status] }}</span>
              </li>
            </ul>
          </div>
          <AgentMessageContent v-else-if="item.sender === 'agent'" :text="item.text"
            :chapter-headings="item.adviceFocus ? adviceTargets(item).map(c => '第' + c.number + '章 ' + c.title) : undefined" />
          <p v-else class="user-text">{{ item.text }}</p>
          <details v-if="adviceTargets(item).length" class="advice-jumps">
            <summary>核对回答中的章节</summary>
            <button v-for="chapter in adviceTargets(item)" :key="chapter.number" type="button"
              :aria-label="chapter.hasPassages ? `查看第${chapter.number}章引用原文` : `定位第${chapter.number}章`"
              @click="openAdviceTarget(item, chapter.number)">
              <span>第{{ chapter.number }}章 · {{ chapter.title }}</span>
              <span>{{ chapter.hasPassages ? '查看原文' : '定位章节' }}<el-icon><ArrowRight /></el-icon></span>
            </button>
          </details>
          <div v-if="scopeConfirmationId && item.execution?.confirmation_id === scopeConfirmationId" class="scope-actions">
            <el-button size="small" type="primary" :icon="Check" :disabled="paperTaskControlsDisabled || !!uploadFiles.length || !!selectedHistoryResult"
              @click="resolveCheckScope(item.execution, 'accept')">按新范围继续</el-button>
            <el-button size="small" :icon="Close" :disabled="paperTaskControlsDisabled"
              @click="resolveCheckScope(item.execution, 'withdraw')">撤回范围变更</el-button>
          </div>
          <div v-if="item.batchProgress" class="execution-diagnostic">
            <strong>{{ item.execution?.kind === 'batch_format' ? executionStateLabel[item.execution.state] : jobStateLabel(item.batchProgress.status) }}</strong>
            <span>{{ item.batchProgress.processed }} / {{ item.batchProgress.total }} 篇已处理，执行失败 {{ item.batchProgress.failed }} 篇</span>
          </div>
          <div v-if="item.batchProgress?.status === 'interrupted' && !item.readOnlyProgress && item.batchProgress.jobId !== backgroundJob?.job_id" class="report-actions">
            <el-button v-if="item.batchProgress.canResume" size="small" plain :disabled="jobLoading" @click="confirmBatchResume(item.batchProgress.jobId, item.batchProgress.remaining)">
              <el-icon><Refresh /></el-icon>{{ item.batchProgress.remaining ? '续做未完成论文' : '完成批次收尾' }}
            </el-button>
            <el-button v-else-if="item.batchProgress.stopPending" size="small" text :disabled="jobLoading" @click="changeJob('cancel', item.batchProgress.jobId)">确认停止批次</el-button>
            <span v-else-if="item.batchProgress.blockReason" class="page-note">{{ item.batchProgress.blockReason }}</span>
          </div>
          <div v-if="item.pdfJob" class="execution-diagnostic">
            <strong>PDF 信息提取 · {{ item.execution?.kind === 'pdf_extract' ? executionStateLabel[item.execution.state] : jobStateLabel(item.pdfJob.status) }}</strong>
          </div>
          <div v-if="item.pdfJob && item.pdfJob.jobId !== backgroundJob?.job_id" class="report-actions">
            <el-button v-if="item.pdfJob.canRecover && !item.readOnlyProgress" size="small" plain :disabled="jobLoading" @click="changeJob('recover-pdf', item.pdfJob.jobId)">
              <el-icon><Refresh /></el-icon>查询原提取任务
            </el-button>
            <el-button v-if="item.pdfJob.status === 'completed'" size="small" text @click="openReportAction(`/api/agent/jobs/${item.pdfJob.jobId}/metadata`)">
              <el-icon><Document /></el-icon>论文信息 JSON
            </el-button>
          </div>
          <div v-if="item.diagnostic && diagnosticLabels[item.diagnostic.code] && !(item.inputStatus && item.diagnostic.code === 'needs_input')" class="execution-diagnostic">
            <strong>{{ diagnosticLabels[item.diagnostic.code] }}</strong>
            <span>{{ item.readOnlyProgress && item.diagnostic.next_action === 'resume_pending'
              ? '请回到原对话续做' : diagnosticActions[item.diagnostic.next_action] }}</span>
          </div>
          <details v-if="item.operations?.length || item.planSteps?.length" class="operation-record">
            <summary>本轮操作 <span v-if="item.operations?.length">{{ item.operations.length }}</span></summary>
            <template v-if="item.planSteps?.length"><strong class="operation-heading">拟定步骤</strong><ol><li v-for="(step, index) in item.planSteps" :key="index">{{ step }}</li></ol></template>
            <strong v-if="item.operations?.length" class="operation-heading">执行记录</strong>
            <ul><li v-for="(operation, index) in item.operations" :key="index"><span>{{ operation.label }}</span><span class="operation-state">{{ operation.state }}</span></li></ul>
          </details>
          <div v-if="item.detailPages?.length" class="detail-pages">
            <div v-for="(page, index) in item.detailPages" :key="`${page.section}-${page.offset}-${index}`" class="detail-page">
              <div class="detail-page-label"><el-icon><Document /></el-icon><strong>{{ page.label }}</strong><span v-if="page.module">{{ page.module }}</span><span v-if="page.history_ref">{{ page.history_ref }}</span></div>
              <p class="page-count">{{ page.display }}</p>
              <span v-if="page.section === 'format_issues'" class="page-note">诊断说明条数，不是格式规则检查项数</span>
              <template v-if="!item.readOnlyProgress">
                <el-button v-if="page.next_offset !== null" size="small" text :disabled="!canContinuePage(page)" @click="continueDetails(page)">
                  继续查看<el-icon><ArrowRight /></el-icon>
                </el-button>
                <span v-else class="page-end">已到最后一页</span>
              </template>
            </div>
          </div>
          <details v-if="item.sources?.length" class="evidence-sources">
            <summary><el-icon><Collection /></el-icon>依据与来源 <span>{{ item.sources.length }}</span></summary>
            <ul>
              <li v-for="(source, index) in item.sources" :key="index">
                <strong>{{ source.kind === 'knowledge_paper' ? '参考论文原文' : source.kind === 'school_knowledge' ? '学校规范与模板' : source.kind === 'project_template' ? '当前项目模板' : source.kind === 'batch_records' ? '已有批次记录' : '已有检测记录' }}</strong>
                <span v-if="source.batch_id">批次 #{{ source.batch_id }}<template v-if="source.snapshot_sha256"> · 快照 {{ source.snapshot_sha256.slice(0, 12) }}</template></span>
                <code v-if="source.path">{{ source.path }}</code>
                <span v-if="source.title">{{ source.title }}<template v-if="source.file_id"> · #{{ source.file_id }}</template></span>
                <template v-if="source.kind === 'knowledge_paper'"><span>{{ source.section }}</span><el-button v-if="source.citation_id" text :icon="View" @click="showKnowledgeExcerpt(source.citation_id, source.resource_id, source.sha256)">查看引用原文</el-button></template>
                <template v-if="source.kind === 'school_knowledge'"><span>{{ source.section }}</span><span>{{ source.version }} · 适用版本待确认</span><el-button v-if="source.citation_id" text :icon="View" class="source-excerpt-button" @click="showKnowledgeExcerpt(source.citation_id)">查看引用条款</el-button></template>
                <span v-if="source.task_id" class="source-reference">任务 {{ source.task_id }}</span>
                <span v-if="source.sha256" class="source-reference" :title="source.sha256">SHA-256 {{ source.sha256.slice(0, 12) }}</span>
              </li>
            </ul>
          </details>
          <div v-if="item.requestId && (item.batchProgress || item.pdfJob || ['uncertain', 'in_progress', 'blocked'].includes(item.status || ''))" class="report-actions">
            <el-button size="small" plain :disabled="loading" @click="queryTask(item)">
              <el-icon><Refresh /></el-icon>
              {{ item.batchProgress ? '查看批次进度' : item.pdfJob ? '查看提取进度' : '查看进度' }}
            </el-button>
          </div>
          <div v-if="item.status === 'not_found' && item.requestId && pendingSubmissions.has(item.requestId)" class="report-actions">
            <el-button size="small" plain :disabled="loading" @click="retrySubmission(item)">
              <el-icon><Refresh /></el-icon>
              重试发送
            </el-button>
          </div>
          <div v-if="item.files?.length && !item.paper" class="file-list">
            <el-tag
              v-for="file in item.files"
              :key="file"
              size="small"
              effect="plain"
            >
              {{ file }}
            </el-tag>
          </div>
          <div v-if="item.batchChoices?.length" class="batch-choices">
            <div v-for="batch in item.batchChoices" :key="batch.batch_id" class="batch-choice">
              <el-button size="small" text :disabled="fileStore.busy || item.id !== latestAgentMessageId" @click="sendMessage(`选择批次 #${batch.batch_id}，继续刚才的批次任务，不重新检测。`)">批次 #{{ batch.batch_id }}<el-icon><ArrowRight /></el-icon></el-button>
              <span>{{ batchStateLabel(batch.status) }} · 登记 {{ batch.declared_total }} 篇</span>
            </div>
          </div>
          <details v-if="item.batchPapers?.length" class="batch-paper-records">
            <summary>单篇记录与文件入口<template v-if="item.batchPapersTruncated">（前 {{ item.batchPapers.length }} 篇，完整列表见报告）</template></summary>
            <div v-for="paper in item.batchPapers" :key="paper.paper_id" class="batch-paper-row">
              <strong>#{{ paper.paper_id }} · {{ paper.filename }}</strong><span>{{ paper.outcome }}</span>
              <div class="report-actions"><el-button v-for="action in paper.actions" :key="action.url" size="small" text @click="openReportAction(action.url)"><el-icon><Document /></el-icon>{{ action.label }}</el-button></div>
            </div>
          </details>
          <div v-if="item.suggestions?.length" class="suggestion-actions">
            <el-button
              v-for="suggestion in item.suggestions"
              :key="suggestion"
              size="small"
              plain
              :disabled="fileStore.busy || item.id !== latestAgentMessageId"
              @click="sendMessage(suggestion)"
            >
              {{ suggestion }}
            </el-button>
          </div>
          <div v-if="item.preferenceProposal" class="suggestion-actions">
            <el-button size="small" text :icon="Setting" @click="preferencesDialog?.open(item.preferenceProposal)">
              {{ item.preferenceProposal === 'enable_priority_three' ? '确认保存偏好' : '确认移除偏好' }}
            </el-button>
          </div>
          <div v-if="item.cards?.length" class="message-cards">
            <div v-for="card in item.cards" :key="card.title" class="message-card">
              <span>{{ card.title }}</span>
              <strong>{{ card.primary }}</strong>
              <p>{{ card.secondary }}</p>
            </div>
          </div>
          <div v-if="item.actions?.length" class="report-actions">
            <el-button v-if="singleReportId(item)" size="small" plain :icon="View" @click="previewSingleReport(item)">预览报告</el-button>
            <el-button
              v-for="action in item.actions"
              :key="action.url"
              size="small"
              plain
              @click="openReportAction(action.url)"
            >
              {{ action.label }}
            </el-button>
          </div>
        </div>
      </div>

    </div>
    <el-tooltip v-if="messages.length && !followLatest" content="回到最新消息" placement="top">
      <button type="button" class="jump-latest" aria-label="回到最新消息" @click="jumpLatest"><el-icon><Bottom /></el-icon></button>
    </el-tooltip>
    </div>

    <section v-if="backgroundJob" class="background-work" aria-label="后台任务">
        <div class="work-heading"><strong>{{ backgroundJob.kind === 'pdf_extract' ? 'PDF信息提取' : '批量格式检测' }}</strong><span>{{ backgroundExecution ? executionStateLabel[backgroundExecution.state] : jobStateLabel(backgroundJob.status) }}</span></div>
        <p v-if="backgroundJob.total">{{ backgroundJob.processed || 0 }} / {{ backgroundJob.total }} 篇已处理，执行失败 {{ backgroundJob.failed || 0 }} 篇</p>
        <p v-else class="work-files">{{ (backgroundJob.files || []).join('、') }}</p>
        <p v-if="backgroundJob.status === 'interrupted' && backgroundJob.can_resume && backgroundJob.remaining">待完成 {{ backgroundJob.remaining }} 篇</p>
        <p v-if="backgroundJob.resume_block_reason">{{ backgroundJob.resume_block_reason }}</p>
        <div class="work-actions">
          <el-button size="small" text :disabled="jobLoading" @click="refreshJob"><el-icon><Refresh /></el-icon>查询进度</el-button>
          <el-button v-if="backgroundJob.kind === 'pdf_extract' && !backgroundJob.extraction_consent && backgroundJob.status === 'staged' && !hasPdfAttachment" size="small" text :disabled="jobLoading" @click="changeJob('consent')">允许交给MinerU处理</el-button>
          <el-button v-if="backgroundJob.kind === 'pdf_extract' && backgroundJob.can_recover_pdf" size="small" text :disabled="jobLoading" @click="changeJob('recover-pdf')"><el-icon><Refresh /></el-icon>查询原提取任务</el-button>
          <el-button v-if="backgroundJob.kind === 'batch_format' && backgroundJob.status === 'running'" size="small" text :disabled="jobLoading" @click="changeJob('cancel')"><el-icon><Close /></el-icon>停止后续论文</el-button>
          <el-button v-if="backgroundJob.status === 'interrupted' && backgroundJob.can_resume" size="small" text :disabled="jobLoading" @click="confirmBatchResume(backgroundJob.job_id, backgroundJob.remaining)"><el-icon><Refresh /></el-icon>{{ backgroundJob.remaining ? '续做未完成论文' : '完成批次收尾' }}</el-button>
          <el-button v-if="backgroundJob.status === 'interrupted' && backgroundJob.stop_pending" size="small" text :disabled="jobLoading" @click="changeJob('cancel')">确认停止批次</el-button>
          <el-button v-if="backgroundJob.status === 'completed' && backgroundJob.failed > 0" size="small" text :disabled="jobLoading" @click="changeJob('retry')"><el-icon><Refresh /></el-icon>仅重试执行失败论文</el-button>
          <el-button v-if="backgroundJob.batch_id && ['completed', 'cancelled'].includes(backgroundJob.status)" size="small" text :disabled="loading" @click="sendMessage(`分析批次 #${backgroundJob.batch_id} 并导出报告，不重新检测。`)"><el-icon><Document /></el-icon>分析并导出报告</el-button>
          <el-button v-for="artifact in backgroundJob.result?.artifacts || []" :key="artifact.url" size="small" text @click="openReportAction(artifact.url)"><el-icon><Document /></el-icon>{{ artifact.label }}</el-button>
        </div>
        <details v-if="backgroundJob.result?.metadata" class="metadata-review"><summary>提取结果待人工核对</summary><pre>{{ JSON.stringify(backgroundJob.result.metadata, null, 2) }}</pre></details>
        <p v-if="backgroundJob.result?.message">{{ backgroundJob.result.message }}</p>
    </section>
    <div class="composer">
      <div class="composer-context">
      <div v-if="selectedHistoryResult" class="current-paper" role="status">
        <el-icon><Link /></el-icon>
        <div class="current-paper-name">
          <span>检测引用 · 只读 · R-{{ selectedHistoryResult.run_id.slice(0, 12) }}</span>
          <strong :title="selectedHistoryResult.title">{{ selectedHistoryResult.title }}</strong>
        </div>
        <el-button text circle :disabled="loading" aria-label="移除检测引用" @click="selectedHistoryResult = null">
          <el-icon><Close /></el-icon>
        </el-button>
      </div>
      <div v-if="selectedPaperTask" class="paper-task-selection" role="status">
        <el-icon><Document /></el-icon>
        <div><strong :title="paperTaskTitle(selectedPaperTask)">{{ paperTaskTitle(selectedPaperTask) }}</strong><span>{{ paperTaskScope(selectedPaperTask) }} · {{ pendingReady ? '可发送' : paperTaskStatus(selectedPaperTask) }}</span></div>
        <el-button text size="small" :disabled="paperTaskControlsDisabled" @click="selectPaperTask(null)">退出续做</el-button>
      </div>
      <section v-if="activeClarification && (selectedPaperTask || latestAgentMessageId) && (!selectedPaperTask || activeClarification.options.length)
          && (hasTaskFile || !wordCheckInputStatus(activeClarification))" class="task-completion" aria-label="补充当前任务">
        <div class="task-completion-heading"><strong>{{ selectedTaskOption?.label || activeClarification.title }}</strong><span>{{ completionState }}</span></div>
        <el-radio-group v-if="activeClarification.options.length" v-model="selectedTaskIntent" size="small" aria-label="检查类型" :disabled="fileStore.busy">
          <el-radio-button v-for="option in activeClarification.options" :key="option.intent" :value="option.intent">{{ option.label }}</el-radio-button>
        </el-radio-group>
      </section>
      <el-checkbox v-if="hasPdfAttachment && !selectedHistoryResult" v-model="pdfConsent" :disabled="loading" class="pdf-consent">允许将本次PDF交给已配置的MinerU服务处理</el-checkbox>
      <div v-if="fileStore.currentFile && !uploadFiles.length && !selectedHistoryResult && (!readingPage || draftAttachmentId || selectedPaperTask)" class="current-paper">
        <el-icon><Document /></el-icon>
        <div class="current-paper-name">
          <span>当前{{ fileStore.currentFile.selection_source === 'pdf_paper' ? '期刊论文' : fileStore.currentFile.file_type === 'pdf' ? 'PDF原件' : fileStore.currentFile.format_profile === 'english_journal' ? '英文期刊DOCX' : '硕士论文' }} · #{{ fileStore.currentFile.file_id }}</span>
          <el-tooltip :content="fileStore.currentFile.title" placement="top">
            <strong>{{ fileStore.currentFile.title }}</strong>
          </el-tooltip>
        </div>
        <el-tooltip content="取消选择" placement="top">
          <el-button text circle :disabled="fileStore.busy || paperTaskLoading || !!selectedPaperTask?.file_id" aria-label="取消选择论文" @click="clearFile">
            <el-icon><Close /></el-icon>
          </el-button>
        </el-tooltip>
      </div>
      <div v-if="uploadFiles.length" class="selected-files">
        <span class="pending-upload-label">待上传</span>
        <el-tag
          v-for="file in uploadFiles"
          :key="file.uid"
          closable
          effect="plain"
          size="small"
          @close="removeSelectedFile(file.uid)"
        >
          {{ file.name }}
        </el-tag>
      </div>

      </div>
      <div class="composer-box">
        <el-input
          ref="composerInput"
          v-model="messageText"
          type="textarea"
          :autosize="{ minRows: 1, maxRows: 4 }"
          resize="none"
          aria-label="给论文助手发消息"
          :placeholder="workspaceHint?.snapshot.knowledge_paper ? '询问这篇论文的章节安排或某一章…' : workspaceHint?.snapshot.batch_result_id ? '询问本批次未达标的论文和检查项…' : workspaceHint?.snapshot.batch_queue ? '核对本批次的论文和检测项…' : workspaceHint?.snapshot.advice_id ? '询问这份建议的章节安排或引用…' : workspaceHint?.snapshot.report_run ? '询问这份报告的判断或依据…' : '询问论文检测问题...'"
          @keydown.enter.exact="handleComposerEnter"
          @keydown.ctrl.enter.prevent="insertNewline"
        />

        <div class="composer-actions">
          <el-upload
            v-if="!readingPage"
            v-model:file-list="uploadFiles"
            class="upload-zone"
            :auto-upload="false"
            :limit="selectedPaperTask ? 1 : 20"
            :accept="selectedPaperTask ? '.docx' : activeClarification?.fileType === 'pdf' ? '.pdf' : '.docx,.pdf'"
            :multiple="!selectedPaperTask"
            :show-file-list="false"
            :disabled="fileStore.busy || paperTaskLoading || !!selectedPaperTask?.file_id || !!selectedHistoryResult"
            :on-change="validateUpload"
            :on-exceed="uploadLimitExceeded"
          >
            <el-tooltip content="添加论文" placement="top">
              <el-button class="icon-button" circle text :disabled="fileStore.busy || paperTaskLoading || !!selectedPaperTask?.file_id || !!selectedHistoryResult" aria-label="上传论文">
                <el-icon><UploadFilled /></el-icon>
              </el-button>
            </el-tooltip>
          </el-upload>

          <el-button v-if="!readingPage" text :disabled="fileStore.busy || paperTaskLoading || !!selectedPaperTask?.file_id || !!selectedHistoryResult" @click="openFilePicker">
            <el-icon><FolderOpened /></el-icon>
            已有论文
          </el-button>
          <el-tooltip v-if="!readingPage" content="引用历史检测（只读）" :show-after="350">
            <el-button text circle :disabled="!activeConversationId || paperTaskControlsDisabled || !!selectedPaperTask || !!uploadFiles.length"
              aria-label="引用检测" @click="openReferencePicker"><el-icon><Link /></el-icon></el-button>
          </el-tooltip>

          <el-button
            class="send-button"
            type="primary"
            circle
            :loading="loading"
            :disabled="!canSend"
            aria-label="发送消息"
            @click="sendMessage()"
          >
            <el-icon><Position /></el-icon>
          </el-button>
        </div>
      </div>
    </div>

    <el-dialog v-model="filePickerOpen" title="选择已有论文" width="min(640px, calc(100vw - 32px))" append-to-body>
      <div class="file-picker-toolbar">
        <el-radio-group v-model="filePickerType" class="file-type-switch" size="small" aria-label="已有论文来源" @change="changePickerType"><el-radio-button value="masters">硕士论文</el-radio-button><el-radio-button value="english">英文期刊</el-radio-button><el-radio-button v-if="canSelectPdf && !selectedPaperTask" value="journals">期刊论文</el-radio-button><el-radio-button v-if="canSelectPdf && !selectedPaperTask" value="originals">PDF原件</el-radio-button></el-radio-group>
        <el-tooltip content="刷新论文列表" :show-after="350"><el-button circle text aria-label="刷新论文列表" :disabled="filesLoading" @click="loadExistingFiles"><el-icon><Refresh /></el-icon></el-button></el-tooltip>
      </div>
      <el-input v-model="fileSearch" placeholder="搜索论文标题或文件名" clearable aria-label="搜索已有论文" @input="scheduleFileSearch" />
      <el-alert v-if="filePickerError" :title="filePickerError" type="error" :closable="false" class="file-picker-error" />
      <el-table v-loading="filesLoading" :data="filteredFiles" :row-key="existingFileKey" max-height="360" class="file-picker-table" empty-text="暂无匹配的论文">
        <el-table-column prop="title" label="论文" min-width="150">
          <template #default="scope">
            <span class="file-picker-title">{{ scope.row.title }}</span>
            <div class="file-picker-meta">{{ scope.row.file_type.toUpperCase() }} · #{{ scope.row.id }} · {{ scope.row.submitDate }}</div>
            <div v-if="scope.row.selection_source === 'pdf_paper'" class="file-picker-meta">单篇论文 · 刊内页码 {{ scope.row.page_start ?? '-' }}-{{ scope.row.page_end ?? '-' }}</div>
            <div v-if="scope.row.available === false" class="file-picker-unavailable">{{ scope.row.unavailable_reason }}</div>
          </template>
        </el-table-column>
        <el-table-column width="90" align="right">
          <template #default="scope">
            <el-button text type="primary" :disabled="fileStore.busy || scope.row.available === false" @click="selectExistingFile(scope.row.id, scope.row.selection_source)">选择</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div class="file-picker-summary">共 {{ filteredFiles.length }} {{ filePickerType === 'originals' ? '份原件' : '篇论文' }}</div>
      <p v-if="filePickerTruncated" class="file-picker-meta">匹配记录较多，请缩小检索范围。</p>
    </el-dialog>
    <el-dialog v-model="referencePickerOpen" title="引用历史检测" width="min(640px, calc(100vw - 32px))" append-to-body>
      <el-input v-model="referenceSearch" maxlength="160" placeholder="搜索论文或对话名称" clearable
        aria-label="搜索检测记录" @input="scheduleReferenceSearch" />
      <el-alert v-if="referenceError" :title="referenceError" type="error" :closable="false" class="file-picker-error" />
      <el-table v-loading="referenceLoading" :data="referenceRows" max-height="340" class="file-picker-table"
        empty-text="其他对话暂无可引用的检测">
        <el-table-column label="检测记录" min-width="145">
          <template #default="{ row }">
            <span class="file-picker-title">{{ row.title || `论文 #${row.file_id}` }}</span>
            <div class="file-picker-meta">{{ row.conversation_title }} · {{ referenceTime(row.updated_at) }}</div>
            <div class="file-picker-meta">{{ referenceChecks(row.checks) }} · R-{{ row.run_id.slice(0, 12) }}</div>
          </template>
        </el-table-column>
        <el-table-column width="76" align="right">
          <template #default="{ row }">
            <el-button text type="primary" :disabled="referenceLoading" @click="chooseReferenceResult(row)">引用</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="referenceOffset || referenceNext !== null" class="reference-pagination">
        <el-button size="small" text :disabled="referenceLoading || referenceOffset === 0" @click="loadReferenceResults(Math.max(0, referenceOffset - 15))">上一页</el-button>
        <el-button size="small" text :disabled="referenceLoading || referenceNext === null" @click="loadReferenceResults(referenceNext ?? 0)">下一页</el-button>
      </div>
    </el-dialog>
    <SingleFormatReport v-model="reportPreviewOpen" :file-id="reportPreviewId" />
    <KnowledgeExcerpt v-model="knowledgeExcerptOpen" :citation-id="knowledgeExcerptId" :expected-resource-id="excerptPaper" :expected-sha256="excerptVersion" />
    <AgentPreferencesDialog ref="preferencesDialog" />
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, toRef, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import type { UploadFile, UploadUserFile } from 'element-plus'
import { ArrowRight, Bottom, ChatDotRound, Check, Close, Collection, DArrowRight, Delete, Document, FolderOpened, Link, Plus, Position, Refresh, Setting, UploadFilled, View } from '@element-plus/icons-vue'
import AssistantWorkspaceHint from './AssistantWorkspaceHint.vue'
import { agentService, type AgentActivityPhase, type AgentChatResponse, type AgentDetailPage, type AgentEvidenceSource, type AgentExecution, type AgentExecutionDiagnostic, type AgentExistingFile, type AgentFileCatalog, type AgentFileSelection, type AgentFileSource, type AgentHistoryReference, type AgentHistoryResult, type AgentPageContext, type AgentPaperTask, type AgentPaperTaskData, type AgentPreferenceProposal, type AgentRequestActivity, type AgentScopeAction } from '@/api/agentService'
import { checkScopeLabel, executionStateLabel, taskClarification, resumeTaskText, wordCheckInputStatus } from '@/api/agentTaskUi'
import AgentMessageContent from './AgentMessageContent.vue'
import AgentPreferencesDialog from './AgentPreferencesDialog.vue'
import SingleFormatReport from './SingleFormatReport.vue'
import KnowledgeExcerpt from './KnowledgeExcerpt.vue'
import { useAgentFileStore } from '@/stores/agentFileStore'
import { usePageAssistant } from '@/composables/usePageAssistant'

const knowledgeExcerptOpen = ref(false), knowledgeExcerptId = ref('')
const preferencesDialog = ref<{ open: (proposal?: AgentPreferenceProposal) => Promise<void> } | null>(null)
const excerptPaper = ref<string>(), excerptVersion = ref<string>()
const showKnowledgeExcerpt = (id: string, resource?: string, version?: string) => { knowledgeExcerptId.value = id; excerptPaper.value = resource; excerptVersion.value = version; knowledgeExcerptOpen.value = true }

interface ChatMessage {
  adviceFocus?: AgentChatResponse['advice_focus']
  id: number
  sender: 'user' | 'agent'
  text: string
  time: string
  files?: string[]
  options?: ClarificationOption[]
  suggestions?: string[]
  preferenceProposal?: AgentPreferenceProposal
  cards?: ResultCard[]
  actions?: ReportAction[]
  missingSlots?: string[]
  requestId?: string
  relatedRequestId?: string
  status?: string
  activity?: AgentRequestActivity
  execution?: AgentExecution
  inputStatus?: ReturnType<typeof wordCheckInputStatus>
  diagnostic?: AgentExecutionDiagnostic
  readOnlyProgress?: boolean
  sources?: AgentEvidenceSource[]
  detailPages?: AgentDetailPage[]
  paper?: { id: number | null; title: string }
  operations?: { label: string; state: string }[]
  planSteps?: string[]
  batchId?: number
  batchProgress?: ReturnType<typeof batchProgressInfo>
  pdfJob?: { jobId: string; status: string; canRecover: boolean }
  batchChoices?: { batch_id: number; status: string; declared_total: number }[]
  batchPapers?: { paper_id: number; filename: string; outcome: string; actions: ReportAction[] }[]
  batchPapersTruncated?: boolean
}

interface Submission {
  conversationId?: string
  paperTaskId?: string
  requestId: string
  text: string
  files: File[]
  page: AgentPageContext
  fileSelection?: AgentFileSelection
  historyReference?: AgentHistoryReference
  scopeAction?: AgentScopeAction
  paper?: { id: number | null; title: string }
}

interface ClarificationOption {
  intent: string
  label: string
  message: string
  score?: number
}

interface ResultCard {
  title: string
  primary: string
  secondary: string
}

interface ReportAction {
  label: string
  url: string
}

const defaultQuickPrompts = [
  '帮我检查这篇论文格式',
  '帮我看看专业术语有没有问题',
  '检查这篇论文的结构是否合理',
  '核对这篇论文的数值是否一致',
  '查看已有检测结果'
]

const props = withDefaults(defineProps<{ active?: boolean; owner: string }>(), { active: true })
const workspaceHint = usePageAssistant(() => props.owner)
const readingPage = computed(() => !!(workspaceHint.value?.snapshot.advice_id || workspaceHint.value?.snapshot.report_run || workspaceHint.value?.snapshot.batch_queue || workspaceHint.value?.snapshot.batch_result_id || workspaceHint.value?.snapshot.knowledge_paper))
const emit = defineEmits<{ collapse: []; close: [] }>()
function adviceTargets(item: ChatMessage) {
  const hint = workspaceHint.value, focus = item.adviceFocus
  if (!focus || !hint?.adviceNavigation || focus.version !== hint.snapshot.advice_id) return []
  const numbers = focus.displayed_chapters ?? focus.chapters
  return hint.adviceNavigation.chapters.filter(chapter => Array.isArray(numbers) && numbers.includes(chapter.number))
}
async function openAdviceTarget(item: ChatMessage, number: number) {
  const target = adviceTargets(item).find(row => row.number === number)
  if (!target || !item.adviceFocus) return
  if (!target.hasPassages && window.matchMedia('(max-width: 1080px)').matches) {
    emit('collapse')
    await nextTick()
  }
  workspaceHint.value?.adviceNavigation?.open(item.adviceFocus.version, number)
}
const composerInput = ref<{ focus: () => void } | null>(null)
const messageList = ref<HTMLElement | null>(null)
const followLatest = ref(true)
let instanceActive = true
let savedScrollTop = 0
const focusComposer = () => composerInput.value?.focus()
defineExpose({ focusComposer })

const updateScrollPosition = () => {
  const list = messageList.value
  if (list) followLatest.value = list.scrollHeight - list.scrollTop - list.clientHeight < 60
}
const scrollToLatest = async () => {
  await nextTick()
  if (props.active && followLatest.value && messageList.value) messageList.value.scrollTop = messageList.value.scrollHeight
}
function jumpLatest() { followLatest.value = true; void scrollToLatest() }
watch(() => props.active, async active => {
  if (!active) { savedScrollTop = messageList.value?.scrollTop || 0; return }
  await nextTick()
  if (messageList.value) messageList.value.scrollTop = followLatest.value ? messageList.value.scrollHeight : savedScrollTop
})
const route = useRoute()
const isEnglishPage = computed(() => route.path === '/english-journal-review'
  || (route.path === '/journal-papers' && route.query.view === 'english'))
const isJournalFilesPage = computed(() => route.path === '/paper-management'
  || (route.path === '/journal-papers' && (!route.query.view || route.query.view === 'papers')))
const quickPrompts = computed(() => {
  if (workspaceHint.value?.snapshot.batch_queue) return ['本批次选了哪些论文和检测项？']
  if (workspaceHint.value?.snapshot.knowledge_paper) return ['这篇论文的章节是怎么安排的？']
  if (workspaceHint.value?.snapshot.batch_result_id) return ['哪几篇没达到阈值，具体是哪些项没通过？']
  if (workspaceHint.value?.snapshot.advice_id) return ['为什么第一章这样安排？', '这份写作建议实际引用了哪些论文？']
  if (workspaceHint.value?.snapshot.report_run) return workspaceHint.value.snapshot.report_run.endsWith('-structure')
    ? ['这份报告的参照论文分别能参考什么？', '这份报告怎样判断整体结构？'] : ['这次有哪些问题？']
  if (isEnglishPage.value) return ['按英文期刊模板检查论文格式', '解释已有英文期刊检测结果', '英文期刊标题格式有什么要求']
  switch (workspaceHint.value?.snapshot.area) {
    case '写作指导': return ['当前成果形式适合怎样安排章节？', '研究内容与关键技术应该怎么填？']
    case '论文检测': return ['当前勾选的项目分别检查什么？', '没有找到可比较的数值是什么意思？']
    case '检测历史': return ['待核对和检测失败有什么区别？']
    case '批量检测': return ['批次提交后如何查看结果？']
    case '知识库': return ['当前分类的资料可以用来做什么？']
    case '期刊论文': return ['当前页面可以处理哪些期刊业务？']
    default: return defaultQuickPrompts
  }
})
const fileStore = useAgentFileStore()
const messageText = ref('')
const uploadFiles = ref<UploadUserFile[]>([])
const messages = ref<ChatMessage[]>([])
const conversationId = ref<string>()
const activeConversationId = ref<string>()
const conversations = ref<{ id: string; title: string }[]>([])
const historyLoading = ref(false)
const paperTaskLoading = ref(false)
const paperTasks = ref<AgentPaperTask[]>([])
const selectedPaperTaskId = ref<string | null>(null)
const draftAttachmentId = ref<number | null>(null)
const scopeConfirmationId = ref<string | null>(null)
const selectedHistoryResult = ref<AgentHistoryResult | null>(null)
const selectedPaperTask = computed(() => paperTasks.value.find(task => task.task_id === selectedPaperTaskId.value))
const paperTaskControlsDisabled = computed(() => fileStore.busy || historyLoading.value || paperTaskLoading.value)
const paperTaskTitle = (task: AgentPaperTask) => task.title || task.label || task.goal || '待处理论文'
const paperTaskScope = (task: AgentPaperTask) => task.checks.length ? checkScopeLabel(task.checks) : '范围未确认'
const paperTaskStatus = (task: AgentPaperTask) => task.missing_slots.includes('file')
  ? task.missing_slots.includes('task_type') ? '待补论文和检查类型' : '待补论文'
  : task.status === 'uncertain' ? '状态待确认'
    : task.missing_slots.includes('task_type') ? '待选检查类型' : task.status === 'partial' ? '待续做' : '待执行'
const applyPaperTaskData = (data: Partial<AgentPaperTaskData>) => {
  paperTasks.value = data.paper_tasks || []
  selectedPaperTaskId.value = data.selected_paper_task_id || null
  scopeConfirmationId.value = data.scope_confirmation_id || null
}
const pdfConsent = ref(false)
const backgroundJob = ref<any>(null)
const backgroundExecution = ref<AgentExecution>()
const jobLoading = ref(false)
let hydratingHistory = false
let jobTimer: ReturnType<typeof setInterval> | undefined
let stopActivityPolling: (() => void) | undefined
watch(() => {
  const latest = messages.value[messages.value.length - 1]
  return [messages.value.length, latest?.text, latest?.activity?.operations.length, fileStore.requestInFlight]
}, () => { void scrollToLatest() }, { flush: 'post' })
const lastReadableFileId = ref<number | null>(null)
const loading = toRef(fileStore, 'requestInFlight')
const lastResponse = ref<AgentChatResponse | null>(null)
const latestAgentMessageId = computed(() => messages.value[messages.value.length - 1]?.sender === 'agent'
  ? messages.value[messages.value.length - 1]?.id : undefined)
const selectedTaskIntent = ref('')
const activeClarification = computed(() => {
  if (selectedHistoryResult.value) return null
  const task = selectedPaperTask.value
  if (task) return taskClarification({ status: 'awaiting_input', intent: 'clarification',
    clarification: { task_kind: 'paper_check', requested_checks: task.checks, missing_slots: task.missing_slots, format_profile: task.format_profile },
    tool_result: { clarification_options: [
      { intent: 'format_check', label: '格式检查', message: '只检查格式。' },
      { intent: 'term_check', label: '术语检查', message: '只检查术语。' },
      { intent: 'structure_check', label: '结构合理性检测', message: '只检查论文结构合理性。' },
      { intent: 'numeric_check', label: '数值一致性检测', message: '只核对论文数值一致性。' },
      { intent: 'paper_check', label: '综合检查', message: '检查格式和术语。' }
    ] } })
  const response = lastResponse.value
  const clarification = taskClarification(response)
  if (clarification?.kind === 'check' && response?.paper_tasks?.length && !response.paper_tasks.some(
    previous => paperTasks.value.some(current => current.task_id === previous.task_id && current.goal === response.pending_task?.goal))) return null
  return clarification
})
const selectedTaskOption = computed(() => activeClarification.value?.options.find(option => option.intent === selectedTaskIntent.value))
const hasPdfAttachment = computed(() => uploadFiles.value.some(file => file.name.toLowerCase().endsWith('.pdf'))
  || (!uploadFiles.value.length && fileStore.currentFile?.file_type === 'pdf'))
const hasTaskFile = computed(() => {
  const required = activeClarification.value?.fileType || 'docx'
  return uploadFiles.value.length ? uploadFiles.value.every(file => file.name.toLowerCase().endsWith('.' + required))
    : !!fileStore.currentFile && (fileStore.currentFile.file_type || 'docx') === required
})
const pendingReady = computed(() => {
  if (selectedPaperTask.value?.status === 'uncertain') return false
  const task = activeClarification.value
  if (selectedPaperTask.value && !task) return !!selectedPaperTask.value.checks.length && hasTaskFile.value
  if (!task || (!selectedPaperTask.value && !latestAgentMessageId.value) || !task.slots.length) return false
  return task.slots.every(slot => slot === 'task_type' ? !!selectedTaskOption.value
    : slot === 'file' ? hasTaskFile.value : slot === 'files' ? hasTaskFile.value && uploadFiles.value.length > 1
    : slot === 'external_processing' ? pdfConsent.value || backgroundJob.value?.extraction_consent : false)
})
const completionState = computed(() => {
  if (pendingReady.value) return '已就绪，可发送'
  if (activeClarification.value?.slots.includes('task_type') && !selectedTaskOption.value) return '待选择检查类型'
  if (!hasTaskFile.value && activeClarification.value?.slots.some(slot => ['file', 'files'].includes(slot))) return activeClarification.value.fileType === 'pdf' ? '待选择PDF原件' : '待选择Word论文'
  if (activeClarification.value?.slots.includes('external_processing')) return '待授权外部处理'
  return '待补充信息'
})
watch(lastResponse, () => { selectedTaskIntent.value = '' })
const taskStatus = computed(() => {
  if (loading.value) return '正在处理'
  const latest = messages.value[messages.value.length - 1]
  if (latest?.sender === 'agent' && latest.inputStatus) return latest.inputStatus.label
  if (latest?.sender === 'agent' && latest.execution) {
    if (latest.execution.confirmation_id && latest.execution.confirmation_id !== scopeConfirmationId.value) return '就绪'
    return latest.execution.state === 'awaiting_confirmation' ? '待确认' : executionStateLabel[latest.execution.state]
  }
  if (backgroundJob.value && ['running', 'starting', 'cancelling'].includes(backgroundJob.value.status)) return '后台处理中'
  const response = lastResponse.value
  const labels: Record<string, string> = {
    completed: '已完成', in_progress: '处理中', uncertain: '状态待确认',
    blocked: '任务受阻', not_found: '未找到任务', failed: '未完成',
    clarification: '待补充信息', needs_clarification: '待补充信息', awaiting_input: '待补充信息',
    partial: '部分完成', cancelled: '已取消', unavailable: '暂不可用'
  }
  if (latest?.sender === 'agent' && latest.status && labels[latest.status]) {
    if (latest.missingSlots?.length && latest.status === 'completed') return '待补充信息'
    if (latest.status === 'completed' && response?.success === false) return '未完成'
    return labels[latest.status || ''] || '未完成'
  }
  if (!response) return '就绪'
  if (response.intent === 'clarification' || response.tool_result?.missing_slots?.length) return '待补充信息'
  if (!response.success) return '未完成'
  return labels[response.status || ''] || '已回复'
})
const handleComposerEnter = (event: KeyboardEvent) => {
  if (event.isComposing || event.keyCode === 229) return
  event.preventDefault()
  void sendMessage()
}
const pendingSubmissions = ref(new Map<string, Submission>())
const filePickerOpen = ref(false)
const fileSearch = ref('')
const filesLoading = ref(false)
const filePickerError = ref('')
const existingFiles = ref<AgentExistingFile[]>([])
const existingFileKey = (row: AgentExistingFile) => `${row.selection_source}-${row.id}`
const filePickerType = ref<AgentFileCatalog>('masters'), canSelectPdf = ref(false), filePickerTruncated = ref(false)
let fileListVersion = 0
let fileSearchTimer: ReturnType<typeof setTimeout> | undefined
const filteredFiles = computed(() => existingFiles.value.filter(file => file.title.toLowerCase().includes(fileSearch.value.trim().toLowerCase())))
const referencePickerOpen = ref(false)
const referenceSearch = ref('')
const referenceRows = ref<AgentHistoryResult[]>([])
const referenceOffset = ref(0)
const referenceNext = ref<number | null>(null)
const referenceLoading = ref(false)
const referenceError = ref('')
let referenceSearchTimer: ReturnType<typeof setTimeout> | undefined
let referenceVersion = 0

const referenceChecks = checkScopeLabel
const referenceTime = (value: number) => new Date(value * 1000).toLocaleString('zh-CN', { hour12: false })
const loadReferenceResults = async (offset = 0) => {
  const id = activeConversationId.value
  if (!id || !referencePickerOpen.value) return
  const version = ++referenceVersion
  referenceLoading.value = true
  referenceError.value = ''
  try {
    const result = await agentService.referenceResults(id, referenceSearch.value.trim(), offset)
    if (version !== referenceVersion || id !== activeConversationId.value || !referencePickerOpen.value) return
    referenceRows.value = result.data.items
    referenceNext.value = result.data.next_offset
    referenceOffset.value = offset
  } catch (error: any) {
    if (version === referenceVersion) {
      referenceRows.value = []
      referenceError.value = error?.message || '无法加载检测记录'
    }
  } finally {
    if (version === referenceVersion) referenceLoading.value = false
  }
}
const scheduleReferenceSearch = () => {
  if (referenceSearchTimer) clearTimeout(referenceSearchTimer)
  ++referenceVersion
  referenceLoading.value = true
  referenceSearchTimer = setTimeout(() => { void loadReferenceResults() }, 220)
}
const openReferencePicker = () => {
  if (referenceSearchTimer) clearTimeout(referenceSearchTimer)
  referenceSearch.value = ''
  referenceRows.value = []
  referenceOffset.value = 0
  referenceNext.value = null
  referencePickerOpen.value = true
  void loadReferenceResults()
}
const chooseReferenceResult = (row: AgentHistoryResult) => {
  if (paperTaskControlsDisabled.value || selectedPaperTask.value || uploadFiles.value.length) return
  selectedHistoryResult.value = row
  referencePickerOpen.value = false
  void nextTick(focusComposer)
}

const canSend = computed(() => {
  const contentReady = !!selectedHistoryResult.value || messageText.value.trim().length > 0 || pendingReady.value
    || (uploadFiles.value.length > 0 && !activeClarification.value?.slots.includes('task_type'))
  return !paperTaskControlsDisabled.value && fileStore.initialized && contentReady
})

const refreshCurrentFile = async () => {
  try {
    await fileStore.refresh()
  } catch {
    ElMessage.warning('暂时无法同步当前论文，请重新选择后再检测')
  }
}

const selectPaperTask = async (task: AgentPaperTask | null) => {
  const id = activeConversationId.value
  if (!id || paperTaskControlsDisabled.value) return
  paperTaskLoading.value = true
  try {
    if (uploadFiles.value.length || selectedHistoryResult.value || messageText.value.trim()) {
      try {
        await ElMessageBox.confirm('切换后，未发送的草稿和附件会从输入框移除，论文原文件不会被删除。', '切换论文待办', {
          confirmButtonText: '继续切换', cancelButtonText: '保留草稿', type: 'warning'
        })
      } catch { return }
    }
    if (!instanceActive) return
    const response = await agentService.selectPaperTask(id, task?.task_id || null)
    if (!instanceActive || id !== activeConversationId.value) return
    applyPaperTaskData(response.data)
    draftAttachmentId.value = null
    selectedTaskIntent.value = ''
    messageText.value = ''
    uploadFiles.value = []
    selectedHistoryResult.value = null
    pdfConsent.value = false
    filePickerOpen.value = false
    lastResponse.value = null
    fileStore.reset()
    await refreshCurrentFile()
    if (task) focusComposer()
  } catch (error: any) { ElMessage.error(error?.message || '无法切换论文待办') }
  finally { paperTaskLoading.value = false }
}

const cancelPaperTask = async (task: AgentPaperTask) => {
  const id = activeConversationId.value
  if (!id || paperTaskControlsDisabled.value) return
  paperTaskLoading.value = true
  try {
    try {
      await ElMessageBox.confirm(`取消「${paperTaskTitle(task)}」？论文原文件和已有检测报告不会删除。`, '取消论文待办', {
        confirmButtonText: '取消待办', cancelButtonText: '保留待办', type: 'warning'
      })
    } catch { return }
    if (!instanceActive) return
    const wasSelected = selectedPaperTaskId.value === task.task_id
    const response = await agentService.cancelPaperTask(id, task.task_id)
    if (!instanceActive || id !== activeConversationId.value) return
    applyPaperTaskData(response.data)
    if (wasSelected) {
      lastResponse.value = null
      selectedTaskIntent.value = ''
      uploadFiles.value = []
      pdfConsent.value = false
    }
    fileStore.reset()
    await refreshCurrentFile()
    ElMessage.success('已取消此待办')
  } catch (error: any) { ElMessage.error(error?.message || '无法取消论文待办') }
  finally { paperTaskLoading.value = false }
}

const loadExistingFiles = async () => {
  const version = ++fileListVersion
  filesLoading.value = true
  filePickerError.value = ''
  try {
    const response = await agentService.listFiles(['masters', 'english'].includes(filePickerType.value) ? 'docx' : 'pdf', fileSearch.value.trim(), filePickerType.value)
    if (version !== fileListVersion) return
    if (!response.success) throw new Error('论文列表加载失败')
    existingFiles.value = response.data.items || []
    canSelectPdf.value = response.data.can_select_pdf
    filePickerTruncated.value = response.data.truncated
  } catch (error: any) {
    if (version === fileListVersion) { existingFiles.value = []; filePickerError.value = error?.message || '论文列表加载失败' }
  } finally {
    if (version === fileListVersion) filesLoading.value = false
  }
}

const openFilePicker = async () => {
  fileSearch.value = ''
  if (lastResponse.value?.role === 'secretary') canSelectPdf.value = true
  filePickerType.value = selectedPaperTask.value ? selectedPaperTask.value.format_profile === 'english_journal' ? 'english' : 'masters'
    : activeClarification.value?.fileType === 'pdf' ? 'journals'
    : activeClarification.value?.formatProfile === 'english_journal' || isEnglishPage.value ? 'english' : 'masters'
  filePickerOpen.value = true
  await loadExistingFiles()
  if (!selectedPaperTask.value && !activeClarification.value && canSelectPdf.value && isJournalFilesPage.value) {
    filePickerType.value = 'journals'
    await loadExistingFiles()
  }
}

const changePickerType = () => { fileSearch.value = ''; existingFiles.value = []; void loadExistingFiles() }
const scheduleFileSearch = () => { if (fileSearchTimer) clearTimeout(fileSearchTimer); fileSearchTimer = setTimeout(() => { void loadExistingFiles() }, 250) }

const selectExistingFile = async (fileId: number, source: AgentFileSource) => {
  try {
    const taskId = selectedPaperTaskId.value || undefined
    await fileStore.select(fileId, source, taskId)
    draftAttachmentId.value = source === 'format_check' && !taskId ? fileId : null
    uploadFiles.value = []
    filePickerOpen.value = false
  } catch (error: any) {
    ElMessage.error(error?.message || '无法选择论文')
  }
}

const clearFile = async () => {
  try {
    await fileStore.select(null)
    draftAttachmentId.value = null
  } catch (error: any) {
    ElMessage.error(error?.message || '无法取消选择')
  }
}

const validateUpload = async (file: UploadFile) => {
  pdfConsent.value = false
  if (!/\.(docx|pdf)$/i.test(file.name) || (file.size || 0) > 30 * 1024 * 1024) {
    // ElUpload's passive v-model publishes its new list after on-change.
    await nextTick()
    uploadFiles.value = uploadFiles.value.filter(item => item.uid !== file.uid)
    ElMessage.warning('请选择不超过30MB的Word或PDF文件')
  }
}

const uploadLimitExceeded = () => ElMessage.warning('一次最多选择20篇Word；PDF请单独选择一份')

watch(() => fileStore.listRevision, () => {
  if (filePickerOpen.value) void loadExistingFiles()
  if (!fileStore.busy) void refreshCurrentFile()
})

watch(() => fileStore.selectionRevision, () => {
  // Selection from either entry point replaces any unsent local attachment.
  uploadFiles.value = []
  pdfConsent.value = false
  scopeConfirmationId.value = null
  filePickerOpen.value = false
  if (!fileStore.currentFile) lastReadableFileId.value = null
})

onMounted(async () => {
  fileStore.reset()
  await loadConversations()
  await refreshCurrentFile()
})
onUnmounted(() => {
  instanceActive = false
  loading.value = false
  fileStore.reset()
  stopActivityPolling?.()
  if (jobTimer) clearInterval(jobTimer)
  if (fileSearchTimer) clearTimeout(fileSearchTimer)
  if (referenceSearchTimer) clearTimeout(referenceSearchTimer)
  ++referenceVersion
})

const pageContext = computed(() => {
  const map: Record<string, { name: string; capability: string }> = {
    '/': { name: '首页', capability: '可以介绍系统能力并引导论文检测任务' },
    '/degree-papers': { name: '学位论文', capability: '写作指导、格式、术语、结构合理性、数值一致性检测和历史。页面视角不改变权限，页面选择不是对话附件或工具授权。' },
    '/journal-papers': { name: '期刊论文', capability: '期刊论文记录、PDF信息提取和英文期刊格式检测；选择的子页面仅提供业务上下文，不改变账号权限' },
    '/preliminary-review': { name: '初审系统', capability: '适合进行论文格式检查、术语检查和综合检查' },
    '/master-paper-review': { name: '硕士论文规范性检测', capability: '适合进行硕士论文格式、术语和综合规范性检测' },
    '/english-journal-review': { name: '英文期刊规范性检测', capability: '单篇英文期刊DOCX本地格式检测，使用项目英文模板；不提供英文专用术语、批量或PDF格式检测' },
    '/operator': { name: '批量检测工作台', capability: '适合处理多篇论文批量检测和批次统计' },
    '/knowledge': { name: '知识库', capability: '已导入学校资料可通过search_paper_knowledge本地检索；普通上传资料未自动索引，检测器规则未关联' },
    '/paper-management': { name: '论文管理', capability: '适合查看论文记录、上传文件和管理论文信息' },
    '/journal-management': { name: '期刊管理', capability: '适合管理期刊、论文目录和导出相关数据' },
    '/personality-center': { name: '个人中心', capability: '适合配置模板、个人信息和导出偏好' },
    '/admin': { name: '用户管理', capability: '适合管理用户、角色和权限配置' }
  }
  const current = isEnglishPage.value ? map['/english-journal-review'] : map[route.path] || { name: '当前页面', capability: '可以根据当前页面辅助完成相关操作' }
  return {
    path: route.path,
    ...current,
    ...(workspaceHint.value ? { workspace: workspaceHint.value.snapshot } : {}),
    ...(isEnglishPage.value ? { format_profile: 'english_journal' as const } : {})
  }
})

const buildResultCards = (response: AgentChatResponse) => {
  const result = response.tool_result || {}
  const cards: ResultCard[] = []
  const statistics = result.data
  const formatSummary = result.format_check?.data?.summary
  const termData = result.term_check?.data
  const structure = result.structure_check?.data?.knowledge_structure
  if (structure) {
    const refs = (structure.references || []).map((r: { title: string; scope_label?: string }) =>
      r.scope_label ? r.title + '（' + r.scope_label + '）' : r.title)
    cards.push({ title: '结构合理性检测', primary: structure.message,
      secondary: refs.length ? '参照论文：' + refs.join('；') : '本轮未形成同类论文对照。' })
  }
  const numeric = result.numeric_check?.data
  if (numeric) {
    const prose = numeric.comparison?.summary || {}, table = numeric.table_comparison?.summary || {}
    const matched = (prose.matched || 0) + (table.matched || 0)
    cards.push({ title: '数值一致性检测', primary: matched ? `已配对 ${matched} 项，不一致 ${(prose.numeric_mismatch || 0) + (table.numeric_mismatch || 0)} 项` : '未找到可核对的数值对',
      secondary: '未配对的数值不计为一致。' })
  }
  const batch = result.batch_analysis
  if (batch?.counts) {
    cards.push({ title: `批次 #${batch.batch_id} · 已保存结果`,
      primary: `完成 ${batch.counts.completed} / ${batch.counts.records} 篇`,
      secondary: `达到阈值 ${batch.counts.threshold_passed} 篇，需修改 ${batch.counts.needs_revision} 篇，执行失败 ${batch.counts.failed} 篇；明细可读 ${batch.details_coverage?.readable ?? 0}/${batch.details_coverage?.completed ?? 0} 篇` })
  }

  if (response.intent === 'statistics' && statistics?.format_files) {
    cards.push({
      title: '格式检查统计',
      primary: `${statistics.format_files.completed || 0}/${statistics.format_files.total || 0}`,
      secondary: '已完成 / 总文件数'
    })
  }

  if (formatSummary) {
    cards.push({
      title: '格式检查',
      ...(result.format_check?.data?.format_profile === 'english_journal' ? { title: '英文期刊格式检查' } : {}),
      primary: `通过 ${formatSummary.passed_checks || 0} / ${formatSummary.total_checks || 0} 项`,
      secondary: [`未通过 ${formatSummary.failed_checks || 0} 项`,
        ...(result.format_check?.data?.incomplete ? ['部分检查未完成，请查看报告警告'] : []),
        ...(result.format_check?.data?.warnings || [])].join('；')
    })
  }

  if (termData) {
    cards.push({
      title: '术语检测',
      primary: `${termData.total_terms || 0} 个术语`,
      secondary: [`${termData.language === 'zh' ? '' : `疑似新术语 ${(termData.new_terms || []).length} 个，`}相似术语对 ${(termData.similar_pairs || []).length} 组`,
        ...(Array.isArray(termData.runtime?.warnings) ? termData.runtime.warnings : ['未记录算法运行模式'])].join('；')
    })
  }

  return cards
}

const buildReportActions = (response: AgentChatResponse) => {
  const result = response.tool_result || {}
  const fileId = result.file_id
  const actions: ReportAction[] = []
  for (const action of result.batch_artifacts || []) {
    if (typeof action.label === 'string' && typeof action.url === 'string' && action.url.startsWith('/api/agent/batches/')) {
      actions.push({ label: action.label, url: action.url })
    }
  }

  if (!fileId) return actions

  if (['format_check', 'paper_check', 'term_check'].includes(response.intent)) {
    actions.push({
      label: '原始论文',
      url: `/api/paper-format/open-original/${fileId}`
    })
  }

  const binding = response.result_binding
  const runs = binding && binding.file_id === fileId ? binding.runs : {}
  if (runs.structure_check && result.structure_check?.success && result.structure_check.data?.summary)
    actions.push({ label: '结构检测报告', url: `/api/paper-checks/runs/${encodeURIComponent(runs.structure_check)}-${fileId}-structure/report` })
  const carriesEarlierRun = Object.values(runs).some(run => run !== response.task_id)
  if (response.recovery?.source === 'tool_journal' || carriesEarlierRun) {
    const artifact = (run: string, kind: string) => `/api/agent/tasks/${encodeURIComponent(run)}/artifacts/${fileId}/${kind}`
    if (runs.format_check && result.format_check?.data?.report_filename) {
      actions.push({ label: '原检测报告', url: artifact(runs.format_check, 'report') })
    }
    if (runs.format_check && result.format_check?.data?.annotated_filename) {
      actions.push({ label: '原批注文档', url: artifact(runs.format_check, 'annotation') })
    }
    if (runs.term_check) actions.push({ label: '原术语结果', url: artifact(runs.term_check, 'terms') })
    return actions
  }

  if (result.format_check?.success) {
    actions.push({
      label: '检测报告',
      url: `/api/paper-format/open-report/${fileId}`
    })
    actions.push({
      label: '批注文档',
      url: `/api/paper-format/open-annotated/${fileId}`
    })
  }

  if (result.term_check?.success) {
    actions.push({
      label: '术语结果',
      url: `/api/paper-format/term-result/${fileId}`
    })
  }

  return actions
}

const operationLabels: Record<string, string> = {
    format_check: '执行格式检查', term_check: '执行术语检查', statistics: '查询统计',
    structure_check: '检测论文结构合理性', numeric_check: '检测论文数值一致性',
    get_last_result: '读取已有结果摘要', get_result_details: '读取已有检测明细',
    get_format_rules: '查询格式规则', get_paper_guidance: '查询业务指引', search_paper_knowledge: '检索学校规范',
    cancel_task: '取消待处理任务',
    start_batch_format: '提交批量格式检测', start_pdf_extract: '提交 PDF 信息提取', list_batches: '查询已有批次', get_batch_analysis: '读取批次检测结果', export_batch_report: '生成批量分析报告'
}
const operationStates: Record<string, string> = {
    succeeded: '成功', failed: '失败', running: '执行中', blocked: '已拦截', uncertain: '状态待确认',
    not_started: '未启动', reused: '已复用'
}
const activityLabels: Record<AgentActivityPhase, string> = {
  submitting: '正在提交请求', processing_request: '正在理解和处理请求', checking: '正在执行检测计划',
  tool_running: '正在执行操作', results_recorded: '检测结果已记录，正在整理回复',
  tool_recorded: '操作结果已记录，正在整理回复', background_recorded: '后台任务提交已记录',
  execution_unconfirmed: '执行状态待确认', receiving_reply: '正在接收回复'
}

const buildOperations = (response: AgentChatResponse) => {
  const trace = Array.isArray(response.execution_trace) ? response.execution_trace : []
  const journal = new Map((response.tool_statuses || []).map(entry => [entry.action, entry.status]))
  const entries = trace.filter(entry => operationLabels[entry.action]).map(entry => ({
    label: operationLabels[entry.action] || '',
    state: operationStates[journal.get(entry.action) || entry.status] || (entry.success === true ? '成功' : entry.success === false ? '未成功'
      : entry.action === 'cancel_task' ? '已取消' : '已记录')
  }))
  const recordedActions = new Set(trace.map(entry => entry.action))
  for (const entry of response.tool_statuses || []) {
    if (operationLabels[entry.action] && !recordedActions.has(entry.action)) entries.push({ label: operationLabels[entry.action] || '', state: operationStates[entry.status] || '状态待确认' })
  }
  return entries
}

const diagnosticLabels: Record<string, string> = {
  batch_restored: '已找回原批次',
  pdf_job_restored: '已找回原提取记录',
  batch_report_restored: '已恢复原批量报告',
  result_restored: '已恢复原检测结果', outcomes_recorded: '执行结果已有记录', execution_unconfirmed: '执行状态待确认',
  request_in_progress: '请求尚未结束', checks_remaining: '有检查待续做',
  needs_input: '需要补充信息', needs_task_selection: '需要选择待办', needs_result_selection: '需要确认检测记录',
  history_unavailable: '历史检测暂不可读', read_only_reference: '当前为只读引用',
  model_setup: '模型配置或账户异常', intent_unconfirmed: '本轮意图未确认', reply_unconfirmed: '答复未通过校验',
  agent_timeout: '智能体处理超时', agent_unavailable: '智能体暂不可用',
}
const diagnosticActions: Record<string, string> = {
  view_result: '查看本次结果或原报告', check_progress: '先查进度，不要重复提交', resume_pending: '在论文待办中确认续做',
  provide_input: '补充信息后再发送', retry_read: '稍后重新查询历史', rephrase: '补充或改写本轮要求',
  check_service: '检查服务状态后再操作',
}

const sendMessage = async (overrideText?: unknown, referencedPage?: AgentDetailPage) => {
  if (paperTaskControlsDisabled.value || !fileStore.initialized) return
  const normalizedOverride = typeof overrideText === 'string' ? overrideText.trim() : ''
  if (!canSend.value && !normalizedOverride) return
  const reference = referencedPage ? referencedPage.external_reference : selectedHistoryResult.value
  const advice = workspaceHint.value?.snapshot.advice_id
  const report = workspaceHint.value?.snapshot.report_run || advice
  const readonly = readingPage.value
  if (readonly && (reference || uploadFiles.value.length || selectedPaperTask.value || draftAttachmentId.value)) {
    ElMessage.warning('当前只核对页面内容，请先移除聊天附件或退出其他待办。')
    return
  }
  if (reference && (uploadFiles.value.length || selectedPaperTask.value)) {
    ElMessage.warning('请先移除待上传论文或退出续做，再发送只读引用。')
    return
  }

  const task = normalizedOverride || reference ? undefined : selectedPaperTask.value
  if (task?.status === 'uncertain') {
    ElMessage.warning('此待办状态尚未确认，请先查询原请求进度。')
    return
  }
  if (task?.file_id && (uploadFiles.value.length || fileStore.currentFile?.file_id !== task.file_id)) {
    ElMessage.warning('当前论文与待办不一致，请重新点击该待办的继续按钮。')
    return
  }

  const resume = activeClarification.value ? resumeTaskText(activeClarification.value, selectedTaskOption.value) : ''
  const typed = messageText.value.trim()
  const text = normalizedOverride || (readonly ? typed : reference ? typed || '解读这条已保存检测结果，告诉我主要问题。' : selectedTaskOption.value ? [resume, typed].filter(Boolean).join('\n')
    : typed || resume || (task ? '继续当前选中的论文待办。' : '论文已上传'))
  const files = uploadFiles.value.reduce<File[]>((result, file) => {
    if (file.raw) result.push(file.raw)
    return result
  }, [])
  const fileNames = files.map(file => file.name)
  const currentFile = fileStore.currentFile
  const contextualWord = currentFile && currentFile.file_type !== 'pdf' && draftAttachmentId.value !== currentFile.file_id
  if (readonly && !text) return
  const outgoingFile = readonly || contextualWord && !task ? null : currentFile
  const paper = reference ? undefined : files.length ? (files.length === 1 ? { id: null, title: files[0]?.name || '待上传论文' } : undefined)
    : outgoingFile ? { id: outgoingFile.file_id, title: outgoingFile.title } : undefined
  const randomBytes = crypto.getRandomValues(new Uint8Array(16))
  const requestId = Array.from(randomBytes, byte => byte.toString(16).padStart(2, '0')).join('')

  messages.value.push({
    id: Date.now(),
    sender: 'user',
    text,
    time: currentTime(),
    paper,
    files: report ? [(advice ? '写作建议' : workspaceHint.value?.snapshot.selection[0] || '本轮报告') + ' · ' + report.slice(0, 8)] : reference ? [`引用检测：${referencedPage?.title || selectedHistoryResult.value?.title || '历史检测'}`]
      : fileNames.length ? fileNames : outgoingFile ? [outgoingFile.title] : []
  })

  followLatest.value = true
  void scrollToLatest()
  if (!referencedPage) {
    messageText.value = ''
    selectedHistoryResult.value = null
  }
  const submission: Submission = { requestId, text, files, page: { ...pageContext.value, pdf_extraction_consent: pdfConsent.value },
    conversationId: conversationId.value,
    paperTaskId: task?.task_id,
    paper,
    historyReference: reference ? { conversation_id: reference.conversation_id, run_id: reference.run_id } : undefined,
    fileSelection: reference || readonly ? undefined : { file_id: files.length ? null : currentFile?.file_id || null,
      source: files.length ? 'format_check' : currentFile?.selection_source || 'format_check',
      ...(contextualWord && !files.length ? { usage: 'context' as const } : {}) } }
  if (!reference) draftAttachmentId.value = null
  if (advice && workspaceHint.value?.adviceReceipt)
    submission.page = { ...submission.page, workspace: { ...workspaceHint.value.snapshot, advice_receipt: workspaceHint.value.adviceReceipt } }
  pendingSubmissions.value.set(requestId, submission)
  await submitRequest(submission)
}

const applyResponse = (item: ChatMessage, response: AgentChatResponse, progressOnly = false) => {
  item.activity = undefined
  item.execution = response.execution
  const readOnlyProgress = response.conversation_context_applied === false
  const referenceOnly = response.read_only_reference === true
  const clarification = readOnlyProgress || referenceOnly ? null : taskClarification(response)
  item.readOnlyProgress = readOnlyProgress
  item.text = response.answer
  item.adviceFocus = response.success && referenceOnly && response.routed_by === 'writing_advice_read' ? response.advice_focus : undefined
  item.options = clarification?.options || []
  item.inputStatus = !response.execution || response.execution.state === 'awaiting_input'
    ? wordCheckInputStatus(clarification) : undefined
  item.suggestions = readOnlyProgress || referenceOnly ? [] : response.tool_result?.suggested_prompts || []
  const proposal = response.tool_result?.preference_proposal
  item.preferenceProposal = !readOnlyProgress && !referenceOnly && (proposal === 'enable_priority_three' || proposal === 'clear_priority_three')
    ? proposal : undefined
  item.cards = buildResultCards(response)
  item.actions = buildReportActions(response)
  item.missingSlots = response.tool_result?.missing_slots || []
  item.status = response.status
  item.diagnostic = response.execution_diagnostic
  const job = response.tool_result?.background_job
  const batchJob = job?.kind === 'batch_format' && Number.isInteger(job.batch_id) ? job : undefined
  item.batchId = response.tool_result?.batch_reference?.batch_id || batchJob?.batch_id
  item.batchProgress = batchJob ? batchProgressInfo(batchJob) : undefined
  item.pdfJob = response.intent === 'background_work' && job?.kind === 'pdf_extract' && job.status !== 'staged'
    ? { jobId: job.job_id, status: job.status, canRecover: job.can_recover_pdf === true } : undefined
  item.batchChoices = !readOnlyProgress && Array.isArray(response.tool_result?.batch_choices) ? response.tool_result.batch_choices : []
  item.batchPapers = response.tool_result?.batch_analysis?.papers || []
  item.batchPapersTruncated = response.tool_result?.batch_analysis?.paper_sample_truncated === true
  if (item.batchId || item.batchChoices?.length) item.paper = undefined
  item.operations = buildOperations(response)
  item.planSteps = response.status !== 'awaiting_input' && Array.isArray(response.plan?.steps)
    ? response.plan.steps.filter(step => typeof step === 'string').slice(0, 8) : []
  const resultFileId = response.tool_result?.file_id || response.tool_result?.detail_pages?.[0]?.file_id
  const resultTitle = response.tool_result?.title || response.tool_result?.detail_pages?.[0]?.title
  if (Number.isInteger(resultFileId) && resultFileId > 0) {
    item.paper = { id: resultFileId, title: resultTitle || item.paper?.title || '论文' }
  }
  const sources: AgentEvidenceSource[] = Array.isArray(response.tool_result?.evidence_sources) ? response.tool_result.evidence_sources : []
  const uniqueSources = new Map<string, AgentEvidenceSource>()
  sources.forEach(source => uniqueSources.set(JSON.stringify([source.kind, source.task_id, source.file_id, source.path, source.sha256, source.citation_id]), source))
  item.sources = Array.from(uniqueSources.values())
  item.detailPages = Array.isArray(response.tool_result?.detail_pages) ? response.tool_result.detail_pages : []
  const latestPage = item.detailPages?.[item.detailPages.length - 1]
  const updateContext = !readOnlyProgress && !referenceOnly && (!progressOnly || messages.value[messages.value.length - 1]?.id === item.id)
  if (updateContext && (response.tool_result?.file_id || latestPage?.file_id)) lastReadableFileId.value = response.tool_result?.file_id || latestPage?.file_id || null
  item.relatedRequestId = response.related_request_id
  if (updateContext) lastResponse.value = response
  if (updateContext && response.tool_result?.background_job) {
    backgroundJob.value = response.tool_result.background_job
    backgroundExecution.value = response.execution?.target.job_id === backgroundJob.value.job_id ? response.execution : undefined
    if (!hydratingHistory) void refreshJob()
  }
  if (!progressOnly && !referenceOnly && response.routed_by !== 'scope_confirmation'
      && (response.file_received || (response.status !== 'not_found' && response.intent !== 'clarification'))) {
    uploadFiles.value = []
    pdfConsent.value = false
  }
  if (!hydratingHistory && (response.file_received || response.tool_result?.format_check || response.tool_result?.term_check)) fileStore.filesChanged()
  if (!['uncertain', 'in_progress', 'blocked', 'not_found'].includes(response.status || '')) {
    if (item.requestId) pendingSubmissions.value.delete(item.requestId)
  }
}

const observeRequestActivity = (item: ChatMessage, submission: Submission) => {
  const controller = new AbortController()
  let timer: ReturnType<typeof setTimeout> | undefined
  const conversation = submission.conversationId
  const poll = async () => {
    if (!conversation || controller.signal.aborted) return
    try {
      const activity = await agentService.getRequestActivity(submission.requestId, conversation, controller.signal)
      if (!controller.signal.aborted && activity) {
        item.activity = { ...activity, operations: activity.operations.filter(entry => operationLabels[entry.action] && operationStates[entry.status]) }
        if (activity.execution) item.execution = activity.execution
        if (!activity.pending) return
      }
    } catch { /* The chat response remains authoritative if polling is unavailable. */ }
    if (!controller.signal.aborted) timer = setTimeout(poll, 1100)
  }
  if (conversation) timer = setTimeout(poll, 650)
  return () => {
    controller.abort()
    if (timer !== undefined) clearTimeout(timer)
  }
}

const resolveCheckScope = async (execution: AgentExecution, action: AgentScopeAction) => {
  const id = activeConversationId.value
  const requestId = execution.confirmation_id
  if (!id || !requestId || requestId !== scopeConfirmationId.value || paperTaskControlsDisabled.value
      || (action === 'accept' && (uploadFiles.value.length || selectedHistoryResult.value))) return
  const text = action === 'accept' ? '按新范围继续' : '撤回范围变更'
  const paper = action === 'accept' && execution.target.title
    ? { id: execution.target.file_id || null, title: execution.target.title } : undefined
  const submission: Submission = { conversationId: id, requestId, text, files: [], page: { ...pageContext.value }, scopeAction: action, paper }
  const userMessageId = Date.now()
  messages.value.push({ id: userMessageId, sender: 'user', text, paper, time: currentTime() })
  pendingSubmissions.value.set(requestId, submission)
  followLatest.value = true
  await submitRequest(submission, undefined, userMessageId)
}

const submitRequest = async (submission: Submission, existing?: ChatMessage, userMessageId?: number) => {
  loading.value = true
  scopeConfirmationId.value = null
  const item = existing || reactive<ChatMessage>({
    id: Date.now() + 1, sender: 'agent', text: '', time: currentTime(), requestId: submission.requestId, paper: submission.paper
  })
  Object.assign(item, { activity: { phase: 'submitting', pending: true, operations: [] },
    execution: undefined, inputStatus: undefined, status: undefined, diagnostic: undefined })
  if (!existing) messages.value.push(item)
  const stop = observeRequestActivity(item, submission)
  stopActivityPolling = stop
  try {
    const page = { ...submission.page }
    const response = submission.scopeAction && submission.conversationId
      ? await agentService.resolveCheckScope(submission.conversationId, submission.requestId, submission.scopeAction)
      : await agentService.chat(submission.text, submission.files, page, submission.requestId,
        submission.fileSelection, submission.conversationId, submission.paperTaskId, submission.historyReference)
    if (!instanceActive) return
    if ('message' in response) {
      messages.value = messages.value.filter(message => message.id !== item.id && message.id !== userMessageId)
      pendingSubmissions.value.delete(submission.requestId)
      ElMessage.warning(response.message)
      if (submission.conversationId === activeConversationId.value && submission.conversationId) {
        try { applyPaperTaskData((await agentService.getPaperTasks(submission.conversationId)).data) } catch { /* Keep the rejected action hidden. */ }
      }
      return
    }
    applyResponse(item, response)
    if (response.conversation_id === activeConversationId.value) applyPaperTaskData(response)
    const current = conversations.value.find(conversation => conversation.id === submission.conversationId)
    if (current?.title === '新对话') current.title = submission.text.slice(0, 28)
  } catch {
    if (!instanceActive) return
    item.activity = undefined
    if (item.execution?.state !== 'completed') item.execution = undefined
    item.text = '本次请求的完成状态暂时无法确认，请先查看进度。'
    item.status = 'uncertain'
    item.diagnostic = { code: 'execution_unconfirmed', next_action: 'check_progress' }
  } finally {
    stop()
    if (stopActivityPolling === stop) stopActivityPolling = undefined
    if (instanceActive) { await refreshCurrentFile(); if (instanceActive) loading.value = false }
  }
}

const queryTask = async (item: ChatMessage) => {
  if (paperTaskControlsDisabled.value || !item.requestId) return
  loading.value = true
  try {
    const response = await agentService.getRequest(item.relatedRequestId || item.requestId)
    if (!instanceActive) return
    if (response.status === 'not_found') {
      item.text = '未找到已提交的任务，可以重试发送本次消息。'
      item.status = 'not_found'
      item.diagnostic = undefined
    } else {
      applyResponse(item, response, true)
      const id = activeConversationId.value
      if (id) {
        const tasks = await agentService.getPaperTasks(id)
        if (instanceActive && id === activeConversationId.value) applyPaperTaskData(tasks.data)
      }
    }
  } catch (error: any) {
    if (instanceActive) ElMessage.error(error?.message || '暂时无法查询进度')
  } finally {
    if (instanceActive) { await refreshCurrentFile(); if (instanceActive) loading.value = false }
  }
}

const retrySubmission = async (item: ChatMessage) => {
  if (paperTaskControlsDisabled.value || !item.requestId) return
  const submission = pendingSubmissions.value.get(item.requestId)
  if (submission) await submitRequest(submission, item)
}

const insertNewline = () => {
  messageText.value += '\n'
}

const removeSelectedFile = (uid: number | undefined) => {
  uploadFiles.value = uploadFiles.value.filter(file => file.uid !== uid)
  pdfConsent.value = false
}

const canContinuePage = (page: AgentDetailPage) => !fileStore.busy && page.next_offset !== null
  && (page.history_ref || (fileStore.currentFile
    ? fileStore.currentFile.file_type !== 'pdf' && fileStore.currentFile.file_id === page.file_id
    : lastReadableFileId.value === page.file_id))

const continueDetails = (page: AgentDetailPage) => {
  if (!canContinuePage(page)) return
  const module = page.module ? `，模块 ${page.module}` : ''
  const reference = page.history_ref ? `历史检测 ${page.history_ref}` : `论文 #${page.file_id}`
  void sendMessage(`继续查看${reference}的${page.label}${module}，从第 ${(page.next_offset || 0) + 1} 条开始，最多 ${page.limit} 条。只读取已有结果，不重新检测。`,
    page)
}

const openReportAction = (url: string) => {
  window.open(url, '_blank')
}

const reportPreviewOpen = ref(false), reportPreviewId = ref<number | null>(null)
const singleReportId = (item: ChatMessage) => {
  const action = item.actions?.find(entry => /^\/api\/paper-format\/open-report\/\d+$/.test(entry.url))
  return action ? Number(action.url.split('/').pop()) : null
}
const previewSingleReport = (item: ChatMessage) => {
  reportPreviewId.value = singleReportId(item)
  reportPreviewOpen.value = Boolean(reportPreviewId.value)
}

const currentTime = () => {
  return new Date().toLocaleTimeString('zh-CN', {
    hour: '2-digit',
    minute: '2-digit'
  })
}

const jobStateLabel = (status: string) => (({ staged: '附件已保存', starting: '正在提交', running: '执行中', interrupted: '执行已中断', completed: '已结束', failed: '执行失败', cancelling: '正在停止', cancelled: '已停止', recovery_required: '原提取任务待查询', submission_unknown: '提交状态待确认' } as Record<string, string>)[status] || status)

const batchProgressInfo = (job: { job_id: string; status: string; processed?: number; total?: number; failed?: number;
  files?: string[]; remaining?: number; can_resume?: boolean; stop_pending?: boolean; resume_block_reason?: string }) => ({
  jobId: job.job_id, status: job.status, processed: job.processed ?? 0, total: job.total ?? job.files?.length ?? 0,
  failed: job.failed ?? 0, remaining: job.remaining ?? 0, canResume: job.can_resume === true,
  stopPending: job.stop_pending === true, blockReason: job.resume_block_reason
})

const applyJobProgress = (id: string, data: any, execution?: AgentExecution) => {
  if (backgroundJob.value?.job_id === id) {
    backgroundJob.value = data
    backgroundExecution.value = execution
  }
  if (execution?.target.job_id === id) {
    for (const item of messages.value) {
      if (item.batchProgress?.jobId === id || item.pdfJob?.jobId === id) item.execution = execution
    }
  }
  if (data?.kind === 'batch_format' && data.batch_id) {
    for (const item of messages.value) {
      if (item.batchProgress?.jobId === id) item.batchProgress = batchProgressInfo(data)
    }
  }
  if (data?.kind === 'pdf_extract') {
    for (const item of messages.value) {
      if (item.pdfJob?.jobId === id) item.pdfJob = { jobId: id, status: data.status, canRecover: data.can_recover_pdf === true }
    }
  }
}

const refreshJob = async (event?: MouseEvent) => {
  if (!backgroundJob.value?.job_id || jobLoading.value) return
  const id = backgroundJob.value.job_id
  jobLoading.value = true
  try {
    const response = await agentService.getJob(id)
    if (instanceActive && backgroundJob.value?.job_id === id) applyJobProgress(id, response.data, response.execution)
  } catch {
    if (event && instanceActive && backgroundJob.value?.job_id === id) ElMessage.warning('暂时无法更新后台任务进度，保留上次记录。')
  }
  finally { jobLoading.value = false }
}

const changeJob = async (action: 'cancel' | 'retry' | 'consent' | 'resume' | 'recover-pdf', id = backgroundJob.value?.job_id) => {
  if (!id || jobLoading.value) return
  const conversation = activeConversationId.value
  jobLoading.value = true
  try {
    const response = await agentService.changeJob(id, action)
    if (!instanceActive || conversation !== activeConversationId.value) return
    applyJobProgress(id, response.data, response.execution)
    if (action === 'consent' && backgroundJob.value?.job_id === id) await sendMessage('已通过页面授权，请继续提取当前PDF的信息。')
  } catch (error: any) {
    if (instanceActive && conversation === activeConversationId.value) {
      ElMessage.error(error?.message || '暂未确认任务操作结果，请先查询进度。')
    }
  }
  finally { jobLoading.value = false }
}

const confirmBatchResume = async (id: string, remaining: number) => {
  const conversation = activeConversationId.value
  try {
    await ElMessageBox.confirm(remaining
      ? `将继续处理 ${remaining} 篇未保存结果的论文。已完成和已明确失败的记录不会重新检测。`
      : '所有论文已有结果，只更新批次状态与汇总，不重新检测。', '确认继续原批次', {
      confirmButtonText: '确认继续', cancelButtonText: '取消'
    })
  } catch { return }
  if (instanceActive && conversation === activeConversationId.value) await changeJob('resume', id)
}

const hydrateMessages = (rows: any[]) => {
  hydratingHistory = true
  messages.value = []
  backgroundJob.value = null
  backgroundExecution.value = undefined
  lastResponse.value = null
  lastReadableFileId.value = null
  uploadFiles.value = []
  selectedHistoryResult.value = null
  draftAttachmentId.value = null
  referencePickerOpen.value = false
  pdfConsent.value = false
  messageText.value = ''
  pendingSubmissions.value.clear()
  for (const [index, row] of rows.entries()) {
    const item: ChatMessage = { id: index + 1, sender: row.speaker, text: '', time: new Date(row.at * 1000).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' }) }
    if (row.speaker === 'user') { item.text = row.body.text; item.files = row.body.files }
    else { item.requestId = row.request_id; applyResponse(item, row.body) }
    messages.value.push(item)
  }
  const pending = rows.filter(row => row.speaker === 'user'
    && !rows.some(other => other.speaker === 'agent' && other.request_id === row.request_id))
  for (const [index, row] of pending.entries()) {
    messages.value.push({ id: rows.length + index + 1, sender: 'agent',
      text: '该请求尚未返回完成结果，请先查询进度，不要重复提交。',
      status: 'uncertain', requestId: row.request_id, time: currentTime(),
      diagnostic: { code: 'execution_unconfirmed', next_action: 'check_progress' } })
  }
  hydratingHistory = false
  followLatest.value = true
  void scrollToLatest()
  void refreshJob()
}

const loadConversations = async (create = false) => {
  if (historyLoading.value || loading.value || paperTaskLoading.value) return
  historyLoading.value = true
  try {
    const response = await agentService.conversations(create)
    if (!response.data?.active_id || !instanceActive) return
    conversationId.value = activeConversationId.value = response.data.active_id
    conversations.value = response.data.conversations || []
    applyPaperTaskData(response.data)
    hydrateMessages(response.data.messages || [])
    if (create) await refreshCurrentFile()
  } catch (error: any) { ElMessage.warning(error?.message || '历史对话暂未加载') }
  finally { historyLoading.value = false }
  if (!jobTimer) jobTimer = setInterval(() => {
    if (backgroundJob.value && ['running', 'starting', 'cancelling'].includes(backgroundJob.value.status)) void refreshJob()
  }, 4000)
}

const switchConversation = async (id: string) => {
  if (loading.value || historyLoading.value || paperTaskLoading.value) return
  historyLoading.value = true
  try {
    const response = await agentService.activateConversation(id)
    activeConversationId.value = conversationId.value = response.data.active_id
    applyPaperTaskData(response.data)
    hydrateMessages(response.data.messages || [])
    await refreshCurrentFile()
  } catch (error: any) { conversationId.value = activeConversationId.value; ElMessage.error(error?.message || '无法切换对话') }
  finally { historyLoading.value = false }
}

const deleteConversation = async () => {
  const id = activeConversationId.value
  if (!id || loading.value || historyLoading.value || paperTaskLoading.value) return
  const title = conversations.value.find(conversation => conversation.id === id)?.title || '当前对话'
  historyLoading.value = true
  try {
    try {
      await ElMessageBox.confirm(`确定删除“${title}”吗？聊天记录将无法恢复。论文和检测报告会保留，已提交的后台任务不会停止。`, '删除对话', {
        confirmButtonText: '删除', cancelButtonText: '取消', type: 'warning',
        confirmButtonClass: 'el-button--danger', closeOnClickModal: false
      })
    } catch { return }
    if (!instanceActive) return
    const response = await agentService.deleteConversation(id)
    if (!instanceActive) return
    conversationId.value = activeConversationId.value = response.data.active_id
    conversations.value = response.data.conversations || []
    applyPaperTaskData(response.data)
    hydrateMessages(response.data.messages || [])
    await refreshCurrentFile()
    ElMessage.success('对话已删除')
  } catch (error: any) { ElMessage.error(error?.message || '删除对话失败，请重试') }
  finally { historyLoading.value = false }
}

const batchStateLabel = (status: string) => {
  const labels: Record<string, string> = { completed: '已完成', running: '检测中', failed: '执行失败', cancelled: '已取消', pending: '待处理' }
  return labels[status] || '状态未知'
}
</script>

<style scoped>
.advice-jumps { margin: 8px 0 0; border-top: 1px solid #e3e9ea; padding-top: 6px; }
.advice-jumps summary { cursor: pointer; color: #435e64; font-size: 13px; }
.advice-jumps button { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; width: 100%; padding: 7px 2px; background: none; border: 0; border-bottom: 1px solid #edf0f2; font: inherit; color: inherit; text-align: left; cursor: pointer; }
.advice-jumps button:hover { background: #f4f7f6; }
.advice-jumps button > span:first-child { min-width: 0; overflow-wrap: anywhere; }
.advice-jumps button > span:last-child { flex: none; font-size: 12px; color: #43655f; }
.conversation-toolbar { display: flex; flex: 0 0 40px; align-items: center; gap: 8px; padding: 0 14px; border-bottom: 1px solid #e5e7eb; }
.conversation-toolbar .el-select { flex: 1; min-width: 0; }
.conversation-toolbar > .el-button { width: 30px; height: 30px; margin-left: 0; color: #505d68; }
.paper-tasks { flex: 0 1 auto; min-height: 33px; max-height: min(175px, 27%); overflow: auto; border-bottom: 1px solid #e5e7eb; }
.paper-tasks summary { padding: 8px 14px; cursor: pointer; font-size: 12px; color: #344054; font-weight: 600; }
.paper-task-count { margin-left: 4px; color: #667085; font-variant-numeric: tabular-nums; }
.paper-tasks ul { list-style: none; margin: 0; padding: 0 10px 6px; }
.paper-tasks li { display: grid; grid-template-columns: minmax(0, 1fr) auto 26px; align-items: center; gap: 3px; padding: 4px; border-radius: 5px; }
.paper-tasks li.selected-task { background: #eaf5f1; }
.paper-tasks li + li { border-top: 1px solid #f1f3f6; }
.paper-tasks .el-button + .el-button { margin-left: 0; }
.paper-task-label, .paper-task-selection > div { min-width: 0; display: grid; gap: 2px; }
.paper-task-label strong, .paper-task-selection strong { font-size: 12px; font-weight: 600; color: #344054; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.paper-task-label span, .paper-task-selection span { font-size: 11px; color: #52636a; overflow-wrap: anywhere; }
.paper-task-selection { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; align-items: center; gap: 7px; margin-bottom: 7px; padding: 5px 7px; border-left: 2px solid #24836e; background: #f4f9f6; }
.message-attachments { margin: 6px 0; font-size: 12px; color: #667085; overflow-wrap: anywhere; }
.message-attachments summary { display: flex; align-items: center; gap: 6px; cursor: pointer; }
.message-attachments ul { margin: 6px 0; padding-left: 18px; }
.background-work { flex: 0 1 auto; min-height: 70px; max-height: 30%; overflow: auto; padding: 10px 12px; border-top: 1px solid #e5e7eb; font-size: 12px; color: #475467; }
.work-heading { display: flex; justify-content: space-between; flex-wrap: wrap; gap: 6px; }
.work-heading strong { font-size: 13px; color: #1d2939; }
.work-actions { display: flex; flex-wrap: wrap; gap: 4px; }
.work-actions .el-button + .el-button { margin-left: 0; }
.work-files, .background-work p { overflow-wrap: anywhere; margin: 6px 0; }
.metadata-review { margin-top: 6px; }
.metadata-review pre { white-space: pre-wrap; overflow-wrap: anywhere; margin: 6px 0; font-size: 11px; }
.pdf-consent { height: auto; margin-bottom: 8px; align-items: flex-start; }
.task-completion { margin-bottom: 10px; padding-bottom: 10px; border-bottom: 1px solid #e5e7eb; min-width: 0; }
.task-completion-heading { display: flex; justify-content: space-between; gap: 8px; flex-wrap: wrap; align-items: center; margin-bottom: 8px; font-size: 12px; color: #667085; }
.task-completion-heading strong { color: #344054; font-size: 13px; }
.task-completion .el-radio-group { display: flex; flex-wrap: wrap; }
.task-completion :deep(.el-radio-button__inner) { padding: 7px 10px; font-size: 12px; }
.file-type-switch { margin-bottom: 12px; }
.pdf-consent :deep(.el-checkbox__label) { white-space: normal; overflow-wrap: anywhere; font-size: 12px; }
.agent-panel {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  background: #fff;
  border-left: 1px solid #e5e7eb;
}

.panel-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 9px 14px 3px;
  background: #fff;
}

.panel-header h3 {
  margin: 0;
  font-size: 16px;
  color: #1f2937;
}

.panel-heading { display: flex; align-items: center; gap: 10px; min-width: 0; }
.assistant-mark { color: #9c0e0e; font-size: 22px; flex-shrink: 0; }
.panel-controls { display: flex; align-items: center; gap: 2px; flex-shrink: 0; }
.panel-controls .el-button { width: 28px; height: 28px; margin: 0; color: #667085; }
.task-status {
  font-size: 12px; color: #55636b; margin-right: 4px; white-space: nowrap;
}
.task-status.is-pending { color: #176b67; }
.message-paper { display: flex; align-items: flex-start; gap: 5px; color: #667085; font-size: 12px; margin: 6px 0; }
.message-paper span { min-width: 0; overflow-wrap: anywhere; }
.message-paper .el-icon { flex-shrink: 0; margin-top: 2px; }
.operation-record { margin: 10px 0; border-top: 1px solid #e5e7eb; padding-top: 8px; font-size: 12px; color: #667085; }
.execution-diagnostic { display: flex; flex-wrap: wrap; gap: 2px 8px; margin-top: 8px; font-size: 12px; color: #667085; }
.execution-diagnostic strong { color: #344054; font-weight: 600; }
.operation-record summary { cursor: pointer; color: #475467; }
.operation-record ul { padding: 0; margin: 6px 0; list-style: none; }
.operation-record ul li { display: flex; gap: 8px; justify-content: space-between; padding: 4px 0; }
.operation-record li { overflow-wrap: anywhere; }
.operation-record ol { margin: 6px 0; padding-left: 20px; }
.operation-heading { display: block; margin-top: 8px; font-weight: 500; }
.operation-state { white-space: nowrap; flex-shrink: 0; }
.batch-choices { margin: 10px 0; border-top: 1px solid #e5e7eb; }
.batch-choice { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 4px 8px; padding: 7px 0; border-bottom: 1px solid #eef0f3; }
.batch-choice span { font-size: 12px; color: #667085; overflow-wrap: anywhere; }
.batch-paper-records { margin-top: 12px; color: #475467; font-size: 12px; }
.batch-paper-records summary { cursor: pointer; }
.batch-paper-row { padding: 9px 0; border-bottom: 1px solid #e5e7eb; }
.batch-paper-row strong, .batch-paper-row > span { display: block; overflow-wrap: anywhere; margin-bottom: 4px; }
.panel-heading h3 { overflow-wrap: anywhere; }
.message-card strong { overflow-wrap: anywhere; }

.quick-actions {
  display: grid;
  width: 100%;
  gap: 0;
  margin-top: 6px;
}

.quick-actions button { display: flex; align-items: center; justify-content: space-between; text-align: left; gap: 8px; min-height: 40px; padding: 7px 2px; background: transparent; border: 0; border-bottom: 1px solid #e5e9ec; color: #435763; font: inherit; font-size: 14px; cursor: pointer; }
.quick-actions button:hover { color: #783c4b; background: #f7f8f8; }
.transcript { flex: 1 1 0; min-height: 0; min-width: 0; display: flex; position: relative; }
.jump-latest { position: absolute; bottom: 9px; right: 15px; width: 34px; height: 34px; display: grid; place-items: center; border: 1px solid #ced7d9; border-radius: 50%; color: #34484e; background: white; box-shadow: 0 2px 6px #253b451f; cursor: pointer; }
.jump-latest:hover { background: #f1f6f4; }

.message-list {
  flex: 1;
  min-height: 0;
  min-width: 0;
  padding: 16px 14px;
  overflow-y: auto;
  overscroll-behavior: contain;
  scrollbar-gutter: stable;
}

.empty-state {
  height: 100%;
  min-height: max-content;
  box-sizing: border-box;
  max-width: 320px;
  margin-inline: auto;
  padding-block: 14px;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  justify-content: center;
  gap: 8px;
  color: #98a2b3;
  font-size: 13px;
  text-align: left;
}

.empty-icon {
  width: 44px;
  height: 44px;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: 8px;
  color: #844354;
  background: #f6eff1;
}

.empty-icon .el-icon {
  font-size: 28px;
}

.empty-state strong {
  color: #344054;
  font-size: 16px;
}

.message-row {
  display: flex;
  margin-bottom: 22px;
  min-width: 0;
}

.message-row.user {
  justify-content: flex-end;
}

.message-bubble {
  max-width: 94%;
  padding: 8px 12px;
  border: 1px solid #edf0f3;
  border-radius: 8px;
  background: #fff;
  color: #1f2937;
  box-shadow: 0 1px 2px rgba(16, 24, 40, 0.04);
}

.message-row.user .message-bubble {
  background: #f0f4f3;
  border-color: #e7edeb;
  color: #344054;
  border-bottom-right-radius: 4px;
}

.message-row.agent .message-bubble {
  width: 100%; max-width: 100%; min-width: 0; padding: 0; border: 0; border-radius: 0; box-shadow: none;
}

.message-meta {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 6px;
  font-size: 12px;
  color: #53616a;
}
.message-meta span { font-weight: 600; }
.message-meta time { color: #64737b; font-size: 11px; font-variant-numeric: tabular-nums; }

.message-bubble p {
  margin: 0;
  line-height: 1.6;
  word-break: break-word;
}
.user-text { white-space: pre-wrap; font-size: 14px; }
.detail-pages { margin-top: 14px; border-top: 1px solid #e4e7ec; }
.detail-page { padding: 10px 0; border-bottom: 1px solid #edf0f3; }
.detail-page-label { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; color: #176b7c; font-size: 12px; }
.detail-page-label span { color: #667085; overflow-wrap: anywhere; }
.page-count { font-size: 12px; margin-top: 4px !important; color: #344054; }
.page-note, .page-end { display: block; font-size: 11px; color: #667085; margin-top: 3px; }
.detail-page .el-button { margin: 5px 0 0; padding: 2px 0; height: 24px; color: #176b7c; }
.evidence-sources { margin-top: 12px; color: #667085; font-size: 12px; }
.evidence-sources summary { display: flex; align-items: center; gap: 5px; cursor: pointer; min-height: 26px; list-style: none; }
.evidence-sources summary::after { content: '+'; margin-left: auto; }
.evidence-sources[open] summary::after { content: '-'; }
.evidence-sources summary span { font-size: 11px; }
.evidence-sources ul { padding: 0; margin: 4px 0 0; list-style: none; }
.evidence-sources li { display: grid; gap: 3px; padding: 8px 0; border-top: 1px solid #edf0f3; overflow-wrap: anywhere; }
.evidence-sources strong { color: #475467; font-weight: 500; }
.evidence-sources code { font-size: 11px; white-space: break-spaces; }
.source-excerpt-button { justify-self: start; margin: 2px 0; padding: 0; height: 26px; }
.source-reference { font-size: 11px; }

.file-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
}

.clarify-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 10px;
}

.clarify-actions .el-button {
  margin-left: 0;
  border-radius: 5px;
}

.suggestion-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 10px;
}

.suggestion-actions .el-button {
  margin-left: 0;
  border-radius: 5px;
  color: #344054;
  border-color: #d9dee7;
  background: #fff;
}

.suggestion-actions .el-button:hover {
  color: #9c0e0e;
  border-color: #e2b4b4;
  background: #fff7f7;
}

.message-cards {
  display: grid;
  gap: 8px;
  margin-top: 10px;
}

.message-card {
  padding: 10px 11px;
  border: 0;
  border-left: 2px solid #79aaa5;
  border-radius: 0;
  background: #f5f9f8;
}

.message-card span {
  display: block;
  color: #667085;
  font-size: 12px;
  margin-bottom: 3px;
}

.message-card strong {
  color: #176b67;
  font-size: 16px;
}

.message-card p {
  margin: 3px 0 0;
  color: #667085;
  font-size: 12px;
}

.report-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 10px;
}

.report-actions .el-button {
  margin-left: 0;
  border-radius: 5px;
  color: #7a0b0b;
  border-color: #ead7d7;
  background: #fff;
}

.report-actions .el-button:hover {
  color: #9c0e0e;
  border-color: #d79a9a;
  background: #fff5f5;
}

.missing-slots {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 10px;
}

.missing-slots span {
  padding: 5px 9px;
  border-radius: 5px;
  color: #854d0e;
  background: #fffbeb;
  border: 1px solid #fde68a;
  font-size: 12px;
}

.execution-summary { margin: 2px 0 10px; border-bottom: 1px solid #e4e7ec; padding: 3px 0 8px; color: #475467; font-size: 12px; }
.execution-summary-heading { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; min-height: 22px; }
.execution-summary-heading strong { font-weight: 600; color: #344054; min-width: 0; overflow-wrap: anywhere; }
.execution-summary-heading span { margin-left: auto; color: #176b7c; }
.execution-summary dl { margin: 4px 0 0; display: grid; gap: 3px; }
.execution-summary dl div { display: grid; grid-template-columns: 70px minmax(0, 1fr); gap: 5px; }
.execution-summary dt { color: #667085; }
.execution-summary dd { margin: 0; overflow-wrap: anywhere; }
.scope-actions { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
.scope-actions .el-button + .el-button { margin-left: 0; }
.request-activity { min-width: 0; border-left: 2px solid #e4e7ec; padding: 2px 0 2px 10px; }
.activity-heading { display: flex; gap: 7px; align-items: center; min-height: 24px; color: #344054; font-size: 13px; }
.activity-heading strong { font-weight: 500; overflow-wrap: anywhere; }
.activity-spinner { flex: 0 0 14px; width: 14px; height: 14px; color: #176b7c; animation: activity-rotate 1.4s linear infinite; }
.request-activity ul { margin: 4px 0 0 20px; padding: 0; list-style: none; font-size: 12px; color: #475467; }
.request-activity li { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 6px; align-items: center; min-height: 24px; overflow-wrap: anywhere; }
.activity-state { color: #667085; }
.activity-state.running { color: #176b7c; }
.activity-state.succeeded, .activity-state.reused { color: #16634a; }
.activity-state.failed, .activity-state.uncertain { color: #9b3c2d; }
@keyframes activity-rotate { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) {
  .activity-spinner { animation: none; }
}

.composer {
  flex: 0 0 auto;
  box-sizing: border-box;
  display: flex;
  flex-direction: column;
  max-height: 48%;
  padding: 8px 12px max(10px, env(safe-area-inset-bottom));
  border-top: 1px solid #e5e7eb;
  background: #fff;
}
.composer-context { min-height: 0; overflow-y: auto; overscroll-behavior: contain; }

.selected-files {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin: 0 0 8px;
  max-height: 70px;
  overflow-y: auto;
}

.current-paper {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
  min-width: 0;
  color: #475467;
}

.current-paper-name {
  flex: 1;
  min-width: 0;
}

.current-paper-name span,
.pending-upload-label {
  display: block;
  font-size: 12px;
  color: #667085;
}

.current-paper-name strong {
  display: block;
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.file-picker-table,
.file-picker-error {
  margin-top: 12px;
}

.file-picker-title {
  overflow-wrap: anywhere;
}

.file-picker-meta {
  font-size: 12px;
  color: #667085;
}

.file-picker-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 4px; margin-bottom: 8px; }
.file-picker-toolbar .file-type-switch { flex: 1; min-width: 0; display: flex; flex-wrap: wrap; row-gap: 4px; }
.file-picker-toolbar :deep(.el-radio-button__inner) { padding: 7px 9px; }
.file-picker-unavailable { color: #a34823; font-size: 12px; overflow-wrap: anywhere; }
.file-picker-summary { margin-top: 10px; color: #667085; font-size: 12px; text-align: right; }
.reference-pagination { display: flex; justify-content: flex-end; gap: 4px; margin-top: 8px; }

.composer-box {
  flex: none;
  padding: 5px 7px;
  border: 1px solid #d9dee7;
  border-radius: 8px;
  background: #fff;
  box-shadow: 0 2px 6px rgba(16, 24, 40, 0.04);
}
.composer-box:focus-within { border-color: #976273; box-shadow: 0 0 0 2px #f3e9ec; }

.composer-box :deep(.el-textarea__inner) {
  min-height: 36px !important;
  padding: 7px 8px;
  border: none;
  box-shadow: none;
  background: transparent;
  color: #1f2937;
  font-size: 15px;
  line-height: 1.5;
}

.composer-actions {
  display: flex;
  align-items: center;
  gap: 3px;
  margin-top: 2px;
}
.composer-actions > .el-button { margin-left: 0; }

.upload-zone {
  display: inline-flex;
}

.icon-button {
  color: #667085;
}

.icon-button:hover {
  color: #9c0e0e;
  background: #fff1f1;
}

.composer-actions > .send-button {
  margin-left: auto;
  width: 34px;
  height: 34px;
  min-height: 34px;
}
@media (max-height: 620px) {
  .panel-header { padding-top: 3px; }
  .paper-tasks, .background-work { max-height: 18%; }
  .composer-box :deep(.el-textarea__inner) { max-height: 64px; }
}
</style>

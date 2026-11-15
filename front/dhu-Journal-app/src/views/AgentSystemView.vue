<template>
  <div class="agent-page">
    <section class="agent-shell">
      <div class="agent-header">
        <div>
          <h2>Agent 系统</h2>
          <p>通过自然语言调用论文格式检查、术语检查、综合检查和统计查询。</p>
        </div>
        <el-tag v-if="lastResponse" effect="plain" type="success">
          {{ lastResponse.role_name }}
        </el-tag>
      </div>

      <div class="agent-body">
        <div class="conversation">
          <div v-if="messages.length === 0" class="empty-state">
            <el-icon><ChatDotRound /></el-icon>
            <span>输入一句话并上传论文文件，即可开始检测。</span>
          </div>

          <div
            v-for="item in messages"
            :key="item.id"
            class="message-row"
            :class="item.sender"
          >
            <div class="message-bubble">
              <div class="message-meta">
                <span>{{ item.sender === 'user' ? '你' : 'Agent' }}</span>
                <span>{{ item.time }}</span>
              </div>
              <p>{{ item.text }}</p>
              <div v-if="item.files?.length" class="file-list">
                <el-tag
                  v-for="file in item.files"
                  :key="file"
                  size="small"
                  type="info"
                  effect="plain"
                >
                  {{ file }}
                </el-tag>
              </div>
            </div>
          </div>
        </div>

        <aside class="result-panel">
          <div class="panel-title">
            <span>执行结果</span>
            <el-tag v-if="lastResponse" size="small" effect="plain">
              {{ lastResponse.intent }}
            </el-tag>
          </div>

          <el-empty v-if="!lastResponse" description="暂无结果" />

          <template v-else>
            <div class="status-grid">
              <div>
                <span>状态</span>
                <strong>{{ lastResponse.success ? '成功' : '失败' }}</strong>
              </div>
              <div>
                <span>路由</span>
                <strong>{{ routeLabel(lastResponse.routed_by) }}</strong>
              </div>
              <div>
                <span>置信度</span>
                <strong>{{ Math.round(lastResponse.confidence * 100) }}%</strong>
              </div>
              <div>
                <span>角色</span>
                <strong>{{ lastResponse.role_name }}</strong>
              </div>
            </div>

            <div class="tool-summary">
              <el-tag
                v-for="tool in executedTools"
                :key="tool"
                type="success"
                effect="plain"
              >
                {{ tool }}
              </el-tag>
            </div>

            <el-collapse>
              <el-collapse-item title="工具返回详情" name="tool">
                <pre>{{ formattedToolResult }}</pre>
              </el-collapse-item>
              <el-collapse-item title="路由轨迹" name="route">
                <pre>{{ formattedRouteTrace }}</pre>
              </el-collapse-item>
            </el-collapse>
          </template>
        </aside>
      </div>

      <div class="composer">
        <el-upload
          v-model:file-list="uploadFiles"
          class="upload-zone"
          drag
          multiple
          :auto-upload="false"
          :limit="6"
          accept=".docx,.pdf"
        >
          <el-icon><UploadFilled /></el-icon>
          <div class="el-upload__text">拖拽文件到此处，或点击选择</div>
        </el-upload>

        <div class="input-row">
          <el-input
            v-model="messageText"
            type="textarea"
            :rows="3"
            resize="none"
            placeholder="例如：帮我看看这篇论文有没有问题"
            @keydown.ctrl.enter.prevent="sendMessage"
          />
          <el-button
            type="primary"
            :loading="loading"
            :disabled="!canSend"
            @click="sendMessage"
          >
            发送
          </el-button>
        </div>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import type { UploadUserFile } from 'element-plus'
import { ChatDotRound, UploadFilled } from '@element-plus/icons-vue'
import { agentService, type AgentChatResponse } from '@/api/agentService'

interface ChatMessage {
  id: number
  sender: 'user' | 'agent'
  text: string
  time: string
  files?: string[]
}

const messageText = ref('')
const uploadFiles = ref<UploadUserFile[]>([])
const messages = ref<ChatMessage[]>([])
const loading = ref(false)
const lastResponse = ref<AgentChatResponse | null>(null)

const canSend = computed(() => {
  return !loading.value && (messageText.value.trim().length > 0 || uploadFiles.value.length > 0)
})

const executedTools = computed(() => {
  const result = lastResponse.value?.tool_result || {}
  const tools: string[] = []
  if (result.executed_by) tools.push(result.executed_by)
  if (result.format_check?.executed_by) tools.push(`格式检查：${result.format_check.executed_by}`)
  if (result.term_check?.executed_by) tools.push(`术语检查：${result.term_check.executed_by}`)
  return tools.length ? tools : ['未返回工具标记']
})

const formattedToolResult = computed(() => {
  return JSON.stringify(lastResponse.value?.tool_result || {}, null, 2)
})

const formattedRouteTrace = computed(() => {
  const trace = lastResponse.value?.route_trace
  if (!trace) return '暂无路由轨迹'
  try {
    return JSON.stringify(JSON.parse(trace), null, 2)
  } catch {
    return trace
  }
})

const sendMessage = async () => {
  if (!canSend.value) return

  const text = messageText.value.trim() || '请检查上传的论文'
  const files = uploadFiles.value
    .map(file => file.raw)
    .filter((file): file is File => Boolean(file))
  const fileNames = files.map(file => file.name)

  messages.value.push({
    id: Date.now(),
    sender: 'user',
    text,
    time: currentTime(),
    files: fileNames
  })

  loading.value = true
  try {
    const response = await agentService.chat(text, files)
    lastResponse.value = response
    messages.value.push({
      id: Date.now() + 1,
      sender: 'agent',
      text: response.answer,
      time: currentTime()
    })
    messageText.value = ''
    uploadFiles.value = []
  } catch (error: any) {
    const text = error?.message || 'Agent 请求失败'
    ElMessage.error(text)
    messages.value.push({
      id: Date.now() + 1,
      sender: 'agent',
      text,
      time: currentTime()
    })
  } finally {
    loading.value = false
  }
}

const routeLabel = (value: string) => {
  if (value === 'jiuwen_workflow_agent') return 'Jiuwen WorkflowAgent'
  if (value === 'rules_fallback') return '规则兜底'
  return value
}

const currentTime = () => {
  return new Date().toLocaleTimeString('zh-CN', {
    hour: '2-digit',
    minute: '2-digit'
  })
}
</script>

<style scoped>
.agent-page {
  min-height: 100%;
  background: #f6f7f9;
  padding: 24px;
  box-sizing: border-box;
}

.agent-shell {
  min-height: calc(100vh - 108px);
  display: flex;
  flex-direction: column;
  background: #fff;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  overflow: hidden;
}

.agent-header {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  align-items: center;
  padding: 18px 22px;
  border-bottom: 1px solid #e5e7eb;
}

.agent-header h2 {
  margin: 0;
  font-size: 22px;
  color: #1f2937;
}

.agent-header p {
  margin: 6px 0 0;
  color: #667085;
  font-size: 14px;
}

.agent-body {
  flex: 1;
  display: grid;
  grid-template-columns: minmax(0, 1fr) 360px;
  min-height: 420px;
}

.conversation {
  padding: 20px;
  overflow-y: auto;
  background: #fbfcfd;
}

.empty-state {
  height: 100%;
  min-height: 280px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  color: #8a94a6;
}

.empty-state .el-icon {
  font-size: 34px;
}

.message-row {
  display: flex;
  margin-bottom: 14px;
}

.message-row.user {
  justify-content: flex-end;
}

.message-row.agent {
  justify-content: flex-start;
}

.message-bubble {
  max-width: 72%;
  padding: 12px 14px;
  border-radius: 8px;
  background: #fff;
  border: 1px solid #e5e7eb;
  color: #1f2937;
  box-shadow: 0 1px 2px rgba(16, 24, 40, 0.04);
}

.message-row.user .message-bubble {
  background: #9c0e0e;
  color: #fff;
  border-color: #9c0e0e;
}

.message-meta {
  display: flex;
  justify-content: space-between;
  gap: 20px;
  font-size: 12px;
  opacity: 0.76;
  margin-bottom: 6px;
}

.message-bubble p {
  margin: 0;
  line-height: 1.7;
  word-break: break-word;
}

.file-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 10px;
}

.result-panel {
  border-left: 1px solid #e5e7eb;
  padding: 18px;
  overflow-y: auto;
}

.panel-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 16px;
  font-weight: 600;
  color: #1f2937;
}

.status-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
  margin-bottom: 14px;
}

.status-grid div {
  border: 1px solid #e5e7eb;
  border-radius: 6px;
  padding: 10px;
}

.status-grid span {
  display: block;
  color: #667085;
  font-size: 12px;
  margin-bottom: 4px;
}

.status-grid strong {
  color: #1f2937;
  font-size: 14px;
}

.tool-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 14px;
}

pre {
  white-space: pre-wrap;
  word-break: break-word;
  margin: 0;
  color: #344054;
  font-size: 12px;
  line-height: 1.6;
}

.composer {
  border-top: 1px solid #e5e7eb;
  padding: 16px 18px;
  background: #fff;
}

.upload-zone {
  margin-bottom: 12px;
}

.input-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 96px;
  gap: 12px;
  align-items: stretch;
}

.input-row .el-button {
  height: 76px;
}

@media (max-width: 980px) {
  .agent-body {
    grid-template-columns: 1fr;
  }

  .result-panel {
    border-left: none;
    border-top: 1px solid #e5e7eb;
  }
}
</style>

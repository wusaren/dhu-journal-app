<template>
  <div class="app-container">
    <!-- 顶部导航栏 -->
    <header class="top-header">
      <div class="header-content">
        <div class="header-left">
          <img class="university-mark" :src="universityMark" alt="东华大学" />
          <h1>论文规范性质量监控智能体</h1>
        </div>
        <div class="header-right">
            <button v-if="showAgentPanel" ref="agentLauncher" class="agent-launcher" aria-label="打开论文助手" title="打开论文助手"
              aria-controls="agent-sidebar" :aria-expanded="agentVisibility === 'open' ? 'true' : 'false'" @click="openAgentPanel">
              <el-icon><ChatDotRound /></el-icon>
              <span>论文助手</span>
              <span v-if="fileStore.requestInFlight" class="agent-busy-dot" aria-label="助手正在处理" />
            </button>
          <el-button v-if="!isLoggedIn" class="login-btn" @click="handleLogin">
            登录
          </el-button>
          <el-dropdown v-else>
            <span class="user-info">
              <el-icon><user /></el-icon>
              {{ currentUser?.username || '用户' }}
            </span>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item @click="router.push('/personality-center')">个人中心</el-dropdown-item>
                <el-dropdown-item v-if="isAdmin" @click="router.push('/admin')">用户管理</el-dropdown-item>
                <el-dropdown-item @click="handleLogout">
                  <el-icon><switch-button /></el-icon>
                  退出登录
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </div>
    </header>

    <!-- 主要内容区域 -->
    <div class="main-content">
      <!-- 左侧工作栏 -->
      <aside class="sidebar">
        <div class="sidebar-heading">论文工作台</div>
        <el-menu
          :default-active="activeNavigation"
          class="work-menu"
          router
        >
          <el-menu-item index="/degree-papers">
            <el-icon><School /></el-icon><span>学位论文</span>
          </el-menu-item>
          <el-menu-item index="/journal-papers">
            <el-icon><Reading /></el-icon><span>期刊论文</span>
          </el-menu-item>
          <el-menu-item index="/knowledge">
            <el-icon><Collection /></el-icon><span>知识库</span>
          </el-menu-item>
          <el-menu-item index="/personality-center">
            <el-icon><User /></el-icon><span>个人中心</span>
          </el-menu-item>
        </el-menu>
        <div class="sidebar-footer"><span class="workspace-dot" />东华大学 · 学术论文</div>
      </aside>

      <div class="workspace">
        <!-- 右侧内容区域 -->
        <main class="content">
          <router-view />
        </main>

        <aside v-if="showAgentPanel" v-show="agentVisibility === 'open'" id="agent-sidebar" class="agent-aside" aria-label="论文助手">
          <AgentChatPanel :key="agentOwner" ref="agentPanel" :owner="agentOwner" :active="agentVisibility === 'open'"
            @collapse="hideAgent('collapsed')" @close="hideAgent('closed')" />
        </aside>
        <aside v-if="showAgentPanel && agentVisibility === 'collapsed'" class="agent-rail" aria-label="已收起的论文助手">
          <el-tooltip content="展开论文助手" placement="left">
            <button class="agent-rail-button" aria-label="展开论文助手" @click="openAgentPanel">
              <el-icon><DArrowLeft /></el-icon>
            </button>
          </el-tooltip>
          <el-tooltip :content="fileStore.requestInFlight ? '助手正在处理' : pageHint ? pageHint.snapshot.area + '：' + pageHint.snapshot.phase : '论文助手'" placement="left">
            <button class="agent-rail-button" aria-label="打开已收起的助手" @click="openAgentPanel">
              <el-icon :class="{ 'is-loading': fileStore.requestInFlight }"><component :is="fileStore.requestInFlight ? Loading : ChatDotRound" /></el-icon>
            </button>
          </el-tooltip>
        </aside>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { useRoute, useRouter } from 'vue-router'
import { computed, ref, onMounted, watch, nextTick } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { User, SwitchButton, ChatDotRound, DArrowLeft, Loading, School, Reading, Collection } from '@element-plus/icons-vue'
import { authService } from '@/api/authService'
import AgentChatPanel from '@/components/AgentChatPanel.vue'
import { useAgentFileStore } from '@/stores/agentFileStore'
import { assistantOpenRequest, usePageAssistant } from '@/composables/usePageAssistant'
import universityMark from '@/assets/dhu.png'

const route = useRoute()
const router = useRouter()

const isLoggedIn = ref(false)
const currentUser = ref<any>(null)
const activeNavigation = computed(() => {
  if (route.path === '/knowledge') return '/knowledge'
  if (['/personality-center', '/admin', '/login', '/register'].includes(route.path)) return '/personality-center'
  if (['/journal-papers', '/paper-management', '/journal-management', '/english-journal-review', '/numeric-consistency', '/create-journal', '/journal-overview'].includes(route.path)) return '/journal-papers'
  return '/degree-papers'
})
const fileStore = useAgentFileStore()
const initialAgentVisibility = () => ['/', '/degree-papers', '/journal-papers'].includes(route.path)
  ? window.innerWidth < 1080 ? 'closed' as const : 'collapsed' as const : 'open' as const
const agentVisibility = ref<'open' | 'collapsed' | 'closed'>(initialAgentVisibility())
const agentLauncher = ref<HTMLButtonElement | null>(null)
const agentPanel = ref<InstanceType<typeof AgentChatPanel> | null>(null)
const agentOwner = computed(() => String(currentUser.value?.id ?? currentUser.value?.username ?? ''))
const pageHint = usePageAssistant(() => agentOwner.value)
const openAgentPanel = async () => {
  agentVisibility.value = 'open'
  await nextTick()
  agentPanel.value?.focusComposer()
}
const hideAgent = async (state: 'collapsed' | 'closed') => {
  agentVisibility.value = state
  await nextTick()
  agentLauncher.value?.focus()
}
watch(agentOwner, () => { agentVisibility.value = initialAgentVisibility() })
watch(assistantOpenRequest, () => { void openAgentPanel() })
watch(() => fileStore.selectionRevision, () => {
  if (fileStore.currentFile) void openAgentPanel()
})
const showAgentPanel = computed(() => {
  return isLoggedIn.value && !['/login', '/register'].includes(route.path)
})

// 检查是否为管理员
const isAdmin = computed(() => {
  return currentUser.value?.role === 'admin' || currentUser.value?.roles?.includes('admin')
})

// 检查登录状态
const checkLoginStatus = () => {
  const user = authService.getCurrentUserFromStorage()
  if (user) {
    isLoggedIn.value = true
    currentUser.value = user
  } else {
    isLoggedIn.value = false
    currentUser.value = null
  }
}

const handleLogin = () => {
  router.push('/login')
}

const handleLogout = async () => {
  try {
    await ElMessageBox.confirm('确定要退出登录吗？', '提示', {
      confirmButtonText: '确定',
      cancelButtonText: '取消',
      type: 'warning',
    })
    
    // 调用后端登出接口
    try {
      await authService.logout()
    } catch (error) {
      console.log('后端登出失败，继续清除前端状态')
    }
    
    // 清除前端状态
    authService.clearUserInfo()
    isLoggedIn.value = false
    currentUser.value = null
    
    ElMessage.success('退出登录成功')
    router.push('/')
  } catch {
    ElMessage.info('取消退出登录')
  }
}

// 监听路由变化，检查登录状态
onMounted(() => {
  checkLoginStatus()
})

// 监听路由变化，实时更新登录状态
watch(() => route.path, () => {
  checkLoginStatus()
})

// 监听storage变化，实时更新登录状态
window.addEventListener('storage', checkLoginStatus)

// 自定义事件监听，用于登录成功后的状态更新
window.addEventListener('user-login', checkLoginStatus)
window.addEventListener('user-logout', checkLoginStatus)
</script>

<style>
.app-container {
  --el-color-primary: #8b3547;
  --el-color-primary-light-3: #ae7180;
  --el-color-primary-light-5: #c69ba6;
  --el-color-primary-light-8: #ecdae0;
  --el-color-primary-light-9: #faf3f5;
  --el-color-primary-dark-2: #6d2739;
  height: 100%;
  width: 100%;
  display: flex;
  flex-direction: column;
}

.top-header { background: #fff; color: #202829; padding: 0 24px; border-bottom: 1px solid #e6e8eb; }
.header-left { display: flex; align-items: center; gap: 12px; min-width: 0; }
.university-mark { width: 34px; height: 34px; flex: 0 0 34px; object-fit: contain; }


.header-content {
  display: flex;
  justify-content: space-between;
  align-items: center;
  height: 59px;
}

.header-left h1 {
  margin: 0;
  font-size: 18px;
  font-weight: 600;
  line-height: 1.4;
}

.header-right {
  display: flex;
  align-items: center;
  gap: 12px;
}

.agent-launcher { display: inline-flex; align-items: center; gap: 7px; height: 32px; padding: 0 10px; color: #70343e; background: #fbf5f6; border: 1px solid #ead6da; border-radius: 5px; font-size: 13px; white-space: nowrap; }
.agent-launcher:hover { background: #f5e9ec; border-color: #bc8591; }
.agent-busy-dot { width: 6px; height: 6px; border-radius: 50%; background: #94e2d5; }
.agent-rail { flex: 0 0 44px; display: flex; flex-direction: column; align-items: center; gap: 6px; padding-top: 12px; border-left: 1px solid #e4e7ec; background: #fafbfc; }
.agent-rail-button { display: grid; place-items: center; width: 32px; height: 32px; padding: 0; border: 0; border-radius: 5px; background: transparent; color: #667085; }
.agent-rail-button:hover { background: #e9eef0; color: #344054; }

.user-info {
  display: flex;
  align-items: center;
  gap: 8px;
  cursor: pointer;
  padding: 8px 12px;
  border-radius: 4px;
  transition: background-color 0.3s;
  color: #47525a;
}

.user-info:hover { background-color: #f2f4f5; }

.login-btn {
  background-color: #9c0e0e !important;
  color: white !important;
  border: 2px solid white !important;
}

.login-btn:hover {
  background-color: #7a0b0b !important;
  border-color: white !important;
}

.main-content {
  flex: 1;
  display: flex;
  height: calc(100vh - 60px);
  min-height: 0;
  overflow: hidden;
}

.sidebar {
  width: 196px;
  flex: 0 0 196px;
  background: #fafbfc;
  border-right: 1px solid #e9ecef;
  display: flex;
  flex-direction: column;
}
.sidebar-heading { padding: 16px 22px 8px; color: #68727b; font-size: 13px; }
.sidebar-footer { display: flex; align-items: center; gap: 7px; padding: 12px 20px; color: #68727b; font-size: 13px; border-top: 1px solid #eceef0; }
.workspace-dot { width: 6px; height: 6px; border-radius: 50%; background: #4a8d80; }

.sidebar-header {
  padding: 1.5rem 1rem;
  background: linear-gradient(135deg, #faafc2ff 0%, #f06170ff 100%);
  color: white;
  text-align: center;
}

.sidebar-header h2 {
  margin: 0;
  font-size: 1.4rem;
  font-weight: 600;
}

.work-menu {
  border-right: none;
  flex: 1;
  background: transparent;
  padding: 0 10px;
}

.work-menu .el-menu-item { height: 44px; line-height: 44px; margin: 3px 0; border-radius: 5px; font-size: 16px; color: #5b6570; padding-left: 14px !important; }
.work-menu .el-menu-item.is-active { background: #f2e7ea; color: #852f40; font-weight: 600; }
.work-menu .el-menu-item:not(.is-active):hover { background: #edf0f2; }

.workspace {
  flex: 1;
  min-width: 0;
  min-height: 0;
  display: flex;
  background-color: #fff;
}

.content {
  flex: 1;
  min-width: 0;
  min-height: 0;
  padding: 0;
  background-color: #fff;
  overflow-y: auto;
  width: 100%;
  box-sizing: border-box;
}

.content:has(> .degree-workspace) {
  scrollbar-gutter: stable both-edges;
}

.agent-aside {
  position: sticky;
  top: 0;
  width: 420px;
  flex: 0 0 420px;
  height: calc(100vh - 60px);
  min-height: 0;
  align-self: flex-start;
  overflow: hidden;
}

@media (max-width: 1280px) {
  .agent-aside {
    width: 370px;
    flex-basis: 370px;
  }
}

@media (max-width: 1080px) {
  .workspace {
    flex-direction: column;
  }

  .agent-aside {
    position: fixed;
    right: 0;
    bottom: 0;
    top: auto;
    z-index: 100;
    width: 100%;
    flex: none;
    border-top: 1px solid #e5e7eb;
    height: min(720px, calc(100dvh - 60px));
    min-height: 0;
    align-self: stretch;
  }

  .agent-rail {
    flex: 0 0 40px;
    flex-direction: row;
    justify-content: flex-end;
    padding: 0 12px;
    border-left: 0;
    border-top: 1px solid #e4e7ec;
  }
}

@media (max-width: 700px) {
  .top-header {
    padding: 0 12px;
  }

  .header-left {
    min-width: 0;
  }

  .header-left h1 {
    font-size: 13px;
    line-height: 1.3;
  }
  .header-left { gap: 7px; }
  .university-mark { width: 27px; height: 27px; flex-basis: 27px; }

  .header-right {
    flex-shrink: 0;
    gap: 6px;
  }

  .agent-launcher { width: 32px; padding: 0; justify-content: center; }
  .agent-launcher > span:not(.agent-busy-dot) { display: none; }
  .agent-launcher .agent-busy-dot { position: absolute; margin: -18px 0 0 20px; }
  .user-info { padding: 6px; max-width: 100px; overflow: hidden; font-size: 12px; }

  .main-content {
    flex-direction: column;
  }

  .sidebar {
    width: 100%;
    flex: 0 0 44px;
    overflow: hidden;
    border-right: 0;
    border-bottom: 1px solid #e9ecef;
  }
  .sidebar-heading, .sidebar-footer { display: none; }

  .work-menu {
    display: flex;
    overflow-x: auto;
    overflow-y: hidden;
  }

  .work-menu .el-menu-item {
    height: 44px;
    line-height: 44px;
    flex-shrink: 0;
    margin: 0;
    padding: 0 12px !important;
    font-size: 14px;
  }
  .work-menu .el-menu-item .el-icon { font-size: 16px; width: 18px; margin-right: 5px; }
  .work-menu { padding: 0 4px; }

  .content {
    min-height: 0;
  }

  .agent-aside {
    height: calc(100dvh - 104px);
  }
}
</style>

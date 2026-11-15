import { createRouter, createWebHistory } from 'vue-router'
import type { RouteRecordRaw } from 'vue-router'

// 定义路由配置
const routes: Array<RouteRecordRaw> = [
  {
    path: '/',
    name: 'Home',
    redirect: '/degree-papers'
  },
  {
    path: '/degree-papers',
    name: 'DegreePapers',
    component: () => import('@/views/DegreePapersView.vue')
  },
  {
    path: '/journal-papers',
    name: 'JournalPapers',
    component: () => import('@/views/JournalPapersView.vue')
  },
  {
    path: '/journal-overview',
    name: 'JournalOverview',
    component: () => import('@/views/HomeView.vue')
  },
  {
    path: '/about',
    name: 'About',
    component: () => import('@/views/AboutView.vue')
  },
  {
    path: '/login',
    name: 'Login',
    component: () => import('@/views/LoginView.vue')
  },
  {
    path: '/register',
    name: 'Register',
    component: () => import('@/views/RegisterView.vue')
  },
  {
    path: '/agent-system',
    name: 'AgentSystem',
    component: () => import('@/views/AgentSystemView.vue')
  },
  {
    path: '/paper-management',
    name: 'PaperManagement',
    component: () => import('@/views/PaperManagementView.vue')
  },
  {
    path: '/journal-management',
    name: 'JournalManagement',
    component: () => import('@/views/JournalManagementView.vue')
  },
  {
    path: '/preliminary-review',
    name: 'PreliminaryReview',
    component: () => import('@/views/PreliminaryReviewView.vue')
  },
  {
    path: '/personality-center',
    name: 'PersonalityCenter',
    component: () => import('@/views/PersonalityCenterView.vue')
  },
  {
    path: '/create-journal',
    name: 'CreateJournal',
    component: () => import('@/views/CreateJournalView.vue')
  },
  {
    path: '/admin',
    name: 'Admin',
    component: () => import('@/views/AdminView.vue')
  },
  {
    path: '/master-paper-review',
    name: 'MasterPaperReview',
    component: () => import('@/views/PreliminaryReviewView.vue')
  },
  {
    path: '/english-journal-review',
    name: 'EnglishJournalReview',
    component: () => import('@/views/EnglishJournalReviewView.vue')
  },
  {
    path: '/operator',
    name: 'Operator',
    component: () => import('@/views/OperatorView.vue')
  },
  {
    path: '/numeric-consistency',
    name: 'NumericConsistency',
    component: () => import('@/views/NumericConsistencyView.vue')
  },
  {
    path: '/knowledge',
    name: 'Knowledge',
    component: () => import('@/views/KnowledgeView.vue')
  },
  // 可以继续添加更多路由...
]

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes
})

export default router

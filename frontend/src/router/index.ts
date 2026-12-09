import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import { useAppStore } from '@/stores/app'

import LoginView from '@/views/LoginView.vue'
import DashboardView from '@/views/DashboardView.vue'
import TasksView from '@/views/TasksView.vue'
import ReviewDetailView from '@/views/ReviewDetailView.vue'
import QaChatView from '@/views/QaChatView.vue'
import RuleConfigView from '@/views/RuleConfigView.vue'
import ReportsView from '@/views/ReportsView.vue'
import RoadmapView from '@/views/RoadmapView.vue'
import AuditLogView from '@/views/AuditLogView.vue'
import ChangePasswordView from '@/views/ChangePasswordView.vue'
import KnowledgeView from '@/views/KnowledgeView.vue'
import ContractDiffView from '@/views/ContractDiffView.vue'
import UsersManageView from '@/views/UsersManageView.vue'
import ShareView from '@/views/ShareView.vue'

const routes: RouteRecordRaw[] = [
  {
    path: '/login',
    name: 'login',
    component: LoginView,
    meta: { public: true, title: '登录门' },
  },
  {
    path: '/share/:token',
    name: 'share-view',
    component: ShareView,
    meta: { public: true, title: '合同风险分享清单' },
  },
  {
    path: '/',
    redirect: '/dashboard',
  },
  {
    path: '/dashboard',
    name: 'dashboard',
    component: DashboardView,
    meta: { title: '工作台大盘' },
  },
  {
    path: '/tasks',
    name: 'tasks',
    component: TasksView,
    meta: { title: '审查任务中心' },
  },
  {
    path: '/tasks/:id',
    name: 'review-detail',
    component: ReviewDetailView,
    meta: { title: '审查详情与批注' },
  },
  {
    path: '/diff',
    name: 'contract-diff',
    component: ContractDiffView,
    meta: { title: '双版本合同比对' },
  },
  {
    path: '/qa',
    name: 'qa',
    component: QaChatView,
    meta: { title: 'ReAct 法务问答' },
  },
  {
    path: '/rules',
    name: 'rules',
    component: RuleConfigView,
    meta: { title: '红线规则配置' },
  },
  {
    path: '/reports',
    name: 'reports',
    component: ReportsView,
    meta: { title: '报告中心' },
  },
  {
    path: '/roadmap',
    name: 'roadmap',
    component: RoadmapView,
    meta: { title: '能力路线图' },
  },
  {
    path: '/audit',
    name: 'audit',
    component: AuditLogView,
    meta: { title: '安全审计日志', requiresAdmin: true },
  },
  {
    path: '/users',
    name: 'users-manage',
    component: UsersManageView,
    meta: { title: '部门与账号管理', requiresAdmin: true },
  },
  {
    path: '/knowledge',
    name: 'knowledge',
    component: KnowledgeView,
    meta: { title: '知识库热管理', requiresAdmin: true },
  },
  {
    path: '/change-password',
    name: 'change-password',
    component: ChangePasswordView,
    meta: { title: '修改密码' },
  },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
})

router.beforeEach((to) => {
  const authStore = useAuthStore()
  const appStore = useAppStore()

  // 0. T50：检测 URL 携带 sso_token 参数 → 校验并写入 authStore → 立即清除 URL 中的 sso_token 参数并跳 /dashboard；
  //    若 token 格式非法或已过期，则清除状态并走现有登录重定向链路。
  if ('sso_token' in to.query) {
    const rawSsoToken = typeof to.query.sso_token === 'string' ? to.query.sso_token : ''
    const cleanedQuery = { ...to.query }
    delete cleanedQuery.sso_token

    if (rawSsoToken && authStore.applySsoToken(rawSsoToken)) {
      return { path: '/dashboard', query: cleanedQuery, replace: true }
    }
    ElMessage.warning('SSO 登录凭据无效或已过期，请重新登录')
    return { path: '/login', query: cleanedQuery, replace: true }
  }

  // 1. 已登录状态下访问 /login → 重定向至 /dashboard
  if (to.path === '/login') {
    if (authStore.isAuthenticated) {
      return { path: '/dashboard' }
    }
    return true
  }

  // 1.5 T78：公开只读分享页（meta.public）无需登录直接放行
  if (to.meta.public) {
    return true
  }

  // 2. 未登录访问受保护路由 → 重定向至 /login
  if (!authStore.isAuthenticated) {
    return { path: '/login', query: { redirect: to.fullPath } }
  }

  // 3. 访问管理员专属路由（/audit 或 /knowledge）但角色非 admin → 拦截并重定向 /dashboard
  if (to.meta.requiresAdmin && authStore.user?.role !== 'admin') {
    ElMessage.warning(`${to.meta.title || '该模块'}仅限系统管理员（admin）访问`)
    return { path: '/dashboard' }
  }

  // 4. T54：访问 /roadmap 但运行期开关 show_roadmap=false → 拦截并重定向 /dashboard
  //    （uiFlags 未加载完成时默认 show_roadmap=true 放行，异步返回 false 时由 App.vue watch 兜底重定向）
  if (to.path === '/roadmap' && !appStore.uiFlags.show_roadmap) {
    return { path: '/dashboard' }
  }

  return true
})

export default router
<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  ChatDotRound,
  Collection,
  Compass,
  Document,
  FolderOpened,
  House,
  Key,
  List,
  OfficeBuilding,
  Search,
  Setting,
  Switch,
  User,
} from '@element-plus/icons-vue'
import { TENANT_OPTIONS, useAuthStore } from '@/stores/auth'
import { useAppStore } from '@/stores/app'

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()
const appStore = useAppStore()

const isLoginPage = computed(() => route.path === '/login')

// T50：检测 URL 带 ?embed=1 → 收起侧栏与顶栏用户菜单（纯 UI 收敛，不改任何既有路由行为）
const embedLatched = ref<boolean>(
  typeof window !== 'undefined' &&
    new URLSearchParams(window.location.search).get('embed') === '1',
)
const isEmbedMode = computed<boolean>(() => {
  if (route.query.embed === '1' || route.query.embed === 'true') {
    embedLatched.value = true
    return true
  }
  if (route.query.embed === '0' || route.query.embed === 'false') {
    embedLatched.value = false
    return false
  }
  return embedLatched.value
})

const activeMenuPath = computed(() => {
  if (route.path.startsWith('/tasks/')) {
    return route.path
  }
  return route.path
})

const currentDetailMenuPath = computed(() => {
  if (route.path.startsWith('/tasks/')) {
    return route.path
  }
  const fallbackId = appStore.currentTaskContext?.taskId || 1
  return `/tasks/${fallbackId}`
})

// T47：检测当前登录账号是否需要首次设置密码（兼容读取 store.mustChangePassword 与 user.must_change_password）
const showMustChangePasswordBanner = computed<boolean>(() => {
  if (route.path === '/change-password') return false
  const storeRef = authStore as unknown as {
    mustChangePassword?: boolean
    user?: { must_change_password?: boolean } | null
  }
  if (typeof storeRef.mustChangePassword === 'boolean') {
    return storeRef.mustChangePassword
  }
  return Boolean(storeRef.user?.must_change_password)
})

function handleTenantCommand(tid: number): void {
  authStore.setTenant(tid)
  const found = TENANT_OPTIONS.find((t) => t.id === tid)
  ElMessage.success(`已切换当前业务部门至：${found?.name || '法务部'}（数据与误报记忆实时隔离）`)
}

function handleUserCommand(cmd: string): void {
  if (cmd === 'audit') {
    router.push('/audit')
    return
  }
  if (cmd === 'change-password') {
    router.push('/change-password')
    return
  }
  if (cmd === 'logout') {
    authStore.logout()
    ElMessage.info('已安全退出登录')
    router.push('/login')
  }
}

// T54：若用户从地址栏直访 /roadmap，当 /api/config/ui 异步返回 show_roadmap=false 时立即重定向 /dashboard
watch(
  () => [route.path, appStore.uiFlags.show_roadmap] as const,
  ([curPath, showRoadmap]) => {
    if (curPath === '/roadmap' && !showRoadmap) {
      router.replace('/dashboard')
    }
  },
)

onMounted(() => {
  void appStore.fetchUiConfig()
})
</script>

<template>
  <!-- 登录页全屏渲染 -->
  <router-view v-if="isLoginPage" />

  <!-- 主应用框架：白底顶栏 + Navy 深色左侧导航栏 + 主内容区 -->
  <div v-else class="app-shell" :class="{ 'is-embed': isEmbedMode }">
    <header class="app-header">
      <div class="brand-area" @click="router.push('/dashboard')">
        <span class="brand-logo">
          <el-icon><Document /></el-icon>
        </span>
        <span class="brand-title">合同风险审查系统</span>
        <span class="env-badge">{{ appStore.envBadge }}</span>
      </div>

      <div class="header-spacer"></div>

      <!-- 多租户部门切换下拉 -->
      <el-dropdown trigger="click" @command="handleTenantCommand">
        <div class="tenant-dropdown-trigger" title="切换部门租户（数据与红线配置隔离）">
          <el-icon class="trigger-icon"><OfficeBuilding /></el-icon>
          <span class="tenant-text">当前部门：<b>{{ authStore.tenantName }}</b></span>
          <span class="caret">▾</span>
        </div>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item
              v-for="item in TENANT_OPTIONS"
              :key="item.id"
              :command="item.id"
              :disabled="item.id === authStore.tenantId"
            >
              {{ item.label }}
            </el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>

      <!-- 当前登录用户下拉（T50：embed 内嵌模式下收起顶栏用户菜单；T59：审计日志与修改密码统一收纳至此） -->
      <el-dropdown v-if="!isEmbedMode" trigger="click" @command="handleUserCommand">
        <div class="user-dropdown-trigger">
          <el-icon class="trigger-icon"><User /></el-icon>
          <span class="user-name">{{ authStore.user?.display_name || authStore.user?.username }}</span>
          <span class="role-tag" :class="authStore.isAdmin ? 'admin' : 'spec'">
            {{ authStore.isAdmin ? '管理员' : '法务专员' }}
          </span>
          <span class="caret">▾</span>
        </div>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item disabled>
              账号：{{ authStore.user?.username }}
            </el-dropdown-item>
            <el-dropdown-item v-if="authStore.isAdmin" divided command="audit">
              <el-icon><Search /></el-icon>
              <span>审计日志</span>
            </el-dropdown-item>
            <el-dropdown-item :divided="!authStore.isAdmin" command="change-password">
              <el-icon><Key /></el-icon>
              <span>修改密码</span>
            </el-dropdown-item>
            <el-dropdown-item divided command="logout">退出登录</el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
    </header>

    <div class="app-body">
      <!-- 深色侧栏（业务模块导航；T50 embed 模式下收起；T59 移除平铺审计日志与修改密码） -->
      <aside v-if="!isEmbedMode" class="app-sidebar">
        <el-menu
          :default-active="activeMenuPath"
          router
          background-color="#0f172a"
          text-color="#cbd5e1"
          active-text-color="#ffffff"
          class="cra-side-menu"
        >
          <div class="menu-group-label">核心审查工作流</div>
          <el-menu-item index="/dashboard">
            <el-icon><House /></el-icon>
            <span>工作台大盘</span>
          </el-menu-item>
          <el-menu-item index="/tasks">
            <el-icon><List /></el-icon>
            <span>审查任务中心</span>
          </el-menu-item>
          <el-menu-item :index="currentDetailMenuPath">
            <el-icon><Document /></el-icon>
            <span>审查详情与批注</span>
          </el-menu-item>
          <el-menu-item index="/diff">
            <el-icon><Switch /></el-icon>
            <span>双版本比对</span>
          </el-menu-item>
          <el-menu-item index="/qa">
            <el-icon><ChatDotRound /></el-icon>
            <span>法务问答</span>
          </el-menu-item>

          <div class="menu-group-label">配置与交付资产</div>
          <el-menu-item index="/rules">
            <el-icon><Setting /></el-icon>
            <span>红线规则配置</span>
          </el-menu-item>
          <el-menu-item v-if="authStore.isAdmin" index="/knowledge">
            <el-icon><Collection /></el-icon>
            <span>知识库</span>
          </el-menu-item>
          <el-menu-item index="/reports">
            <el-icon><FolderOpened /></el-icon>
            <span>报告中心</span>
          </el-menu-item>

          <template v-if="appStore.uiFlags.show_roadmap">
            <div class="menu-group-label">架构与合规治理</div>
            <el-menu-item index="/roadmap">
              <el-icon><Compass /></el-icon>
              <span>能力路线与架构</span>
            </el-menu-item>
          </template>
        </el-menu>

        <div class="sidebar-footer">
          <div><b>审查引擎：</b>规则与语义双模协同</div>
          <div><b>知识底座：</b>法规库与标准合同模板</div>
          <div><b>批注导出：</b>Word / PDF / 扫描件回写</div>
        </div>
      </aside>

      <!-- 主内容视图区 -->
      <main class="app-main">
        <!-- T47 首次登录未设密码全局提示条（el-alert warning 风格 + 去设置入口） -->
        <el-alert
          v-if="showMustChangePasswordBanner"
          type="warning"
          show-icon
          :closable="false"
          class="must-change-pwd-alert"
        >
          <template #title>
            <div class="pwd-alert-row">
              <span>首次使用请设置密码：当前账号尚未设置独立的生产级密码，请尽快完成密码设置。</span>
              <el-button
                type="warning"
                size="small"
                @click="router.push('/change-password')"
              >
                去设置 →
              </el-button>
            </div>
          </template>
        </el-alert>

        <router-view />
      </main>
    </div>
  </div>
</template>

<style scoped>
.app-shell {
  min-height: 100vh;
  display: flex;
  flex-direction: column;
  background: var(--bg);
}

.app-header {
  height: 58px;
  background: #ffffff;
  border-bottom: 1px solid var(--line);
  display: flex;
  align-items: center;
  padding: 0 24px;
  gap: 16px;
  position: sticky;
  top: 0;
  z-index: 50;
  box-shadow: var(--shadow-sm);
}

.brand-area {
  display: flex;
  align-items: center;
  gap: 10px;
  cursor: pointer;
}

.brand-logo {
  width: 32px;
  height: 32px;
  border-radius: 8px;
  background: linear-gradient(135deg, var(--blue), var(--indigo));
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 16px;
  color: #fff;
}

.brand-title {
  font-size: 16px;
  font-weight: 800;
  color: var(--navy);
  letter-spacing: -0.2px;
}

.env-badge {
  font-size: 11.5px;
  font-weight: 600;
  background: #f1f5f9;
  color: #475569;
  border: 1px solid #e2e8f0;
  padding: 2px 10px;
  border-radius: 99px;
}

.header-spacer {
  flex: 1;
}

.tenant-dropdown-trigger,
.user-dropdown-trigger {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 6px 12px;
  border-radius: 8px;
  border: 1px solid var(--line);
  background: #f8fafc;
  color: var(--txt);
  font-size: 12.5px;
  cursor: pointer;
  transition: all 0.15s;
}

.trigger-icon {
  font-size: 14px;
  color: #64748b;
}

.tenant-dropdown-trigger:hover,
.user-dropdown-trigger:hover {
  border-color: var(--blue);
  background: var(--blue-soft);
}

.user-name {
  font-weight: 700;
  color: var(--navy);
}

.role-tag {
  font-size: 11px;
  padding: 1px 8px;
  border-radius: 99px;
  font-weight: 600;
}

.role-tag.admin {
  background: #f1f5f9;
  color: #334155;
  border: 1px solid #cbd5e1;
}

.role-tag.spec {
  background: var(--blue-soft);
  color: var(--blue);
}

.caret {
  color: var(--mut);
  font-size: 11px;
}

.app-body {
  display: flex;
  flex: 1;
  min-height: calc(100vh - 58px);
}

.app-sidebar {
  width: 224px;
  background: var(--navy);
  color: #cbd5e1;
  display: flex;
  flex-direction: column;
  flex-shrink: 0;
  padding: 12px 10px;
}

.cra-side-menu {
  border-right: none !important;
  flex: 1;
}

.menu-group-label {
  font-size: 11px;
  font-weight: 700;
  color: #64748b;
  padding: 14px 14px 6px;
  text-transform: uppercase;
  letter-spacing: 0.5px;
}

:deep(.el-menu-item) {
  height: 42px;
  line-height: 42px;
  border-radius: 8px;
  margin-bottom: 4px;
  font-size: 13.5px;
  font-weight: 500;
}

:deep(.el-menu-item .el-icon) {
  font-size: 16px;
  margin-right: 8px;
}

:deep(.el-menu-item.is-active) {
  background: var(--blue) !important;
  color: #ffffff !important;
  font-weight: 700;
  box-shadow: 0 4px 12px rgba(37, 99, 235, 0.35);
}

:deep(.el-menu-item:hover) {
  background: var(--navy-light) !important;
}

.sidebar-footer {
  margin-top: auto;
  padding: 12px;
  background: rgba(255, 255, 255, 0.05);
  border: 1px solid rgba(255, 255, 255, 0.08);
  border-radius: 10px;
  font-size: 11.5px;
  color: #94a3b8;
  line-height: 1.65;
}

.sidebar-footer b {
  color: #e2e8f0;
}

.app-main {
  flex: 1;
  min-width: 0;
  width: 100%;
  max-width: 1680px;
  margin: 0 auto;
  padding: 22px 28px;
  overflow-x: hidden;
}

@media (max-width: 1280px) {
  .app-main {
    padding: 16px 20px;
  }
}

/* T50：iframe ?embed=1 内嵌模式下自适应撑满父窗口 */
.app-shell.is-embed .app-main {
  max-width: none;
  width: 100%;
  padding: 16px 24px;
}

.must-change-pwd-alert {
  margin-bottom: 16px;
  border-radius: 10px;
}

.pwd-alert-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  width: 100%;
}
</style>

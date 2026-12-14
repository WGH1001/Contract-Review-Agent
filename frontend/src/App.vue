<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  Bell,
  ChatDotRound,
  Collection,
  Compass,
  Document,
  FolderOpened,
  House,
  Hide,
  Key,
  List,
  OfficeBuilding,
  Search,
  Setting,
  Switch,
  User,
  UserFilled,
  View,
} from '@element-plus/icons-vue'
import { modelConfigApi } from '@/api'
import { useAuthStore } from '@/stores/auth'
import { SIDEBAR_THEMES, useAppStore } from '@/stores/app'
import {
  useTaskNotificationsStore,
  type TaskNotificationItem,
  type TrackedReviewTask,
} from '@/stores/taskNotifications'

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()
const appStore = useAppStore()
const notificationStore = useTaskNotificationsStore()
const notifPopoverOpen = ref(false)

const isShareRoute = computed(
  () =>
    route.path.startsWith('/share/') ||
    (typeof window !== 'undefined' && window.location.pathname.startsWith('/share/')),
)
const isStandalonePage = computed(
  () => route.path === '/login' || Boolean(route.meta.public) || isShareRoute.value,
)

// T75：登录态 → 通知作用域同步（按账号/租户隔离历史；登出或进入公开页时停止轮询并清空内存态）
watch(
  () => [
    authStore.isAuthenticated,
    authStore.user?.username,
    authStore.tenantId,
    isStandalonePage.value,
  ] as const,
  ([authed, username, tid, standalone]) => {
    if (standalone) {
      notificationStore.stopAndReset()
      notifPopoverOpen.value = false
      return
    }
    if (authed && username) {
      notificationStore.syncUserScope(username, tid)
    } else {
      notificationStore.stopAndReset()
      notifPopoverOpen.value = false
    }
  },
  { immediate: true },
)

function formatNotifTime(iso: string): string {
  try {
    const dt = new Date(iso)
    if (Number.isNaN(dt.getTime())) return ''
    return dt.toLocaleTimeString([], {
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
    })
  } catch {
    return ''
  }
}

function handleClickTrackedTask(job: TrackedReviewTask): void {
  notifPopoverOpen.value = false
  notificationStore.navigateToTask(job.taskId)
}

function handleClickNotification(item: TaskNotificationItem): void {
  notifPopoverOpen.value = false
  notificationStore.openNotification(item)
}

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
  const fallbackId = appStore.currentTaskContext?.taskId
  return fallbackId ? `/tasks/${fallbackId}` : '/tasks/latest'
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

// ── T60 个人“模型配置”预设模板与弹窗状态 ──────────────────────────
interface ModelPresetItem {
  key: string
  label: string
  provider_name: string
  base_url: string
  model_flash: string
  model_flagship: string
  supports_reasoning_effort: boolean
}

const MODEL_PRESETS: ModelPresetItem[] = [
  {
    key: 'zhipu',
    label: '智谱开放平台 (BigModel)',
    provider_name: '智谱开放平台',
    base_url: 'https://open.bigmodel.cn/api/paas/v4',
    model_flash: 'glm-5.3-flash',
    model_flagship: 'glm-5.3',
    supports_reasoning_effort: true,
  },
  {
    key: 'deepseek',
    label: 'DeepSeek 官方开放平台',
    provider_name: 'DeepSeek',
    base_url: 'https://api.deepseek.com',
    model_flash: 'deepseek-flash',
    model_flagship: 'deepseek-v4-pro',
    supports_reasoning_effort: false,
  },
  {
    key: 'kimi',
    label: 'Kimi (月之暗面 Moonshot)',
    provider_name: 'Kimi',
    base_url: 'https://api.moonshot.cn/v1',
    model_flash: 'kimi-k3.1-pro-highspeed',
    model_flagship: 'kimi-k3.1-pro',
    supports_reasoning_effort: false,
  },
  {
    key: 'qwen',
    label: '通义千问 (阿里云百炼 DashScope)',
    provider_name: '通义千问',
    base_url: 'https://maas.qianwenaiapi.com/compatible-mode/v1',
    model_flash: 'qwen3.8-flash',
    model_flagship: 'qwen3.8-max',
    supports_reasoning_effort: false,
  },
  {
    key: 'siliconflow',
    label: 'SiliconFlow (硅基流动)',
    provider_name: 'SiliconFlow',
    base_url: 'https://api.siliconflow.cn/v1',
    model_flash: 'deepseek-ai/DeepSeek-V4-Flash',
    model_flagship: 'deepseek-ai/DeepSeek-V4-Pro',
    supports_reasoning_effort: false,
  },
  {
    key: 'custom',
    label: 'OpenAI 兼容自定义',
    provider_name: '自定义服务商',
    base_url: '',
    model_flash: '',
    model_flagship: '',
    supports_reasoning_effort: false,
  },
]

const modelConfigDialogVisible = ref(false)
const modelConfigLoading = ref(false)
const modelConfigTesting = ref(false)
const modelConfigSaving = ref(false)
const modelConfigDeleting = ref(false)
const selectedPresetKey = ref('deepseek')
const modelKeyVisible = ref(false)
const showPricingFields = ref(false)

const modelConfigMeta = reactive({
  configured: false,
  has_api_key: false,
  api_key_masked: '',
})

const modelConfigForm = reactive({
  provider_name: 'DeepSeek',
  base_url: 'https://api.deepseek.com',
  api_key: '',
  model_flash: 'deepseek-flash',
  model_flagship: 'deepseek-v4-pro',
  supports_reasoning_effort: false,
  flash_prompt_price: 0,
  flash_completion_price: 0,
  flagship_prompt_price: 0,
  flagship_completion_price: 0,
  enabled: true,
})

const hasCustomPricing = computed(
  () =>
    Number(modelConfigForm.flash_prompt_price || 0) > 0 ||
    Number(modelConfigForm.flash_completion_price || 0) > 0 ||
    Number(modelConfigForm.flagship_prompt_price || 0) > 0 ||
    Number(modelConfigForm.flagship_completion_price || 0) > 0,
)

function parsePriceInput(raw: string | number): number {
  const num = Number(raw)
  return Number.isFinite(num) && num >= 0 ? num : 0
}

function handlePresetChange(presetKey: string): void {
  const found = MODEL_PRESETS.find((p) => p.key === presetKey)
  if (!found) return
  modelConfigForm.provider_name = found.provider_name
  modelConfigForm.base_url = found.base_url
  modelConfigForm.model_flash = found.model_flash
  modelConfigForm.model_flagship = found.model_flagship
  modelConfigForm.supports_reasoning_effort = found.supports_reasoning_effort
  // T84：切换厂商预设时重置 4 个计费单价为 0，防止残留上一厂商单价
  modelConfigForm.flash_prompt_price = 0
  modelConfigForm.flash_completion_price = 0
  modelConfigForm.flagship_prompt_price = 0
  modelConfigForm.flagship_completion_price = 0
}

async function openModelConfigDialog(): Promise<void> {
  modelConfigDialogVisible.value = true
  modelConfigLoading.value = true
  modelConfigForm.api_key = ''
  modelKeyVisible.value = false
  showPricingFields.value = false
  try {
    const data = await modelConfigApi.getMyConfig()
    modelConfigMeta.configured = data.configured
    modelConfigMeta.has_api_key = data.has_api_key
    modelConfigMeta.api_key_masked = data.api_key_masked || ''
    if (data.configured) {
      modelConfigForm.provider_name = data.provider_name
      modelConfigForm.base_url = data.base_url
      modelConfigForm.model_flash = data.model_flash
      modelConfigForm.model_flagship = data.model_flagship
      modelConfigForm.supports_reasoning_effort = data.supports_reasoning_effort
      modelConfigForm.flash_prompt_price = Number(data.flash_prompt_price ?? 0)
      modelConfigForm.flash_completion_price = Number(data.flash_completion_price ?? 0)
      modelConfigForm.flagship_prompt_price = Number(data.flagship_prompt_price ?? 0)
      modelConfigForm.flagship_completion_price = Number(data.flagship_completion_price ?? 0)
      modelConfigForm.enabled = data.enabled
      const matched = MODEL_PRESETS.find((p) => p.base_url === data.base_url)
      selectedPresetKey.value = matched ? matched.key : 'custom'
    } else {
      selectedPresetKey.value = 'deepseek'
      handlePresetChange('deepseek')
      modelConfigForm.enabled = true
    }
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    ElMessage.error(axiosErr?.response?.data?.detail || axiosErr?.message || '读取模型配置失败')
  } finally {
    modelConfigLoading.value = false
  }
}

async function handleTestModelConfig(): Promise<void> {
  if (!modelConfigForm.base_url || !modelConfigForm.model_flash) {
    ElMessage.warning('请先填写接口地址与快速模型名称')
    return
  }
  if (!modelConfigForm.api_key && !modelConfigMeta.has_api_key) {
    ElMessage.warning('请输入 API Key 后再测试连接')
    return
  }
  modelConfigTesting.value = true
  try {
    const data = await modelConfigApi.testConnection({
      provider_name: modelConfigForm.provider_name,
      base_url: modelConfigForm.base_url,
      api_key: modelConfigForm.api_key || undefined,
      model_flash: modelConfigForm.model_flash,
      model_flagship: modelConfigForm.model_flagship || modelConfigForm.model_flash,
      supports_reasoning_effort: modelConfigForm.supports_reasoning_effort,
      flash_prompt_price: parsePriceInput(modelConfigForm.flash_prompt_price),
      flash_completion_price: parsePriceInput(modelConfigForm.flash_completion_price),
      flagship_prompt_price: parsePriceInput(modelConfigForm.flagship_prompt_price),
      flagship_completion_price: parsePriceInput(modelConfigForm.flagship_completion_price),
    })
    const ext = data as unknown as { model_matched?: boolean; message?: string }
    const tipText =
      ext.message || `鉴权通过（${data.latency_ms}ms，模型：${data.model}）`
    if (ext.model_matched === false) {
      ElMessage.warning(tipText)
    } else {
      ElMessage.success(tipText)
    }
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    ElMessage.error(
      axiosErr?.response?.data?.detail || axiosErr?.message || '测试连接失败，请检查地址与 API Key',
    )
  } finally {
    modelConfigTesting.value = false
  }
}

async function handleSaveModelConfig(): Promise<void> {
  if (!modelConfigForm.provider_name || !modelConfigForm.base_url || !modelConfigForm.model_flash) {
    ElMessage.warning('请完整填写平台名称、接口地址与模型名称')
    return
  }
  if (!modelConfigForm.api_key && !modelConfigMeta.has_api_key) {
    ElMessage.warning('首次保存请输入有效的 API Key')
    return
  }
  modelConfigSaving.value = true
  try {
    const data = await modelConfigApi.saveMyConfig({
      provider_name: modelConfigForm.provider_name,
      base_url: modelConfigForm.base_url,
      api_key: modelConfigForm.api_key || undefined,
      model_flash: modelConfigForm.model_flash,
      model_flagship: modelConfigForm.model_flagship || modelConfigForm.model_flash,
      supports_reasoning_effort: modelConfigForm.supports_reasoning_effort,
      flash_prompt_price: parsePriceInput(modelConfigForm.flash_prompt_price),
      flash_completion_price: parsePriceInput(modelConfigForm.flash_completion_price),
      flagship_prompt_price: parsePriceInput(modelConfigForm.flagship_prompt_price),
      flagship_completion_price: parsePriceInput(modelConfigForm.flagship_completion_price),
      enabled: modelConfigForm.enabled,
    })
    modelConfigMeta.configured = data.configured
    modelConfigMeta.has_api_key = data.has_api_key
    modelConfigMeta.api_key_masked = data.api_key_masked || ''
    modelConfigForm.api_key = ''
    window.dispatchEvent(new CustomEvent('user-model-config-updated', { detail: data }))
    ElMessage.success('个人模型配置已保存')
    modelConfigDialogVisible.value = false
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    ElMessage.error(axiosErr?.response?.data?.detail || axiosErr?.message || '保存配置失败')
  } finally {
    modelConfigSaving.value = false
  }
}

async function handleDeleteModelConfig(): Promise<void> {
  modelConfigDeleting.value = true
  try {
    await modelConfigApi.deleteMyConfig()
    modelConfigMeta.configured = false
    modelConfigMeta.has_api_key = false
    modelConfigMeta.api_key_masked = ''
    modelConfigForm.api_key = ''
    window.dispatchEvent(new CustomEvent('user-model-config-updated', { detail: null }))
    ElMessage.success('已清除个人模型配置，恢复使用系统默认模型')
    modelConfigDialogVisible.value = false
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    ElMessage.error(axiosErr?.response?.data?.detail || axiosErr?.message || '清除配置失败')
  } finally {
    modelConfigDeleting.value = false
  }
}

function handleTenantCommand(tid: number): void {
  if (!authStore.isAdmin) return
  authStore.setTenant(tid)
  ElMessage.success(
    `已切换当前业务部门至：${authStore.getTenantName(tid)}（数据与误报记忆实时隔离）`,
  )
}

function handleUserCommand(cmd: string): void {
  if (cmd === 'model-config') {
    void openModelConfigDialog()
    return
  }
  if (cmd === 'users') {
    router.push('/users')
    return
  }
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

watch(
  () => [authStore.isAuthenticated, isStandalonePage.value] as const,
  ([authed, standalone]) => {
    if (authed && !standalone) {
      void authStore.refreshMe()
      void authStore.fetchTenants()
    }
  },
)

onMounted(() => {
  if (!isShareRoute.value) {
    void appStore.fetchUiConfig()
  }
  if (authStore.isAuthenticated && !isStandalonePage.value) {
    void authStore.refreshMe()
    void authStore.fetchTenants()
  }
})
</script>

<template>
  <!-- 登录页与公开分享页全屏渲染 -->
  <router-view v-if="isStandalonePage" />

  <!-- 主应用框架：白底顶栏 + 固定左侧导航栏（默认经典深海蓝，支持 4 套外观切换） + 主内容区 -->
  <div
    v-else
    class="app-shell"
    :class="{ 'is-embed': isEmbedMode }"
    :data-sidebar-theme="appStore.sidebarTheme"
  >
    <header class="app-header">
      <div class="brand-area" @click="router.push('/dashboard')">
        <span class="brand-logo">
          <el-icon><Document /></el-icon>
        </span>
        <span class="brand-title">合同风险审查系统</span>
        <span class="env-badge">{{ appStore.envBadge }}</span>
      </div>

      <div class="header-spacer"></div>

      <!-- T75：全局后台任务与完成通知中心（跨页保活，点击直达审查详情） -->
      <el-popover
        v-model:visible="notifPopoverOpen"
        placement="bottom-end"
        :width="370"
        trigger="click"
      >
        <template #reference>
          <el-badge
            :value="notificationStore.unreadCount"
            :hidden="notificationStore.unreadCount === 0"
            :max="99"
            class="task-notif-badge"
          >
            <button
              type="button"
              class="task-notif-btn"
              :class="{ 'is-running': notificationStore.runningCount > 0 }"
              title="查看后台审查任务进度与完成通知"
            >
              <span
                v-if="notificationStore.runningCount > 0"
                class="task-notif-pulse"
              ></span>
              <el-icon><Bell /></el-icon>
              <span>
                {{
                  notificationStore.runningCount > 0
                    ? `任务运行中 (${notificationStore.runningCount})`
                    : '任务通知'
                }}
              </span>
            </button>
          </el-badge>
        </template>

        <div class="task-notif-pop">
          <div class="task-notif-hd">
            <span class="task-notif-title">后台任务与完成通知</span>
            <div class="task-notif-ops">
              <button
                v-if="notificationStore.unreadCount > 0"
                type="button"
                class="task-notif-link"
                @click="notificationStore.markAllRead()"
              >
                全部已读
              </button>
              <button
                v-if="notificationStore.notifications.length > 0"
                type="button"
                class="task-notif-link muted"
                @click="notificationStore.clearNotifications()"
              >
                清空
              </button>
            </div>
          </div>

          <div v-if="notificationStore.trackedTasks.length > 0" class="task-notif-sec">
            <div class="task-notif-sec-label">
              正在运行 ({{ notificationStore.trackedTasks.length }})
            </div>
            <div
              v-for="job in notificationStore.trackedTasks"
              :key="job.taskId"
              class="task-notif-item is-active"
              @click="handleClickTrackedTask(job)"
            >
              <div class="task-notif-item-top">
                <span class="task-notif-kind">合同审查</span>
                <span class="task-notif-time">{{ job.progress }}%</span>
              </div>
              <div class="task-notif-item-title">{{ job.title }}</div>
              <div class="task-notif-item-summary">{{ job.stageDetail }}</div>
            </div>
          </div>

          <div class="task-notif-sec">
            <div class="task-notif-sec-label">近期完成记录</div>
            <div
              v-if="notificationStore.notifications.length === 0"
              class="task-notif-empty"
            >
              暂无任务完成通知；上传合同发起审查后，完成或中断会自动在此提醒。
            </div>
            <div
              v-for="item in notificationStore.notifications"
              :key="item.id"
              class="task-notif-item"
              :class="[`tone-${item.tone}`, { 'is-unread': !item.read }]"
              @click="handleClickNotification(item)"
            >
              <div class="task-notif-item-top">
                <span class="task-notif-kind">合同审查</span>
                <span class="task-notif-time">{{ formatNotifTime(item.createdAt) }}</span>
              </div>
              <div class="task-notif-item-title">{{ item.title }}</div>
              <div class="task-notif-item-summary">{{ item.summary }}</div>
            </div>
          </div>
        </div>
      </el-popover>

      <!-- 多租户部门切换（仅系统管理员可切换；业务专员与部门规则管理员只读展示） -->
      <el-dropdown v-if="authStore.isAdmin" trigger="click" @command="handleTenantCommand">
        <div class="tenant-dropdown-trigger" title="切换部门租户（数据与红线配置隔离）">
          <el-icon class="trigger-icon"><OfficeBuilding /></el-icon>
          <span class="tenant-text">当前部门：<b>{{ authStore.tenantName }}</b></span>
          <span class="caret">▾</span>
        </div>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item
              v-for="item in authStore.tenantsList"
              :key="item.id"
              :command="item.id"
              :disabled="item.id === authStore.tenantId"
            >
              {{ item.label }}
            </el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
      <div
        v-else
        class="tenant-readonly-badge"
        title="当前账号所属业务部门已锁定（仅本部门数据与规则可见）"
      >
        <el-icon class="trigger-icon"><OfficeBuilding /></el-icon>
        <span class="tenant-text">所属部门：<b>{{ authStore.tenantName }}</b></span>
      </div>

      <!-- 当前登录用户下拉（T50：embed 内嵌模式下收起顶栏用户菜单；T59/T60：模型配置、审计日志、修改密码统一收纳至此） -->
      <el-dropdown v-if="!isEmbedMode" trigger="click" @command="handleUserCommand">
        <div class="user-dropdown-trigger">
          <el-icon class="trigger-icon"><User /></el-icon>
          <span class="user-name">{{ authStore.user?.display_name || authStore.user?.username }}</span>
          <span
            class="role-tag"
            :class="authStore.isAdmin ? 'admin' : authStore.isDeptAdmin ? 'dept-admin' : 'spec'"
          >
            {{ authStore.roleLabel }}
          </span>
          <span class="caret">▾</span>
        </div>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item disabled>
              账号：{{ authStore.user?.username }}
            </el-dropdown-item>
            <el-dropdown-item divided command="model-config">
              <el-icon><Setting /></el-icon>
              <span>模型配置</span>
            </el-dropdown-item>
            <el-dropdown-item v-if="authStore.isAdmin" command="users">
              <el-icon><UserFilled /></el-icon>
              <span>部门与账号管理</span>
            </el-dropdown-item>
            <el-dropdown-item v-if="authStore.isAdmin" command="audit">
              <el-icon><Search /></el-icon>
              <span>审计日志</span>
            </el-dropdown-item>
            <el-dropdown-item command="change-password">
              <el-icon><Key /></el-icon>
              <span>修改密码</span>
            </el-dropdown-item>
            <el-dropdown-item divided command="logout">退出登录</el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
    </header>

    <div class="app-body">
      <!-- 固定侧栏（T81：sticky 固定 + 经典深海蓝/3 套浅色系主题 + 模型配置快捷入口；T50 embed 模式下收起） -->
      <aside v-if="!isEmbedMode" class="app-sidebar">
        <el-menu
          :default-active="activeMenuPath"
          router
          background-color="transparent"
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
          <el-menu-item v-if="authStore.isAdmin" index="/users">
            <el-icon><UserFilled /></el-icon>
            <span>部门与账号管理</span>
          </el-menu-item>

          <template v-if="appStore.uiFlags.show_roadmap">
            <div class="menu-group-label">架构与合规治理</div>
            <el-menu-item index="/roadmap">
              <el-icon><Compass /></el-icon>
              <span>能力路线与架构</span>
            </el-menu-item>
          </template>
        </el-menu>

        <div class="sidebar-bottom">
          <button
            type="button"
            class="sidebar-action-btn"
            title="打开个人模型配置"
            @click="openModelConfigDialog"
          >
            <el-icon><Setting /></el-icon>
            <span>模型配置</span>
          </button>

          <div class="sb-theme-switcher" role="group" aria-label="侧栏外观切换">
            <span class="sb-theme-label">侧栏外观</span>
            <div class="sb-theme-pills">
              <button
                v-for="t in SIDEBAR_THEMES"
                :key="t.key"
                type="button"
                class="sb-theme-btn"
                :class="{ active: appStore.sidebarTheme === t.key }"
                :style="{ backgroundColor: t.swatch }"
                :title="t.label"
                :aria-label="t.label"
                :aria-pressed="appStore.sidebarTheme === t.key"
                @click="appStore.setSidebarTheme(t.key)"
              />
            </div>
          </div>

          <div class="sidebar-footer">
            <div><b>审查引擎：</b>规则与语义双模协同</div>
            <div><b>知识底座：</b>法规库与标准合同模板</div>
            <div><b>批注导出：</b>Word / PDF / 扫描件回写</div>
          </div>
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

        <!-- T66：问答页（QaChatView）走 KeepAlive 缓存 —— 切到别的页面再回来，
             组件不销毁，多轮对话、滚动位置与进行中的流式回答都原样保留 -->
        <router-view v-slot="{ Component }">
          <keep-alive :include="['QaChatView']">
            <component :is="Component" />
          </keep-alive>
        </router-view>
      </main>
    </div>

    <!-- T60 个人模型服务配置弹窗（所有登录角色可见） -->
    <el-dialog
      v-model="modelConfigDialogVisible"
      title="个人模型服务配置"
      width="560px"
      :close-on-click-modal="false"
      destroy-on-close
    >
      <el-form
        v-loading="modelConfigLoading"
        :model="modelConfigForm"
        label-width="115px"
        label-position="left"
      >
        <el-form-item label="预设平台模板">
          <el-select
            v-model="selectedPresetKey"
            placeholder="选择常用模型平台自动填充"
            style="width: 100%"
            @change="handlePresetChange"
          >
            <el-option
              v-for="item in MODEL_PRESETS"
              :key="item.key"
              :label="item.label"
              :value="item.key"
            />
          </el-select>
        </el-form-item>

        <el-form-item label="平台名称" required>
          <el-input
            v-model.trim="modelConfigForm.provider_name"
            placeholder="例如：DeepSeek / 智谱开放平台"
            maxlength="64"
          />
        </el-form-item>

        <el-form-item label="接口地址 (URL)" required>
          <el-input
            v-model.trim="modelConfigForm.base_url"
            placeholder="https://api.deepseek.com"
            maxlength="256"
          />
        </el-form-item>

        <el-form-item label="API Key" :required="!modelConfigMeta.has_api_key">
          <el-input
            v-model.trim="modelConfigForm.api_key"
            type="text"
            :style="modelKeyVisible ? undefined : { WebkitTextSecurity: 'disc' }"
            :placeholder="
              modelConfigMeta.has_api_key
                ? `已保存密钥（${modelConfigMeta.api_key_masked}），不修改请留空`
                : '请输入对应平台的 API Key（加密存储，不落明文）'
            "
            autocomplete="off"
            spellcheck="false"
          >
            <template #suffix>
              <el-icon
                class="key-visibility-toggle"
                :title="modelKeyVisible ? '隐藏密钥' : '显示密钥'"
                @click="modelKeyVisible = !modelKeyVisible"
              >
                <Hide v-if="modelKeyVisible" />
                <View v-else />
              </el-icon>
            </template>
          </el-input>
        </el-form-item>

        <el-form-item label="快速模型" required>
          <el-input
            v-model.trim="modelConfigForm.model_flash"
            placeholder="用于法务问答、提取与轻量评估，如 deepseek-flash"
            maxlength="128"
          />
          <span class="form-item-hint">即 Flash 档：轻量快速模型，区别于下方旗舰模型</span>
        </el-form-item>

        <el-form-item label="旗舰模型" required>
          <el-input
            v-model.trim="modelConfigForm.model_flagship"
            placeholder="用于深度语义审查，可与快速模型相同"
            maxlength="128"
          />
        </el-form-item>

        <el-form-item label="推理档位控制">
          <el-switch v-model="modelConfigForm.supports_reasoning_effort" />
          <span class="form-item-hint">
            开启表示该模型支持 reasoning_effort（极速/均衡/深度三档切换）
          </span>
        </el-form-item>

        <div class="pricing-collapse-wrap">
          <button
            type="button"
            class="pricing-toggle-btn"
            @click="showPricingFields = !showPricingFields"
          >
            <span>{{ showPricingFields ? '▾' : '▸' }} 计费单价（选填 · 元 / 千 Tokens）</span>
            <span class="pricing-toggle-status">
              {{ hasCustomPricing ? '已配置自定义单价' : '默认 0（不计费）' }}
            </span>
          </button>

          <div v-if="showPricingFields" class="pricing-grid">
            <div class="pricing-field">
              <label>Flash 输入单价</label>
              <el-input
                v-model="modelConfigForm.flash_prompt_price"
                type="number"
                min="0"
                step="0.0001"
                placeholder="0"
              />
            </div>
            <div class="pricing-field">
              <label>Flash 输出单价</label>
              <el-input
                v-model="modelConfigForm.flash_completion_price"
                type="number"
                min="0"
                step="0.0001"
                placeholder="0"
              />
            </div>
            <div class="pricing-field">
              <label>Flagship 输入单价</label>
              <el-input
                v-model="modelConfigForm.flagship_prompt_price"
                type="number"
                min="0"
                step="0.0001"
                placeholder="0"
              />
            </div>
            <div class="pricing-field">
              <label>Flagship 输出单价</label>
              <el-input
                v-model="modelConfigForm.flagship_completion_price"
                type="number"
                min="0"
                step="0.0001"
                placeholder="0"
              />
            </div>
            <div class="pricing-grid-note">
              单位为人民币元 / 千 Tokens；快速与旗舰模型同名时自动合并非零单价。
            </div>
          </div>
        </div>

        <el-form-item label="启用个人配置">
          <el-switch v-model="modelConfigForm.enabled" />
          <span class="form-item-hint">
            关闭或清除后自动回退至系统默认模型配置（models.yaml）
          </span>
        </el-form-item>
      </el-form>

      <div class="model-config-notice">
        启用后，合同内容与提问将发送至你所配置的模型服务
      </div>

      <template #footer>
        <div class="model-config-footer">
          <div class="footer-left">
            <el-button
              :loading="modelConfigTesting"
              @click="handleTestModelConfig"
            >
              测试连接
            </el-button>
            <el-button
              v-if="modelConfigMeta.configured"
              type="danger"
              plain
              :loading="modelConfigDeleting"
              @click="handleDeleteModelConfig"
            >
              恢复系统默认
            </el-button>
          </div>
          <div class="footer-right">
            <el-button @click="modelConfigDialogVisible = false">取消</el-button>
            <el-button
              type="primary"
              :loading="modelConfigSaving"
              @click="handleSaveModelConfig"
            >
              保存配置
            </el-button>
          </div>
        </div>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.app-shell {
  min-height: 100vh;
  display: flex;
  flex-direction: column;
  background: var(--bg);
  /* T81 默认侧栏主题：经典深海蓝（navy） */
  --sb-bg: #0f172a;
  --sb-border: rgba(148, 163, 184, 0.16);
  --sb-text: #cbd5e1;
  --sb-group: #64748b;
  --sb-hover-bg: #1e293b;
  --sb-hover-text: #ffffff;
  --sb-active-bg: var(--blue);
  --sb-active-text: #ffffff;
  --sb-active-shadow: 0 4px 12px rgba(37, 99, 235, 0.35);
  --sb-card-bg: rgba(255, 255, 255, 0.05);
  --sb-card-border: rgba(255, 255, 255, 0.1);
  --sb-muted: #94a3b8;
  --sb-strong: #e2e8f0;
  --sb-action-hover-bg: rgba(255, 255, 255, 0.1);
  --sb-action-hover-border: rgba(96, 165, 250, 0.45);
  --sb-action-hover-text: #ffffff;
  --sb-swatch-border: rgba(226, 232, 240, 0.45);
  --sb-swatch-ring-gap: #172236;
  --sb-swatch-ring-outer: #60a5fa;
}

.app-shell[data-sidebar-theme='slate'] {
  --sb-bg: #f1f5f9;
  --sb-border: #e2e8f0;
  --sb-text: #334155;
  --sb-group: #64748b;
  --sb-hover-bg: #e2e8f0;
  --sb-hover-text: #0f172a;
  --sb-active-bg: #dbeafe;
  --sb-active-text: #1d4ed8;
  --sb-active-shadow: inset 3px 0 0 #2563eb;
  --sb-card-bg: rgba(255, 255, 255, 0.72);
  --sb-card-border: #dce3ec;
  --sb-muted: #64748b;
  --sb-strong: #1e293b;
  --sb-action-hover-bg: #ffffff;
  --sb-action-hover-border: #cbd5e1;
  --sb-action-hover-text: #1d4ed8;
  --sb-swatch-border: rgba(15, 23, 42, 0.2);
  --sb-swatch-ring-gap: #ffffff;
  --sb-swatch-ring-outer: #1d4ed8;
}

.app-shell[data-sidebar-theme='oat'] {
  --sb-bg: #f5f0e8;
  --sb-border: #e5ddd0;
  --sb-text: #44403c;
  --sb-group: #78716c;
  --sb-hover-bg: #e8dfd1;
  --sb-hover-text: #1c1917;
  --sb-active-bg: #ede0cc;
  --sb-active-text: #9a3412;
  --sb-active-shadow: inset 3px 0 0 #c2410c;
  --sb-card-bg: rgba(255, 253, 249, 0.78);
  --sb-card-border: #e1d7c8;
  --sb-muted: #78716c;
  --sb-strong: #292524;
  --sb-action-hover-bg: #fffdf9;
  --sb-action-hover-border: #d6c8b4;
  --sb-action-hover-text: #9a3412;
  --sb-swatch-border: rgba(68, 64, 60, 0.24);
  --sb-swatch-ring-gap: #fffdf9;
  --sb-swatch-ring-outer: #9a3412;
}

.app-shell[data-sidebar-theme='fjord'] {
  --sb-bg: #eaf2f7;
  --sb-border: #d4e2ec;
  --sb-text: #1e3a5f;
  --sb-group: #52708d;
  --sb-hover-bg: #d8e6ef;
  --sb-hover-text: #0f2942;
  --sb-active-bg: #cfe2f0;
  --sb-active-text: #1d4ed8;
  --sb-active-shadow: inset 3px 0 0 #1d4ed8;
  --sb-card-bg: rgba(255, 255, 255, 0.72);
  --sb-card-border: #c8d9e6;
  --sb-muted: #4e6b85;
  --sb-strong: #132f4c;
  --sb-action-hover-bg: #ffffff;
  --sb-action-hover-border: #b3cbde;
  --sb-action-hover-text: #1d4ed8;
  --sb-swatch-border: rgba(30, 58, 95, 0.22);
  --sb-swatch-ring-gap: #ffffff;
  --sb-swatch-ring-outer: #1d4ed8;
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
.tenant-readonly-badge,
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

.tenant-readonly-badge {
  cursor: default;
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

.role-tag.dept-admin {
  background: #eef2ff;
  color: #4338ca;
  border: 1px solid #c7d2fe;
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
  position: sticky;
  top: 58px;
  height: calc(100vh - 58px);
  overflow-y: auto;
  align-self: flex-start;
  background: var(--sb-bg);
  border-right: 1px solid var(--sb-border);
  color: var(--sb-text);
  display: flex;
  flex-direction: column;
  flex-shrink: 0;
  padding: 12px 10px;
  transition: background-color 0.2s ease, border-color 0.2s ease, color 0.2s ease;
}

.cra-side-menu {
  border-right: none !important;
  flex: 1 0 auto;
  background: transparent !important;
  --el-menu-bg-color: transparent;
  --el-menu-text-color: var(--sb-text);
  --el-menu-active-color: var(--sb-active-text);
  --el-menu-hover-bg-color: var(--sb-hover-bg);
}

.menu-group-label {
  font-size: 11px;
  font-weight: 700;
  color: var(--sb-group);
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
  color: var(--sb-text);
  transition: background-color 0.16s ease, color 0.16s ease, box-shadow 0.16s ease;
}

:deep(.el-menu-item .el-icon) {
  font-size: 16px;
  margin-right: 8px;
  color: inherit;
}

:deep(.el-menu-item.is-active) {
  background: var(--sb-active-bg) !important;
  color: var(--sb-active-text) !important;
  font-weight: 700;
  box-shadow: var(--sb-active-shadow);
}

:deep(.el-menu-item:hover) {
  background: var(--sb-hover-bg) !important;
  color: var(--sb-hover-text) !important;
}

.sidebar-bottom {
  margin-top: auto;
  padding-top: 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.sidebar-action-btn {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  height: 36px;
  padding: 0 12px;
  border-radius: 8px;
  border: 1px solid var(--sb-card-border);
  background: var(--sb-card-bg);
  color: var(--sb-text);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  transition: background-color 0.16s ease, border-color 0.16s ease, color 0.16s ease;
}

.sidebar-action-btn:hover {
  background: var(--sb-action-hover-bg);
  border-color: var(--sb-action-hover-border);
  color: var(--sb-action-hover-text);
}

.sb-theme-switcher {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 6px 10px;
  border-radius: 8px;
  border: 1px solid var(--sb-card-border);
  background: var(--sb-card-bg);
}

.sb-theme-label {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--sb-muted);
}

.sb-theme-pills {
  display: flex;
  align-items: center;
  gap: 8px;
}

.sb-theme-btn {
  width: 18px;
  height: 18px;
  border-radius: 999px;
  border: 1px solid var(--sb-swatch-border);
  padding: 0;
  cursor: pointer;
  transition: transform 0.15s ease, box-shadow 0.15s ease;
}

.sb-theme-btn:hover {
  transform: scale(1.08);
}

.sb-theme-btn.active {
  border-color: var(--sb-swatch-ring-outer);
  box-shadow: 0 0 0 2px var(--sb-swatch-ring-gap), 0 0 0 3.5px var(--sb-swatch-ring-outer);
}

.sidebar-footer {
  padding: 10px 12px;
  background: var(--sb-card-bg);
  border: 1px solid var(--sb-card-border);
  border-radius: 10px;
  font-size: 11.5px;
  color: var(--sb-muted);
  line-height: 1.65;
}

.sidebar-footer b {
  color: var(--sb-strong);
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

/* T60 模型配置弹窗样式 */
.form-item-hint {
  margin-left: 10px;
  font-size: 12px;
  color: #909399;
}

/* API Key 明文切换眼睛（text + text-security 方案，规避浏览器保存密码弹窗） */
.key-visibility-toggle {
  cursor: pointer;
  color: #a8abb2;
  transition: color 0.2s;
}

.key-visibility-toggle:hover {
  color: #409eff;
}


.model-config-notice {
  margin-top: 8px;
  padding: 10px 12px;
  border-radius: 6px;
  background-color: #f4f4f5;
  border-left: 3px solid #909399;
  font-size: 12px;
  color: #606266;
  line-height: 1.5;
}

.pricing-collapse-wrap {
  margin: 4px 0 14px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
  overflow: hidden;
}

.pricing-toggle-btn {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 12px;
  border: none;
  background: transparent;
  font-size: 12.5px;
  font-weight: 600;
  color: #334155;
  cursor: pointer;
}

.pricing-toggle-btn:hover {
  background: #f1f5f9;
}

.pricing-toggle-status {
  font-size: 11.5px;
  font-weight: 500;
  color: #64748b;
}

.pricing-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px 12px;
  padding: 4px 12px 12px;
  border-top: 1px dashed #e2e8f0;
}

.pricing-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.pricing-field label {
  font-size: 11.5px;
  color: #475569;
  font-weight: 500;
}

.pricing-grid-note {
  grid-column: 1 / -1;
  font-size: 11.5px;
  color: #64748b;
  line-height: 1.45;
}

.model-config-footer {
  display: flex;
  justify-content: space-between;
  align-items: center;
  width: 100%;
}

.footer-left,
.footer-right {
  display: flex;
  gap: 8px;
}

/* ── T75 顶栏任务通知中心 ─────────────────────────────────────────── */
.task-notif-badge {
  line-height: 1;
}

.task-notif-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 34px;
  padding: 0 12px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: #f8fafc;
  color: var(--txt);
  font-size: 12.5px;
  cursor: pointer;
  position: relative;
  transition: all 0.15s;
}

.task-notif-btn:hover {
  border-color: var(--blue);
  background: var(--blue-soft);
}

.task-notif-btn.is-running {
  border-color: #93c5fd;
  background: #eff6ff;
  color: #1d4ed8;
}

.task-notif-pulse {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #3b82f6;
  animation: taskNotifPulse 1.6s infinite;
}

@keyframes taskNotifPulse {
  0% {
    box-shadow: 0 0 0 0 rgba(59, 130, 246, 0.45);
  }
  70% {
    box-shadow: 0 0 0 7px rgba(59, 130, 246, 0);
  }
  100% {
    box-shadow: 0 0 0 0 rgba(59, 130, 246, 0);
  }
}

.task-notif-pop {
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-height: 460px;
  overflow-y: auto;
}

.task-notif-hd {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-bottom: 8px;
  border-bottom: 1px solid #eef2f7;
}

.task-notif-title {
  font-size: 13px;
  font-weight: 700;
  color: var(--navy);
}

.task-notif-ops {
  display: flex;
  gap: 10px;
}

.task-notif-link {
  border: none;
  background: transparent;
  color: var(--blue);
  font-size: 12px;
  cursor: pointer;
  padding: 0;
}

.task-notif-link.muted {
  color: #94a3b8;
}

.task-notif-sec {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.task-notif-sec-label {
  font-size: 11.5px;
  font-weight: 600;
  color: #94a3b8;
  letter-spacing: 0.2px;
}

.task-notif-empty {
  padding: 18px 12px;
  text-align: center;
  font-size: 12px;
  color: #94a3b8;
  background: #f8fafc;
  border-radius: 8px;
}

.task-notif-item {
  padding: 9px 10px;
  border: 1px solid #eef2f7;
  border-left: 3px solid #cbd5e1;
  border-radius: 8px;
  background: #fff;
  cursor: pointer;
  transition: all 0.15s;
}

.task-notif-item:hover {
  border-color: #dbeafe;
  background: #f8fbff;
}

.task-notif-item.is-active {
  border-left-color: #3b82f6;
  background: #f8fbff;
}

.task-notif-item.is-unread {
  background: #f8fbff;
}

.task-notif-item.tone-success {
  border-left-color: #22c55e;
}

.task-notif-item.tone-warning {
  border-left-color: #f59e0b;
}

.task-notif-item.tone-error {
  border-left-color: #ef4444;
}

.task-notif-item-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 3px;
}

.task-notif-kind {
  font-size: 11px;
  font-weight: 600;
  color: var(--blue);
}

.task-notif-time {
  font-size: 11px;
  color: #94a3b8;
}

.task-notif-item-title {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--navy);
  line-height: 1.4;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.task-notif-item-summary {
  margin-top: 2px;
  font-size: 12px;
  color: #64748b;
  line-height: 1.45;
}
</style>
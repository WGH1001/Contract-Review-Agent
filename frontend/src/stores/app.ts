import { ref } from 'vue'
import { defineStore } from 'pinia'
import { get } from '@/api/http'

export type SidebarThemeMode = 'navy' | 'slate' | 'oat' | 'fjord'

export interface SidebarThemeOption {
  key: SidebarThemeMode
  label: string
  swatch: string
}

const SIDEBAR_THEME_STORAGE_KEY = 'cra_sidebar_theme'

export const SIDEBAR_THEMES: SidebarThemeOption[] = [
  { key: 'navy', label: '经典深海蓝', swatch: '#0f172a' },
  { key: 'slate', label: '工业浅岩灰', swatch: '#e2e8f0' },
  { key: 'oat', label: '暖砂燕麦灰', swatch: '#ebe2d3' },
  { key: 'fjord', label: '晴岚雾蓝灰', swatch: '#d6e5f0' },
]

function loadSavedSidebarTheme(): SidebarThemeMode {
  try {
    const saved = localStorage.getItem(SIDEBAR_THEME_STORAGE_KEY)
    if (saved === 'navy' || saved === 'slate' || saved === 'oat' || saved === 'fjord') {
      return saved
    }
  } catch {
    // ignore storage errors in restricted contexts
  }
  return 'navy'
}

export interface TaskContextInfo {
  taskId: number
  title: string
  fileName?: string
}

/** T54 后端运行期下发的演示快捷账号项（生产模式关闭时后端返回空数组，前端零硬编码） */
export interface DemoAccountItem {
  key: string
  icon: string
  title: string
  username: string
  password: string
  desc: string
}

/** T54 GET /api/config/ui 响应契约 */
export interface UiFlagsConfig {
  show_demo_login: boolean
  show_roadmap: boolean
  demo_accounts: DemoAccountItem[]
}

export const useAppStore = defineStore('app', () => {
  const envBadge = ref<string>('V2.0 企业版')
  const sidebarCollapsed = ref<boolean>(false)
  const sidebarTheme = ref<SidebarThemeMode>(loadSavedSidebarTheme())
  const currentTaskContext = ref<TaskContextInfo | null>(null)

  function applyDomTheme(mode: SidebarThemeMode): void {
    if (typeof document !== 'undefined') {
      document.documentElement.setAttribute('data-sidebar-theme', mode)
    }
  }

  function setSidebarTheme(mode: SidebarThemeMode): void {
    sidebarTheme.value = mode
    try {
      localStorage.setItem(SIDEBAR_THEME_STORAGE_KEY, mode)
    } catch {
      // ignore storage errors in restricted contexts
    }
    applyDomTheme(mode)
  }

  applyDomTheme(sidebarTheme.value)

  // T54 运行期 UI 开关与演示账号列表（默认全 true，请求失败兜底全 true 绝不阻塞登录主链路）
  const uiFlags = ref<UiFlagsConfig>({
    show_demo_login: true,
    show_roadmap: true,
    demo_accounts: [],
  })
  const uiFlagsLoaded = ref<boolean>(false)
  let uiConfigPromise: Promise<UiFlagsConfig> | null = null

  async function fetchUiConfig(): Promise<UiFlagsConfig> {
    if (uiFlagsLoaded.value) {
      return uiFlags.value
    }
    if (uiConfigPromise) {
      return uiConfigPromise
    }
    uiConfigPromise = get<UiFlagsConfig>('/config/ui')
      .then((res) => {
        const showDemo = res?.show_demo_login !== false
        const showRoad = res?.show_roadmap !== false
        uiFlags.value = {
          show_demo_login: showDemo,
          show_roadmap: showRoad,
          demo_accounts: showDemo && Array.isArray(res?.demo_accounts) ? res.demo_accounts : [],
        }
        envBadge.value = 'V2.0 企业版'
        uiFlagsLoaded.value = true
        return uiFlags.value
      })
      .catch(() => {
        // T54 硬约束 4：配置接口请求失败必须兜底全 true，不得阻塞登录主链路
        uiFlags.value = {
          show_demo_login: true,
          show_roadmap: true,
          demo_accounts: [],
        }
        uiFlagsLoaded.value = true
        return uiFlags.value
      })
      .finally(() => {
        uiConfigPromise = null
      })
    return uiConfigPromise
  }

  function setCurrentTaskContext(ctx: TaskContextInfo | null): void {
    currentTaskContext.value = ctx
  }

  function toggleSidebar(): void {
    sidebarCollapsed.value = !sidebarCollapsed.value
  }

  // Store 初始化时自动拉取运行期 UI 配置
  void fetchUiConfig()

  return {
    envBadge,
    sidebarCollapsed,
    sidebarTheme,
    currentTaskContext,
    uiFlags,
    uiFlagsLoaded,
    fetchUiConfig,
    setCurrentTaskContext,
    setSidebarTheme,
    toggleSidebar,
  }
})

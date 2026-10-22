import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { authApi } from '@/api'
import type { UserInfo } from '@/api/types'

export interface TenantOption {
  id: number
  code: string
  name: string
  label: string
}

// 对齐 backend/database.py SEED_TENANTS 顺序（1:采购部, 2:销售部, 3:法务部）
export const TENANT_OPTIONS: TenantOption[] = [
  { id: 1, code: 'dept_procurement', name: '采购部', label: '📦 集团采购部 (dept_procurement)' },
  { id: 2, code: 'dept_sales', name: '销售部', label: '📈 政企销售部 (dept_sales)' },
  { id: 3, code: 'dept_legal', name: '法务部', label: '🏛️ 法务风控部 (dept_legal)' },
]

const STORAGE_KEY = 'cra_auth'

interface PersistedAuthState {
  token: string
  user: UserInfo | null
  tenantId: number
  tenantName: string
}

function loadFromStorage(): PersistedAuthState {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<PersistedAuthState>
      if (parsed && typeof parsed.token === 'string' && parsed.token) {
        const tid = Number(parsed.tenantId) || parsed.user?.tenant_id || 3
        const matched = TENANT_OPTIONS.find((t) => t.id === tid)
        return {
          token: parsed.token,
          user: parsed.user || null,
          tenantId: tid,
          tenantName: matched ? matched.name : parsed.tenantName || '法务部',
        }
      }
    }
  } catch {
    // 忽略损坏缓存
  }
  return {
    token: '',
    user: null,
    tenantId: 3,
    tenantName: '法务部',
  }
}

export const useAuthStore = defineStore('auth', () => {
  const initial = loadFromStorage()

  const token = ref<string>(initial.token)
  const user = ref<UserInfo | null>(initial.user)
  const tenantId = ref<number>(initial.tenantId)
  const tenantName = ref<string>(initial.tenantName)
  // T47：首次登录未设置密码标记（顶层响应式，供全局提示条/改密页读取）
  const mustChangePassword = ref<boolean>(Boolean(initial.user?.must_change_password ?? false))

  const isAuthenticated = computed(() => Boolean(token.value))
  const isAdmin = computed(() => user.value?.role === 'admin')
  const tenantCode = computed(() => {
    const found = TENANT_OPTIONS.find((t) => t.id === tenantId.value)
    return found ? found.code : 'dept_legal'
  })

  function persist(): void {
    const payload: PersistedAuthState = {
      token: token.value,
      user: user.value,
      tenantId: tenantId.value,
      tenantName: tenantName.value,
    }
    localStorage.setItem(STORAGE_KEY, JSON.stringify(payload))
  }

  async function login(username: string, preferredTenantId?: number, password?: string): Promise<UserInfo> {
    const res = await authApi.login(username, password)
    token.value = res.token
    user.value = res.user

    // T47：同步首次改密标记（顶层与 user 内双写，响应式一致）
    const flag = Boolean(res.must_change_password ?? res.user.must_change_password)
    mustChangePassword.value = flag
    if (user.value) user.value.must_change_password = flag

    const targetTenantId = preferredTenantId || res.user.tenant_id || 3
    const matched = TENANT_OPTIONS.find((t) => t.id === targetTenantId)
    tenantId.value = matched ? matched.id : 3
    tenantName.value = matched ? matched.name : '法务部'

    persist()
    return res.user
  }

  // T47：改密成功后由 ChangePasswordView 调用，清除首次改密标记
  function setMustChangePassword(val: boolean): void {
    mustChangePassword.value = val
    if (user.value) user.value.must_change_password = val
    persist()
  }

  function setTenant(newTenantId: number): void {
    const matched = TENANT_OPTIONS.find((t) => t.id === Number(newTenantId))
    if (matched) {
      tenantId.value = matched.id
      tenantName.value = matched.name
      persist()
    }
  }

  function logout(): void {
    token.value = ''
    user.value = null
    mustChangePassword.value = false
    tenantId.value = 3
    tenantName.value = '法务部'
    localStorage.removeItem(STORAGE_KEY)
  }

  return {
    token,
    user,
    tenantId,
    tenantName,
    mustChangePassword,
    tenantCode,
    isAuthenticated,
    isAdmin,
    login,
    setTenant,
    setMustChangePassword,
    logout,
  }
})
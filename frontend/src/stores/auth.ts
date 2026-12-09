import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { authApi } from '@/api'
import type { TenantOption, UserInfo, UserRole } from '@/api/types'
import { useQaChatStore } from '@/stores/qaChat'

export type { TenantOption }

// 对齐 backend/database.py SEED_TENANTS 顺序（1:采购部, 2:销售部, 3:法务部）；
// 作为未拉取到服务端最新部门列表前的兜底初值
export const TENANT_OPTIONS: TenantOption[] = [
  { id: 1, code: 'dept_procurement', name: '采购部', label: '集团采购部' },
  { id: 2, code: 'dept_sales', name: '销售部', label: '政企销售部' },
  { id: 3, code: 'dept_legal', name: '法务部', label: '法务风控部' },
]

const STORAGE_KEY = 'cra_auth'

interface PersistedAuthState {
  token: string
  user: UserInfo | null
  tenantId: number
  tenantName: string
  tenantsList?: TenantOption[]
}

function loadFromStorage(): PersistedAuthState {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<PersistedAuthState>
      if (parsed && typeof parsed.token === 'string' && parsed.token) {
        const list =
          Array.isArray(parsed.tenantsList) && parsed.tenantsList.length > 0
            ? parsed.tenantsList
            : [...TENANT_OPTIONS]
        const tid = Number(parsed.tenantId) || parsed.user?.tenant_id || 3
        const matched = list.find((t) => t.id === tid)
        return {
          token: parsed.token,
          user: parsed.user || null,
          tenantId: tid,
          tenantName:
            parsed.user?.tenant_name || matched?.name || parsed.tenantName || '法务部',
          tenantsList: list,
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
    tenantsList: [...TENANT_OPTIONS],
  }
}

/** T50 / T79：解析并校验 URL 传入的本系统 HMAC token 载荷（支持 specialist / dept_admin / admin） */
function parseSsoTokenPayload(rawToken: string): {
  sub: string
  role: UserRole
  tenant_id: number | null
  exp: number
} | null {
  if (!rawToken || typeof rawToken !== 'string') return null
  const trimmed = rawToken.trim()
  const parts = trimmed.split('.')
  if (parts.length !== 2 || !parts[0] || !/^[0-9a-f]{64}$/i.test(parts[1])) {
    return null
  }
  try {
    const base64 = parts[0].replace(/-/g, '+').replace(/_/g, '/')
    const padLen = (4 - (base64.length % 4)) % 4
    const padded = base64 + '='.repeat(padLen)
    const binary = atob(padded)
    const bytes = Uint8Array.from(binary, (ch) => ch.charCodeAt(0))
    const jsonStr = new TextDecoder('utf-8').decode(bytes)
    const parsed = JSON.parse(jsonStr) as Record<string, unknown>
    if (!parsed || typeof parsed.sub !== 'string' || !parsed.sub.trim()) {
      return null
    }
    const role: UserRole | null =
      parsed.role === 'admin'
        ? 'admin'
        : parsed.role === 'dept_admin'
          ? 'dept_admin'
          : parsed.role === 'specialist'
            ? 'specialist'
            : null
    if (!role) return null
    const exp = Number(parsed.exp || 0)
    if (!Number.isFinite(exp) || exp * 1000 <= Date.now()) {
      return null
    }
    const tid = parsed.tenant_id != null ? Number(parsed.tenant_id) : null
    return {
      sub: parsed.sub.trim(),
      role,
      tenant_id: tid && Number.isFinite(tid) ? tid : null,
      exp,
    }
  } catch {
    return null
  }
}

export function getRoleLabel(role?: UserRole | string | null): string {
  if (role === 'admin') return '系统管理员'
  if (role === 'dept_admin') return '部门规则管理员'
  return '业务专员'
}

export const useAuthStore = defineStore('auth', () => {
  const initial = loadFromStorage()

  const token = ref<string>(initial.token)
  const user = ref<UserInfo | null>(initial.user)
  const tenantId = ref<number>(initial.tenantId)
  const tenantName = ref<string>(initial.tenantName)
  const tenantsList = ref<TenantOption[]>(initial.tenantsList || [...TENANT_OPTIONS])
  // T47：首次登录未设置密码标记（顶层响应式，供全局提示条/改密页读取）
  const mustChangePassword = ref<boolean>(Boolean(initial.user?.must_change_password ?? false))

  const isAuthenticated = computed(() => Boolean(token.value))
  const isAdmin = computed(() => user.value?.role === 'admin')
  const isDeptAdmin = computed(() => user.value?.role === 'dept_admin')
  const isRuleEditor = computed(
    () => user.value?.role === 'admin' || user.value?.role === 'dept_admin',
  )
  const roleLabel = computed(() => getRoleLabel(user.value?.role))
  const tenantCode = computed(() => {
    const found = tenantsList.value.find((t) => t.id === tenantId.value)
    return found ? found.code : 'dept_legal'
  })

  function getTenantName(tid?: number | null): string {
    if (tid == null) return '全局/系统'
    const found = tenantsList.value.find((t) => t.id === tid)
    if (found) return found.name
    if (tid === tenantId.value && tenantName.value) return tenantName.value
    return `部门#${tid}`
  }

  function persist(): void {
    const payload: PersistedAuthState = {
      token: token.value,
      user: user.value,
      tenantId: tenantId.value,
      tenantName: tenantName.value,
      tenantsList: tenantsList.value,
    }
    localStorage.setItem(STORAGE_KEY, JSON.stringify(payload))
  }

  async function fetchTenants(): Promise<TenantOption[]> {
    if (!token.value) return tenantsList.value
    try {
      const list = await authApi.getTenantOptions()
      if (Array.isArray(list) && list.length > 0) {
        tenantsList.value = list
        const matched = list.find((t) => t.id === tenantId.value)
        if (matched) {
          tenantName.value = matched.name
        }
        persist()
      }
    } catch {
      // 非阻塞：接口失败时沿用本地列表兜底
    }
    return tenantsList.value
  }

  async function refreshMe(): Promise<void> {
    if (!token.value) return
    try {
      const me = await authApi.me()
      if (user.value) {
        user.value = {
          ...user.value,
          id: me.id ?? user.value.id,
          display_name: me.display_name || user.value.display_name,
          role: me.role || user.value.role,
          tenant_id: me.tenant_id ?? user.value.tenant_id,
          tenant_name: me.tenant_name || user.value.tenant_name,
        }
      }
      if (me.tenant_id != null && !isAdmin.value) {
        tenantId.value = me.tenant_id
        tenantName.value = me.tenant_name || getTenantName(me.tenant_id)
      } else if (me.tenant_name && me.tenant_id === tenantId.value) {
        tenantName.value = me.tenant_name
      }
      persist()
    } catch {
      // 401 将由 http 拦截器统一清理并跳回登录页
    }
  }

  async function login(
    username: string,
    preferredTenantId?: number,
    password?: string,
  ): Promise<UserInfo> {
    const res = await authApi.login(username, password)
    token.value = res.token
    user.value = res.user

    const flag = Boolean(res.must_change_password ?? res.user.must_change_password)
    mustChangePassword.value = flag
    if (user.value) user.value.must_change_password = flag

    const targetTenantId = res.user.tenant_id || preferredTenantId || 3
    const matched = tenantsList.value.find((t) => t.id === targetTenantId)
    tenantId.value = targetTenantId
    tenantName.value = res.user.tenant_name || matched?.name || `部门#${targetTenantId}`

    persist()
    void fetchTenants()
    return res.user
  }

  // T50 / T79：从 URL sso_token 参数静默写入登录态（保留原始 tenant_id，不强制回退到 3）
  function applySsoToken(rawToken: string): boolean {
    const payload = parseSsoTokenPayload(rawToken)
    if (!payload) {
      logout()
      return false
    }
    const cleanToken = rawToken.trim()
    const targetTenantId = payload.tenant_id || 3
    const matched = tenantsList.value.find((t) => t.id === targetTenantId)

    token.value = cleanToken
    user.value = {
      username: payload.sub,
      display_name: payload.sub,
      role: payload.role,
      tenant_id: targetTenantId,
      tenant_name: matched?.name || `部门#${targetTenantId}`,
      must_change_password: false,
    }
    mustChangePassword.value = false
    tenantId.value = targetTenantId
    tenantName.value = matched ? matched.name : `部门#${targetTenantId}`
    persist()
    void refreshMe()
    void fetchTenants()
    return true
  }

  function updateToken(newToken?: string | null): void {
    if (newToken && newToken.trim()) {
      token.value = newToken.trim()
      persist()
    }
  }

  // T47：改密成功后由 ChangePasswordView 调用，清除首次改密标记
  function setMustChangePassword(val: boolean): void {
    mustChangePassword.value = val
    if (user.value) user.value.must_change_password = val
    persist()
  }

  function setTenant(newTenantId: number): void {
    if (!isAdmin.value) return
    const tid = Number(newTenantId)
    const matched = tenantsList.value.find((t) => t.id === tid)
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
    tenantsList.value = [...TENANT_OPTIONS]
    localStorage.removeItem(STORAGE_KEY)
    try {
      useQaChatStore().reset()
    } catch {
      // Pinia 尚未激活时忽略
    }
  }

  return {
    token,
    user,
    tenantId,
    tenantName,
    tenantsList,
    mustChangePassword,
    tenantCode,
    isAuthenticated,
    isAdmin,
    isDeptAdmin,
    isRuleEditor,
    roleLabel,
    getTenantName,
    getRoleLabel,
    fetchTenants,
    refreshMe,
    login,
    applySsoToken,
    updateToken,
    setTenant,
    setMustChangePassword,
    logout,
  }
})

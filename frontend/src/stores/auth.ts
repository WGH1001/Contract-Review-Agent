import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { authApi } from '@/api'
import type { UserInfo } from '@/api/types'
import { useQaChatStore } from '@/stores/qaChat'

export interface TenantOption {
  id: number
  code: string
  name: string
  label: string
}

// 对齐 backend/database.py SEED_TENANTS 顺序（1:采购部, 2:销售部, 3:法务部）；
// 租户身份以服务端登录响应为权威，本表用于登录页部门选择与展示兜底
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

/** T50：解析并校验 URL 传入的本系统 HMAC token 载荷（格式与过期时间检查） */
function parseSsoTokenPayload(rawToken: string): {
  sub: string
  role: 'specialist' | 'admin'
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
    const role =
      parsed.role === 'admin' ? 'admin' : parsed.role === 'specialist' ? 'specialist' : null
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

    // 租户身份以服务端（登录用户归属）为权威，页面预选仅作展示兜底
    const targetTenantId = res.user.tenant_id || preferredTenantId || 3
    const matched = TENANT_OPTIONS.find((t) => t.id === targetTenantId)
    tenantId.value = targetTenantId
    tenantName.value = matched ? matched.name : '法务部'

    persist()
    return res.user
  }

  // T50：从 URL sso_token 参数静默写入登录态（格式非法或过期返回 false）
  function applySsoToken(rawToken: string): boolean {
    const payload = parseSsoTokenPayload(rawToken)
    if (!payload) {
      logout()
      return false
    }
    const cleanToken = rawToken.trim()
    const targetTenantId = payload.tenant_id || 3
    const matched = TENANT_OPTIONS.find((t) => t.id === targetTenantId)
    const resolvedTid = matched ? matched.id : 3
    const resolvedTname = matched ? matched.name : '法务部'

    token.value = cleanToken
    user.value = {
      username: payload.sub,
      display_name: payload.sub,
      role: payload.role,
      tenant_id: resolvedTid,
      must_change_password: false,
    }
    mustChangePassword.value = false
    tenantId.value = resolvedTid
    tenantName.value = resolvedTname
    persist()
    return true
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
    // T66：问答页对话记录与「上次会话」指针一并清空，避免换账号后残留上一个人的提问内容
    try {
      useQaChatStore().reset()
    } catch {
      // Pinia 尚未激活时忽略（正常登出流程不会走到这里）
    }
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
    applySsoToken,
    setTenant,
    setMustChangePassword,
    logout,
  }
})
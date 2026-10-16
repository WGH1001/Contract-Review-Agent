import { get, post, put } from './http'
import type {
  AuditLogListResponse,
  LoginResponse,
  MeResponse,
  QARequest,
  QAResponseOut,
  RuleConfigOut,
  RulesResponse,
  TaskDetailResponse,
  TaskListResponse,
} from './types'

export const authApi = {
  login(username: string): Promise<LoginResponse> {
    return post<LoginResponse>('/auth/login', { username })
  },
  me(): Promise<MeResponse> {
    return get<MeResponse>('/auth/me')
  },
}

export const tasksApi = {
  list(params?: {
    tenant_id?: number
    status?: string
    keyword?: string
    page?: number
    page_size?: number
  }): Promise<TaskListResponse> {
    return get<TaskListResponse>('/tasks', { params })
  },
  detail(taskId: number): Promise<TaskDetailResponse> {
    return get<TaskDetailResponse>(`/tasks/${taskId}`)
  },
}

export const qaApi = {
  ask(payload: QARequest): Promise<QAResponseOut> {
    return post<QAResponseOut>('/qa/ask', payload)
  },
}

export const rulesApi = {
  getRules(tenantId: number): Promise<RulesResponse> {
    return get<RulesResponse>('/rules', { params: { tenant_id: tenantId } })
  },
  updateRules(payload: RuleConfigOut): Promise<RulesResponse> {
    return put<RulesResponse>('/rules', payload)
  },
}

export const auditApi = {
  listLogs(params?: {
    user_name?: string
    action?: string
    tenant_id?: number
    page?: number
    page_size?: number
  }): Promise<AuditLogListResponse> {
    return get<AuditLogListResponse>('/audit/logs', { params })
  },
}
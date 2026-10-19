import { del, get, post, put } from './http'
import type { QaSessionDetail, QaSessionMeta } from './types'

/** T44 问答历史会话 API（后端 /api/qa/sessions，租户由 token 强制隔离） */
export const qaSessionsApi = {
  /** 历史会话列表（updated_at 倒序；taskId 缺省=本租户全部合同） */
  list(taskId?: number): Promise<QaSessionMeta[]> {
    const q = taskId != null ? `?task_id=${taskId}` : ''
    return get<QaSessionMeta[]>(`/qa/sessions${q}`)
  },

  /** 会话详情（含完整多轮 messages） */
  detail(id: number): Promise<QaSessionDetail> {
    return get<QaSessionDetail>(`/qa/sessions/${id}`)
  },

  /** 新建会话（title 缺省自动取首条 user 消息前 30 字） */
  create(payload: { task_id: number; title?: string; messages: unknown[] }): Promise<QaSessionDetail> {
    return post<QaSessionDetail>('/qa/sessions', payload)
  },

  /** 更新会话（title/messages 均可选；只传 messages 时标题自动重取首问） */
  update(id: number, payload: { title?: string; messages?: unknown[] }): Promise<QaSessionDetail> {
    return put<QaSessionDetail>(`/qa/sessions/${id}`, payload)
  },

  /** 删除单条会话 */
  remove(id: number): Promise<{ ok: boolean; deleted_id: number }> {
    return del<{ ok: boolean; deleted_id: number }>(`/qa/sessions/${id}`)
  },
}

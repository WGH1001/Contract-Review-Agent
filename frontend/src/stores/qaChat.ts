import { ref } from 'vue'
import { defineStore } from 'pinia'

import type { QaMessage } from '@/api/types'

/** 上次打开的会话指针（用于刷新页面后自动恢复） */
export interface LastQaSession {
  taskId: number
  sessionId: number
}

const LAST_SESSION_KEY = 'qa-chat:last-session'

/**
 * T66 问答会话状态外置。
 *
 * 背景：多轮对话记录原先存在 QaChatView 的组件内 ref 里，路由切走即随组件销毁，
 * 切回来只剩欢迎语；正在流式生成时切走还会被 onUnmounted 主动 abort，答案既不上屏也不落库。
 * 这里把「对话数据 + 流式中断句柄 + 上次会话指针」移出组件生命周期：
 * - 同一浏览器会话内切走切回：内存里的 sessionMap 直接复用，零请求恢复；
 * - 刷新页面：Pinia 重建为空，由 localStorage 指针 + 后端会话详情恢复。
 */
export const useQaChatStore = defineStore('qaChat', () => {
  /** 按 taskId 缓存的多轮对话记录（跨路由存活，切走不销毁） */
  const sessionMap = ref<Record<number, QaMessage[]>>({})
  /** 按 taskId 记录的当前打开的历史会话 id（无值=未持久化的新会话） */
  const activeSessionIds = ref<Record<number, number>>({})

  // 流式中断句柄：需跨组件生命周期可控，避免「切了合同旧流还在往同一个会话里写」
  let streamController: AbortController | null = null

  function setStreamController(controller: AbortController | null): void {
    streamController = controller
  }

  function isCurrentStream(controller: AbortController): boolean {
    return streamController === controller
  }

  function abortActiveStream(): void {
    if (streamController) {
      streamController.abort()
      streamController = null
    }
  }

  // ── 上次会话指针（localStorage，仅存 id 不存内容，避免个人信息落盘） ──
  function readLastSession(): LastQaSession | null {
    try {
      const raw = window.localStorage.getItem(LAST_SESSION_KEY)
      if (!raw) return null
      const parsed = JSON.parse(raw) as Partial<LastQaSession>
      if (typeof parsed?.taskId !== 'number' || typeof parsed?.sessionId !== 'number') return null
      return { taskId: parsed.taskId, sessionId: parsed.sessionId }
    } catch {
      return null
    }
  }

  function rememberLastSession(taskId: number, sessionId: number): void {
    try {
      window.localStorage.setItem(LAST_SESSION_KEY, JSON.stringify({ taskId, sessionId }))
    } catch {
      // 隐私模式/配额不足时静默——只是失去刷新恢复能力，不影响当次使用
    }
  }

  function clearLastSession(): void {
    try {
      window.localStorage.removeItem(LAST_SESSION_KEY)
    } catch {
      // 同上，静默
    }
  }

  /** 登出/换账号时清空：缓存组件会被布局销毁，但会话指针与内存数据要一并清掉 */
  function reset(): void {
    abortActiveStream()
    sessionMap.value = {}
    activeSessionIds.value = {}
    clearLastSession()
  }

  return {
    sessionMap,
    activeSessionIds,
    setStreamController,
    isCurrentStream,
    abortActiveStream,
    readLastSession,
    rememberLastSession,
    clearLastSession,
    reset,
  }
})

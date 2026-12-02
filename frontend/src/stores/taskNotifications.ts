import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { ElNotification } from 'element-plus/es/components/notification/index'
import router from '@/router'
import { tasksApi } from '@/api'
import type { TaskOut, TaskStatus } from '@/api/types'

/**
 * T75 全局任务通知中心（参考 BidGuard E44 顶栏通知中心逻辑）。
 *
 * 定位：把「后台审查任务」从页面生命周期里解耦出来——用户上传/重试任务后
 * 无论切到哪个页面，store 都会轮询任务终态；完成/失败/用户中断时弹
 * ElNotification 并写入顶栏铃铛历史，点击直达审查详情。
 *
 * 隔离：通知历史按「租户 + 用户名」存 localStorage，换账号互不可见；
 * 登出时 App.vue 调 stopAndReset 清空内存态。
 */
export type TaskNotificationTone = 'success' | 'warning' | 'error'

export interface TrackedReviewTask {
  taskId: number
  title: string
  status: TaskStatus
  progress: number
  stageDetail: string
  startedAt: string
}

export interface TaskNotificationItem {
  id: string
  dedupKey: string
  taskId: number
  title: string
  summary: string
  tone: TaskNotificationTone
  routePath: string
  createdAt: string
  read: boolean
}

const MAX_HISTORY_ITEMS = 20
const POLL_INTERVAL_MS = 3000

const STATUS_LABELS: Record<string, string> = {
  pending: '排队中',
  running: '实时审查中',
  confirming: '待复核确认',
  done: '审查完成',
  failed: '审查中断',
}

const STEP_LABELS: Record<string, string> = {
  PREPROCESS: '预处理',
  PARSE: '文档解析',
  SPLIT: '条款切分',
  LLM_EXTRACT: '全局上下文提取',
  RULE_CHECK: '红线规则审查',
  LLM_SEMANTIC: 'AI 语义审查',
  REPORT: '报告汇总',
}

const STEP_PROGRESS: Record<string, number> = {
  PREPROCESS: 12,
  PARSE: 25,
  SPLIT: 38,
  LLM_EXTRACT: 52,
  RULE_CHECK: 66,
  LLM_SEMANTIC: 82,
  REPORT: 94,
}

function buildStorageKey(scopeKey: string): string {
  return `cra_task_notifications_v1_${scopeKey}`
}

function loadHistoryFromStorage(scopeKey: string): TaskNotificationItem[] {
  if (!scopeKey) return []
  try {
    const raw = localStorage.getItem(buildStorageKey(scopeKey))
    if (!raw) return []
    const parsed = JSON.parse(raw)
    if (!Array.isArray(parsed)) return []
    return parsed
      .filter(
        (x) =>
          x &&
          typeof x === 'object' &&
          typeof x.id === 'string' &&
          typeof x.title === 'string',
      )
      .slice(0, MAX_HISTORY_ITEMS)
  } catch {
    return []
  }
}

function saveHistoryToStorage(scopeKey: string, items: TaskNotificationItem[]): void {
  if (!scopeKey) return
  try {
    localStorage.setItem(
      buildStorageKey(scopeKey),
      JSON.stringify(items.slice(0, MAX_HISTORY_ITEMS)),
    )
  } catch {
    // 忽略 localStorage 配额/隐私模式异常
  }
}

function buildStageDetail(task: TaskOut): string {
  const statusLabel = STATUS_LABELS[task.status] || task.status || '审查中'
  const stepLabel = STEP_LABELS[task.current_step || ''] || ''
  return stepLabel ? `${statusLabel} · ${stepLabel}` : statusLabel
}

export const useTaskNotificationsStore = defineStore('taskNotifications', () => {
  const activeScopeKey = ref<string>('')
  const trackedTasks = ref<TrackedReviewTask[]>([])
  const notifications = ref<TaskNotificationItem[]>([])
  const seenDedupKeys = new Set<string>()

  let pollTimer: number | null = null
  let pollingBusy = false

  const runningCount = computed(() => trackedTasks.value.length)
  const unreadCount = computed(
    () => notifications.value.filter((item) => !item.read).length,
  )

  function stopPoller(): void {
    if (pollTimer !== null) {
      window.clearInterval(pollTimer)
      pollTimer = null
    }
  }

  function ensurePoller(): void {
    if (pollTimer !== null || trackedTasks.value.length === 0) return
    pollTimer = window.setInterval(() => {
      void pollTrackedTasks()
    }, POLL_INTERVAL_MS)
  }

  function persistNotifications(): void {
    if (activeScopeKey.value) {
      saveHistoryToStorage(activeScopeKey.value, notifications.value)
    }
  }

  /** 登录态变化时切换通知作用域（历史按账号/租户隔离）。 */
  function syncUserScope(username?: string | null, tenantId?: number | null): void {
    const cleanUser = (username || '').trim()
    if (!cleanUser) {
      stopAndReset()
      return
    }
    const nextScope = `${tenantId ?? 0}_${cleanUser}`
    if (nextScope === activeScopeKey.value) return
    stopPoller()
    trackedTasks.value = []
    seenDedupKeys.clear()
    activeScopeKey.value = nextScope
    notifications.value = loadHistoryFromStorage(nextScope)
    for (const item of notifications.value) {
      if (item.dedupKey) seenDedupKeys.add(item.dedupKey)
    }
  }

  function stopAndReset(): void {
    stopPoller()
    trackedTasks.value = []
    notifications.value = []
    seenDedupKeys.clear()
    activeScopeKey.value = ''
  }

  /** 登记一个后台任务；同一任务重复登记（重试）会重置去重键，允许再次提醒。 */
  function registerTrackedTask(payload: {
    taskId: number
    title?: string
    status?: TaskStatus
    progress?: number
  }): void {
    if (!payload.taskId || payload.taskId <= 0) return
    for (const key of Array.from(seenDedupKeys)) {
      if (key.startsWith(`${payload.taskId}:`)) seenDedupKeys.delete(key)
    }
    const nextItem: TrackedReviewTask = {
      taskId: payload.taskId,
      title: (payload.title || `审查任务 #${payload.taskId}`).trim(),
      status: payload.status || 'pending',
      progress: payload.progress ?? 0,
      stageDetail: '已提交后台审查，切页不中断…',
      startedAt: new Date().toISOString(),
    }
    const idx = trackedTasks.value.findIndex((t) => t.taskId === payload.taskId)
    if (idx >= 0) {
      trackedTasks.value[idx] = nextItem
    } else {
      trackedTasks.value = [nextItem, ...trackedTasks.value]
    }
    ensurePoller()
  }

  function untrackTask(taskId: number): void {
    trackedTasks.value = trackedTasks.value.filter((t) => t.taskId !== taskId)
    if (trackedTasks.value.length === 0) stopPoller()
  }

  function notifyTerminal(task: TaskOut, fallbackTitle: string): void {
    untrackTask(task.id)
    const isFailed = task.status === 'failed'
    const isUserCancelled = isFailed && (task.error_msg || '').includes('用户中断')
    const dedupKey = isFailed
      ? `${task.id}:failed:${task.error_msg || ''}`
      : `${task.id}:done:${task.high_count}-${task.medium_count}-${task.low_count}`
    if (seenDedupKeys.has(dedupKey)) return
    seenDedupKeys.add(dedupKey)

    const title = (task.title || fallbackTitle || `审查任务 #${task.id}`).trim()
    let summary: string
    let tone: TaskNotificationTone
    if (isFailed) {
      summary = isUserCancelled ? '任务已由用户中断' : task.error_msg || '审查执行失败'
      tone = 'error'
    } else {
      summary = `审查完成：高危 ${task.high_count} / 中危 ${task.medium_count} / 低危 ${task.low_count}`
      tone = task.high_count > 0 ? 'warning' : 'success'
    }

    const item: TaskNotificationItem = {
      id: `${dedupKey}_${Date.now()}`,
      dedupKey,
      taskId: task.id,
      title,
      summary,
      tone,
      routePath: `/tasks/${task.id}`,
      createdAt: new Date().toISOString(),
      read: false,
    }
    notifications.value = [item, ...notifications.value].slice(0, MAX_HISTORY_ITEMS)
    persistNotifications()

    ElNotification({
      title: isFailed ? '【合同审查】任务中断' : '【合同审查】审查完成',
      message: `${title}：${summary}`,
      type: tone,
      position: 'top-right',
      duration: 7500,
      onClick: () => openNotification(item),
    })
  }

  async function pollTrackedTasks(): Promise<void> {
    if (pollingBusy || trackedTasks.value.length === 0) {
      if (trackedTasks.value.length === 0) stopPoller()
      return
    }
    pollingBusy = true
    try {
      const snapshot = [...trackedTasks.value]
      for (const job of snapshot) {
        try {
          const res = await tasksApi.detail(job.taskId)
          const task = res.task
          if (task.status === 'pending' || task.status === 'running' || task.status === 'confirming') {
            job.status = task.status
            job.stageDetail = buildStageDetail(task)
            const stepPct = STEP_PROGRESS[task.current_step || '']
            if (typeof stepPct === 'number') job.progress = stepPct
            continue
          }
          notifyTerminal(task, job.title)
        } catch (err: unknown) {
          const status = (err as { response?: { status?: number } })?.response?.status
          // 任务行被删除：静默停止跟踪，不产生骚扰通知
          if (status === 404) untrackTask(job.taskId)
        }
      }
    } finally {
      pollingBusy = false
    }
  }

  function markRead(itemId: string): void {
    const target = notifications.value.find((item) => item.id === itemId)
    if (!target || target.read) return
    target.read = true
    persistNotifications()
  }

  function markAllRead(): void {
    let changed = false
    for (const item of notifications.value) {
      if (!item.read) {
        item.read = true
        changed = true
      }
    }
    if (changed) persistNotifications()
  }

  function clearNotifications(): void {
    notifications.value = []
    persistNotifications()
  }

  function openNotification(item: TaskNotificationItem): void {
    markRead(item.id)
    void router.push(item.routePath)
  }

  function navigateToTask(taskId: number): void {
    void router.push(`/tasks/${taskId}`)
  }

  return {
    activeScopeKey,
    trackedTasks,
    notifications,
    runningCount,
    unreadCount,
    syncUserScope,
    stopAndReset,
    registerTrackedTask,
    untrackTask,
    markRead,
    markAllRead,
    clearNotifications,
    openNotification,
    navigateToTask,
  }
})

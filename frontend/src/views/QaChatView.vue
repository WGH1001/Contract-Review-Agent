<script setup lang="ts">
import { computed, onActivated, onMounted, onUnmounted, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useRoute, useRouter } from 'vue-router'

import { modelConfigApi, qaApi, tasksApi } from '@/api'
import { buildQaAttachmentPayload, buildQaHistory, streamQaAsk } from '@/api/qaStream'
import { qaSessionsApi } from '@/api/qaSessions'
import type {
  FindingOut,
  QaAttachmentExtractOut,
  QaMessage,
  QaSessionMeta,
  TaskOut,
} from '@/api/types'
import { useAuthStore } from '@/stores/auth'
import { useAppStore } from '@/stores/app'
import { useQaChatStore } from '@/stores/qaChat'
import QaMessageList from '@/components/QaMessageList.vue'

// T66：显式组件名，供 App.vue 的 KeepAlive include 匹配（页面切走不销毁，对话不丢）
defineOptions({ name: 'QaChatView' })

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()
const appStore = useAppStore()
const qaChat = useQaChatStore()

// 部门过滤范围：默认当前部门，若 query.taskId 指向其他部门任务则自动切换至 'all'
const scopeMode = ref<'current' | 'all'>('current')
const loadingTasks = ref<boolean>(true)
const doneTasks = ref<TaskOut[]>([])
const selectedTaskId = ref<number | null>(null)
const sending = ref<boolean>(false)
// v2.0.6 推理深度三档：极速 low(默认) / 均衡 high / 深度 max
// （上游 glm-5.3-flash 合法值实测仅 low/high/max，无 medium）
const effortMode = ref<'low' | 'high' | 'max'>('low')
// T60：用户配置能力位（supports_reasoning_effort=false 时隐藏三档思考按钮）
const supportsReasoningEffort = ref<boolean>(true)

// T66：对话记录与当前会话 id 移入 Pinia store —— 组件卸载不再带走对话内容，
// 切到别的页面再回来可直接复用内存里的记录；刷新页面由 localStorage + 后端会话详情恢复。
const { sessionMap, activeSessionIds } = storeToRefs(qaChat)

// ── T44 问答历史会话：后端持久化 + 左侧历史侧栏 ──
const sessions = ref<QaSessionMeta[]>([])
const sessionsScope = ref<'current' | 'all'>('current')
const sessionsLoading = ref<boolean>(false)

async function refreshUserModelCapability(): Promise<void> {
  try {
    const data = await modelConfigApi.getMyConfig()
    if (data.configured && data.enabled) {
      supportsReasoningEffort.value = Boolean(data.supports_reasoning_effort)
    } else {
      supportsReasoningEffort.value = true
    }
    if (!supportsReasoningEffort.value) {
      effortMode.value = 'low'
    }
  } catch {
    supportsReasoningEffort.value = true
  }
}

function onUserModelConfigUpdated(): void {
  void refreshUserModelCapability()
}

function formatSessionTime(ts?: string | null): string {
  if (!ts) return ''
  const d = new Date(ts)
  if (Number.isNaN(d.getTime())) return ''
  const pad = (n: number): string => String(n).padStart(2, '0')
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

// 全部历史视图：会话项显示所属合同短名（替代易混淆的纯编号）
function contractShortName(taskId: number): string {
  const t = doneTasks.value.find((x) => x.id === taskId)
  const name = (t?.title || t?.file_name || '').trim()
  if (!name) return `合同#${taskId}`
  return name.length > 10 ? `${name.slice(0, 10)}…` : name
}

async function refreshSessions(): Promise<void> {
  sessionsLoading.value = true
  try {
    sessions.value = await qaSessionsApi.list(
      sessionsScope.value === 'current' && selectedTaskId.value != null ? selectedTaskId.value : undefined,
    )
  } catch {
    // 历史列表加载失败静默（侧栏显示为空，不影响主流程）
  } finally {
    sessionsLoading.value = false
  }
}

const pendingAttachments = ref<QaAttachmentExtractOut[]>([])
const uploadingAttachment = ref<boolean>(false)

function clearPendingAttachments(): void {
  pendingAttachments.value = []
}

async function handleUploadAttachment(file: File): Promise<void> {
  if (sending.value || uploadingAttachment.value || selectedTaskId.value == null) return
  if (pendingAttachments.value.length >= 2) {
    ElMessage.warning('单次提问最多附带 2 个补充附件')
    return
  }
  const lowerName = (file.name || '').toLowerCase()
  if (!lowerName.endsWith('.docx') && !lowerName.endsWith('.pdf') && !lowerName.endsWith('.txt')) {
    ElMessage.warning('仅支持 .docx / .pdf / .txt 格式的补充附件')
    return
  }
  if (file.size <= 0) {
    ElMessage.warning('不能上传空文件')
    return
  }
  if (file.size > 5 * 1024 * 1024) {
    ElMessage.warning('单个补充附件不能超过 5MB')
    return
  }
  const tidAtStart = selectedTaskId.value
  uploadingAttachment.value = true
  try {
    const res = await qaApi.extractAttachment(file)
    // 防止解析过程中切换合同造成跨合同串发
    if (selectedTaskId.value !== tidAtStart) return
    pendingAttachments.value = [...pendingAttachments.value, res]
    const totalChars = pendingAttachments.value.reduce((acc, a) => acc + (a.char_count || 0), 0)
    if (res.truncated) {
      ElMessage.warning(
        `附件「${res.file_name}」内容较长（原 ${res.original_char_count} 字），已截断取前 ${res.char_count} 字`,
      )
    } else if (totalChars > 6000) {
      ElMessage.warning(
        `当前补充附件合计 ${totalChars} 字，超过 6000 字预算，发送时将自动裁剪`,
      )
    } else {
      ElMessage.success(`已读取附件「${res.file_name}」（${res.char_count} 字）`)
    }
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    ElMessage.error(
      axiosErr?.response?.data?.detail || axiosErr?.message || '附件文本提取失败',
    )
  } finally {
    uploadingAttachment.value = false
  }
}

function handleRemoveAttachment(index: number): void {
  pendingAttachments.value = pendingAttachments.value.filter((_, idx) => idx !== index)
}

async function handleNewConversation(): Promise<void> {
  if (selectedTaskId.value == null || sending.value) return
  abortActiveStream()
  clearPendingAttachments()
  const tid = selectedTaskId.value
  const rest = { ...activeSessionIds.value }
  delete rest[tid]
  activeSessionIds.value = rest
  const task = doneTasks.value.find((t) => t.id === tid)
  sessionMap.value = { ...sessionMap.value, [tid]: task ? [buildWelcomeMessage(task)] : [] }
  // T66：已开新对话，刷新时不该再跳回旧会话
  const last = qaChat.readLastSession()
  if (last && last.taskId === tid) qaChat.clearLastSession()
  ElMessage.info('已开启新对话（原会话仍保留在历史列表）')
}

async function openSession(meta: QaSessionMeta): Promise<void> {
  if (sending.value) return
  try {
    const detail = await qaSessionsApi.detail(meta.id)
    const msgs = (detail.messages || []) as QaMessage[]
    if (!msgs.length) {
      ElMessage.warning('该会话内容为空')
      return
    }
    abortActiveStream()
    clearPendingAttachments()
    sessionMap.value = { ...sessionMap.value, [meta.task_id]: msgs }
    activeSessionIds.value = { ...activeSessionIds.value, [meta.task_id]: meta.id }
    // T66：打开哪个会话就记住哪个，刷新后回到这里
    qaChat.rememberLastSession(meta.task_id, meta.id)
    // 跨合同自动切换（仅 admin 允许自动扩至全部部门，非 admin 锁定本部门）
    if (meta.task_id !== selectedTaskId.value || !doneTasks.value.some((t) => t.id === meta.task_id)) {
      if (authStore.isAdmin) {
        scopeMode.value = 'all'
      }
      await fetchDoneTasks(meta.task_id)
    }
    const found = doneTasks.value.find((t) => t.id === meta.task_id)
    if (found) {
      appStore.setCurrentTaskContext({
        taskId: found.id,
        title: found.title,
        fileName: found.file_name,
      })
    }
    router.replace({ path: '/qa', query: { taskId: String(meta.task_id) } })
  } catch {
    ElMessage.error('载入历史会话失败')
  }
}

async function deleteSession(meta: QaSessionMeta): Promise<void> {
  try {
    await qaSessionsApi.remove(meta.id)
    sessions.value = sessions.value.filter((s) => s.id !== meta.id)
    if (meta.task_id === selectedTaskId.value && activeSessionIds.value[meta.task_id] === meta.id) {
      // 删除的是当前打开的会话 → 视图切回新对话状态
      const task = doneTasks.value.find((t) => t.id === meta.task_id)
      const rest = { ...activeSessionIds.value }
      delete rest[meta.task_id]
      activeSessionIds.value = rest
      sessionMap.value = { ...sessionMap.value, [meta.task_id]: task ? [buildWelcomeMessage(task)] : [] }
      // T66：被删的会话若正是上次记住的那条，指针一并清掉，避免刷新时请求已删除的 id
      const last = qaChat.readLastSession()
      if (last && last.sessionId === meta.id) qaChat.clearLastSession()
    }
    ElMessage.success('会话已删除')
  } catch {
    ElMessage.error('删除会话失败')
  }
}

async function renameSession(meta: QaSessionMeta): Promise<void> {
  try {
    const { value } = await ElMessageBox.prompt('新的会话标题', '重命名会话', {
      inputValue: meta.title,
      inputPattern: /\S/,
      inputErrorMessage: '标题不能为空',
      confirmButtonText: '保存',
      cancelButtonText: '取消',
    })
    const title = String(value || '').trim()
    if (!title || title === meta.title) return
    await qaSessionsApi.update(meta.id, { title })
    sessions.value = sessions.value.map((s) => (s.id === meta.id ? { ...s, title } : s))
    ElMessage.success('已重命名')
  } catch {
    // 取消输入或校验失败静默
  }
}

function buildSmartChips(findings: FindingOut[]): string[] {
  // 基于真实审查发现生成「贴身」快捷问题：高危发现 → 具体追问；不足补通用兜底
  const chips: string[] = []
  const highs = findings.filter((f) => f.severity === 'high')
  for (const f of highs.slice(0, 3)) {
    chips.push(f.clause_no ? `${f.clause_no}的${f.rule_name}风险怎么处理？` : `${f.rule_name}风险怎么处理？`)
  }
  if (chips.length < 4) chips.push('逐条比对标准模板差异')
  if (chips.length < 5) chips.push('帮我把整体违约敞口算一下')
  return chips.slice(0, 5)
}

async function persistSessionFor(taskId: number, finalAnswer: string): Promise<void> {
  try {
    const bucket = sessionMap.value[taskId] || []
    // 打字机可能仍在逐字上屏——持久化快照直接采用终帧全文（含 T45 suggestions），保证重载完整
    const snapshot = bucket.map((m, idx) =>
      idx === bucket.length - 1 && m.role === 'assistant'
        ? { ...m, text: finalAnswer || m.text, loading: false, streaming: false }
        : m,
    )
    const sid = activeSessionIds.value[taskId]
    let finalSid: number | undefined = sid
    if (sid) {
      await qaSessionsApi.update(sid, { messages: snapshot })
    } else {
      const detail = await qaSessionsApi.create({ task_id: taskId, messages: snapshot })
      activeSessionIds.value = { ...activeSessionIds.value, [taskId]: detail.id }
      finalSid = detail.id
    }
    // T66：记住上次打开的会话（只存 id 不存内容），刷新页面后据此恢复
    if (finalSid != null) qaChat.rememberLastSession(taskId, finalSid)
    void refreshSessions()
  } catch {
    // 持久化失败静默——不影响当次问答，下次完成再同步
  }
}

const PRESET_CHIPS: string[] = [
  '违约金过高怎么调减？',
  '定金上限是多少？',
  '逾期利息怎么算？',
  '这份合同最危险的三处是？',
  '对方单方解除权合理吗？',
]
// 快捷问题随选中合同动态生成（基于真实审查发现；详情拉取失败回退通用问题）
const smartChips = ref<string[]>([...PRESET_CHIPS])

function abortActiveStream(): void {
  // T66：中断句柄在 store 里，跨组件生命周期仍可中断（切合同/新对话/删会话时用）
  qaChat.abortActiveStream()
}

const selectedTask = computed<TaskOut | null>(() => {
  if (!selectedTaskId.value) return null
  return doneTasks.value.find((t) => t.id === selectedTaskId.value) || null
})

function getTenantShortName(tid: number): string {
  return authStore.getTenantName(tid)
}

function buildWelcomeMessage(task: TaskOut): QaMessage {
  return {
    id: `welcome-${task.id}`,
    role: 'assistant',
    text:
      `您好！我是智能合同法务顾问。\n` +
      `当前已挂载合同上下文：《${task.title || task.file_name}》（任务 #${task.id} · 检出高危 ${task.high_count} 处 / 中危 ${task.medium_count} 处 / 低危 ${task.low_count} 处）。\n\n` +
      `我可以为您执行以下深度法务分析：\n` +
      `1. 检索《民法典》及司法解释权威条文；\n` +
      `2. 将待审条款与我方标准合同模板做差异比对；\n` +
      `3. 精确测算违约金、逾期利息与长账期资金占用敞口；\n` +
      `4. 检索本部门历史误报记忆库。\n\n` +
      `请直接点击下方高频法务问题，或在输入框自由提问！`,
  }
}

function ensureSession(task: TaskOut): QaMessage[] {
  if (!sessionMap.value[task.id]) {
    sessionMap.value[task.id] = [buildWelcomeMessage(task)]
  }
  return sessionMap.value[task.id]
}

const currentMessages = computed<QaMessage[]>(() => {
  if (!selectedTask.value) return []
  return ensureSession(selectedTask.value)
})

async function fetchDoneTasks(preferQueryTaskId?: number | null): Promise<void> {
  loadingTasks.value = true
  try {
    const res = await tasksApi.list({
      tenant_id: scopeMode.value === 'current' ? authStore.tenantId : undefined,
      status: 'done',
      page: 1,
      page_size: 50,
    })
    let list = res.items || []

    const targetQueryId =
      preferQueryTaskId !== undefined
        ? preferQueryTaskId
        : route.query.taskId
          ? Number(route.query.taskId)
          : null

    if (
      targetQueryId &&
      !Number.isNaN(targetQueryId) &&
      !list.some((t) => t.id === targetQueryId) &&
      scopeMode.value === 'current' && authStore.isAdmin
    ) {
      const allRes = await tasksApi.list({
        status: 'done',
        page: 1,
        page_size: 50,
      })
      if ((allRes.items || []).some((t) => t.id === targetQueryId)) {
        scopeMode.value = 'all'
        list = allRes.items || []
      }
    }

    doneTasks.value = list

    if (list.length === 0) {
      selectedTaskId.value = null
      return
    }

    if (targetQueryId && list.some((t) => t.id === targetQueryId)) {
      selectedTaskId.value = targetQueryId
    } else if (selectedTaskId.value && list.some((t) => t.id === selectedTaskId.value)) {
      // 保持当前选中任务
    } else {
      selectedTaskId.value = list[0].id
    }

    if (selectedTask.value) {
      ensureSession(selectedTask.value)
      appStore.setCurrentTaskContext({
        taskId: selectedTask.value.id,
        title: selectedTask.value.title,
        fileName: selectedTask.value.file_name,
      })
    }
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    ElMessage.error(axiosErr?.response?.data?.detail || '加载已完成合同列表失败')
  } finally {
    loadingTasks.value = false
  }
}

function handleTaskSelectChange(newId: number): void {
  abortActiveStream()
  selectedTaskId.value = newId
  const found = doneTasks.value.find((t) => t.id === newId)
  if (found) {
    ensureSession(found)
    appStore.setCurrentTaskContext({
      taskId: found.id,
      title: found.title,
      fileName: found.file_name,
    })
    router.replace({ path: '/qa', query: { taskId: String(newId) } })
  }
}

const INTERRUPTED_SUFFIX = '（已中断生成）'
const INTERRUPTED_EMPTY_TEXT = '（已中断当前流式生成）'
const sentAttachmentsByUserMsgId = new Map<string, QaAttachmentExtractOut[]>()
let activeStopTypewriter: (() => void) | null = null

function isCancelError(err: unknown, signal: AbortSignal): boolean {
  if (signal.aborted) return true
  if (err && typeof err === 'object') {
    const e = err as { name?: string; code?: string }
    if (e.name === 'AbortError' || e.name === 'CanceledError' || e.code === 'ERR_CANCELED') {
      return true
    }
  }
  return false
}

function handleStopGeneration(): void {
  activeStopTypewriter?.()
  activeStopTypewriter = null
  abortActiveStream()
}

function handleClearCurrentSession(): void {
  if (!selectedTask.value || sending.value) return
  clearPendingAttachments()
  sentAttachmentsByUserMsgId.clear()
  sessionMap.value[selectedTask.value.id] = [buildWelcomeMessage(selectedTask.value)]
  ElMessage.info('已重置当前合同的问答会话上下文')
}

async function executeQaTurn(params: {
  activeTask: TaskOut
  list: QaMessage[]
  placeholderId: string
  question: string
  historyPayload: ReturnType<typeof buildQaHistory>
  attachPayload: QaAttachmentExtractOut[]
  effectiveEffort: 'low' | 'high' | 'max'
}): Promise<void> {
  const {
    activeTask,
    list,
    placeholderId,
    question: clean,
    historyPayload,
    attachPayload,
    effectiveEffort,
  } = params

  sending.value = true
  const startMs = performance.now()
  abortActiveStream()
  const controller = new AbortController()
  qaChat.setStreamController(controller)

  const getTarget = () => list.find((m) => m.id === placeholderId)
  let serverErrorHandled = false

  // v2.0.5 打字机渲染：delta 文本先进缓冲队列，定时器逐字上屏——
  // 后端整段单帧下发（reasoning_effort=low 后模型直接写全 answer 字段，
  // 不再走强制流式分支）时也能保持逐字蹦的演示效果；done 帧后加速吐完。
  let twQueue = ''
  let twSpeed = 4
  let twTimer: ReturnType<typeof setInterval> | null = null
  const stopTypewriter = () => {
    if (twTimer !== null) {
      clearInterval(twTimer)
      twTimer = null
    }
    if (activeStopTypewriter === stopTypewriter) {
      activeStopTypewriter = null
    }
  }
  activeStopTypewriter = stopTypewriter
  const startTypewriter = () => {
    if (twTimer !== null) return
    twTimer = setInterval(() => {
      const target = getTarget()
      if (!target) {
        stopTypewriter()
        return
      }
      if (!twQueue) {
        if (!target.streaming) stopTypewriter()
        return
      }
      const take = twQueue.slice(0, twSpeed)
      twQueue = twQueue.slice(take.length)
      target.text += take
      if (!twQueue && !target.streaming) stopTypewriter()
    }, 25)
  }

  const settleInterrupted = (target: QaMessage | undefined): void => {
    stopTypewriter()
    twQueue = ''
    if (!target) return
    target.loading = false
    target.streaming = false
    const partial = (target.text || '').trim()
    if (partial) {
      target.isError = false
      if (!partial.endsWith(INTERRUPTED_SUFFIX)) {
        target.text = `${partial}\n\n${INTERRUPTED_SUFFIX}`
      }
      void persistSessionFor(activeTask.id, target.text)
    } else {
      target.isError = true
      target.text = INTERRUPTED_EMPTY_TEXT
    }
  }

  try {
    await streamQaAsk(
      {
        task_id: activeTask.id,
        question: clean,
        reasoning_effort: effectiveEffort,
        history: historyPayload.length > 0 ? historyPayload : undefined,
        attachments: attachPayload.length > 0 ? attachPayload : undefined,
      },
      {
        signal: controller.signal,
        onStep(stepEvt) {
          const target = getTarget()
          if (target) {
            if (!target.steps) target.steps = []
            target.steps.push(stepEvt)
          }
        },
        onDelta({ text }) {
          const target = getTarget()
          if (target) {
            target.loading = false
            twQueue += text
            startTypewriter()
          }
        },
        onDone(doneEvt) {
          const elapsedSec = Number(((performance.now() - startMs) / 1000).toFixed(2))
          const target = getTarget()
          if (target) {
            target.loading = false
            target.streaming = false
            // 终帧对齐：把尚未上屏的剩余部分入队加速吐完，不直接整段覆盖
            const finalAnswer = doneEvt.answer || target.text + twQueue
            twQueue = finalAnswer.slice(target.text.length)
            twSpeed = 10
            startTypewriter()
            target.citations = doneEvt.citations || []
            target.steps = doneEvt.steps || target.steps || []
            target.suggestions = doneEvt.suggestions || []
            target.cost = doneEvt.cost_estimate || 0
            target.elapsedSec = doneEvt.elapsed_sec ?? elapsedSec
            target.promptTokens = doneEvt.prompt_tokens
            target.completionTokens = doneEvt.completion_tokens
            // T44 + T45：问答完成即持久化（快照采用终帧全文并携带 suggestions）
            void persistSessionFor(activeTask.id, doneEvt.answer || '')
          }
        },
        onError({ detail }) {
          serverErrorHandled = true
          stopTypewriter()
          twQueue = ''
          const target = getTarget()
          if (target) {
            target.loading = false
            target.streaming = false
            target.isError = true
            target.text = `问答服务响应提示：${detail}`
          }
        },
      },
    )
  } catch (streamErr: unknown) {
    if (isCancelError(streamErr, controller.signal)) {
      settleInterrupted(getTarget())
      return
    }

    if (serverErrorHandled) {
      return
    }

    // ★ 降级兼容路径：流式异常时自动切换原同步 qaApi.ask 重试一次
    stopTypewriter()
    twQueue = ''
    ElMessage.warning('已切换兼容模式')
    const target = getTarget()
    if (target) {
      target.loading = true
      target.streaming = false
      target.text = ''
    }

    try {
      const res = await qaApi.ask(
        {
          task_id: activeTask.id,
          question: clean,
          reasoning_effort: effectiveEffort,
          history: historyPayload.length > 0 ? historyPayload : undefined,
          attachments: attachPayload.length > 0 ? attachPayload : undefined,
        },
        controller.signal,
      )

      const elapsedSec = Number(((performance.now() - startMs) / 1000).toFixed(2))
      const fallbackTarget = getTarget()
      if (fallbackTarget) {
        fallbackTarget.loading = false
        fallbackTarget.streaming = false
        // 兼容模式的同步答案同样走打字机，观感一致
        twQueue = res.answer || ''
        twSpeed = 10
        startTypewriter()
        fallbackTarget.citations = res.citations || []
        fallbackTarget.steps = res.steps || []
        fallbackTarget.suggestions = res.suggestions || []
        fallbackTarget.cost = res.cost_estimate || 0
        fallbackTarget.elapsedSec = elapsedSec
        fallbackTarget.promptTokens = res.prompt_tokens
        fallbackTarget.completionTokens = res.completion_tokens
      }
      // T44：兼容模式答案同样持久化（绑定当前轮 activeTask.id）
      void persistSessionFor(activeTask.id, res.answer || '')
    } catch (err: unknown) {
      if (isCancelError(err, controller.signal)) {
        settleInterrupted(getTarget())
        return
      }
      const axiosErr = err as {
        response?: { status?: number; data?: { detail?: string } }
        message?: string
      }
      const status = axiosErr?.response?.status
      const detail =
        axiosErr?.response?.data?.detail ||
        axiosErr?.message ||
        '问答服务暂不可用，请检查后端模型网关配置'
      const fallbackTarget = getTarget()
      if (fallbackTarget) {
        stopTypewriter()
        twQueue = ''
        fallbackTarget.loading = false
        fallbackTarget.streaming = false
        fallbackTarget.isError = true
        fallbackTarget.text = `问答服务响应提示（HTTP ${status || '异常'}）：${detail}`
      }
    }
  } finally {
    if (qaChat.isCurrentStream(controller)) {
      qaChat.setStreamController(null)
    }
    sending.value = false
  }
}

async function handleSendQuestion(question: string): Promise<void> {
  const clean = question.trim()
  if (!clean || sending.value || !selectedTask.value) return

  const activeTask = selectedTask.value
  const list = ensureSession(activeTask)
  const effectiveEffort = supportsReasoningEffort.value ? effortMode.value : 'low'
  // T82：必须在 push 当前提问与占位气泡前快照提取多轮历史上下文
  const historyPayload = buildQaHistory(list)
  // T85：快照本轮补充附件载荷与轻量元信息（qa_sessions 仅持久化元信息，不存原文）
  const { payload: attachPayload, metas: attachMetas } = buildQaAttachmentPayload(
    pendingAttachments.value,
  )
  clearPendingAttachments()

  const userMsgId = `u-${Date.now()}`
  if (attachPayload.length > 0) {
    sentAttachmentsByUserMsgId.set(userMsgId, attachPayload)
  }
  list.push({
    id: userMsgId,
    role: 'user',
    text: clean,
    attachments: attachMetas.length > 0 ? attachMetas : undefined,
  })

  const placeholderId = `a-${Date.now()}`
  list.push({
    id: placeholderId,
    role: 'assistant',
    text: '',
    steps: [],
    loading: true,
    streaming: true,
  })

  await executeQaTurn({
    activeTask,
    list,
    placeholderId,
    question: clean,
    historyPayload,
    attachPayload,
    effectiveEffort,
  })
}

async function handleRegenerateLast(): Promise<void> {
  if (sending.value || !selectedTask.value) return
  const activeTask = selectedTask.value
  const list = ensureSession(activeTask)
  if (list.length < 2) return
  const lastIdx = list.length - 1
  const lastAi = list[lastIdx]
  if (lastAi.role !== 'assistant' || String(lastAi.id ?? '').startsWith('welcome-')) return
  const prevUserIdx = lastIdx - 1
  const prevUser = list[prevUserIdx]
  if (!prevUser || prevUser.role !== 'user') return
  const questionText = (prevUser.text || '').trim()
  if (!questionText) return

  const historyPayload = buildQaHistory(list.slice(0, prevUserIdx))
  const cachedAtts = sentAttachmentsByUserMsgId.get(String(prevUser.id ?? '')) || []
  if (cachedAtts.length === 0 && prevUser.attachments && prevUser.attachments.length > 0) {
    ElMessage.info('历史会话未保存附件原文，本次仅按问题与上下文重新生成')
  }

  // 原地清空并复用最后一条 AI 气泡（全部旧元信息彻底重置，防上一轮残留）
  const placeholderId = String(lastAi.id || `a-${Date.now()}`)
  lastAi.id = placeholderId
  lastAi.text = ''
  lastAi.steps = []
  lastAi.citations = []
  lastAi.suggestions = []
  lastAi.cost = undefined
  lastAi.elapsedSec = undefined
  lastAi.promptTokens = undefined
  lastAi.completionTokens = undefined
  lastAi.isError = false
  lastAi.loading = true
  lastAi.streaming = true

  const effectiveEffort = supportsReasoningEffort.value ? effortMode.value : 'low'
  await executeQaTurn({
    activeTask,
    list,
    placeholderId,
    question: questionText,
    historyPayload,
    attachPayload: cachedAtts,
    effectiveEffort,
  })
}

watch(
  () => authStore.tenantId,
  () => {
    if (scopeMode.value === 'current') {
      fetchDoneTasks(null)
    }
  },
)

watch(
  () => route.query.taskId,
  (newQueryId) => {
    if (newQueryId) {
      const qid = Number(newQueryId)
      if (!Number.isNaN(qid) && qid !== selectedTaskId.value) {
        fetchDoneTasks(qid)
      }
    }
  },
)

/** T66：刷新页面后恢复上次打开的会话（内存里已有时不重复请求） */
async function restoreLastSession(preferTaskId: number | null): Promise<void> {
  const last = qaChat.readLastSession()
  if (!last) return
  // URL 明确指定了别的合同 → 尊重 URL，不强行拉回上次那条
  if (preferTaskId != null && preferTaskId !== last.taskId) return
  if (!doneTasks.value.some((t) => t.id === last.taskId)) return
  // 同一浏览器会话内切走再回来：store 里已有记录，零请求恢复
  if (activeSessionIds.value[last.taskId]) return
  // T66b：该合同的记录里若存在未完成的流式消息（思考中/生成中），
  // 说明有一轮进行中的问答——保留实时状态，绝不用已持久化的旧快照覆盖
  const existing = sessionMap.value[last.taskId]
  if (existing?.some((m) => m.streaming || m.loading)) return
  try {
    const detail = await qaSessionsApi.detail(last.sessionId)
    const msgs = (detail.messages || []) as QaMessage[]
    if (!msgs.length) {
      qaChat.clearLastSession()
      return
    }
    sessionMap.value = { ...sessionMap.value, [last.taskId]: msgs }
    activeSessionIds.value = { ...activeSessionIds.value, [last.taskId]: last.sessionId }
    if (selectedTaskId.value !== last.taskId) {
      selectedTaskId.value = last.taskId
      const found = doneTasks.value.find((t) => t.id === last.taskId)
      if (found) {
        ensureSession(found)
        appStore.setCurrentTaskContext({
          taskId: found.id,
          title: found.title,
          fileName: found.file_name,
        })
      }
      router.replace({ path: '/qa', query: { taskId: String(last.taskId) } })
    }
  } catch {
    // 会话已被删除或无权限 → 清掉指针，不再反复重试
    qaChat.clearLastSession()
  }
}

onMounted(async () => {
  const initQueryId = route.query.taskId ? Number(route.query.taskId) : null
  await fetchDoneTasks(initQueryId)
  refreshSessions()
  void refreshUserModelCapability()
  window.addEventListener('user-model-config-updated', onUserModelConfigUpdated)
  // T66：合同列表就绪后再恢复会话，避免与 fetchDoneTasks 的默认选中逻辑互相覆盖
  await restoreLastSession(initQueryId)
})

// T66：KeepAlive 缓存下切回不重新挂载 —— 静默刷新列表，对话内容保持原样
let qaActivatedOnce = false
onActivated(() => {
  if (!qaActivatedOnce) {
    qaActivatedOnce = true
    return
  }
  fetchDoneTasks(null)
  void refreshSessions()
})

// T44：切换任务或历史范围时刷新历史会话列表；T85：切换合同自动清空未发送附件托盘
watch(selectedTaskId, () => {
  clearPendingAttachments()
  if (sessionsScope.value === 'current') void refreshSessions()
})
watch(sessionsScope, () => {
  void refreshSessions()
})

// 快捷问题随选中合同动态生成（基于真实审查发现；失败回退通用问题）
watch(selectedTaskId, async (tid) => {
  if (tid == null) {
    smartChips.value = [...PRESET_CHIPS]
    return
  }
  try {
    const detail = await tasksApi.detail(tid)
    smartChips.value = buildSmartChips(detail.findings || [])
  } catch {
    smartChips.value = [...PRESET_CHIPS]
  }
})

onUnmounted(() => {
  // T66：不再在此中断流式生成 —— 切走时让当前这轮答完并落库，
  // 回来（或从历史列表点开）即可看到完整答案；中断只发生在切合同/新对话等主动操作。
  window.removeEventListener('user-model-config-updated', onUserModelConfigUpdated)
})
</script>

<template>
  <div class="page-container qa-full-page">
    <!-- 顶部页面标题与合同上下文选择条 -->
    <div class="page-hd">
      <div>
        <h1>法务多轮问答中心</h1>
        <div class="sub">
          多步法务推理循环 · 四大专业工具协同调用 · 法条与条款引用防幻觉校验
        </div>
      </div>

      <div class="context-selector-bar">
        <el-radio-group v-if="authStore.isAdmin" v-model="scopeMode" size="small" @change="fetchDoneTasks(null)">
          <el-radio-button value="current">当前部门 ({{ authStore.tenantName }})</el-radio-button>
          <el-radio-button value="all">全部部门</el-radio-button>
        </el-radio-group>

        <div class="select-wrap">
          <span class="ctx-label">合同上下文：</span>
          <el-select
            :model-value="selectedTaskId"
            size="small"
            placeholder="请选择已完成的审查合同…"
            style="width: 320px"
            :loading="loadingTasks"
            @change="handleTaskSelectChange"
          >
            <el-option
              v-for="item in doneTasks"
              :key="item.id"
              :label="`#${item.id} ${item.title || item.file_name}`"
              :value="item.id"
            >
              <div class="task-opt-row">
                <span class="opt-title">#{{ item.id }} {{ item.title || item.file_name }}</span>
                <span class="opt-meta">
                  {{ getTenantShortName(item.tenant_id) }} · {{ item.high_count }}高/{{
                    item.medium_count
                  }}中
                </span>
              </div>
            </el-option>
          </el-select>
        </div>
      </div>
    </div>

    <!-- 加载骨架 -->
    <div v-if="loadingTasks" class="cra-card">
      <el-skeleton :rows="8" animated />
    </div>

    <!-- 无已完成任务时的引导空态 -->
    <div v-else-if="!selectedTask" class="cra-card empty-guide-card">
      <el-empty description="当前范围内暂无已完成的合同审查任务，请先前往审查任务中心上传并完成一次合同审查">
        <el-button type="primary" @click="router.push('/tasks')">
          前往审查任务中心 →
        </el-button>
      </el-empty>
    </div>

    <!-- 问答主工作区（复用 QaMessageList） -->
    <div v-else class="qa-workspace-card cra-card">
      <div class="qa-main-flex">
        <!-- T44 历史会话侧栏 -->
        <aside class="history-sidebar">
          <button
            class="hs-new-btn"
            :disabled="sending || selectedTaskId == null"
            @click="handleNewConversation"
          >
            ＋ 新建对话
          </button>
          <div class="hs-scope">
            <el-radio-group v-model="sessionsScope" size="small" @change="refreshSessions">
              <el-radio-button value="current">当前合同</el-radio-button>
              <el-radio-button value="all">全部历史</el-radio-button>
            </el-radio-group>
          </div>
          <div class="hs-list">
            <div
              v-for="s in sessions"
              :key="s.id"
              class="hs-item"
              :class="{ active: s.task_id === selectedTaskId && s.id === activeSessionIds[selectedTaskId ?? -1] }"
              @click="openSession(s)"
            >
              <div class="hs-item-title">{{ s.title }}</div>
              <div class="hs-item-meta">
                <span v-if="sessionsScope === 'all'" class="hs-task-badge">{{ contractShortName(s.task_id) }}</span>
                <span>{{ formatSessionTime(s.updated_at) }}</span>
                <span>{{ s.message_count }} 条</span>
              </div>
              <button class="hs-ren" title="重命名" @click.stop="renameSession(s)">✎</button>
              <button class="hs-del" title="删除会话" @click.stop="deleteSession(s)">✕</button>
            </div>
            <div v-if="sessionsLoading" class="hs-empty">加载中…</div>
            <div v-else-if="sessions.length === 0" class="hs-empty">暂无历史会话</div>
          </div>
        </aside>

        <!-- 主对话列 -->
        <div class="qa-main-col">
          <!-- 顶部工具能力提示条与当前合同徽标 -->
          <div class="chat-toolbar">
            <div class="toolbar-left">
              <span class="contract-context-badge">
                当前挂载合同：<b>#{{ selectedTask.id }} {{ selectedTask.title || selectedTask.file_name }}</b>
              </span>
              <span class="tag-pill high">{{ selectedTask.high_count }} 高危</span>
              <span class="tag-pill medium">{{ selectedTask.medium_count }} 中危</span>
              <span class="tag-pill low">{{ selectedTask.low_count }} 低危</span>
            </div>

            <div class="toolbar-tools">
              <span class="tools-title">已挂载分析工具：</span>
              <span class="tool-pill">1. 法条检索</span>
              <span class="tool-pill">2. 模板比对</span>
              <span class="tool-pill">3. 敞口测算</span>
              <span class="tool-pill">4. 部门记忆</span>
            </div>

            <div class="toolbar-actions">
              <el-button
                size="small"
                type="primary"
                plain
                @click="router.push(`/tasks/${selectedTask.id}`)"
              >
                查看审查报告详情
              </el-button>
              <el-button
                size="small"
                :disabled="sending"
                @click="handleClearCurrentSession"
              >
                清空会话
              </el-button>
            </div>
          </div>

          <!-- 多轮消息与输入组件（T60：supportsReasoningEffort=false 时传入 undefined 自动隐藏三档思考按钮） -->
          <div class="chat-body-holder">
            <QaMessageList
              :messages="currentMessages"
              :preset-chips="smartChips"
              :sending="sending"
              :effort="supportsReasoningEffort ? effortMode : undefined"
              :attachments="pendingAttachments"
              :uploading-attachment="uploadingAttachment"
              :enable-attachments="true"
              @update:effort="(val) => (effortMode = val)"
              @upload-attachment="handleUploadAttachment"
              @remove-attachment="handleRemoveAttachment"
              @stop="handleStopGeneration"
              @regenerate="handleRegenerateLast"
              @send="handleSendQuestion"
            />
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.qa-full-page {
  display: flex;
  flex-direction: column;
  height: calc(100vh - 106px);
  min-height: 620px;
}

.context-selector-bar {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.select-wrap {
  display: flex;
  align-items: center;
  gap: 6px;
}

.ctx-label {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--navy);
}

.task-opt-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font-size: 12.5px;
}

.opt-title {
  font-weight: 700;
  color: var(--navy);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.opt-meta {
  font-size: 11px;
  color: var(--mut);
  flex-shrink: 0;
}

.empty-guide-card {
  padding: 56px 20px;
}

.qa-workspace-card {
  flex: 1;
  display: flex;
  flex-direction: column;
  padding: 0;
  margin-bottom: 0;
  overflow: hidden;
}

.chat-toolbar {
  background: #ffffff;
  padding: 11px 18px;
  border-bottom: 1px solid var(--line);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.toolbar-left {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.contract-context-badge {
  font-size: 12.5px;
  background: var(--blue-soft);
  color: #1e40af;
  border: 1px solid #bfdbfe;
  padding: 3px 10px;
  border-radius: 8px;
}

.toolbar-tools {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.tools-title {
  font-size: 12px;
  font-weight: 800;
  color: var(--navy);
}

.tool-pill {
  font-size: 11px;
  background: #f1f5f9;
  color: var(--txt-sec);
  padding: 2px 9px;
  border-radius: 6px;
  font-weight: 600;
  border: 1px solid var(--line);
}

.toolbar-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.chat-body-holder {
  flex: 1;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}

/* ── T44 历史会话侧栏 ── */
.qa-main-flex {
  display: flex;
  flex: 1;
  min-height: 0;
}

.history-sidebar {
  width: 240px;
  flex-shrink: 0;
  border-right: 1px solid #e2e8f0;
  display: flex;
  flex-direction: column;
  padding: 12px 10px;
  gap: 8px;
  overflow: hidden;
}

.hs-new-btn {
  width: 100%;
  padding: 8px 0;
  border: 1px solid #2563eb;
  border-radius: 8px;
  background: #eff6ff;
  color: #1d4ed8;
  font-size: 13px;
  cursor: pointer;
}

.hs-new-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.hs-new-btn:hover:not(:disabled) {
  background: #dbeafe;
}

.hs-scope {
  display: flex;
  justify-content: center;
}

.hs-list {
  flex: 1;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.hs-item {
  position: relative;
  padding: 8px 26px 8px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  cursor: pointer;
  background: #f8fafc;
}

.hs-item:hover {
  border-color: #93c5fd;
  background: #eff6ff;
}

.hs-item.active {
  border-color: #2563eb;
  background: #dbeafe;
}

.hs-item-title {
  font-size: 12.5px;
  color: #0f172a;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  padding-right: 4px;
}

.hs-item-meta {
  display: flex;
  gap: 6px;
  align-items: center;
  font-size: 11px;
  color: #64748b;
  margin-top: 3px;
}

.hs-task-badge {
  background: #e2e8f0;
  border-radius: 4px;
  padding: 0 4px;
  color: #475569;
}

.hs-ren,
.hs-del {
  position: absolute;
  border: none;
  background: transparent;
  color: #94a3b8;
  cursor: pointer;
  font-size: 12px;
  display: none;
}

.hs-del {
  right: 6px;
  top: 8px;
}

.hs-ren {
  right: 26px;
  top: 8px;
}

.hs-item:hover .hs-del,
.hs-item:hover .hs-ren {
  display: block;
}

.hs-del:hover {
  color: #dc2626;
}

.hs-empty {
  text-align: center;
  color: #94a3b8;
  font-size: 12px;
  padding: 16px 0;
}

/* ── 主对话列 ── */
.qa-main-col {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
</style>
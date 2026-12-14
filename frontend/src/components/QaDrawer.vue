<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { qaApi } from '@/api'
import { buildQaAttachmentPayload, buildQaHistory, streamQaAsk } from '@/api/qaStream'
import { qaSessionsApi } from '@/api/qaSessions'
import type { QaAttachmentExtractOut, QaMessage } from '@/api/types'
import QaMessageList from './QaMessageList.vue'

const props = defineProps<{
  visible: boolean
  taskId: number
  contractTitle: string
}>()

const emit = defineEmits<{
  (e: 'update:visible', val: boolean): void
}>()

const router = useRouter()
const sending = ref<boolean>(false)
// v2.0.6 推理深度三档（与 QaChatView 同款联动）：合法值 low/high/max
const effortMode = ref<'low' | 'high' | 'max'>('low')
const pendingAttachments = ref<QaAttachmentExtractOut[]>([])
const uploadingAttachment = ref<boolean>(false)
let activeAbortController: AbortController | null = null

function clearPendingAttachments(): void {
  pendingAttachments.value = []
}

async function handleUploadAttachment(file: File): Promise<void> {
  if (sending.value || uploadingAttachment.value) return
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
  const tidAtStart = props.taskId
  uploadingAttachment.value = true
  try {
    const res = await qaApi.extractAttachment(file)
    if (props.taskId !== tidAtStart) return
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

// 按 taskId 缓存多轮会话状态（切换或关闭重开抽屉不丢失记录）
const sessionMap = ref<Record<number, QaMessage[]>>({})
// T44：当前任务已持久化的会话 id（无则下一次完成问答时新建）
const activeSessionIds = ref<Record<number, number>>({})

// 打开抽屉时自动载入当前合同的最近一条历史会话（与主问答页互通）
watch(
  () => props.visible,
  async (visible) => {
    if (!visible || sending.value) return
    try {
      const list = await qaSessionsApi.list(props.taskId)
      if (!list.length) return
      const detail = await qaSessionsApi.detail(list[0].id)
      const msgs = (detail.messages || []) as QaMessage[]
      if (!msgs.length) return
      sessionMap.value = { ...sessionMap.value, [props.taskId]: msgs }
      activeSessionIds.value = { ...activeSessionIds.value, [props.taskId]: list[0].id }
    } catch {
      // 历史载入失败静默——抽屉照常使用
    }
  },
)

function handleNewConversation(): void {
  abortActiveStream()
  clearPendingAttachments()
  const tid = props.taskId
  const rest = { ...activeSessionIds.value }
  delete rest[tid]
  activeSessionIds.value = rest
  sessionMap.value = {
    ...sessionMap.value,
    [tid]: [
      {
        id: `welcome-${tid}`,
        role: 'assistant',
        text: `您好！我是基于受控 ReAct 引擎的 AI 法务顾问。\n当前已挂载合同上下文：《${props.contractTitle}》（任务 #${tid}）。您可以点击下方预设问题或自由输入追问。`,
      },
    ],
  }
}

async function persistSessionFor(taskId: number, finalAnswer: string): Promise<void> {
  try {
    const bucket = sessionMap.value[taskId] || []
    const snapshot = bucket.map((m, idx) =>
      idx === bucket.length - 1 && m.role === 'assistant'
        ? { ...m, text: finalAnswer || m.text, loading: false, streaming: false }
        : m,
    )
    const sid = activeSessionIds.value[taskId]
    if (sid) {
      await qaSessionsApi.update(sid, { messages: snapshot })
    } else {
      const detail = await qaSessionsApi.create({ task_id: taskId, messages: snapshot })
      activeSessionIds.value = { ...activeSessionIds.value, [taskId]: detail.id }
    }
  } catch {
    // 持久化失败静默——不影响当次问答
  }
}

function abortActiveStream(): void {
  if (activeAbortController) {
    activeAbortController.abort()
    activeAbortController = null
  }
}

function ensureTaskSession(tid: number, title: string): QaMessage[] {
  if (!sessionMap.value[tid]) {
    sessionMap.value[tid] = [
      {
        id: `welcome-${tid}`,
        role: 'assistant',
        text: `您好！我是基于受控 ReAct 引擎的 AI 法务顾问。\n当前已挂载合同上下文：《${title}》（任务 #${tid}）。您可以点击下方预设问题或自由输入追问。`,
      },
    ]
  }
  return sessionMap.value[tid]
}

const currentMessages = computed<QaMessage[]>(() => {
  return ensureTaskSession(props.taskId, props.contractTitle || `合同 #${props.taskId}`)
})

function closeDrawer(): void {
  abortActiveStream()
  emit('update:visible', false)
}

function openInNewPage(): void {
  closeDrawer()
  router.push({ path: '/qa', query: { taskId: String(props.taskId) } })
}

const INTERRUPTED_SUFFIX = '（已中断生成）'
const INTERRUPTED_EMPTY_TEXT = '（已中断当前流式生成）'
const sentAttachmentsByUserMsgId = new Map<string, QaAttachmentExtractOut[]>()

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
  abortActiveStream()
}

async function executeQaTurn(params: {
  activeTaskId: number
  list: QaMessage[]
  placeholderId: string
  question: string
  historyPayload: ReturnType<typeof buildQaHistory>
  attachPayload: QaAttachmentExtractOut[]
}): Promise<void> {
  const { activeTaskId, list, placeholderId, question: clean, historyPayload, attachPayload } = params

  sending.value = true
  const startMs = performance.now()
  abortActiveStream()
  const controller = new AbortController()
  activeAbortController = controller

  const getTarget = () => list.find((m) => m.id === placeholderId)
  let serverErrorHandled = false

  const settleInterrupted = (target: QaMessage | undefined): void => {
    if (!target) return
    target.loading = false
    target.streaming = false
    const partial = (target.text || '').trim()
    if (partial) {
      target.isError = false
      if (!partial.endsWith(INTERRUPTED_SUFFIX)) {
        target.text = `${partial}\n\n${INTERRUPTED_SUFFIX}`
      }
      void persistSessionFor(activeTaskId, target.text)
    } else {
      target.isError = true
      target.text = INTERRUPTED_EMPTY_TEXT
    }
  }

  try {
    await streamQaAsk(
      {
        task_id: activeTaskId,
        question: clean,
        reasoning_effort: effortMode.value,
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
            target.text += text
          }
        },
        onDone(doneEvt) {
          const elapsedSec = Number(((performance.now() - startMs) / 1000).toFixed(2))
          const target = getTarget()
          if (target) {
            target.loading = false
            target.streaming = false
            target.text = doneEvt.answer || target.text
            target.citations = doneEvt.citations || []
            target.steps = doneEvt.steps || target.steps || []
            target.suggestions = doneEvt.suggestions || []
            target.cost = doneEvt.cost_estimate || 0
            target.elapsedSec = doneEvt.elapsed_sec ?? elapsedSec
            target.promptTokens = doneEvt.prompt_tokens
            target.completionTokens = doneEvt.completion_tokens
            // T44：问答完成即持久化（终帧全文快照）
            void persistSessionFor(activeTaskId, doneEvt.answer || target.text)
          }
        },
        onError({ detail }) {
          serverErrorHandled = true
          const target = getTarget()
          if (target) {
            target.loading = false
            target.streaming = false
            target.isError = true
            target.text = `问答请求未能完成：${detail}`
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

    // ★ 降级兼容路径：流式接口抛错时自动切换回原同步 qaApi.ask 重试一次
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
          task_id: activeTaskId,
          question: clean,
          reasoning_effort: effortMode.value,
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
        fallbackTarget.text = res.answer
        fallbackTarget.citations = res.citations || []
        fallbackTarget.steps = res.steps || []
        fallbackTarget.suggestions = res.suggestions || []
        fallbackTarget.cost = res.cost_estimate || 0
        fallbackTarget.elapsedSec = elapsedSec
        fallbackTarget.promptTokens = res.prompt_tokens
        fallbackTarget.completionTokens = res.completion_tokens
      }
      // T44：兼容模式答案同样持久化（绑定当前轮 activeTaskId）
      void persistSessionFor(activeTaskId, res.answer || '')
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
        '法务问答服务暂时不可用，请检查后端模型网关配置'
      const fallbackTarget = getTarget()
      if (fallbackTarget) {
        fallbackTarget.loading = false
        fallbackTarget.streaming = false
        fallbackTarget.isError = true
        fallbackTarget.text = `问答请求未能完成（HTTP ${status || '异常'}）：${detail}`
      }
    }
  } finally {
    if (activeAbortController === controller) {
      activeAbortController = null
    }
    sending.value = false
  }
}

async function handleSendQuestion(question: string): Promise<void> {
  const clean = question.trim()
  if (!clean || sending.value) return

  const activeTaskId = props.taskId
  const list = ensureTaskSession(activeTaskId, props.contractTitle)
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
    activeTaskId,
    list,
    placeholderId,
    question: clean,
    historyPayload,
    attachPayload,
  })
}

async function handleRegenerateLast(): Promise<void> {
  if (sending.value) return
  const activeTaskId = props.taskId
  const list = ensureTaskSession(activeTaskId, props.contractTitle)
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

  await executeQaTurn({
    activeTaskId,
    list,
    placeholderId,
    question: questionText,
    historyPayload,
    attachPayload: cachedAtts,
  })
}

watch(
  () => props.taskId,
  () => {
    clearPendingAttachments()
  },
)

watch(
  () => [props.taskId, props.contractTitle],
  ([tid, title]) => {
    if (tid) {
      ensureTaskSession(Number(tid), String(title || `合同 #${tid}`))
    }
  },
  { immediate: true },
)

watch(
  () => props.visible,
  (val) => {
    if (!val) {
      abortActiveStream()
    }
  },
)

onUnmounted(() => {
  abortActiveStream()
})

defineExpose({
  handleSendQuestion,
})
</script>

<template>
  <!-- ★ E1 旗舰版右侧滑出式问答抽屉：fixed 500px / 半透明遮罩 / slideLeft 动画 / navy 深色头部 -->
  <div
    v-if="visible"
    class="qa-drawer-backdrop"
    @click.self="closeDrawer"
  >
    <div class="qa-drawer-panel">
      <div class="qa-drawer-hd">
        <div class="hd-info">
          <div class="hd-title">针对本合同追问法务</div>
          <div class="hd-contract">当前合同：{{ contractTitle }}（#{{ taskId }}）</div>
          <div class="hd-tools-hint">
            已挂载分析工具：法条检索 · 模板比对 · 敞口计算 · 部门记忆
          </div>
        </div>

        <div class="hd-btns">
          <button class="drawer-btn link-btn" :disabled="sending" @click="handleNewConversation">
            ＋ 新对话
          </button>
          <button class="drawer-btn link-btn" @click="openInNewPage">
            在新页打开 ↗
          </button>
          <button class="drawer-btn close-btn" @click="closeDrawer">
            ✕ 关闭
          </button>
        </div>
      </div>

      <div class="qa-drawer-body">
        <QaMessageList
          :messages="currentMessages"
          :sending="sending"
          v-model:effort="effortMode"
          :attachments="pendingAttachments"
          :uploading-attachment="uploadingAttachment"
          :enable-attachments="true"
          @upload-attachment="handleUploadAttachment"
          @remove-attachment="handleRemoveAttachment"
          @stop="handleStopGeneration"
          @regenerate="handleRegenerateLast"
          @send="handleSendQuestion"
        />
      </div>
    </div>
  </div>
</template>

<style scoped>
.qa-drawer-backdrop {
  position: fixed;
  inset: 0;
  background: rgba(15, 23, 42, 0.35);
  z-index: 120;
  display: flex;
  justify-content: flex-end;
}

.qa-drawer-panel {
  width: 500px;
  max-width: 92vw;
  background: #ffffff;
  height: 100%;
  display: flex;
  flex-direction: column;
  box-shadow: -10px 0 35px rgba(0, 0, 0, 0.22);
  animation: slideLeft 0.22s ease-out;
}

@keyframes slideLeft {
  from {
    transform: translateX(100%);
  }
  to {
    transform: translateX(0);
  }
}

.qa-drawer-hd {
  background: var(--navy);
  color: #ffffff;
  padding: 15px 18px;
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.hd-title {
  font-weight: 800;
  font-size: 15px;
}

.hd-contract {
  font-size: 12px;
  color: #93c5fd;
  margin-top: 3px;
  font-weight: 600;
}

.hd-tools-hint {
  font-size: 11px;
  color: #cbd5e1;
  margin-top: 4px;
}

.hd-btns {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.drawer-btn {
  border: none;
  cursor: pointer;
  padding: 5px 10px;
  border-radius: 6px;
  font-size: 11.5px;
  font-weight: 700;
  transition: 0.15s;
}

.link-btn {
  background: rgba(59, 130, 246, 0.25);
  color: #93c5fd;
  border: 1px solid rgba(147, 197, 253, 0.35);
}

.link-btn:hover {
  background: rgba(59, 130, 246, 0.4);
  color: #ffffff;
}

.close-btn {
  background: rgba(255, 255, 255, 0.12);
  color: #e2e8f0;
}

.close-btn:hover {
  background: rgba(255, 255, 255, 0.24);
}

.qa-drawer-body {
  flex: 1;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}
</style>
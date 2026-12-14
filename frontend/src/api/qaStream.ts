import type {
  QaAttachmentExtractOut,
  QaAttachmentMeta,
  QAHistoryMessage,
  QaMessage,
  QARequest,
  ReActStepItem,
} from './types'
import { useAuthStore } from '@/stores/auth'

/**
 * T85：按最多 2 件、单件 <=4000 字、总计 <=6000 字裁剪待发补充附件载荷，并同步产出元信息快照。
 */
export function buildQaAttachmentPayload(
  list: QaAttachmentExtractOut[],
  maxCount = 2,
  maxItemChars = 4000,
  maxTotalChars = 6000,
): { payload: QaAttachmentExtractOut[]; metas: QaAttachmentMeta[]; anyTruncated: boolean } {
  const payload: QaAttachmentExtractOut[] = []
  const metas: QaAttachmentMeta[] = []
  let used = 0
  let anyTruncated = false

  for (const att of list) {
    if (payload.length >= maxCount) break
    const rawText = (att.text || '').trim()
    if (!rawText) continue
    const remaining = maxTotalChars - used
    if (remaining <= 0) break
    const limit = Math.min(maxItemChars, remaining)
    const cut = rawText.length > limit
    const text = cut ? rawText.slice(0, limit) : rawText
    const truncated = Boolean(att.truncated || cut)
    if (truncated) anyTruncated = true
    used += text.length
    payload.push({
      file_name: att.file_name,
      text,
      char_count: text.length,
      original_char_count: att.original_char_count || rawText.length,
      truncated,
    })
    metas.push({
      file_name: att.file_name,
      char_count: text.length,
      original_char_count: att.original_char_count || rawText.length,
      truncated,
    })
  }
  return { payload, metas, anyTruncated }
}

/**
 * T82：从前端会话消息列表中提取干净的多轮历史上下文（必须在 push 当前提问与占位气泡前调用）。
 * 规则：仅保留 role='user'|'assistant'、映射 QaMessage.text -> content、过滤 welcome-* /
 * isError / loading / streaming 与空白文本，并切片保留最近 maxMessages 条（默认 6 轮 = 12 条）。
 */
export function buildQaHistory(list: QaMessage[], maxMessages = 12): QAHistoryMessage[] {
  const cleaned: QAHistoryMessage[] = []
  for (const msg of list) {
    if (!msg) continue
    if (msg.role !== 'user' && msg.role !== 'assistant') continue
    const idStr = String(msg.id ?? '')
    if (idStr.startsWith('welcome-')) continue
    if (msg.isError || msg.loading || msg.streaming) continue
    const content = (msg.text || '').trim()
    if (!content) continue
    cleaned.push({ role: msg.role, content })
  }
  return maxMessages > 0 ? cleaned.slice(-maxMessages) : cleaned
}

export type StepEvent = ReActStepItem

export interface DoneEvent {
  answer: string
  citations: string[]
  steps: ReActStepItem[]
  /** T45 每轮答完生成的 AI 追问推荐（最多 3 条、每条 <= 20 字） */
  suggestions?: string[]
  prompt_tokens: number
  completion_tokens: number
  cost_estimate: number
  elapsed_sec?: number
  model_tier_used?: string
}

export interface QaStreamHandlers {
  onStep?: (d: StepEvent) => void
  onDelta?: (d: { text: string }) => void
  onDone?: (d: DoneEvent) => void
  onError?: (d: { detail: string }) => void
  signal?: AbortSignal
}

/**
 * 基于 fetch + ReadableStream 的 POST /api/qa/ask/stream 流式读取器
 * （原生 EventSource 不支持 POST 与自定义 Authorization 头）
 */
export async function streamQaAsk(
  payload: QARequest,
  handlers: QaStreamHandlers,
): Promise<void> {
  const authStore = useAuthStore()
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    Accept: 'text/event-stream',
  }
  if (authStore.token) {
    headers.Authorization = `Bearer ${authStore.token}`
  }

  const response = await fetch('/api/qa/ask/stream', {
    method: 'POST',
    headers,
    body: JSON.stringify(payload),
    signal: handlers.signal,
  })

  if (!response.ok) {
    let errDetail = `HTTP ${response.status}`
    try {
      const errJson = await response.json()
      if (errJson && errJson.detail) {
        errDetail = String(errJson.detail)
      }
    } catch {
      try {
        const rawText = await response.text()
        if (rawText) errDetail = rawText
      } catch {
        // ignore
      }
    }
    throw new Error(errDetail)
  }

  if (!response.body) {
    throw new Error('当前浏览器环境不支持 ReadableStream 流式读取')
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let buffer = ''
  let terminalFrameReceived = false

  function processEventBlock(block: string): void {
    const lines = block.split(/\r?\n/)
    const dataLines: string[] = []
    for (const line of lines) {
      if (line.startsWith('data:')) {
        dataLines.push(line.slice(5).trim())
      }
    }
    if (dataLines.length === 0) return

    const jsonStr = dataLines.join('\n')
    if (!jsonStr) return

    let parsed: { type?: string; data?: unknown }
    try {
      parsed = JSON.parse(jsonStr)
    } catch {
      return
    }

    const ftype = parsed.type
    const fdata = (parsed.data || {}) as Record<string, unknown>

    if (ftype === 'step') {
      handlers.onStep?.({
        step_no: Number(fdata.step_no || 1),
        thought: String(fdata.thought || ''),
        action: String(fdata.action || ''),
        action_input: (fdata.action_input as Record<string, unknown>) || {},
        observation: String(fdata.observation || ''),
      })
    } else if (ftype === 'answer_delta') {
      const txt = String(fdata.text || '')
      if (txt) {
        handlers.onDelta?.({ text: txt })
      }
    } else if (ftype === 'done') {
      terminalFrameReceived = true
      const rawSugs = Array.isArray(fdata.suggestions) ? (fdata.suggestions as unknown[]) : []
      const cleanSugs = rawSugs
        .map((s) => String(s || '').trim())
        .filter((s) => s.length > 0)
        .slice(0, 3)

      handlers.onDone?.({
        answer: String(fdata.answer || ''),
        citations: Array.isArray(fdata.citations) ? (fdata.citations as string[]) : [],
        steps: Array.isArray(fdata.steps) ? (fdata.steps as ReActStepItem[]) : [],
        suggestions: cleanSugs,
        prompt_tokens: Number(fdata.prompt_tokens || 0),
        completion_tokens: Number(fdata.completion_tokens || 0),
        cost_estimate: Number(fdata.cost_estimate || 0),
        elapsed_sec: fdata.elapsed_sec != null ? Number(fdata.elapsed_sec) : undefined,
        model_tier_used: fdata.model_tier_used ? String(fdata.model_tier_used) : undefined,
      })
    } else if (ftype === 'error') {
      terminalFrameReceived = true
      handlers.onError?.({
        detail: String(fdata.detail || '法务问答流式生成失败'),
      })
    }
  }

  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })

      let sepIdx = buffer.indexOf('\n\n')
      while (sepIdx !== -1) {
        const block = buffer.slice(0, sepIdx)
        buffer = buffer.slice(sepIdx + 2)
        processEventBlock(block)
        sepIdx = buffer.indexOf('\n\n')
      }
    }

    buffer += decoder.decode()
    if (buffer.trim()) {
      processEventBlock(buffer)
    }
  } finally {
    try {
      reader.releaseLock()
    } catch {
      // ignore
    }
  }

  if (!terminalFrameReceived) {
    throw new Error('SSE 流式连接意外中断（未收到终态帧）')
  }
}
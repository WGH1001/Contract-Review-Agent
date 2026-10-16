import type { TaskProgressMessage } from './types'

/**
 * 订阅任务 SSE 实时进度流（/api/tasks/{taskId}/stream）
 * 收到 done / failed 终态帧后自动关闭连接，返回手动关闭函数
 */
export function openTaskStream(
  taskId: number,
  onFrame: (frame: TaskProgressMessage) => void,
  onError?: (err: Event) => void,
): () => void {
  const es = new EventSource(`/api/tasks/${taskId}/stream`)

  es.onmessage = (event: MessageEvent) => {
    if (!event.data) return
    try {
      const parsed = JSON.parse(event.data) as TaskProgressMessage
      onFrame(parsed)
      if (parsed.status === 'done' || parsed.status === 'failed') {
        es.close()
      }
    } catch {
      // 忽略非 JSON 心跳或格式异常帧
    }
  }

  es.onerror = (err: Event) => {
    if (onError) {
      onError(err)
    }
    es.close()
  }

  return () => {
    es.close()
  }
}
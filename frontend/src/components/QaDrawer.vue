<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { qaApi } from '@/api'
import type { QaMessage } from '@/api/types'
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

// 按 taskId 缓存多轮会话状态（切换或关闭重开抽屉不丢失记录）
const sessionMap = ref<Record<number, QaMessage[]>>({})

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
  emit('update:visible', false)
}

function openInNewPage(): void {
  closeDrawer()
  router.push({ path: '/qa', query: { taskId: String(props.taskId) } })
}

async function handleSendQuestion(question: string): Promise<void> {
  const clean = question.trim()
  if (!clean || sending.value) return

  const list = ensureTaskSession(props.taskId, props.contractTitle)
  list.push({
    id: `u-${Date.now()}`,
    role: 'user',
    text: clean,
  })

  const placeholderId = `a-${Date.now()}`
  list.push({
    id: placeholderId,
    role: 'assistant',
    text: '',
    loading: true,
  })

  sending.value = true
  const startMs = performance.now()
  try {
    const res = await qaApi.ask({
      task_id: props.taskId,
      question: clean,
      max_steps: 2, // T31 提速：默认 2 步（1 次工具 + 收敛），降低串行等待
    })
    const elapsedSec = Number(((performance.now() - startMs) / 1000).toFixed(2))
    const target = list.find((m) => m.id === placeholderId)
    if (target) {
      target.loading = false
      target.text = res.answer
      target.citations = res.citations || []
      target.steps = res.steps || []
      target.cost = res.cost_estimate || 0
      target.elapsedSec = elapsedSec
      target.promptTokens = res.prompt_tokens
      target.completionTokens = res.completion_tokens
    }
  } catch (err: unknown) {
    const axiosErr = err as {
      response?: { status?: number; data?: { detail?: string } }
      message?: string
    }
    const status = axiosErr?.response?.status
    const detail =
      axiosErr?.response?.data?.detail ||
      axiosErr?.message ||
      '法务问答服务暂时不可用，请检查后端模型网关配置'
    const target = list.find((m) => m.id === placeholderId)
    if (target) {
      target.loading = false
      target.isError = true
      target.text = `⚠️ 问答请求未能完成（HTTP ${status || '异常'}）：${detail}`
    }
  } finally {
    sending.value = false
  }
}

watch(
  () => [props.taskId, props.contractTitle],
  ([tid, title]) => {
    if (tid) {
      ensureTaskSession(Number(tid), String(title || `合同 #${tid}`))
    }
  },
  { immediate: true },
)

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
          <div class="hd-title">🤖 针对本合同追问 AI 法务</div>
          <div class="hd-contract">当前合同：{{ contractTitle }}（#{{ taskId }}）</div>
          <div class="hd-tools-hint">
            🛠 已挂载 ReAct 四大标准工具：法条检索 · 模板比对 · 敞口计算 · 部门记忆
          </div>
        </div>

        <div class="hd-btns">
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
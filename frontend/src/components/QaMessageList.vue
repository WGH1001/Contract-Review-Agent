<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'
import ReActSteps from './ReActSteps.vue'
import type { QaMessage } from '@/api/types'

const props = withDefaults(
  defineProps<{
    messages: QaMessage[]
    sending?: boolean
    presetChips?: string[]
    placeholder?: string
    /** v2.0.6 传入时在输入区上方显示推理深度三档选择器（双向绑定） */
    effort?: 'low' | 'high' | 'max'
  }>(),
  {
    sending: false,
    presetChips: () => [
      '违约金过高怎么调减？',
      '定金上限是多少？',
      '逾期利息怎么算？',
      '这份合同最危险的三处是？',
      '对方单方解除权合理吗？',
    ],
    placeholder: '输入您的法务追问（Enter 发送，Shift + Enter 换行）…',
    effort: undefined,
  },
)

const emit = defineEmits<{
  (e: 'send', text: string): void
  (e: 'update:effort', value: 'low' | 'high' | 'max'): void
}>()

const inputText = ref<string>('')
const scrollBoxRef = ref<HTMLElement | null>(null)

function handleChipClick(chipText: string): void {
  if (props.sending) return
  emit('send', chipText)
}

function handleSend(): void {
  const clean = inputText.value.trim()
  if (!clean || props.sending) return
  inputText.value = ''
  emit('send', clean)
}

function handleKeydown(e: KeyboardEvent): void {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault()
    handleSend()
  }
}

function getToolCallCount(msg: QaMessage): number {
  if (!msg.steps) return 0
  return msg.steps.filter((s) => s.action && s.action !== 'finish').length
}

function scrollToBottom(): void {
  nextTick(() => {
    if (scrollBoxRef.value) {
      scrollBoxRef.value.scrollTop = scrollBoxRef.value.scrollHeight
    }
  })
}

watch(
  () =>
    props.messages.map(
      (m) =>
        `${m.id}_${m.loading}_${m.streaming}_${m.steps?.length || 0}_${m.text?.length || 0}_${m.suggestions?.length || 0}`,
    ),
  () => {
    scrollToBottom()
  },
)

defineExpose({
  scrollToBottom,
})
</script>

<template>
  <div class="qa-message-list-wrap">
    <!-- 消息气泡滚动区 -->
    <div ref="scrollBoxRef" class="chat-messages">
      <div
        v-for="(msg, idx) in messages"
        :key="msg.id || idx"
        class="msg-row"
        :class="msg.role === 'user' ? 'user' : 'agent'"
      >
        <!-- 用户右侧蓝底气泡 -->
        <div v-if="msg.role === 'user'" class="msg-bubble user-bubble">
          {{ msg.text }}
        </div>

        <!-- Assistant 左侧白底气泡 -->
        <div
          v-else
          class="msg-bubble agent-bubble"
          :class="{ 'error-bubble': msg.isError }"
        >
          <!-- Loading 态（尚未收到首个 answer_delta 时展示思考动画，同时实时点亮已产出的 ReAct 步骤） -->
          <template v-if="msg.loading">
            <div class="typing-indicator">
              <span class="dot"></span>
              <span class="dot"></span>
              <span class="dot"></span>
              <span class="typing-text">
                {{
                  msg.steps && msg.steps.length > 0
                    ? `AI 法务已完成 ${msg.steps.length} 步工具检索，正在生成解答…`
                    : 'AI 法务思考中…'
                }}
              </span>
            </div>

            <ReActSteps v-if="msg.steps && msg.steps.length > 0" :steps="msg.steps" :default-open="true" />
          </template>

          <template v-else>
            <!-- 回答正文（流式打印时显示闪烁光标） -->
            <div class="answer-text">
              <span>{{ msg.text }}</span>
              <span v-if="msg.streaming" class="stream-cursor">▋</span>
            </div>

            <!-- ★ E3：ReAct 推理过程紫色折叠面板 -->
            <ReActSteps v-if="msg.steps && msg.steps.length > 0" :steps="msg.steps" />

            <!-- ★ E3：citation-bar（虚线分隔 + 蓝色 cit-tag 标签组 + token-meta 等宽尾注） -->
            <div
              v-if="
                !msg.streaming &&
                ((msg.citations && msg.citations.length > 0) ||
                  (msg.steps && msg.steps.length > 0))
              "
              class="citation-bar"
            >
              <template v-if="msg.citations && msg.citations.length > 0">
                <span class="cit-prefix">📎 引用依据：</span>
                <span v-for="cit in msg.citations" :key="cit" class="cit-tag">
                  {{ cit }}
                </span>
              </template>

              <span v-if="msg.steps && msg.steps.length > 0" class="token-meta">
                本次消耗 ¥{{ Number(msg.cost || 0).toFixed(4) }} · {{ getToolCallCount(msg) }} 次工具调用
              </span>
            </div>

            <!-- ★ T45：AI 追问推荐（「猜你想问」答后 chips，与开场 presetChips 互补） -->
            <div
              v-if="!msg.streaming && !msg.isError && msg.suggestions && msg.suggestions.length > 0"
              class="followup-bar"
            >
              <span class="followup-prefix">💡 猜你想问：</span>
              <span
                v-for="sug in msg.suggestions"
                :key="sug"
                class="qa-chip followup-chip"
                :class="{ 'is-disabled': sending }"
                @click="handleChipClick(sug)"
              >
                {{ sug }}
              </span>
            </div>
          </template>
        </div>
      </div>
    </div>

    <!-- 底部输入区：5 预设 qa-chip + textarea + 发送按钮 -->
    <div class="chat-footer">
      <!-- 快捷问题：仅在对话尚未开始（无用户消息）时展示，开始后自动收起 -->
      <div
        v-if="presetChips && presetChips.length > 0 && !messages.some((m) => m.role === 'user')"
        class="qa-chips"
      >
        <span
          v-for="chip in presetChips"
          :key="chip"
          class="qa-chip"
          @click="handleChipClick(chip)"
        >
          {{ chip }}
        </span>
      </div>

      <!-- v2.0.6 推理深度三档选择器：父组件传入 effort 时显示（对话框旁切换） -->
      <div v-if="effort" class="chat-options-row" :class="{ 'is-disabled': sending }">
        <span class="effort-label">推理深度：</span>
        <el-radio-group
          :model-value="effort"
          size="small"
          :disabled="sending"
          @update:model-value="emit('update:effort', $event as 'low' | 'high' | 'max')"
        >
          <el-radio-button value="low">⚡ 极速</el-radio-button>
          <el-radio-button value="high">⚖️ 均衡</el-radio-button>
          <el-radio-button value="max">🧠 深度</el-radio-button>
        </el-radio-group>
      </div>

      <div class="chat-input-area">
        <textarea
          v-model="inputText"
          :placeholder="placeholder"
          :disabled="sending"
          @keydown="handleKeydown"
        ></textarea>
        <el-button
          type="primary"
          class="send-btn"
          :loading="sending"
          @click="handleSend"
        >
          发送 ↑
        </el-button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.qa-message-list-wrap {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 420px;
  background: #f8fafc;
  overflow: hidden;
}

.chat-messages {
  flex: 1;
  padding: 16px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.msg-row {
  display: flex;
  flex-direction: column;
  max-width: 88%;
}

.msg-row.user {
  align-self: flex-end;
  align-items: flex-end;
}

.msg-row.agent {
  align-self: flex-start;
  align-items: flex-start;
  width: 88%;
}

.msg-bubble {
  padding: 12px 15px;
  border-radius: 14px;
  font-size: 13px;
  line-height: 1.65;
  box-shadow: var(--shadow-sm);
  word-break: break-word;
}

.user-bubble {
  background: linear-gradient(135deg, #2563eb, #4f46e5);
  color: #ffffff;
  border-bottom-right-radius: 3px;
  white-space: pre-wrap;
}

.agent-bubble {
  background: #ffffff;
  color: var(--txt);
  border: 1px solid var(--line);
  border-bottom-left-radius: 3px;
  width: 100%;
}

.agent-bubble.error-bubble {
  background: var(--red-soft);
  border-color: #fecaca;
  color: #991b1b;
}

.answer-text {
  white-space: pre-wrap;
}

.stream-cursor {
  display: inline-block;
  margin-left: 2px;
  color: var(--purple);
  font-weight: 700;
  animation: cursorBlink 0.9s infinite;
}

@keyframes cursorBlink {
  0%,
  100% {
    opacity: 1;
  }
  50% {
    opacity: 0;
  }
}

/* 三点跳动加载动画 */
.typing-indicator {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: var(--purple);
  font-weight: 700;
}

.typing-indicator .dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--purple);
  animation: dotBounce 1.2s infinite ease-in-out;
}

.typing-indicator .dot:nth-child(2) {
  animation-delay: 0.2s;
}

.typing-indicator .dot:nth-child(3) {
  animation-delay: 0.4s;
}

.typing-text {
  margin-left: 4px;
  font-size: 12.5px;
}

@keyframes dotBounce {
  0%,
  80%,
  100% {
    transform: translateY(0);
    opacity: 0.4;
  }
  40% {
    transform: translateY(-4px);
    opacity: 1;
  }
}

/* ★ E3 citation-bar 旗舰版样式 */
.citation-bar {
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px dashed var(--line);
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.cit-prefix {
  font-size: 11px;
  font-weight: 700;
  color: var(--mut);
}

.cit-tag {
  font-size: 11px;
  background: #eff6ff;
  color: #1d4ed8;
  border: 1px solid #bfdbfe;
  padding: 2px 8px;
  border-radius: 6px;
  font-weight: 600;
}

.token-meta {
  margin-left: auto;
  font-size: 10.5px;
  color: var(--mut);
  font-family: Consolas, monospace;
}

/* ★ T45 答后追问推荐栏 */
.followup-bar {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed #e2e8f0;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.followup-prefix {
  font-size: 11px;
  font-weight: 700;
  color: var(--purple);
}

.followup-chip {
  padding: 3px 10px;
  font-size: 11px;
  background: #faf5ff;
  border-color: #ddd6ff;
  color: #5b21b6;
}

.followup-chip:hover {
  border-color: var(--purple);
  background: #f3e8ff;
  color: #4c1d95;
}

.followup-chip.is-disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.chat-footer {
  background: #ffffff;
  border-top: 1px solid var(--line);
  padding: 10px 14px 12px;
}

.chat-options-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.chat-options-row.is-disabled {
  opacity: 0.6;
}

.effort-label {
  font-size: 12px;
  color: #64748b;
}

.qa-chips {
  display: flex;
  gap: 7px;
  flex-wrap: wrap;
  margin-bottom: 9px;
}

/* ★ E2 旗舰版 qa-chip 样式：白底圆角 99px，hover 蓝边蓝字浅蓝底 */
.qa-chip {
  border: 1px solid var(--line);
  background: #ffffff;
  border-radius: 99px;
  padding: 5px 12px;
  font-size: 11.5px;
  cursor: pointer;
  transition: all 0.15s;
  color: var(--txt-sec);
  font-weight: 500;
}

.qa-chip:hover {
  border-color: var(--blue);
  color: var(--blue);
  background: var(--blue-soft);
}

.chat-input-area {
  display: flex;
  gap: 10px;
  align-items: flex-end;
}

.chat-input-area textarea {
  flex: 1;
  border: 1.5px solid var(--line);
  border-radius: 10px;
  padding: 9px 12px;
  font-size: 13px;
  resize: none;
  height: 42px;
  outline: none;
  transition: 0.15s;
}

.chat-input-area textarea:focus {
  border-color: var(--blue);
}

.send-btn {
  height: 42px;
  padding: 0 18px;
  border-radius: 10px;
  font-weight: 700;
}
</style>
<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'
import ReActSteps from './ReActSteps.vue'
import type { QaAttachmentExtractOut, QaMessage } from '@/api/types'

const props = withDefaults(
  defineProps<{
    messages: QaMessage[]
    sending?: boolean
    presetChips?: string[]
    placeholder?: string
    /** v2.0.6 传入时在输入区上方显示推理深度三档选择器（双向绑定） */
    effort?: 'low' | 'high' | 'max'
    /** T85 补充附件托盘（最多 2 件，参考标书智能体芯片排版） */
    attachments?: QaAttachmentExtractOut[]
    uploadingAttachment?: boolean
    enableAttachments?: boolean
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
    attachments: () => [],
    uploadingAttachment: false,
    enableAttachments: false,
  },
)

const emit = defineEmits<{
  (e: 'send', text: string): void
  (e: 'stop'): void
  (e: 'regenerate'): void
  (e: 'update:effort', value: 'low' | 'high' | 'max'): void
  (e: 'upload-attachment', file: File): void
  (e: 'remove-attachment', index: number): void
}>()

function isLastRegeneratableAssistant(msg: QaMessage, idx: number): boolean {
  if (props.sending) return false
  if (idx !== props.messages.length - 1) return false
  if (msg.role !== 'assistant') return false
  if (msg.loading || msg.streaming) return false
  if (String(msg.id ?? '').startsWith('welcome-')) return false
  return true
}

const inputText = ref<string>('')
const scrollBoxRef = ref<HTMLElement | null>(null)
const attachInputRef = ref<HTMLInputElement | null>(null)

function triggerAttachPicker(): void {
  if (props.sending || props.uploadingAttachment || (props.attachments?.length || 0) >= 2) return
  attachInputRef.value?.click()
}

function onAttachFilePicked(e: Event): void {
  const input = e.target as HTMLInputElement | null
  const file = input?.files?.[0]
  if (input) input.value = ''
  if (!file) return
  emit('upload-attachment', file)
}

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
        <!-- 用户右侧蓝底气泡（T85：含补充附件元信息胶囊） -->
        <div v-if="msg.role === 'user'" class="msg-bubble user-bubble">
          <div v-if="msg.attachments && msg.attachments.length > 0" class="u-att-pills">
            <span
              v-for="(att, aidx) in msg.attachments"
              :key="`${att.file_name}_${aidx}`"
              class="u-att-pill"
              :title="att.truncated ? `已截断（原 ${att.original_char_count || att.char_count} 字，取前 ${att.char_count} 字）` : `共 ${att.char_count} 字`"
            >
              📎 {{ att.file_name }}
              <em v-if="att.truncated" class="u-att-trunc">已截断</em>
            </span>
          </div>
          <div>{{ msg.text }}</div>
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
                <span class="cit-prefix">引用依据：</span>
                <span v-for="cit in msg.citations" :key="cit" class="cit-tag">
                  {{ cit }}
                </span>
              </template>

              <span v-if="msg.steps && msg.steps.length > 0" class="token-meta">
                本次消耗 ¥{{ Number(msg.cost || 0).toFixed(4) }} · {{ getToolCallCount(msg) }} 次工具调用
              </span>
            </div>

            <!-- T45：AI 追问推荐（「猜你想问」答后 chips，与开场 presetChips 互补） -->
            <div
              v-if="!msg.streaming && !msg.isError && msg.suggestions && msg.suggestions.length > 0"
              class="followup-bar"
            >
              <span class="followup-prefix">猜你想问：</span>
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

            <!-- v2.0.40：仅最后一条非 welcome-* 的 AI 气泡（含报错/已中断）露出「重新生成」 -->
            <div v-if="isLastRegeneratableAssistant(msg, idx)" class="agent-actions-bar">
              <button
                type="button"
                class="regen-btn"
                title="基于上一轮问题与上下文重新生成回答"
                @click="emit('regenerate')"
              >
                ↻ 重新生成
              </button>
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

      <!-- T85 补充附件芯片托盘（参考标书智能体排版） -->
      <div v-if="enableAttachments && attachments && attachments.length > 0" class="att-tray">
        <span class="att-tray-lbl">本轮附带材料（{{ attachments.length }}/2）：</span>
        <div
          v-for="(att, aidx) in attachments"
          :key="`${att.file_name}_${aidx}`"
          class="att-pill"
          :class="{ 'is-truncated': att.truncated }"
        >
          <span class="att-name" :title="att.file_name">📎 {{ att.file_name }}</span>
          <span class="att-meta">
            {{ att.char_count }} 字<template v-if="att.truncated"> · 已截断</template>
          </span>
          <button
            type="button"
            class="att-del-btn"
            title="移除该附件"
            :disabled="sending"
            @click.stop="emit('remove-attachment', aidx)"
          >
            ×
          </button>
        </div>
      </div>

      <!-- v2.0.6 推理深度三档选择器 + T85 上传附件按钮 -->
      <div
        v-if="effort || enableAttachments"
        class="chat-options-row"
        :class="{ 'is-disabled': sending }"
      >
        <template v-if="effort">
          <span class="effort-label">推理深度：</span>
          <el-radio-group
            :model-value="effort"
            size="small"
            :disabled="sending"
            @update:model-value="emit('update:effort', $event as 'low' | 'high' | 'max')"
          >
            <el-radio-button value="low">极速</el-radio-button>
            <el-radio-button value="high">均衡</el-radio-button>
            <el-radio-button value="max">深度</el-radio-button>
          </el-radio-group>
        </template>

        <template v-if="enableAttachments">
          <input
            ref="attachInputRef"
            type="file"
            accept=".docx,.pdf,.txt"
            style="display: none"
            @change="onAttachFilePicked"
          />
          <button
            type="button"
            class="dock-tool-btn"
            :disabled="sending || uploadingAttachment || (attachments?.length || 0) >= 2"
            title="上传补充材料（.docx / .pdf / .txt，单文件 <= 5MB，最多 2 件，即用即毁不入库）"
            @click="triggerAttachPicker"
          >
            {{
              uploadingAttachment
                ? '解析中…'
                : (attachments?.length || 0) >= 2
                  ? '已达 2 件上限'
                  : '+ 上传补充附件'
            }}
          </button>
        </template>
      </div>

      <div class="chat-input-area">
        <textarea
          v-model="inputText"
          :placeholder="placeholder"
          :disabled="sending"
          @keydown="handleKeydown"
        ></textarea>
        <el-button
          v-if="sending"
          type="danger"
          plain
          class="send-btn stop-btn"
          @click="emit('stop')"
        >
          ■ 停止生成
        </el-button>
        <el-button
          v-else
          type="primary"
          class="send-btn"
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
  color: var(--blue);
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
  color: var(--blue);
  font-weight: 700;
}

.typing-indicator .dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--blue);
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
  color: var(--blue);
}

.followup-chip {
  padding: 3px 10px;
  font-size: 11px;
  background: #eff6ff;
  border-color: #bfdbfe;
  color: #1d4ed8;
}

.followup-chip:hover {
  border-color: var(--blue);
  background: #dbeafe;
  color: #1e40af;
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
  flex-wrap: wrap;
  margin-bottom: 8px;
}

.u-att-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  margin-bottom: 6px;
}

.u-att-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 8px;
  border-radius: 99px;
  font-size: 11px;
  background: rgba(255, 255, 255, 0.2);
  color: #f8fafc;
}

.u-att-trunc {
  font-style: normal;
  padding: 0 4px;
  border-radius: 4px;
  background: rgba(245, 158, 11, 0.35);
  font-size: 10px;
}

.att-tray {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 8px;
  padding: 6px 8px;
  border-radius: 8px;
  background: #f8fafc;
  border: 1px dashed #cbd5e1;
}

.att-tray-lbl {
  font-size: 11.5px;
  color: #64748b;
  font-weight: 600;
}

.att-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 280px;
  padding: 2px 8px;
  border-radius: 99px;
  font-size: 11.5px;
  background: #eff6ff;
  border: 1px solid #bfdbfe;
  color: #1e40af;
}

.att-pill.is-truncated {
  background: #fffbeb;
  border-color: #fde68a;
  color: #92400e;
}

.att-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 150px;
}

.att-meta {
  font-size: 10.5px;
  opacity: 0.85;
  flex-shrink: 0;
}

.att-del-btn {
  border: none;
  background: transparent;
  color: inherit;
  cursor: pointer;
  padding: 0 2px;
  font-size: 13px;
  line-height: 1;
}

.dock-tool-btn {
  margin-left: auto;
  border: 1px solid #cbd5e1;
  background: #ffffff;
  color: #334155;
  border-radius: 6px;
  height: 26px;
  padding: 0 10px;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: all 0.15s ease;
}

.dock-tool-btn:hover:not(:disabled) {
  border-color: var(--blue);
  color: var(--blue);
  background: var(--blue-soft);
}

.dock-tool-btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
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

.stop-btn {
  flex-shrink: 0;
}

.agent-actions-bar {
  margin-top: 8px;
  padding-top: 6px;
  border-top: 1px dashed #e2e8f0;
  display: flex;
  justify-content: flex-end;
}

.regen-btn {
  border: 1px solid #cbd5e1;
  background: #ffffff;
  color: #475569;
  border-radius: 6px;
  padding: 3px 10px;
  font-size: 11.5px;
  font-weight: 500;
  cursor: pointer;
  transition: all 0.15s ease;
}

.regen-btn:hover {
  border-color: var(--blue);
  color: var(--blue);
  background: var(--blue-soft);
}
</style>
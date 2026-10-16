<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { openTaskStream } from '@/api/sse'
import type { CurrentStep, StepStatus, TaskMode, TaskProgressMessage, TaskStatus } from '@/api/types'
import { getStepsForMode, type StepDefinition } from '@/constants/steps'

const props = defineProps<{
  taskId: number
  mode: TaskMode
  initialStatus: TaskStatus
  initialStep?: string | null
  initialError?: string | null
  initialElapsedSec?: number | null
}>()

const emit = defineEmits<{
  (e: 'finished', payload: { status: TaskStatus; error?: string | null }): void
  (e: 'frame', frame: TaskProgressMessage): void
}>()

const taskStatus = ref<TaskStatus>(props.initialStatus)
const currentStep = ref<string>(props.initialStep || (props.mode === 'llm' ? 'PREPROCESS' : 'PARSE'))
const stepStatus = ref<StepStatus>('waiting')
const progress = ref<number>(0)
const detailText = ref<string>('')
const errorText = ref<string | null>(props.initialError || null)
const elapsedSec = ref<number>(props.initialElapsedSec || 0)
const streamConnected = ref<boolean>(false)

let closeStreamFn: (() => void) | null = null

const stepList = computed<StepDefinition[]>(() => getStepsForMode(props.mode))

const currentStepIndex = computed<number>(() => {
  const idx = stepList.value.findIndex((s) => s.code === currentStep.value)
  if (idx !== -1) return idx
  // 若 pure rules 模式收到 PREPROCESS 等非 4 节点名，映射到最近节点
  if (currentStep.value === 'PREPROCESS') return 0
  if (currentStep.value === 'LLM_EXTRACT') return 1
  if (currentStep.value === 'LLM_SEMANTIC') return 2
  return 0
})

function getNodeVisualState(index: number): 'done' | 'running' | 'failed' | 'waiting' {
  if (taskStatus.value === 'done' || taskStatus.value === 'confirming') {
    return 'done'
  }
  if (taskStatus.value === 'failed') {
    if (index < currentStepIndex.value) return 'done'
    if (index === currentStepIndex.value) return 'failed'
    return 'waiting'
  }
  if (taskStatus.value === 'pending') {
    return 'waiting'
  }
  // running 状态
  if (index < currentStepIndex.value) {
    return 'done'
  }
  if (index === currentStepIndex.value) {
    if (stepStatus.value === 'done') return 'done'
    if (stepStatus.value === 'failed') return 'failed'
    return 'running'
  }
  return 'waiting'
}

function getNodeBadgeText(index: number): string {
  const st = getNodeVisualState(index)
  if (st === 'done') return '✓ 完成'
  if (st === 'failed') return '✕ 中断'
  if (st === 'running') {
    return detailText.value ? detailText.value : '执行中…'
  }
  return '等待'
}

function stopStream(): void {
  if (closeStreamFn) {
    closeStreamFn()
    closeStreamFn = null
  }
  streamConnected.value = false
}

function applyInitialState(): void {
  stopStream()
  taskStatus.value = props.initialStatus
  errorText.value = props.initialError || null
  elapsedSec.value = props.initialElapsedSec || 0

  if (props.initialStatus === 'done' || props.initialStatus === 'confirming') {
    currentStep.value = 'REPORT'
    stepStatus.value = 'done'
    progress.value = 100
    detailText.value = '已完成全部审查节点'
    return
  }

  if (props.initialStatus === 'failed') {
    currentStep.value = props.initialStep || 'PARSE'
    stepStatus.value = 'failed'
    const failIdx = stepList.value.findIndex((s) => s.code === currentStep.value)
    progress.value = failIdx >= 0 ? Math.max(15, stepList.value[failIdx].defaultPct - 10) : 20
    detailText.value = '审查异常中断'
    return
  }

  // pending 或 running：启动 SSE 实时流订阅
  currentStep.value = props.initialStep || stepList.value[0].code
  stepStatus.value = props.initialStatus === 'running' ? 'running' : 'waiting'
  const initIdx = stepList.value.findIndex((s) => s.code === currentStep.value)
  progress.value = initIdx >= 0 ? Math.max(8, stepList.value[initIdx].defaultPct - 12) : 8
  detailText.value = '正在建立 SSE 实时进度流…'

  streamConnected.value = true
  closeStreamFn = openTaskStream(
    props.taskId,
    (frame: TaskProgressMessage) => {
      taskStatus.value = frame.status
      currentStep.value = frame.current_step as CurrentStep
      stepStatus.value = frame.step_status
      // 保持进度单调不回退
      if (frame.status === 'done') {
        progress.value = 100
      } else {
        progress.value = Math.max(progress.value, frame.progress || 0)
      }
      if (frame.detail) {
        detailText.value = frame.detail
      }
      if (frame.elapsed_sec) {
        elapsedSec.value = frame.elapsed_sec
      }
      if (frame.error) {
        errorText.value = frame.error
      }
      emit('frame', frame)

      if (frame.status === 'done' || frame.status === 'failed') {
        streamConnected.value = false
        emit('finished', { status: frame.status, error: frame.error })
      }
    },
    () => {
      streamConnected.value = false
    },
  )
}

watch(
  () => [props.taskId, props.initialStatus, props.mode],
  () => {
    applyInitialState()
  },
)

onMounted(() => {
  applyInitialState()
})

onUnmounted(() => {
  stopStream()
})
</script>

<template>
  <div class="flow-stepper-card cra-card">
    <!-- 顶部状态说明与总进度条 -->
    <div class="stepper-meta-row">
      <div class="meta-left">
        <span class="sse-dot" :class="{ active: streamConnected, fail: taskStatus === 'failed' }"></span>
        <span class="sse-title">
          <template v-if="taskStatus === 'done' || taskStatus === 'confirming'">
            ⚡ 状态机执行完毕（{{ stepList.length }} 节点全绿通过 · 耗时 {{ elapsedSec || 0 }}s）
          </template>
          <template v-else-if="taskStatus === 'failed'">
            ⚠️ 状态机中断于节点 <b>{{ currentStep }}</b>
          </template>
          <template v-else>
            ⚡ SSE 实时状态流推送中 (<code>/api/tasks/{{ taskId }}/stream</code>)：当前节点
            <b>{{ currentStep }}</b>
            <span v-if="detailText"> — {{ detailText }}</span>
          </template>
        </span>
      </div>
      <div class="meta-right">
        <span class="pct-num" :class="{ fail: taskStatus === 'failed' }">{{ progress }}%</span>
      </div>
    </div>

    <!-- 渐进进度横条 -->
    <div class="flow-bar-bg">
      <div
        class="flow-bar-fill"
        :class="{ fail: taskStatus === 'failed', done: taskStatus === 'done' }"
        :style="{ width: `${progress}%` }"
      ></div>
    </div>

    <!-- 4 或 7 节点网格（含节点间连接线点亮效果） -->
    <div class="flow-nodes-grid" :style="{ gridTemplateColumns: `repeat(${stepList.length}, 1fr)` }">
      <div
        v-for="(step, idx) in stepList"
        :key="step.code"
        class="fstep-item"
        :class="getNodeVisualState(idx)"
      >
        <!-- 节点间渐进连接线 -->
        <div
          v-if="idx > 0"
          class="node-connector"
          :class="{ lit: getNodeVisualState(idx) !== 'waiting' }"
        ></div>

        <div class="fstep-box">
          <div class="fstep-top">
            <span class="fstep-icon">{{ step.icon }}</span>
            <span class="fstep-label">{{ step.label }}</span>
          </div>
          <div class="fstep-code">{{ step.code }}</div>
          <span class="fstep-badge">{{ getNodeBadgeText(idx) }}</span>
        </div>
      </div>
    </div>

    <!-- Failed 红色错误明细横幅 -->
    <div v-if="taskStatus === 'failed' && errorText" class="flow-error-banner">
      <span class="err-icon">🚨</span>
      <div class="err-content">
        <b>审查执行异常中断：</b>{{ errorText }}
      </div>
    </div>
  </div>
</template>

<style scoped>
.flow-stepper-card {
  padding: 14px 18px;
  margin-bottom: 16px;
}

.stepper-meta-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
  font-size: 12px;
  color: var(--mut);
}

.meta-left {
  display: flex;
  align-items: center;
  gap: 8px;
}

.sse-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--green);
}

.sse-dot.active {
  background: var(--blue);
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.2);
  animation: ssePulse 1.2s infinite;
}

.sse-dot.fail {
  background: var(--red);
}

@keyframes ssePulse {
  0%,
  100% {
    transform: scale(0.9);
    opacity: 0.7;
  }
  50% {
    transform: scale(1.25);
    opacity: 1;
  }
}

.pct-num {
  font-size: 13px;
  font-weight: 800;
  color: var(--blue);
  font-family: Consolas, monospace;
}

.pct-num.fail {
  color: var(--red);
}

.flow-bar-bg {
  height: 6px;
  background: #e2e8f0;
  border-radius: 99px;
  overflow: hidden;
  margin-bottom: 12px;
}

.flow-bar-fill {
  height: 100%;
  background: linear-gradient(90deg, var(--blue), var(--purple));
  transition: width 0.35s ease;
}

.flow-bar-fill.done {
  background: linear-gradient(90deg, var(--blue), var(--green));
}

.flow-bar-fill.fail {
  background: var(--red);
}

.flow-nodes-grid {
  display: grid;
  gap: 10px;
  position: relative;
}

.fstep-item {
  position: relative;
}

.node-connector {
  position: absolute;
  top: 50%;
  left: -10px;
  width: 10px;
  height: 3px;
  background: #e2e8f0;
  transform: translateY(-50%);
  transition: background 0.3s;
}

.node-connector.lit {
  background: var(--blue);
}

.fstep-box {
  background: #ffffff;
  border: 1.5px solid var(--line);
  border-radius: 10px;
  padding: 10px 8px;
  text-align: center;
  transition: all 0.22s ease;
}

.fstep-top {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
}

.fstep-icon {
  font-size: 14px;
}

.fstep-label {
  font-size: 12px;
  font-weight: 800;
  color: var(--navy);
}

.fstep-code {
  font-size: 10px;
  font-family: Consolas, monospace;
  color: var(--mut);
  margin-top: 2px;
}

.fstep-badge {
  display: inline-block;
  margin-top: 6px;
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 9px;
  border-radius: 99px;
  background: #f1f5f9;
  color: var(--mut);
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 完成态节点 */
.fstep-item.done .fstep-box {
  border-color: #93c5fd;
  background: #f8fbff;
}

.fstep-item.done .fstep-badge {
  background: var(--blue);
  color: #ffffff;
}

/* 运行中脉冲呼吸动画节点 */
.fstep-item.running .fstep-box {
  border-color: var(--blue);
  background: var(--blue-soft);
  animation: nodeBreathe 1.6s infinite ease-in-out;
}

.fstep-item.running .fstep-badge {
  background: var(--blue);
  color: #ffffff;
}

@keyframes nodeBreathe {
  0%,
  100% {
    box-shadow: 0 0 0 2px rgba(37, 99, 235, 0.15);
  }
  50% {
    box-shadow: 0 0 0 6px rgba(37, 99, 235, 0.28);
  }
}

/* 失败态红色节点 */
.fstep-item.failed .fstep-box {
  border-color: var(--red);
  background: var(--red-soft);
}

.fstep-item.failed .fstep-label {
  color: var(--red);
}

.fstep-item.failed .fstep-badge {
  background: var(--red);
  color: #ffffff;
}

.flow-error-banner {
  margin-top: 12px;
  padding: 10px 14px;
  background: var(--red-soft);
  border: 1px solid #fecaca;
  border-left: 4px solid var(--red);
  border-radius: 8px;
  color: var(--red);
  font-size: 12.5px;
  display: flex;
  align-items: flex-start;
  gap: 8px;
}
</style>
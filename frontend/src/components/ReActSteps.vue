<script setup lang="ts">
import { ref } from 'vue'
import type { ReActStepItem } from '@/api/types'

defineProps<{
  steps: ReActStepItem[]
  defaultOpen?: boolean
}>()

const isOpen = ref<boolean>(false)
const expandedObsMap = ref<Record<number, boolean>>({})

const ACTION_NAME_MAP: Record<string, string> = {
  search_statutes: '法条检索 (search_statutes)',
  diff_template: '模板比对 (diff_template)',
  calc_exposure: '敞口计算器 (calc_exposure)',
  query_memory: '部门记忆 (query_memory)',
  finish: '最终作答 (finish)',
}

function formatActionLabel(action: string): string {
  return ACTION_NAME_MAP[action] || action
}

function formatActionInput(input?: Record<string, unknown>): string {
  if (!input || Object.keys(input).length === 0) return '{}'
  try {
    return JSON.stringify(input)
  } catch {
    return '{}'
  }
}

function isLongObs(obs?: string): boolean {
  return Boolean(obs && obs.length > 300)
}

function getDisplayObs(stepNo: number, obs?: string): string {
  if (!obs) return ''
  if (!isLongObs(obs) || expandedObsMap.value[stepNo]) {
    return obs
  }
  return `${obs.slice(0, 300)}…`
}

function toggleObs(stepNo: number): void {
  expandedObsMap.value[stepNo] = !expandedObsMap.value[stepNo]
}
</script>

<template>
  <div v-if="steps && steps.length > 0" class="react-trace" :class="{ open: isOpen || defaultOpen }">
    <!-- 紫色系折叠头部 -->
    <div class="react-trace-hd" @click="isOpen = !isOpen">
      <span>查看推理与工具检索过程（{{ steps.length }} 步）</span>
      <span class="arrow-icon">{{ isOpen ? '▲ 收起' : '▼ 展开' }}</span>
    </div>

    <!-- 展开步骤明细 -->
    <div v-show="isOpen" class="react-trace-body">
      <div v-for="s in steps" :key="s.step_no" class="react-step">
        <div class="thought-quote">
          <b>步骤 {{ s.step_no }} · 思考：</b>{{ s.thought || '分析上下文并决策下一步行动' }}
        </div>

        <div class="action-line">
          <span class="st-act">{{ formatActionLabel(s.action) }}</span>
          <span v-if="s.action === 'finish'" class="st-input">分析完成，正文与引用见消息</span>
          <span v-else class="st-input">参数：{{ formatActionInput(s.action_input) }}</span>
        </div>

        <div v-if="s.observation" class="st-obs">
          <div class="obs-text">
            <b>返回结果：</b>{{ getDisplayObs(s.step_no, s.observation) }}
          </div>
          <span
            v-if="isLongObs(s.observation)"
            class="obs-expand-btn"
            @click.stop="toggleObs(s.step_no)"
          >
            {{ expandedObsMap[s.step_no] ? '收起全文 ▲' : `展开全文（共 ${s.observation.length} 字）▼` }}
          </span>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* T59 克制蓝灰系推理过程折叠面板 */
.react-trace {
  margin-top: 10px;
  border: 1px solid #cbd5e1;
  background: #f8fafc;
  border-radius: 9px;
  overflow: hidden;
  font-size: 11.5px;
}

.react-trace-hd {
  padding: 6px 11px;
  background: #f1f5f9;
  color: #334155;
  font-weight: 700;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: space-between;
  user-select: none;
}

.react-trace-hd:hover {
  background: #e2e8f0;
}

.arrow-icon {
  font-size: 11px;
}

.react-trace-body {
  padding: 9px 11px;
  border-top: 1px solid #e2e8f0;
}

.react-step {
  margin-bottom: 9px;
  padding-bottom: 9px;
  border-bottom: 1px dashed #cbd5e1;
}

.react-step:last-child {
  margin-bottom: 0;
  padding-bottom: 0;
  border-bottom: none;
}

.thought-quote {
  background: #eff6ff;
  border-left: 3px solid var(--blue);
  padding: 5px 8px;
  border-radius: 0 5px 5px 0;
  color: #1e3a8a;
  line-height: 1.5;
}

.action-line {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 5px;
}

.st-act {
  display: inline-block;
  background: var(--blue);
  color: #ffffff;
  font-size: 10.5px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 4px;
  font-family: Consolas, monospace;
}

.st-input {
  font-size: 10.5px;
  color: #475569;
  font-family: Consolas, monospace;
  word-break: break-all;
}

.st-obs {
  background: #ffffff;
  border: 1px solid #e2e8f0;
  padding: 6px 9px;
  border-radius: 5px;
  color: #475569;
  margin-top: 5px;
  font-size: 11px;
  font-family: Consolas, monospace;
  white-space: pre-wrap;
  word-break: break-word;
}

.obs-expand-btn {
  display: inline-block;
  margin-top: 4px;
  color: var(--blue);
  font-weight: 700;
  cursor: pointer;
}

.obs-expand-btn:hover {
  text-decoration: underline;
}
</style>
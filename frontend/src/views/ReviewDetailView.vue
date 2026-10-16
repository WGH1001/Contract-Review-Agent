<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { reportsApi, tasksApi } from '@/api'
import type { FindingOut, TaskOut, TaskStatus } from '@/api/types'
import { useAppStore } from '@/stores/app'

import FlowStepper from '@/components/FlowStepper.vue'
import ClauseViewer from '@/components/ClauseViewer.vue'
import RiskCard from '@/components/RiskCard.vue'
import QaDrawer from '@/components/QaDrawer.vue'

const route = useRoute()
const router = useRouter()
const appStore = useAppStore()

const taskId = computed<number>(() => Number(route.params.id) || 1)

const loading = ref<boolean>(true)
const notFound = ref<boolean>(false)
const notFoundDetail = ref<string>('')

const task = ref<TaskOut | null>(null)
const findings = ref<FindingOut[]>([])
const selectedClauseNo = ref<string | null>(null)

// 导出按钮独立 loading 状态
const downloadingDocx = ref<boolean>(false)
const downloadingRedline = ref<boolean>(false)
const downloadingCsv = ref<boolean>(false)

// 右侧滑出式问答抽屉状态
const qaDrawerVisible = ref<boolean>(false)
const qaDrawerRef = ref<InstanceType<typeof QaDrawer> | null>(null)
const clauseViewerRef = ref<InstanceType<typeof ClauseViewer> | null>(null)

// T30 失败任务补救：FlowStepper 重挂载 key + 重试 loading
const flowKey = ref<number>(0)
const retrying = ref<boolean>(false)

const isRunningOrPending = computed<boolean>(() => {
  return task.value?.status === 'pending' || task.value?.status === 'running'
})

function getStatusTagType(status?: TaskStatus): 'info' | 'primary' | 'success' | 'danger' | 'warning' {
  switch (status) {
    case 'pending':
      return 'info'
    case 'running':
      return 'primary'
    case 'confirming':
      return 'warning'
    case 'done':
      return 'success'
    case 'failed':
      return 'danger'
    default:
      return 'info'
  }
}

function getStatusLabel(status?: TaskStatus): string {
  const map: Record<string, string> = {
    pending: '排队中',
    running: '实时审查中',
    confirming: '待复核确认',
    done: '审查完成',
    failed: '审查中断',
  }
  return (status && map[status]) || status || '-'
}

async function loadTaskDetail(showSkeleton = true): Promise<void> {
  if (showSkeleton) {
    loading.value = true
  }
  notFound.value = false
  try {
    const res = await tasksApi.detail(taskId.value)
    task.value = res.task
    appStore.setCurrentTaskContext({
      taskId: res.task.id,
      title: res.task.title,
      fileName: res.task.file_name,
    })
    // 进行中时不渲染半成品 findings，待 SSE finished 后全量展示
    if (res.task.status === 'pending' || res.task.status === 'running') {
      findings.value = []
    } else {
      findings.value = res.findings || []
    }
  } catch (err: unknown) {
    const axiosErr = err as {
      response?: { status?: number; data?: { detail?: string } }
      message?: string
    }
    if (axiosErr?.response?.status === 404) {
      notFound.value = true
      notFoundDetail.value =
        axiosErr?.response?.data?.detail || `未找到 ID 为 #${taskId.value} 的审查任务`
    } else {
      ElMessage.error(axiosErr?.response?.data?.detail || '加载审查任务详情失败')
    }
  } finally {
    loading.value = false
  }
}

// FlowStepper 收到 SSE done/failed 终态帧后回调重拉完整详情
async function handleStreamFinished(): Promise<void> {
  await loadTaskDetail(false)
  if (task.value?.status === 'done') {
    ElMessage.success(`「${task.value.title}」审查完成，已加载全部风险发现与批注预览`)
  }
}

// 接收 RiskCard 误报/确认反馈更新，乐观更新本地状态与三级计数（零闪屏）
function handleFindingUpdated(updated: FindingOut): void {
  const idx = findings.value.findIndex((f) => f.id === updated.id)
  if (idx !== -1) {
    findings.value[idx] = updated
  }
  if (task.value) {
    const activeList = findings.value.filter((f) => f.status !== 'suppressed')
    task.value.high_count = activeList.filter((f) => f.severity === 'high').length
    task.value.medium_count = activeList.filter((f) => f.severity === 'medium').length
    task.value.low_count = activeList.filter((f) => f.severity === 'low').length
  }
}

function handleSelectClause(clauseNo: string | null): void {
  selectedClauseNo.value = clauseNo
  if (clauseNo && clauseViewerRef.value) {
    clauseViewerRef.value.scrollToClause(clauseNo)
  }
}

// 点击风险卡片上的「💬 追问此条款」：自动打开抽屉并发送针对该条款的法务问题
async function handleAskClause(payload: {
  clauseNo: string
  ruleName: string
  message: string
}): Promise<void> {
  qaDrawerVisible.value = true
  await nextTick()
  const q = `针对本合同【${payload.clauseNo}】检出的「${payload.ruleName}」（${payload.message}），依据《民法典》该如何认定并修改？`
  qaDrawerRef.value?.handleSendQuestion(q)
}

async function handleExportDocx(): Promise<void> {
  if (!task.value || downloadingDocx.value) return
  downloadingDocx.value = true
  try {
    const fn = await reportsApi.downloadDocx(task.value.id, task.value.file_name)
    ElMessage.success(`已导出 Word 审查报告：${fn}`)
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '导出 Word 报告失败')
  } finally {
    downloadingDocx.value = false
  }
}

async function handleExportRedline(): Promise<void> {
  if (!task.value || downloadingRedline.value) return
  downloadingRedline.value = true
  try {
    const fn = await reportsApi.downloadRedline(task.value.id, task.value.file_name)
    ElMessage.success(`已导出 Redline 原合同批注副本：${fn}`)
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '导出 Redline 批注副本失败')
  } finally {
    downloadingRedline.value = false
  }
}

async function handleExportCsv(): Promise<void> {
  if (!task.value || downloadingCsv.value) return
  downloadingCsv.value = true
  try {
    const fn = await reportsApi.downloadCsv(task.value.id, task.value.file_name)
    ElMessage.success(`已导出 CSV 风险明细：${fn}`)
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '导出 CSV 明细失败')
  } finally {
    downloadingCsv.value = false
  }
}

// ── T30 失败任务补救：重新扫描 / 删除记录 ────────────────────────

/** 开启 OCR 重新扫描：重试成功后 flowKey++ 强制 FlowStepper 重挂载
 * （重新订阅 SSE），并静默重拉详情渲染 pending 态。 */
async function handleRetryFromDetail(): Promise<void> {
  if (!task.value) return
  retrying.value = true
  try {
    await tasksApi.retry(task.value.id)
    ElMessage.success('已重新入队，扫描件将自动逐页 OCR 识别')
    await loadTaskDetail(false)
    flowKey.value++
  } catch (err: unknown) {
    const detail =
      (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
      (err instanceof Error ? err.message : '重新扫描请求失败')
    ElMessage.error(detail)
  } finally {
    retrying.value = false
  }
}

/** 删除记录：二次确认后删除并返回任务中心。 */
async function handleDeleteFromDetail(): Promise<void> {
  if (!task.value) return
  try {
    await ElMessageBox.confirm(
      `确定删除任务 #${task.value.id}「${task.value.title}」吗？上传的原文件（含 OCR 缓存）将同时清理，此操作不可恢复。`,
      '删除审查记录',
      { confirmButtonText: '确认删除', cancelButtonText: '取消', type: 'warning' },
    )
  } catch {
    return // 用户取消
  }
  try {
    await tasksApi.remove(task.value.id)
    ElMessage.success(`记录 #${task.value.id} 已删除`)
    router.push('/tasks')
  } catch (err: unknown) {
    const detail =
      (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
      (err instanceof Error ? err.message : '删除请求失败')
    ElMessage.error(detail)
  }
}

watch(
  () => route.params.id,
  () => {
    selectedClauseNo.value = null
    loadTaskDetail(true)
  },
)

onMounted(() => {
  loadTaskDetail(true)
})
</script>

<template>
  <div class="page-container">
    <!-- 404 任务不存在友好页面 -->
    <div v-if="notFound" class="cra-card not-found-box">
      <el-empty :description="notFoundDetail || '未找到对应的审查任务'">
        <el-button type="primary" @click="router.push('/tasks')">
          ← 返回审查任务中心
        </el-button>
      </el-empty>
    </div>

    <!-- 初次加载骨架 -->
    <div v-else-if="loading && !task" class="cra-card">
      <el-skeleton :rows="10" animated />
    </div>

    <!-- 审查详情工作台主体 -->
    <template v-else-if="task">
      <!-- 顶部工作台标题与三格式导出 + 右上常驻追问按钮 -->
      <div class="page-hd">
        <div>
          <div class="top-badges-row">
            <el-button size="small" @click="router.push('/tasks')">
              ← 返回任务中心
            </el-button>
            <el-tag :type="getStatusTagType(task.status)" size="small" effect="dark">
              {{ getStatusLabel(task.status) }}
            </el-tag>
            <span class="mode-pill" :class="task.mode">
              {{ task.mode === 'llm' ? '🧠 规则 + GLM 语义双引擎' : '⚡ 纯确定性规则引擎' }}
            </span>
            <span v-if="task.contract_type" class="type-pill">
              📂 {{ task.contract_type }}
            </span>
          </div>

          <h1 class="detail-title">{{ task.title || task.file_name }}</h1>
          <div class="sub">
            任务 ID: <code>#{{ task.id }}</code> · 原始文件：{{ task.file_name }} ·
            {{ task.pages || '-' }} 页 / {{ task.chars || '-' }} 字符 · 耗时
            {{ task.elapsed_sec != null ? `${task.elapsed_sec}s` : '-' }} · 成本 ¥{{
              Number(task.cost || 0).toFixed(4)
            }}
          </div>
        </div>

        <div class="action-btn-group">
          <el-button
            :loading="downloadingDocx"
            :disabled="isRunningOrPending"
            @click="handleExportDocx"
          >
            ⬇ 审查报告 docx
          </el-button>
          <el-button
            type="primary"
            plain
            :loading="downloadingRedline"
            :disabled="isRunningOrPending"
            @click="handleExportRedline"
          >
            📝 Redline 批注副本
          </el-button>
          <el-button
            :loading="downloadingCsv"
            :disabled="isRunningOrPending"
            @click="handleExportCsv"
          >
            ⬇ CSV 明细
          </el-button>

          <!-- ★ E1 右上常驻主按钮：针对本合同追问 AI 法务 -->
          <el-button
            color="#7c3aed"
            class="qa-cta-btn"
            @click="qaDrawerVisible = true"
          >
            🤖 针对本合同追问 AI 法务
          </el-button>
        </div>
      </div>

      <!-- SSE 实时驱动 4/7 节点进度条（flowKey：retry 后 ++ 强制重挂载重新订阅） -->
      <FlowStepper
        :key="flowKey"
        :task-id="task.id"
        :mode="task.mode"
        :initial-status="task.status"
        :initial-step="task.current_step"
        :initial-error="task.error_msg"
        :initial-elapsed-sec="task.elapsed_sec"
        @finished="handleStreamFinished"
      />

      <!-- T30 失败任务补救操作条 -->
      <div v-if="task.status === 'failed'" class="cra-card failed-action-bar">
        <span class="failed-hint">
          💡 该记录审查中断。可开启 <b>OCR 重新扫描</b>（扫描件/图片型 PDF 将自动逐页识别并缓存），
          或删除记录后重新上传。
        </span>
        <div class="failed-actions">
          <el-button type="warning" :loading="retrying" @click="handleRetryFromDetail">
            🔄 开启 OCR 重新扫描
          </el-button>
          <el-button type="danger" plain @click="handleDeleteFromDetail">🗑️ 删除记录</el-button>
        </div>
      </div>

      <!-- 审查进行中引导骨架区（done 前展示） -->
      <div v-if="isRunningOrPending" class="cra-card running-guide-card">
        <div class="guide-hd">
          ⏳ <b>审查进行中，完成后此处将实时展示合同原文 Redline 批注气泡与风险明细…</b>
        </div>
        <el-skeleton :rows="6" animated />
      </div>

      <!-- 左右分屏主工作台：左 ClauseViewer (40%) + 右 RiskCard 列表 (60%) -->
      <div v-else class="workbench-split">
        <div class="left-col">
          <ClauseViewer
            ref="clauseViewerRef"
            :findings="findings"
            :selected-clause-no="selectedClauseNo"
            :contract-name="task.file_name"
            @select-clause="handleSelectClause"
          />
        </div>

        <div class="right-col">
          <RiskCard
            :task-id="task.id"
            :findings="findings"
            :selected-clause-no="selectedClauseNo"
            @finding-updated="handleFindingUpdated"
            @select-clause="handleSelectClause"
            @ask-clause="handleAskClause"
          />
        </div>
      </div>

      <!-- ★ E1 右侧滑出式问答抽屉 -->
      <QaDrawer
        ref="qaDrawerRef"
        v-model:visible="qaDrawerVisible"
        :task-id="task.id"
        :contract-title="task.title || task.file_name"
      />
    </template>
  </div>
</template>

<style scoped>
.not-found-box {
  padding: 48px 20px;
}

.top-badges-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
  flex-wrap: wrap;
}

.detail-title {
  margin-top: 2px;
}

.mode-pill,
.type-pill {
  font-size: 11px;
  padding: 2px 10px;
  border-radius: 99px;
  font-weight: 700;
}

.mode-pill.llm {
  background: var(--purple-soft);
  color: var(--purple);
}

.mode-pill.rules {
  background: var(--blue-soft);
  color: var(--blue);
}

.type-pill {
  background: #f1f5f9;
  color: var(--txt-sec);
}

.action-btn-group {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.qa-cta-btn {
  font-weight: 700;
  box-shadow: 0 4px 12px rgba(124, 58, 237, 0.28);
}

.running-guide-card {
  padding: 24px;
}

/* T30 失败任务补救操作条 */
.failed-action-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 16px 24px;
  border-left: 3px solid var(--warn, #d97706);
}
.failed-hint {
  font-size: 13.5px;
  color: var(--txt-sec);
  line-height: 1.6;
}
.failed-hint b {
  color: var(--warn, #d97706);
}
.failed-actions {
  display: flex;
  gap: 10px;
  flex-shrink: 0;
}
@media (max-width: 768px) {
  .failed-action-bar {
    flex-direction: column;
    align-items: stretch;
  }
}

.guide-hd {
  font-size: 13.5px;
  color: var(--blue);
  margin-bottom: 16px;
}

/* 主体左右分屏：左 40% / 右 60%，窄屏纵向堆叠 */
.workbench-split {
  display: grid;
  grid-template-columns: 4fr 6fr;
  gap: 16px;
  align-items: start;
}

@media (max-width: 1024px) {
  .workbench-split {
    grid-template-columns: 1fr;
  }
}
</style>
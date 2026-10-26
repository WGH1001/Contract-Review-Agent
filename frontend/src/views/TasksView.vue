<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import type { UploadFile, UploadFiles } from 'element-plus'

import { tasksApi } from '@/api'
import type { TaskMode, TaskOut, TaskStatus } from '@/api/types'
import { TENANT_OPTIONS, useAuthStore } from '@/stores/auth'
import { useAppStore } from '@/stores/app'

const router = useRouter()
const authStore = useAuthStore()
const appStore = useAppStore()

// 列表查询与分页状态
const scopeMode = ref<'current' | 'all'>('current')
const statusFilter = ref<string>('')
const formatFilter = ref<string>('')
const keyword = ref<string>('')
const currentPage = ref<number>(1)
const pageSize = ref<number>(10)
const total = ref<number>(0)
// T30 失败任务重试 / 删除记录
const retryLoadingId = ref<number | null>(null)
const tasks = ref<TaskOut[]>([])
const loading = ref<boolean>(false)

const ALLOWED_UPLOAD_EXTS = ['.docx', '.pdf', '.txt', '.md', '.png', '.jpg', '.jpeg']

function getFileExt(fileName?: string | null): string {
  const name = (fileName || '').trim().toLowerCase()
  return name.includes('.') ? name.slice(name.lastIndexOf('.')) : ''
}

function getFileFormatBadge(fileName?: string | null): { label: string; cls: string } {
  const ext = getFileExt(fileName)
  if (ext === '.docx') return { label: 'DOCX', cls: 'fmt-docx' }
  if (ext === '.pdf') return { label: 'PDF/OCR', cls: 'fmt-pdf' }
  if (ext === '.md') return { label: 'MD', cls: 'fmt-txt' }
  if (ext === '.txt') return { label: 'TXT', cls: 'fmt-txt' }
  if (ext === '.png' || ext === '.jpg' || ext === '.jpeg') return { label: '图片OCR', cls: 'fmt-img' }
  return { label: 'FILE', cls: 'fmt-txt' }
}

const displayedTasks = computed<TaskOut[]>(() => {
  if (!formatFilter.value) return tasks.value
  return tasks.value.filter((t) => {
    const ext = getFileExt(t.file_name || t.title)
    if (formatFilter.value === 'docx') return ext === '.docx'
    if (formatFilter.value === 'pdf') return ext === '.pdf'
    if (formatFilter.value === 'txt') return ext === '.txt' || ext === '.md'
    if (formatFilter.value === 'image') return ext === '.png' || ext === '.jpg' || ext === '.jpeg'
    return true
  })
})

// 新建审查弹窗状态
const createDialogVisible = ref<boolean>(false)
const uploadMode = ref<TaskMode>('rules')
const selectedFiles = ref<UploadFile[]>([])
const submitting = ref<boolean>(false)

// 3s 队列状态轮询定时器
let pollTimer: number | null = null

const STEP_LABELS: Record<string, { label: string; pct: number }> = {
  PREPROCESS: { label: '① 公告噪音清洗', pct: 14 },
  PARSE: { label: '② 文档解析提取', pct: 28 },
  SPLIT: { label: '③ 条款结构切分', pct: 42 },
  LLM_EXTRACT: { label: '④ 全局背景提取', pct: 57 },
  RULE_CHECK: { label: '⑤ 红线规则审查', pct: 71 },
  LLM_SEMANTIC: { label: '⑥ AI 语义深审', pct: 85 },
  REPORT: { label: '⑦ 生成报告汇总', pct: 100 },
}

const hasActiveTasks = computed<boolean>(() => {
  return tasks.value.some((t) => t.status === 'pending' || t.status === 'running')
})

function getTenantName(tid: number): string {
  const found = TENANT_OPTIONS.find((t) => t.id === tid)
  return found ? found.name : `部门#${tid}`
}

function getStatusTagType(status: TaskStatus): 'info' | 'primary' | 'success' | 'danger' | 'warning' {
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

function getStatusText(status: TaskStatus): string {
  const map: Record<string, string> = {
    pending: '排队中 (pending)',
    running: '审查中 (running)',
    confirming: '待确认 (confirming)',
    done: '已完成 (done)',
    failed: '失败 (failed)',
  }
  return map[status] || status
}

function getStepDisplay(task: TaskOut): { text: string; progress: number } {
  if (task.status === 'done') {
    return { text: '✓ 全部节点完成 (REPORT)', progress: 100 }
  }
  if (task.status === 'failed') {
    const stepCode = task.current_step || 'PARSE'
    const stepName = STEP_LABELS[stepCode]?.label || stepCode
    return { text: `✕ 中断于 ${stepName}`, progress: STEP_LABELS[stepCode]?.pct || 20 }
  }
  if (task.status === 'pending') {
    return { text: '⏳ 队列等待调度…', progress: 8 }
  }
  const code = task.current_step || 'PARSE'
  const info = STEP_LABELS[code] || { label: code, pct: 35 }
  return { text: `⚡ ${info.label}`, progress: info.pct }
}

function formatIsoTime(iso?: string | null): string {
  if (!iso) return '-'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) {
    return iso.slice(5, 16).replace('T', ' ')
  }
  const mm = String(d.getMonth() + 1).padStart(2, '0')
  const dd = String(d.getDate()).padStart(2, '0')
  const hh = String(d.getHours()).padStart(2, '0')
  const mi = String(d.getMinutes()).padStart(2, '0')
  return `${mm}-${dd} ${hh}:${mi}`
}

async function fetchTasks(silent = false): Promise<void> {
  if (!silent) {
    loading.value = true
  }
  try {
    const res = await tasksApi.list({
      tenant_id: scopeMode.value === 'current' ? authStore.tenantId : undefined,
      status: statusFilter.value || undefined,
      keyword: keyword.value.trim() || undefined,
      page: currentPage.value,
      page_size: pageSize.value,
    })
    total.value = res.total
    tasks.value = res.items || []
    syncPollingState()
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    const detail = axiosErr?.response?.data?.detail || axiosErr?.message || '获取审查任务列表失败'
    if (!silent) {
      ElMessage.error(detail)
    }
  } finally {
    if (!silent) {
      loading.value = false
    }
  }
}

function syncPollingState(): void {
  if (hasActiveTasks.value) {
    if (pollTimer === null) {
      pollTimer = window.setInterval(() => {
        fetchTasks(true)
      }, 3000)
    }
  } else if (pollTimer !== null) {
    window.clearInterval(pollTimer)
    pollTimer = null
  }
}

function handleSearch(): void {
  currentPage.value = 1
  fetchTasks()
}

function handlePageChange(page: number): void {
  currentPage.value = page
  fetchTasks()
}

function handleSizeChange(size: number): void {
  pageSize.value = size
  currentPage.value = 1
  fetchTasks()
}

function handleRowClick(row: TaskOut): void {
  appStore.setCurrentTaskContext({
    taskId: row.id,
    title: row.title,
    fileName: row.file_name,
  })
  router.push(`/tasks/${row.id}`)
}

// ── T30 失败任务重试 / 删除记录 ──────────────────────────────────

/** 重新扫描：failed 任务重置 pending 重新入队。
 * T29 后 parser 对扫描件 PDF 自动 OCR，重试即自动走 OCR 兜底，
 * 无需显式开关。 */
async function handleRetry(row: TaskOut): Promise<void> {
  retryLoadingId.value = row.id
  try {
    await tasksApi.retry(row.id)
    ElMessage.success(`任务 #${row.id} 已重新入队，将自动启用 OCR 扫描件兜底`)
    await fetchTasks(true)
  } catch (err: unknown) {
    const detail =
      (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
      (err instanceof Error ? err.message : '重新扫描请求失败')
    ElMessage.error(detail)
  } finally {
    retryLoadingId.value = null
  }
}

/** 删除任务记录（仅终态可删）：二次确认后删除并刷新列表。 */
async function handleDeleteTask(row: TaskOut): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确定删除任务 #${row.id}「${row.title}」吗？` +
        (row.status === 'done' ? '该任务的风险发现明细将一并删除。' : '') +
        '上传的原文件（含 OCR 缓存）将同时清理，此操作不可恢复。',
      '删除审查记录',
      { confirmButtonText: '确认删除', cancelButtonText: '取消', type: 'warning' },
    )
  } catch {
    return // 用户取消
  }
  try {
    const res = await tasksApi.remove(row.id)
    ElMessage.success(
      res.removed_files.length > 0
        ? `记录已删除，已清理文件：${res.removed_files.join('、')}`
        : `记录 #${row.id} 已删除`,
    )
    await fetchTasks(true)
  } catch (err: unknown) {
    const detail =
      (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
      (err instanceof Error ? err.message : '删除请求失败')
    ElMessage.error(detail)
  }
}

// 上传文件变更与扩展名拦截校验（允许 .docx / .pdf / .txt / .md / .png / .jpg / .jpeg）
function handleFileChange(uploadFile: UploadFile, uploadFiles: UploadFiles): void {
  const name = uploadFile.name || ''
  const ext = name.includes('.') ? name.slice(name.lastIndexOf('.')).toLowerCase() : ''
  if (!ALLOWED_UPLOAD_EXTS.includes(ext)) {
    ElMessage.warning(
      `不支持的文件格式「${name}」，仅支持上传 .docx / .pdf / .txt / .md / .png / .jpg 格式合同`,
    )
    const idx = uploadFiles.indexOf(uploadFile)
    if (idx !== -1) {
      uploadFiles.splice(idx, 1)
    }
  }
  selectedFiles.value = [...uploadFiles]
}

function handleFileRemove(_uploadFile: UploadFile, uploadFiles: UploadFiles): void {
  selectedFiles.value = [...uploadFiles]
}

function openCreateDialog(): void {
  selectedFiles.value = []
  uploadMode.value = 'rules'
  createDialogVisible.value = true
}

async function submitNewTasks(): Promise<void> {
  if (selectedFiles.value.length === 0) {
    ElMessage.warning('请先选择至少一份待审合同文件')
    return
  }

  const formData = new FormData()
  for (const item of selectedFiles.value) {
    if (item.raw) {
      formData.append('files', item.raw, item.name)
    }
  }
  formData.append('mode', uploadMode.value)
  formData.append('tenant_id', String(authStore.tenantId))
  // creator_id 由后端从 Bearer token 解析（creator_id 是 users.id 外键，
  // 前端曾错传 tenant_id 导致 FK 约束失败，故不再上传该字段）

  submitting.value = true
  try {
    const created = await tasksApi.create(formData)
    createDialogVisible.value = false
    selectedFiles.value = []
    ElMessage.success(
      `成功创建并入队 ${created.length} 个审查任务，已启动实时状态追踪，可点击任务查看实时进度`,
    )
    currentPage.value = 1
    await fetchTasks()
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    const detail =
      axiosErr?.response?.data?.detail || axiosErr?.message || '上传创建审查任务失败'
    ElMessage.error(String(detail))
  } finally {
    submitting.value = false
  }
}

watch(
  () => [authStore.tenantId, scopeMode.value],
  () => {
    currentPage.value = 1
    fetchTasks()
  },
)

onMounted(() => {
  fetchTasks()
})

onUnmounted(() => {
  if (pollTimer !== null) {
    window.clearInterval(pollTimer)
    pollTimer = null
  }
})
</script>

<template>
  <div class="page-container">
    <!-- 顶部标题栏 -->
    <div class="page-hd">
      <div>
        <h1>📋 审查任务中心</h1>
        <div class="sub">
          异步线程池队列调度（TaskWorker）· 在途任务每 3 秒自动刷新进度 · 点击任意任务行进入左右分屏审查详情
        </div>
      </div>

      <div class="hd-btns">
        <span v-if="hasActiveTasks" class="polling-indicator">
          <span class="pulse-dot"></span> 队列活跃任务自动同步中 (3s)
        </span>
        <el-button type="primary" size="default" @click="openCreateDialog">
          ＋ 新建审查任务
        </el-button>
      </div>
    </div>

    <!-- 筛选与搜索工具条 -->
    <div class="cra-card filter-toolbar">
      <el-radio-group v-model="scopeMode" size="default">
        <el-radio-button value="current">当前部门 ({{ authStore.tenantName }})</el-radio-button>
        <el-radio-button value="all">全部部门</el-radio-button>
      </el-radio-group>

      <el-select
        v-model="statusFilter"
        placeholder="全部任务状态"
        clearable
        style="width: 165px"
        @change="handleSearch"
      >
        <el-option label="全部状态" value="" />
        <el-option label="排队中 (pending)" value="pending" />
        <el-option label="审查中 (running)" value="running" />
        <el-option label="已完成 (done)" value="done" />
        <el-option label="失败 (failed)" value="failed" />
      </el-select>

      <el-select
        v-model="formatFilter"
        placeholder="全部文档格式"
        clearable
        style="width: 175px"
      >
        <el-option label="全部文档格式" value="" />
        <el-option label="Word 合同 (.docx)" value="docx" />
        <el-option label="PDF / 扫描件 (.pdf)" value="pdf" />
        <el-option label="纯文本 (.txt / .md)" value="txt" />
        <el-option label="拍照图片 (.png / .jpg)" value="image" />
      </el-select>

      <el-input
        v-model="keyword"
        placeholder="🔍 搜索任务标题或合同文件名（按回车搜索）…"
        clearable
        style="flex: 1; min-width: 220px"
        @keyup.enter="handleSearch"
        @clear="handleSearch"
      />

      <el-button type="primary" plain @click="handleSearch">搜索</el-button>
      <el-button :loading="loading" @click="fetchTasks()">🔄 刷新列表</el-button>
    </div>

    <!-- 任务台账表格 -->
    <div class="cra-card table-card">
      <el-table
        v-loading="loading"
        :data="displayedTasks"
        stripe
        row-class-name="clickable-row"
        style="width: 100%"
        @row-click="handleRowClick"
      >
        <!-- 展开行：展示失败任务的 error_msg 人话原因或文件路径详情 -->
        <el-table-column type="expand">
          <template #default="{ row }">
            <div class="expand-detail-box">
              <div v-if="row.status === 'failed'" class="error-banner">
                <b>⚠️ 审查异常中断原因（error_msg）：</b>
                <span>{{ row.error_msg || '未知解析或执行错误，请检查合同文件是否损坏或为纯图片扫描件' }}</span>
              </div>
              <div class="meta-line">
                <span><b>原始文件名：</b>{{ row.file_name }}</span>
                <span><b>服务端存储路径：</b><code>{{ row.file_path }}</code></span>
                <span><b>文档规模：</b>{{ row.pages || '-' }} 页 / {{ row.chars || '-' }} 字符</span>
              </div>
            </div>
          </template>
        </el-table-column>

        <el-table-column prop="id" label="ID" width="68">
          <template #default="{ row }">
            <span class="mono-id">#{{ row.id }}</span>
          </template>
        </el-table-column>

        <el-table-column label="任务名称 / 文件名" min-width="240">
          <template #default="{ row }">
            <div class="task-title-cell">
              <span class="main-title">{{ row.title }}</span>
              <span class="sub-filename">
                <span class="fmt-badge" :class="getFileFormatBadge(row.file_name).cls">
                  {{ getFileFormatBadge(row.file_name).label }}
                </span>
                {{ row.file_name }}
              </span>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="模式" width="125">
          <template #default="{ row }">
            <span class="mode-tag" :class="row.mode">
              {{ row.mode === 'llm' ? '规则 + AI 语义' : '纯规则 (秒级)' }}
            </span>
          </template>
        </el-table-column>

        <el-table-column label="所属部门" width="100">
          <template #default="{ row }">
            <el-tag size="small" effect="plain">{{ getTenantName(row.tenant_id) }}</el-tag>
          </template>
        </el-table-column>

        <el-table-column label="状态" width="140">
          <template #default="{ row }">
            <el-tag :type="getStatusTagType(row.status)" size="small" effect="light">
              {{ getStatusText(row.status) }}
            </el-tag>
          </template>
        </el-table-column>

        <el-table-column label="当前节点与进度" min-width="195">
          <template #default="{ row }">
            <div class="step-progress-cell">
              <div class="step-text">{{ getStepDisplay(row).text }}</div>
              <el-progress
                v-if="row.status === 'running' || row.status === 'pending'"
                :percentage="getStepDisplay(row).progress"
                :stroke-width="6"
                status="primary"
              />
            </div>
          </template>
        </el-table-column>

        <el-table-column label="风险 (高/中/低)" width="165">
          <template #default="{ row }">
            <div v-if="row.status === 'done'" class="risk-pills">
              <span class="tag-pill high">{{ row.high_count }}高</span>
              <span class="tag-pill medium">{{ row.medium_count }}中</span>
              <span class="tag-pill low">{{ row.low_count }}低</span>
            </div>
            <span v-else class="muted-dash">-</span>
          </template>
        </el-table-column>

        <el-table-column label="成本 / 耗时" width="135">
          <template #default="{ row }">
            <div class="mono-meta">
              <div>¥{{ Number(row.cost || 0).toFixed(4) }}</div>
              <div class="elapsed-sub">
                {{ row.elapsed_sec != null ? `${row.elapsed_sec}s` : '-' }}
              </div>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="创建时间" width="115">
          <template #default="{ row }">
            <span class="time-cell">{{ formatIsoTime(row.created_at) }}</span>
          </template>
        </el-table-column>

        <el-table-column label="操作" width="168" fixed="right">
          <template #default="{ row }">
            <div class="op-cell">
              <el-button size="small" type="primary" link @click.stop="handleRowClick(row)">
                详情 →
              </el-button>
              <!-- T30：failed 行显示重新扫描（parser 自动 OCR 兜底） -->
              <el-button
                v-if="row.status === 'failed'"
                size="small"
                type="warning"
                link
                :loading="retryLoadingId === row.id"
                @click.stop="handleRetry(row)"
              >
                🔄 重新扫描
              </el-button>
              <!-- T30：终态行（done/failed）显示删除记录 -->
              <el-button
                v-if="row.status === 'done' || row.status === 'failed'"
                size="small"
                type="danger"
                link
                @click.stop="handleDeleteTask(row)"
              >
                🗑️ 删除
              </el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>

      <div class="pagination-bar">
        <el-pagination
          v-model:current-page="currentPage"
          v-model:page-size="pageSize"
          :page-sizes="[10, 20, 50]"
          :total="total"
          layout="total, sizes, prev, pager, next"
          @current-change="handlePageChange"
          @size-change="handleSizeChange"
        />
      </div>
    </div>

    <!-- 新建审查任务弹窗 -->
    <el-dialog
      v-model="createDialogVisible"
      title="＋ 新建合同风险审查任务"
      width="540px"
      destroy-on-close
    >
      <div class="dialog-body">
        <div class="field-block">
          <div class="field-label">
            1. 上传待审合同文件（支持 .docx / 文本与扫描件 .pdf / .txt / .md / 合同图片 .png·.jpg）
          </div>
          <el-upload
            drag
            multiple
            :auto-upload="false"
            :file-list="selectedFiles"
            accept=".docx,.pdf,.txt,.md,.png,.jpg,.jpeg"
            :on-change="handleFileChange"
            :on-remove="handleFileRemove"
          >
            <div class="upload-inner">
              <div class="upload-icon">📄</div>
              <div class="upload-title">
                将 .docx / .pdf / .txt / .md / .png / .jpg 合同拖到此处，或 <em>点击选择文件</em>
              </div>
              <div class="upload-tip">
                内置扫描件 PDF 与拍照图片离线 OCR 识别 (T29/T46) · 自动剥离公告头尾噪音 (T14) · 支持批量并发入队
              </div>
            </div>
          </el-upload>
        </div>

        <div class="field-block">
          <div class="field-label">2. 选择审查引擎模式</div>
          <el-radio-group v-model="uploadMode" class="mode-radio-group">
            <el-radio value="rules" border>
              <b>⚡ 纯规则引擎模式 (rules)</b> — 15 条确定性红线，0 Token 消耗，秒级出报告
            </el-radio>
            <el-radio value="llm" border>
              <b>🧠 规则 + GLM 深度语义审查 (llm)</b> — 含跨条款关联推理与原文逐字溯源（约数十秒）
            </el-radio>
          </el-radio-group>
        </div>

        <div class="tenant-notice">
          🏢 任务将归属至当前部门：<b>{{ authStore.tenantName }}（{{ authStore.tenantCode }}）</b>，自动应用该部门专属红线阈值与误报抑制记忆。
        </div>
      </div>

      <template #footer>
        <el-button @click="createDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submitNewTasks">
          立即提交并入队审查 ({{ selectedFiles.length }} 份)
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.hd-btns {
  display: flex;
  align-items: center;
  gap: 12px;
}

.polling-indicator {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-weight: 700;
  color: var(--blue);
  background: var(--blue-soft);
  border: 1px solid #bfdbfe;
  padding: 5px 12px;
  border-radius: 99px;
}

.pulse-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--blue);
  animation: craPulse 1.2s infinite ease-in-out;
}

@keyframes craPulse {
  0%,
  100% {
    transform: scale(0.9);
    opacity: 0.6;
  }
  50% {
    transform: scale(1.3);
    opacity: 1;
  }
}

.filter-toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding: 14px 18px;
}

.table-card {
  padding: 10px 18px 18px;
}

:deep(.clickable-row) {
  cursor: pointer;
}

.expand-detail-box {
  padding: 10px 18px;
  background: #f8fafc;
  border-radius: 8px;
  font-size: 12.5px;
}

.error-banner {
  background: var(--red-soft);
  color: var(--red);
  border: 1px solid #fecaca;
  padding: 8px 12px;
  border-radius: 6px;
  margin-bottom: 8px;
}

.meta-line {
  display: flex;
  gap: 24px;
  flex-wrap: wrap;
  color: var(--txt-sec);
}

.mono-id {
  font-family: Consolas, monospace;
  color: var(--mut);
  font-weight: 700;
}

.task-title-cell {
  display: flex;
  flex-direction: column;
}

.main-title {
  font-weight: 700;
  color: var(--navy);
}

.sub-filename {
  font-size: 11.5px;
  color: var(--mut);
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin-top: 2px;
}

.fmt-badge {
  font-size: 10px;
  font-weight: 800;
  padding: 0 6px;
  border-radius: 4px;
  font-family: Consolas, monospace;
  line-height: 1.5;
}

.fmt-badge.fmt-docx {
  background: var(--blue-soft);
  color: var(--blue);
}

.fmt-badge.fmt-pdf {
  background: var(--red-soft);
  color: var(--red);
}

.fmt-badge.fmt-txt {
  background: #f1f5f9;
  color: var(--txt-sec);
}

.fmt-badge.fmt-img {
  background: var(--amber-soft);
  color: var(--amber);
}

.mode-tag {
  display: inline-block;
  font-size: 11px;
  padding: 2px 9px;
  border-radius: 99px;
  font-weight: 700;
}

.mode-tag.llm {
  background: var(--purple-soft);
  color: var(--purple);
}

.mode-tag.rules {
  background: var(--blue-soft);
  color: var(--blue);
}

.step-progress-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.step-text {
  font-size: 12px;
  font-weight: 600;
  color: var(--txt-sec);
}

.risk-pills {
  display: flex;
  gap: 4px;
}

.muted-dash {
  color: var(--mut);
}

.mono-meta {
  font-family: Consolas, monospace;
  font-size: 12px;
  line-height: 1.35;
}

.elapsed-sub {
  color: var(--mut);
  font-size: 11px;
}

.time-cell {
  font-family: Consolas, monospace;
  font-size: 12px;
  color: var(--txt-sec);
}

/* T30 操作列：按钮纵向排布避免溢出 */
.op-cell {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
}
.op-cell .el-button + .el-button {
  margin-left: 0;
}

.pagination-bar {
  margin-top: 16px;
  display: flex;
  justify-content: flex-end;
}

.dialog-body {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.field-label {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--navy);
  margin-bottom: 8px;
}

.upload-inner {
  padding: 10px 0;
}

.upload-icon {
  font-size: 32px;
  margin-bottom: 6px;
}

.upload-title {
  font-size: 13.5px;
  color: var(--txt);
}

.upload-title em {
  color: var(--blue);
  font-style: normal;
  font-weight: 700;
}

.upload-tip {
  font-size: 11.5px;
  color: var(--mut);
  margin-top: 4px;
}

.mode-radio-group {
  display: flex;
  flex-direction: column;
  gap: 10px;
  align-items: stretch;
}

.mode-radio-group :deep(.el-radio) {
  margin-right: 0;
  height: auto;
  padding: 10px 14px;
}

.tenant-notice {
  background: var(--blue-soft);
  border: 1px solid #bfdbfe;
  color: #1e40af;
  padding: 9px 12px;
  border-radius: 8px;
  font-size: 12px;
}
</style>
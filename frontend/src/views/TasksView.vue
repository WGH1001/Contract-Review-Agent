<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { UploadFilled } from '@element-plus/icons-vue'
import type { UploadFile, UploadFiles } from 'element-plus'

import { projectsApi, tasksApi } from '@/api'
import type {
  BusinessScene,
  OurSideRole,
  ProjectBizStatus,
  ProjectOut,
  ResolveStanceResponse,
  TaskMode,
  TaskOut,
  TaskStatus,
  TaskSummaryOut,
} from '@/api/types'
import { useAuthStore } from '@/stores/auth'
import { useAppStore } from '@/stores/app'
import { useTaskNotificationsStore } from '@/stores/taskNotifications'
import { BUSINESS_SCENE_OPTIONS, formatBusinessSceneLabel } from '@/utils/domainClassifier'

const router = useRouter()
const authStore = useAuthStore()
const appStore = useAppStore()
const notificationStore = useTaskNotificationsStore()

// T80 视图模式切换：默认按合同主任务聚合，保留全部扫描流水视图方便排查
const viewMode = ref<'projects' | 'tasks'>('projects')

// 列表查询与分页状态
const scopeMode = ref<'current' | 'all'>('current')
const bizStatusFilter = ref<string>('')
const statusFilter = ref<string>('')
const formatFilter = ref<string>('')
const keyword = ref<string>('')
const currentPage = ref<number>(1)
const pageSize = ref<number>(10)
const total = ref<number>(0)
// T30 失败任务重试 / 删除记录
const retryLoadingId = ref<number | null>(null)
// T75 运行中任务中断
const cancelingId = ref<number | null>(null)
// T76 重新审查（基于原文件新建任务，保留原结果）
const recheckLoadingId = ref<number | null>(null)
// T80 主任务操作状态
const finalLoadingId = ref<number | null>(null)
const bizToggleLoadingId = ref<number | null>(null)
const deleteProjectLoadingId = ref<number | null>(null)
// 展开行内双版本快速对比选择：{ [projectId]: { baseId?: number, targetId?: number } }
const projectDiffPick = ref<Record<number, { baseId?: number; targetId?: number }>>({})
// 窄屏（<1360px）隐藏 ID 列，避免任务台账横向溢出
const isNarrow = ref<boolean>(typeof window !== 'undefined' && window.innerWidth < 1360)
const projects = ref<ProjectOut[]>([])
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

// 新建审查弹窗状态（T80 支持「新建合同主任务」与「追加为已有合同的新版本」双模式）
const createDialogVisible = ref<boolean>(false)
const createMode = ref<'new' | 'append'>('new')
const appendProjectId = ref<number | undefined>(undefined)
const appendProjectOptions = ref<ProjectOut[]>([])
const loadingAppendProjects = ref<boolean>(false)
const uploadProjectTitle = ref<string>('')
const uploadCustomerName = ref<string>('')
const uploadSalesOwner = ref<string>('')
const uploadSignerName = ref<string>('')
const uploadVersionLabel = ref<string>('')
const uploadVersionNote = ref<string>('')
const uploadMode = ref<TaskMode>('rules')
const uploadOurSide = ref<OurSideRole>('')
const uploadBusinessRole = ref<string>('')
const uploadStanceInput = ref<string>('')
const resolvingStance = ref<boolean>(false)
const stanceResolution = ref<ResolveStanceResponse | null>(null)
const stanceConfirmed = ref<boolean>(false)
const uploadBusinessScene = ref<BusinessScene>('general')
const selectedFiles = ref<UploadFile[]>([])
const submitting = ref<boolean>(false)

// T80 编辑主任务业务归属与闭环状态弹窗
const editProjectDialogVisible = ref<boolean>(false)
const editingProjectId = ref<number | null>(null)
const editProjectTitle = ref<string>('')
const editCustomerName = ref<string>('')
const editSalesOwner = ref<string>('')
const editSignerName = ref<string>('')
const editBizStatus = ref<ProjectBizStatus>('in_review')
const editProjectRemark = ref<string>('')
const savingProjectMeta = ref<boolean>(false)

/** T80：基于 /api/tasks/resolve-stance 返回的 parties（0 Token）推导合同对方主体名，供一键预填 */
const suggestedCounterpartyName = computed<string>(() => {
  const res = stanceResolution.value
  const parties = res?.parties || {}
  const entries = Object.entries(parties).filter(([, name]) => Boolean((name || '').trim()))
  if (entries.length === 0) return ''
  const ourRole = uploadOurSide.value || res?.our_party_role || ''
  if (ourRole === '甲方' && parties['乙方']?.trim()) return parties['乙方'].trim()
  if (ourRole === '乙方' && parties['甲方']?.trim()) return parties['甲方'].trim()
  const ourComp = (res?.company_name || '').trim()
  const other = entries.find(([, name]) => name.trim() !== ourComp)
  return other ? other[1].trim() : ''
})

function applyCounterpartySuggestion(): void {
  const name = suggestedCounterpartyName.value
  if (!name) return
  uploadCustomerName.value = name
  if (!uploadSignerName.value.trim()) {
    uploadSignerName.value = name
  }
  ElMessage.success(`已预填对方主体/客户名称：「${name}」`)
}

const BUSINESS_ROLE_OPTIONS = [
  { value: '', label: '自动按合同条款识别（不预设甲=买/乙=卖）' },
  { value: '服务/供货/平台方', label: '服务 / 供货 / 平台运营方' },
  { value: '采购/买方/使用方', label: '采购 / 买方 / 委托使用方' },
  { value: '出租方', label: '出租方' },
  { value: '承租方', label: '承租方' },
  { value: '发包人', label: '发包人（工程/发包方）' },
  { value: '承包人', label: '承包人（施工/承建方）' },
  { value: '居间撮合方', label: '居间 / 经纪撮合方' },
]

// 3s 队列状态轮询定时器
let pollTimer: number | null = null

const STEP_LABELS: Record<string, { label: string; pct: number }> = {
  PREPROCESS: { label: '1. 公告噪音清洗', pct: 14 },
  PARSE: { label: '2. 文档解析提取', pct: 28 },
  SPLIT: { label: '3. 条款结构切分', pct: 42 },
  LLM_EXTRACT: { label: '4. 全局背景提取', pct: 57 },
  RULE_CHECK: { label: '5. 红线规则审查', pct: 71 },
  LLM_SEMANTIC: { label: '6. AI 语义深审', pct: 85 },
  REPORT: { label: '7. 生成报告汇总', pct: 100 },
}

const hasActiveTasks = computed<boolean>(() => {
  if (viewMode.value === 'projects') {
    return projects.value.some((p) =>
      (p.versions || []).some((v) => v.status === 'pending' || v.status === 'running'),
    )
  }
  return tasks.value.some((t) => t.status === 'pending' || t.status === 'running')
})

function getProjectBizMeta(status: ProjectBizStatus): {
  label: string
  type: 'primary' | 'success' | 'info'
} {
  if (status === 'completed') return { label: '已完成', type: 'success' }
  if (status === 'voided') return { label: '已作废', type: 'info' }
  return { label: '审核进行中', type: 'primary' }
}

function getRepresentativeTask(proj: ProjectOut): TaskSummaryOut | null {
  return proj.final_task || proj.latest_task || null
}

function syncProjectDiffDefaults(list: ProjectOut[]): void {
  const next: Record<number, { baseId?: number; targetId?: number }> = { ...projectDiffPick.value }
  for (const proj of list) {
    const vers = proj.versions || []
    if (vers.length >= 2) {
      const prev = next[proj.id]
      const validBase = prev?.baseId && vers.some((v) => v.id === prev.baseId)
      const validTarget = prev?.targetId && vers.some((v) => v.id === prev.targetId)
      if (!validBase || !validTarget) {
        next[proj.id] = {
          baseId: vers[vers.length - 2].id,
          targetId: vers[vers.length - 1].id,
        }
      }
    } else {
      delete next[proj.id]
    }
  }
  projectDiffPick.value = next
}

function getTenantName(tid: number): string {
  return authStore.getTenantName(tid)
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
    pending: '排队中',
    running: '审查中',
    confirming: '待确认',
    done: '已完成',
    failed: '失败',
  }
  return map[status] || status
}

function getStepDisplay(task: Pick<TaskOut, 'status' | 'current_step'>): {
  text: string
  progress: number
} {
  if (task.status === 'done') {
    return { text: '全部节点完成', progress: 100 }
  }
  if (task.status === 'failed') {
    const stepCode = task.current_step || 'PARSE'
    const stepName = STEP_LABELS[stepCode]?.label || stepCode
    return { text: `中断于 ${stepName}`, progress: STEP_LABELS[stepCode]?.pct || 20 }
  }
  if (task.status === 'pending') {
    return { text: '队列等待调度…', progress: 8 }
  }
  const code = task.current_step || 'PARSE'
  const info = STEP_LABELS[code] || { label: code, pct: 35 }
  return { text: info.label, progress: info.pct }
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

async function fetchProjects(silent = false): Promise<void> {
  if (!silent) {
    loading.value = true
  }
  try {
    const res = await projectsApi.list({
      tenant_id: scopeMode.value === 'current' ? authStore.tenantId : undefined,
      biz_status: bizStatusFilter.value || undefined,
      keyword: keyword.value.trim() || undefined,
      page: currentPage.value,
      page_size: pageSize.value,
    })
    total.value = res.total
    projects.value = res.items || []
    syncProjectDiffDefaults(projects.value)
    syncPollingState()
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    const detail = axiosErr?.response?.data?.detail || axiosErr?.message || '获取合同主任务列表失败'
    if (!silent) {
      ElMessage.error(detail)
    }
  } finally {
    if (!silent) {
      loading.value = false
    }
  }
}

async function fetchCurrentView(silent = false): Promise<void> {
  if (viewMode.value === 'projects') {
    await fetchProjects(silent)
  } else {
    await fetchTasks(silent)
  }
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
        fetchCurrentView(true)
      }, 3000)
    }
  } else if (pollTimer !== null) {
    window.clearInterval(pollTimer)
    pollTimer = null
  }
}

function handleSearch(): void {
  currentPage.value = 1
  fetchCurrentView()
}

function handlePageChange(page: number): void {
  currentPage.value = page
  fetchCurrentView()
}

function handleSizeChange(size: number): void {
  pageSize.value = size
  currentPage.value = 1
  fetchCurrentView()
}

function handleRowClick(row: Pick<TaskOut, 'id' | 'title' | 'file_name'>): void {
  appStore.setCurrentTaskContext({
    taskId: row.id,
    title: row.title,
    fileName: row.file_name,
  })
  router.push(`/tasks/${row.id}`)
}

function handleOpenProjectDetail(proj: ProjectOut): void {
  const rep = getRepresentativeTask(proj)
  if (!rep) {
    ElMessage.info('该主任务暂无版本记录，请先上传首个版本')
    return
  }
  handleRowClick(rep)
}

async function handleToggleProjectFinal(proj: ProjectOut, ver: TaskSummaryOut): Promise<void> {
  finalLoadingId.value = ver.id
  const nextTaskId = ver.is_final ? null : ver.id
  try {
    await projectsApi.setFinalVersion(proj.id, nextTaskId)
    ElMessage.success(
      nextTaskId
        ? `已将「${ver.version_label || `V${ver.version_no}`}」标记为最终生效版`
        : '已取消最终生效版标记',
    )
    await fetchCurrentView(true)
  } catch (err: unknown) {
    const detail =
      (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
      (err instanceof Error ? err.message : '更新最终生效版失败')
    ElMessage.error(detail)
  } finally {
    finalLoadingId.value = null
  }
}

async function handleQuickToggleBizStatus(proj: ProjectOut): Promise<void> {
  const nextStatus: ProjectBizStatus = proj.biz_status === 'completed' ? 'in_review' : 'completed'
  bizToggleLoadingId.value = proj.id
  try {
    await projectsApi.update(proj.id, { biz_status: nextStatus })
    ElMessage.success(
      nextStatus === 'completed'
        ? `「${proj.title}」已标记为审核完成`
        : `「${proj.title}」已重新开启为审核进行中`,
    )
    await fetchCurrentView(true)
  } catch (err: unknown) {
    const detail =
      (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
      (err instanceof Error ? err.message : '切换主任务状态失败')
    ElMessage.error(detail)
  } finally {
    bizToggleLoadingId.value = null
  }
}

function openEditProjectDialog(proj: ProjectOut): void {
  editingProjectId.value = proj.id
  editProjectTitle.value = proj.title || ''
  editCustomerName.value = proj.customer_name || ''
  editSalesOwner.value = proj.sales_owner || ''
  editSignerName.value = proj.signer_name || ''
  editBizStatus.value = proj.biz_status || 'in_review'
  editProjectRemark.value = proj.remark || ''
  editProjectDialogVisible.value = true
}

async function submitEditProjectMeta(): Promise<void> {
  if (!editingProjectId.value) return
  if (!editProjectTitle.value.trim()) {
    ElMessage.warning('合同主任务名称不能为空')
    return
  }
  savingProjectMeta.value = true
  try {
    await projectsApi.update(editingProjectId.value, {
      title: editProjectTitle.value.trim(),
      customer_name: editCustomerName.value.trim() || null,
      sales_owner: editSalesOwner.value.trim() || null,
      signer_name: editSignerName.value.trim() || null,
      biz_status: editBizStatus.value,
      remark: editProjectRemark.value.trim() || null,
    })
    editProjectDialogVisible.value = false
    ElMessage.success('合同主任务归属与状态已更新')
    await fetchCurrentView(true)
  } catch (err: unknown) {
    const detail =
      (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
      (err instanceof Error ? err.message : '保存主任务信息失败')
    ElMessage.error(detail)
  } finally {
    savingProjectMeta.value = false
  }
}

async function handleDeleteProject(proj: ProjectOut): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确定删除合同主任务「${proj.title}」及其全部 ${proj.version_count} 个版本审查记录吗？关联的问答历史、分享短链与无其他引用的原文件将一并清理，此操作不可恢复。`,
      '删除合同主任务',
      { confirmButtonText: '确认删除', cancelButtonText: '取消', type: 'warning' },
    )
  } catch {
    return
  }
  deleteProjectLoadingId.value = proj.id
  try {
    const res = await projectsApi.remove(proj.id)
    if (
      appStore.currentTaskContext?.taskId &&
      res.deleted_task_ids.includes(appStore.currentTaskContext.taskId)
    ) {
      appStore.setCurrentTaskContext(null)
    }
    ElMessage.success(
      `已删除主任务「${proj.title}」（共清理 ${res.deleted_task_ids.length} 个版本）`,
    )
    await fetchCurrentView(true)
  } catch (err: unknown) {
    const detail =
      (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
      (err instanceof Error ? err.message : '删除主任务失败')
    ElMessage.error(detail)
  } finally {
    deleteProjectLoadingId.value = null
  }
}

function handleProjectDiffJump(proj: ProjectOut): void {
  const picked = projectDiffPick.value[proj.id]
  if (!picked?.baseId || !picked?.targetId) {
    ElMessage.warning('请先选择要对比的两个版本')
    return
  }
  if (picked.baseId === picked.targetId) {
    ElMessage.warning('请选择两个不同的版本进行对比')
    return
  }
  const vA = proj.versions.find((v) => v.id === picked.baseId)
  const vB = proj.versions.find((v) => v.id === picked.targetId)
  let baseId = picked.baseId
  let targetId = picked.targetId
  if (vA && vB && vB.version_no < vA.version_no) {
    baseId = vB.id
    targetId = vA.id
  }
  router.push({
    path: '/diff',
    query: { base_task_id: String(baseId), target_task_id: String(targetId) },
  })
}

// ── T30 失败任务重试 / 删除记录 ──────────────────────────────────

async function handleRetry(row: Pick<TaskOut, 'id' | 'title'>): Promise<void> {
  retryLoadingId.value = row.id
  try {
    await tasksApi.retry(row.id)
    // T75：重新扫描后重新纳入全局通知跟踪
    notificationStore.registerTrackedTask({ taskId: row.id, title: row.title })
    ElMessage.success(`任务 #${row.id} 已重新入队，将自动启用 OCR 扫描件兜底`)
    await fetchCurrentView(true)
  } catch (err: unknown) {
    const detail =
      (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
      (err instanceof Error ? err.message : '重新扫描请求失败')
    ElMessage.error(detail)
  } finally {
    retryLoadingId.value = null
  }
}

async function handleCancelTask(row: Pick<TaskOut, 'id' | 'title'>): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确定中断任务 #${row.id}「${row.title}」吗？中断后任务将置为失败，可在本页重新扫描或删除。`,
      '中断审查任务',
      { confirmButtonText: '确认中断', cancelButtonText: '继续审查', type: 'warning' },
    )
  } catch {
    return
  }
  cancelingId.value = row.id
  try {
    await tasksApi.cancel(row.id)
    // 用户主动中断已即时给出反馈，移出通知跟踪避免重复弹错
    notificationStore.untrackTask(row.id)
    ElMessage.success(`任务 #${row.id} 已中断`)
    await fetchCurrentView(true)
  } catch (err: unknown) {
    const detail =
      (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
      (err instanceof Error ? err.message : '中断任务失败')
    ElMessage.error(detail)
  } finally {
    cancelingId.value = null
  }
}

async function handleRecheck(row: Pick<TaskOut, 'id' | 'title' | 'file_name'>): Promise<void> {
  try {
    await ElMessageBox.confirm(
      '将按当前规则/模型原地重审本版本并覆盖原有结果，版本号不变；如存在按勾选风险生成的分享链接将同步失效',
      '重新审查',
      { confirmButtonText: '开始原地重审', cancelButtonText: '取消', type: 'warning' },
    )
  } catch {
    return
  }
  recheckLoadingId.value = row.id
  try {
    const updated = await tasksApi.recheck(row.id)
    notificationStore.registerTrackedTask({
      taskId: updated.id,
      title: updated.title,
      status: 'pending',
    })
    ElMessage.success(
      `已启动「${updated.version_label || `#${updated.id}`}」原地重审，原版本号不变`,
    )
    await fetchCurrentView(true)
  } catch (err: unknown) {
    const detail =
      (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
      (err instanceof Error ? err.message : '原地重审发起失败')
    ElMessage.error(detail)
  } finally {
    recheckLoadingId.value = null
  }
}

async function handleDeleteTask(row: Pick<TaskOut, 'id' | 'title' | 'status'>): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确定删除版本记录 #${row.id}「${row.title}」吗？` +
        (row.status === 'done' ? '该版本的风险发现明细将一并删除；' : '') +
        '若无其他重审版本共用原文件，原文件与 OCR 缓存将同步清理，此操作不可恢复。',
      '删除单版本记录',
      { confirmButtonText: '确认删除', cancelButtonText: '取消', type: 'warning' },
    )
  } catch {
    return
  }
  try {
    const res = await tasksApi.remove(row.id)
    if (appStore.currentTaskContext?.taskId === row.id) {
      appStore.setCurrentTaskContext(null)
    }
    ElMessage.success(
      res.removed_files.length > 0
        ? `记录已删除，已清理文件：${res.removed_files.join('、')}`
        : `记录 #${row.id} 已删除`,
    )
    await fetchCurrentView(true)
  } catch (err: unknown) {
    const detail =
      (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
      (err instanceof Error ? err.message : '删除请求失败')
    ElMessage.error(detail)
  }
}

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
  stanceResolution.value = null
  stanceConfirmed.value = false
}

function handleFileRemove(_uploadFile: UploadFile, uploadFiles: UploadFiles): void {
  selectedFiles.value = [...uploadFiles]
  stanceResolution.value = null
  stanceConfirmed.value = false
}

function resetStanceResolution(): void {
  stanceResolution.value = null
  stanceConfirmed.value = false
}

async function handleResolveStance(): Promise<void> {
  const desc = uploadStanceInput.value.trim()
  if (!desc && selectedFiles.value.length === 0) {
    ElMessage.warning('请先上传合同文件或输入我方立场描述')
    return
  }
  resolvingStance.value = true
  stanceConfirmed.value = false
  try {
    const fd = new FormData()
    const firstRaw = selectedFiles.value[0]?.raw
    if (firstRaw) {
      fd.append('file', firstRaw, selectedFiles.value[0].name)
    }
    fd.append('stance_input', desc)
    fd.append('tenant_id', String(authStore.tenantId))
    const res = await tasksApi.resolveStance(fd)
    stanceResolution.value = res
    if (!res.resolved) {
      ElMessage.info(res.basis_note || '未能从合同首部与描述中唯一识别立场，请直接在上方手选')
    }
  } catch {
    stanceResolution.value = {
      resolved: false,
      our_party_role: '',
      company_name: '',
      role_desc: '',
      stance_source: 'fallback',
      basis_note: '立场识别暂不可用，请直接手动选择我方立场',
      parties: {},
    }
  } finally {
    resolvingStance.value = false
  }
}

function confirmStanceResolution(): void {
  const res = stanceResolution.value
  if (!res || !res.resolved || !res.our_party_role) return
  if (res.our_party_role === '甲方' || res.our_party_role === '乙方' || res.our_party_role === '居间') {
    uploadOurSide.value = res.our_party_role
  }
  if (res.role_desc) {
    uploadBusinessRole.value = res.role_desc
  }
  stanceConfirmed.value = true
}

function dismissStanceResolution(): void {
  stanceConfirmed.value = false
  stanceResolution.value = null
}

async function loadAppendProjectOptions(): Promise<void> {
  loadingAppendProjects.value = true
  try {
    const res = await projectsApi.list({
      tenant_id: authStore.isAdmin && scopeMode.value === 'all' ? undefined : authStore.tenantId,
      page: 1,
      page_size: 100,
    })
    appendProjectOptions.value = res.items || []
  } catch {
    appendProjectOptions.value = []
  } finally {
    loadingAppendProjects.value = false
  }
}

function openCreateDialog(targetProject?: ProjectOut): void {
  selectedFiles.value = []
  uploadMode.value = 'rules'
  uploadOurSide.value = ''
  uploadBusinessRole.value = ''
  uploadStanceInput.value = ''
  stanceResolution.value = null
  stanceConfirmed.value = false
  uploadBusinessScene.value = 'general'
  uploadProjectTitle.value = ''
  uploadCustomerName.value = ''
  uploadSalesOwner.value = ''
  uploadSignerName.value = ''
  uploadVersionLabel.value = ''
  uploadVersionNote.value = ''
  if (targetProject) {
    createMode.value = 'append'
    appendProjectId.value = targetProject.id
    if (targetProject.our_side === '甲方' || targetProject.our_side === '乙方' || targetProject.our_side === '居间') {
      uploadOurSide.value = targetProject.our_side
    }
    if (
      targetProject.business_scene === 'general' ||
      targetProject.business_scene === 'software_service' ||
      targetProject.business_scene === 'hardware_purchase'
    ) {
      uploadBusinessScene.value = targetProject.business_scene
    }
  } else {
    createMode.value = 'new'
    appendProjectId.value = undefined
  }
  loadAppendProjectOptions()
  createDialogVisible.value = true
}

watch(createMode, (nextMode) => {
  if (nextMode === 'append' && selectedFiles.value.length > 1) {
    selectedFiles.value = selectedFiles.value.slice(0, 1)
    ElMessage.info('追加新版本模式默认单次上传 1 份修订稿，已保留首份文件')
  }
})

async function submitNewTasks(): Promise<void> {
  if (selectedFiles.value.length === 0) {
    ElMessage.warning('请先选择待审合同文件')
    return
  }

  // 模式 B：向既有合同主任务追加单份新修订版本（POST /api/projects/{id}/versions）
  if (createMode.value === 'append') {
    if (!appendProjectId.value) {
      ElMessage.warning('请选择要追加版本的目标合同主任务')
      return
    }
    const firstItem = selectedFiles.value[0]
    if (!firstItem?.raw) {
      ElMessage.warning('请重新选择待上传的新修订稿文件')
      return
    }
    const fd = new FormData()
    fd.append('file', firstItem.raw, firstItem.name)
    fd.append('mode', uploadMode.value)
    if (uploadOurSide.value) fd.append('our_side', uploadOurSide.value)
    if (uploadBusinessScene.value) fd.append('business_scene', uploadBusinessScene.value)
    if (uploadBusinessRole.value.trim()) fd.append('business_role', uploadBusinessRole.value.trim())
    if (uploadStanceInput.value.trim()) fd.append('stance_input', uploadStanceInput.value.trim())
    if (uploadVersionLabel.value.trim()) fd.append('version_label', uploadVersionLabel.value.trim())
    if (uploadVersionNote.value.trim()) fd.append('version_note', uploadVersionNote.value.trim())
    if (stanceConfirmed.value && stanceResolution.value?.resolved) {
      fd.append(
        'stance_parsed',
        JSON.stringify({
          resolved: true,
          our_party_role: uploadOurSide.value || stanceResolution.value.our_party_role,
          company_name: stanceResolution.value.company_name,
          role_desc: uploadBusinessRole.value.trim() || stanceResolution.value.role_desc,
          stance_source: stanceResolution.value.stance_source,
          basis_note: stanceResolution.value.basis_note,
          confirmed: true,
        }),
      )
    }

    submitting.value = true
    try {
      const created = await projectsApi.uploadVersion(appendProjectId.value, fd)
      notificationStore.registerTrackedTask({ taskId: created.id, title: created.title })
      createDialogVisible.value = false
      selectedFiles.value = []
      ElMessage.success(
        `已为该合同追加新版本「${created.version_label || `V${created.version_no}`}」并入队审查`,
      )
      currentPage.value = 1
      await fetchCurrentView()
    } catch (err: unknown) {
      const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
      const detail =
        axiosErr?.response?.data?.detail || axiosErr?.message || '上传新修订版本失败'
      ElMessage.error(String(detail))
    } finally {
      submitting.value = false
    }
    return
  }

  // 模式 A：新建合同主任务（单份或批量逐文件各自创建独立主任务）
  const formData = new FormData()
  for (const item of selectedFiles.value) {
    if (item.raw) {
      formData.append('files', item.raw, item.name)
    }
  }
  formData.append('mode', uploadMode.value)
  formData.append('tenant_id', String(authStore.tenantId))
  formData.append('our_side', uploadOurSide.value)
  formData.append('business_scene', uploadBusinessScene.value)
  if (uploadProjectTitle.value.trim() && selectedFiles.value.length === 1) {
    formData.append('project_title', uploadProjectTitle.value.trim())
  }
  if (uploadCustomerName.value.trim()) {
    formData.append('customer_name', uploadCustomerName.value.trim())
  }
  if (uploadSalesOwner.value.trim()) {
    formData.append('sales_owner', uploadSalesOwner.value.trim())
  }
  if (uploadSignerName.value.trim()) {
    formData.append('signer_name', uploadSignerName.value.trim())
  }
  if (uploadVersionLabel.value.trim()) {
    formData.append('version_label', uploadVersionLabel.value.trim())
  }
  if (uploadVersionNote.value.trim()) {
    formData.append('version_note', uploadVersionNote.value.trim())
  }
  if (uploadBusinessRole.value.trim()) {
    formData.append('business_role', uploadBusinessRole.value.trim())
  }
  if (uploadStanceInput.value.trim()) {
    formData.append('stance_input', uploadStanceInput.value.trim())
  }
  if (stanceConfirmed.value && stanceResolution.value?.resolved) {
    formData.append(
      'stance_parsed',
      JSON.stringify({
        resolved: true,
        our_party_role: uploadOurSide.value || stanceResolution.value.our_party_role,
        company_name: stanceResolution.value.company_name,
        role_desc: uploadBusinessRole.value.trim() || stanceResolution.value.role_desc,
        stance_source: stanceResolution.value.stance_source,
        basis_note: stanceResolution.value.basis_note,
        confirmed: true,
      }),
    )
  }

  submitting.value = true
  try {
    const created = await tasksApi.create(formData)
    // T75：批量创建后逐个纳入全局通知跟踪（完成/失败/中断都会在顶栏提醒）
    for (const task of created) {
      notificationStore.registerTrackedTask({ taskId: task.id, title: task.title })
    }
    createDialogVisible.value = false
    selectedFiles.value = []
    ElMessage.success(
      `成功创建 ${created.length} 个独立合同主任务并入队审查，可展开查看版本时间轴`,
    )
    currentPage.value = 1
    await fetchCurrentView()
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
  () => [authStore.tenantId, scopeMode.value, viewMode.value],
  () => {
    currentPage.value = 1
    fetchCurrentView()
  },
)

function syncViewport(): void {
  isNarrow.value = typeof window !== 'undefined' && window.innerWidth < 1360
}

onMounted(() => {
  fetchCurrentView()
  syncViewport()
  window.addEventListener('resize', syncViewport)
})

onUnmounted(() => {
  if (pollTimer !== null) {
    window.clearInterval(pollTimer)
    pollTimer = null
  }
  window.removeEventListener('resize', syncViewport)
})
</script>

<template>
  <div class="page-container">
    <!-- 顶部标题栏 -->
    <div class="page-hd">
      <div>
        <h1>审查任务中心</h1>
        <div class="sub">
          异步任务队列自动调度 · 在途任务实时刷新进度 · 点击任务行进入审查详情
        </div>
      </div>

      <div class="hd-btns">
        <span v-if="hasActiveTasks" class="polling-indicator">
          <span class="pulse-dot"></span> 队列活跃任务自动同步中
        </span>
        <el-button type="primary" size="default" @click="openCreateDialog()">
          ＋ 新建审查任务
        </el-button>
      </div>
    </div>

    <!-- 筛选与搜索工具条 -->
    <div class="cra-card filter-toolbar">
      <el-radio-group v-model="viewMode" size="default">
        <el-radio-button value="projects">合同主任务视图</el-radio-button>
        <el-radio-button value="tasks">全部扫描流水</el-radio-button>
      </el-radio-group>

      <el-radio-group v-if="authStore.isAdmin" v-model="scopeMode" size="default">
        <el-radio-button value="current">当前部门 ({{ authStore.tenantName }})</el-radio-button>
        <el-radio-button value="all">全部部门</el-radio-button>
      </el-radio-group>

      <el-select
        v-if="viewMode === 'projects'"
        v-model="bizStatusFilter"
        placeholder="全部业务状态"
        clearable
        style="width: 145px"
        @change="handleSearch"
      >
        <el-option label="全部业务状态" value="" />
        <el-option label="审核进行中" value="in_review" />
        <el-option label="已完成" value="completed" />
        <el-option label="已作废" value="voided" />
      </el-select>

      <template v-else>
        <el-select
          v-model="statusFilter"
          placeholder="全部任务状态"
          clearable
          style="width: 140px"
          @change="handleSearch"
        >
          <el-option label="全部状态" value="" />
          <el-option label="排队中" value="pending" />
          <el-option label="审查中" value="running" />
          <el-option label="已完成" value="done" />
          <el-option label="失败" value="failed" />
        </el-select>

        <el-select
          v-model="formatFilter"
          placeholder="全部文档格式"
          clearable
          style="width: 155px"
        >
          <el-option label="全部文档格式" value="" />
          <el-option label="Word 合同 (.docx)" value="docx" />
          <el-option label="PDF / 扫描件 (.pdf)" value="pdf" />
          <el-option label="纯文本 (.txt / .md)" value="txt" />
          <el-option label="拍照图片 (.png / .jpg)" value="image" />
        </el-select>
      </template>

      <el-input
        v-model="keyword"
        placeholder="搜索合同名称、客户、销售、签署人或文件名（按回车搜索）…"
        clearable
        style="flex: 1; min-width: 190px"
        @keyup.enter="handleSearch"
        @clear="handleSearch"
      />

      <el-button type="primary" plain @click="handleSearch">搜索</el-button>
      <el-button :loading="loading" @click="fetchCurrentView()">刷新列表</el-button>
    </div>

    <!-- T80 主任务聚合视图表格 -->
    <div v-if="viewMode === 'projects'" class="cra-card table-card">
      <el-table
        v-loading="loading"
        :data="projects"
        row-key="id"
        stripe
        style="width: 100%"
      >
        <!-- 展开行：版本迭代时间轴 + 快速对比 + 空版本引导 -->
        <el-table-column type="expand" width="38">
          <template #default="{ row }">
            <div class="proj-expand-box">
              <div class="peb-toolbar">
                <div class="peb-left">
                  <span class="peb-heading">版本迭代时间轴（共 {{ row.version_count }} 版）</span>
                  <span v-if="row.remark" class="peb-remark">备注：{{ row.remark }}</span>
                </div>
                <div class="peb-actions">
                  <el-button size="small" type="primary" plain @click="openCreateDialog(row)">
                    ＋ 上传新修订版
                  </el-button>
                  <el-button size="small" plain @click="openEditProjectDialog(row)">
                    编辑归属 / 备注
                  </el-button>
                  <template v-if="row.versions.length >= 2 && projectDiffPick[row.id]">
                    <el-select
                      v-model="projectDiffPick[row.id].baseId"
                      size="small"
                      style="width: 132px"
                    >
                      <el-option
                        v-for="v in row.versions"
                        :key="v.id"
                        :value="v.id"
                        :label="`${v.version_label || `V${v.version_no}`} (#${v.id})`"
                      />
                    </el-select>
                    <span class="peb-vs">vs</span>
                    <el-select
                      v-model="projectDiffPick[row.id].targetId"
                      size="small"
                      style="width: 132px"
                    >
                      <el-option
                        v-for="v in row.versions"
                        :key="v.id"
                        :value="v.id"
                        :label="`${v.version_label || `V${v.version_no}`} (#${v.id})`"
                      />
                    </el-select>
                    <el-button
                      size="small"
                      type="warning"
                      plain
                      @click="handleProjectDiffJump(row)"
                    >
                      比对两版
                    </el-button>
                  </template>
                </div>
              </div>

              <!-- 空版本引导态 -->
              <div v-if="row.versions.length === 0" class="peb-empty">
                <span>当前主任务暂无审查版本记录，可直接上传首个版本或删除空主任务。</span>
                <div class="peb-empty-ops">
                  <el-button size="small" type="primary" @click="openCreateDialog(row)">
                    上传首个版本
                  </el-button>
                  <el-button size="small" type="danger" plain @click="handleDeleteProject(row)">
                    删除空主任务
                  </el-button>
                </div>
              </div>

              <!-- 版本时间轴 -->
              <el-timeline v-else class="proj-timeline">
                <el-timeline-item
                  v-for="ver in row.versions"
                  :key="ver.id"
                  :type="ver.is_final ? 'warning' : ver.status === 'done' ? 'success' : ver.status === 'failed' ? 'danger' : 'primary'"
                  :hollow="!ver.is_final"
                >
                  <div class="ver-row-card" :class="{ isFinal: ver.is_final }">
                    <div class="vrc-main">
                      <span class="vrc-ver-badge">{{ ver.version_label || `V${ver.version_no}` }}</span>
                      <span v-if="ver.is_final" class="final-star-pill">★ 最终生效版</span>
                      <el-tag :type="getStatusTagType(ver.status)" size="small" effect="light">
                        {{ getStatusText(ver.status) }}
                      </el-tag>
                      <span class="vrc-fname" :title="ver.file_name">{{ ver.file_name }}</span>
                      <span v-if="ver.status === 'done'" class="vrc-risks">
                        <span class="tag-pill high">{{ ver.high_count }}高</span>
                        <span class="tag-pill medium">{{ ver.medium_count }}中</span>
                        <span class="tag-pill low">{{ ver.low_count }}低</span>
                      </span>
                      <span class="vrc-time">{{ formatIsoTime(ver.created_at) }}</span>
                    </div>
                    <div v-if="ver.version_note" class="vrc-note">说明：{{ ver.version_note }}</div>
                    <div class="vrc-ops">
                      <el-button size="small" type="primary" link @click="handleRowClick(ver)">
                        查看详情
                      </el-button>
                      <el-button
                        v-if="ver.status === 'done'"
                        size="small"
                        :type="ver.is_final ? 'warning' : 'success'"
                        link
                        :loading="finalLoadingId === ver.id"
                        @click="handleToggleProjectFinal(row, ver)"
                      >
                        {{ ver.is_final ? '取消最终版' : '设为最终版' }}
                      </el-button>
                      <el-button
                        v-if="ver.status === 'pending' || ver.status === 'running'"
                        size="small"
                        type="danger"
                        link
                        :loading="cancelingId === ver.id"
                        @click="handleCancelTask(ver)"
                      >
                        中断
                      </el-button>
                      <el-button
                        v-if="ver.status === 'failed'"
                        size="small"
                        type="warning"
                        link
                        :loading="retryLoadingId === ver.id"
                        @click="handleRetry(ver)"
                      >
                        重新扫描
                      </el-button>
                      <el-button
                        v-if="ver.status === 'done'"
                        size="small"
                        type="warning"
                        link
                        :loading="recheckLoadingId === ver.id"
                        @click="handleRecheck(ver)"
                      >
                        重新审查
                      </el-button>
                      <el-button
                        v-if="ver.status === 'done' || ver.status === 'failed'"
                        size="small"
                        type="danger"
                        link
                        @click="handleDeleteTask(ver)"
                      >
                        删除此版
                      </el-button>
                    </div>
                  </div>
                </el-timeline-item>
              </el-timeline>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="合同主任务 / 业务归属" min-width="230">
          <template #default="{ row }">
            <div class="proj-title-cell">
              <div class="ptc-top">
                <span
                  class="main-title clickable-title"
                  :title="row.title"
                  @click="handleOpenProjectDetail(row)"
                >
                  {{ row.title }}
                </span>
                <span v-if="row.final_task" class="final-star-pill">
                  ★ {{ row.final_task.version_label || `V${row.final_task.version_no}` }} 最终生效
                </span>
              </div>
              <div class="ptc-chips">
                <span v-if="row.customer_name" class="biz-chip">客户：{{ row.customer_name }}</span>
                <span v-if="row.sales_owner" class="biz-chip">销售：{{ row.sales_owner }}</span>
                <span v-if="row.signer_name" class="biz-chip">签署：{{ row.signer_name }}</span>
                <span
                  v-if="!row.customer_name && !row.sales_owner && !row.signer_name"
                  class="biz-chip-empty"
                  @click.stop="openEditProjectDialog(row)"
                >
                  ＋ 补填客户/销售归属
                </span>
                <span v-if="scopeMode === 'all'" class="dept-inline-tag">
                  {{ getTenantName(row.tenant_id) }}
                </span>
              </div>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="版本 / 最新状态" width="150">
          <template #default="{ row }">
            <div v-if="getRepresentativeTask(row)" class="step-progress-cell">
              <div class="ver-stat-line">
                <span class="ver-count-pill">共 {{ row.version_count }} 版</span>
                <el-tag
                  :type="getStatusTagType(getRepresentativeTask(row)!.status)"
                  size="small"
                  effect="light"
                >
                  {{ getStatusText(getRepresentativeTask(row)!.status) }}
                </el-tag>
              </div>
              <el-progress
                v-if="
                  getRepresentativeTask(row)!.status === 'running' ||
                  getRepresentativeTask(row)!.status === 'pending'
                "
                :percentage="getStepDisplay(getRepresentativeTask(row)!).progress"
                :stroke-width="5"
                status="primary"
              />
              <div v-else class="ver-sub-time">
                {{ getRepresentativeTask(row)!.version_label || `V${getRepresentativeTask(row)!.version_no}` }} ·
                {{ formatIsoTime(getRepresentativeTask(row)!.created_at) }}
              </div>
            </div>
            <div v-else class="ver-sub-time">0 版 · 待上传</div>
          </template>
        </el-table-column>

        <el-table-column label="代表版风险" width="122">
          <template #default="{ row }">
            <div v-if="getRepresentativeTask(row)?.status === 'done'" class="risk-col-box">
              <div class="risk-pills">
                <span class="tag-pill high">{{ getRepresentativeTask(row)!.high_count }}高</span>
                <span class="tag-pill medium">{{ getRepresentativeTask(row)!.medium_count }}中</span>
                <span class="tag-pill low">{{ getRepresentativeTask(row)!.low_count }}低</span>
              </div>
              <span class="risk-src-sub">{{ row.final_task ? '最终生效版' : '最新审查版' }}</span>
            </div>
            <span v-else class="muted-dash">-</span>
          </template>
        </el-table-column>

        <el-table-column label="业务状态" width="96">
          <template #default="{ row }">
            <el-tag :type="getProjectBizMeta(row.biz_status).type" size="small" effect="light">
              {{ getProjectBizMeta(row.biz_status).label }}
            </el-tag>
          </template>
        </el-table-column>

        <el-table-column label="操作" width="215">
          <template #default="{ row }">
            <div class="op-cell">
              <el-button
                size="small"
                type="primary"
                link
                :disabled="row.version_count === 0"
                @click="handleOpenProjectDetail(row)"
              >
                详情
              </el-button>
              <el-button size="small" type="primary" link @click="openCreateDialog(row)">
                ＋新版
              </el-button>
              <el-button size="small" link @click="openEditProjectDialog(row)">
                归属
              </el-button>
              <el-button
                size="small"
                :type="row.biz_status === 'completed' ? 'info' : 'success'"
                link
                :loading="bizToggleLoadingId === row.id"
                @click="handleQuickToggleBizStatus(row)"
              >
                {{ row.biz_status === 'completed' ? '重开' : '完结' }}
              </el-button>
              <el-button
                size="small"
                type="danger"
                link
                :loading="deleteProjectLoadingId === row.id"
                @click="handleDeleteProject(row)"
              >
                删除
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

    <!-- 全部扫描流水表格（兼容排查单次扫描记录） -->
    <div v-else class="cra-card table-card">
      <el-table
        v-loading="loading"
        :data="displayedTasks"
        stripe
        row-class-name="clickable-row"
        style="width: 100%"
        @row-click="handleRowClick"
      >
        <!-- 展开行：展示失败任务的 error_msg 人话原因或文件路径详情 -->
        <el-table-column type="expand" width="40">
          <template #default="{ row }">
            <div class="expand-detail-box">
              <div v-if="row.status === 'failed'" class="error-banner">
                <b>审查异常中断原因：</b>
                <span>{{ row.error_msg || '未知解析或执行错误，请检查合同文件是否损坏或为纯图片扫描件' }}</span>
              </div>
              <div class="meta-line">
                <span><b>原始文件名：</b>{{ row.file_name }}</span>
                <span><b>版本标签：</b>{{ row.version_label || `V${row.version_no || 1}` }}</span>
                <span v-if="row.customer_name"><b>客户：</b>{{ row.customer_name }}</span>
                <span v-if="row.sales_owner"><b>销售：</b>{{ row.sales_owner }}</span>
                <span><b>存储路径：</b><code>{{ row.file_path }}</code></span>
                <span><b>文档规模：</b>{{ row.pages || '-' }} 页 / {{ row.chars || '-' }} 字符</span>
              </div>
            </div>
          </template>
        </el-table-column>

        <el-table-column v-if="!isNarrow" prop="id" label="ID" width="58">
          <template #default="{ row }">
            <span class="mono-id">#{{ row.id }}</span>
          </template>
        </el-table-column>

        <el-table-column label="任务名称 / 文件名" min-width="190">
          <template #default="{ row }">
            <div class="task-title-cell">
              <div class="ptc-top">
                <span class="main-title" :title="row.title">{{ row.title }}</span>
                <span v-if="row.version_label" class="ver-mini-pill">{{ row.version_label }}</span>
                <span v-if="row.is_final" class="final-star-pill">★最终版</span>
              </div>
              <span class="sub-filename" :title="row.file_name">
                <span class="fmt-badge" :class="getFileFormatBadge(row.file_name).cls">
                  {{ getFileFormatBadge(row.file_name).label }}
                </span>
                <span class="filename-text">{{ row.file_name }}</span>
                <span v-if="row.customer_name" class="biz-chip">{{ row.customer_name }}</span>
              </span>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="模式 / 立场" min-width="110">
          <template #default="{ row }">
            <div class="mode-stance-cell">
              <span class="mode-tag" :class="row.mode">
                {{ row.mode === 'llm' ? '规则 + AI 语义' : '纯规则' }}
              </span>
              <span v-if="row.our_side || (row.business_scene && row.business_scene !== 'general')" class="stance-sub-tag">
                {{ row.our_side ? `我方${row.our_side}` : '默认立场' }}
                <template v-if="row.business_scene && row.business_scene !== 'general'">
                  · {{ formatBusinessSceneLabel(row.business_scene) }}
                </template>
              </span>
              <span v-if="scopeMode === 'all'" class="dept-inline-tag">
                {{ getTenantName(row.tenant_id) }}
              </span>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="状态" width="84">
          <template #default="{ row }">
            <el-tag :type="getStatusTagType(row.status)" size="small" effect="light">
              {{ getStatusText(row.status) }}
            </el-tag>
          </template>
        </el-table-column>

        <el-table-column label="节点 / 进度" min-width="120">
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

        <el-table-column label="风险分布" width="120">
          <template #default="{ row }">
            <div v-if="row.status === 'done'" class="risk-pills">
              <span class="tag-pill high">{{ row.high_count }}高</span>
              <span class="tag-pill medium">{{ row.medium_count }}中</span>
              <span class="tag-pill low">{{ row.low_count }}低</span>
            </div>
            <span v-else class="muted-dash">-</span>
          </template>
        </el-table-column>

        <el-table-column label="成本 / 耗时" width="112">
          <template #default="{ row }">
            <div class="mono-meta">
              <div>¥{{ Number(row.cost || 0).toFixed(4) }}</div>
              <div class="elapsed-sub">
                {{ row.elapsed_sec != null ? `${row.elapsed_sec}s` : '-' }} ·
                {{ formatIsoTime(row.created_at) }}
              </div>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="操作" width="170" fixed="right">
          <template #default="{ row }">
            <div class="op-cell">
              <el-button size="small" type="primary" link @click.stop="handleRowClick(row)">
                详情
              </el-button>
              <el-button
                v-if="row.status === 'pending' || row.status === 'running'"
                size="small"
                type="danger"
                link
                :loading="cancelingId === row.id"
                @click.stop="handleCancelTask(row)"
              >
                中断
              </el-button>
              <el-button
                v-if="row.status === 'failed'"
                size="small"
                type="warning"
                link
                :loading="retryLoadingId === row.id"
                @click.stop="handleRetry(row)"
              >
                重新扫描
              </el-button>
              <el-button
                v-if="row.status === 'done'"
                size="small"
                type="warning"
                link
                :loading="recheckLoadingId === row.id"
                @click.stop="handleRecheck(row)"
              >
                重新审查
              </el-button>
              <el-button
                v-if="row.status === 'done' || row.status === 'failed'"
                size="small"
                type="danger"
                link
                @click.stop="handleDeleteTask(row)"
              >
                删除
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

    <!-- 新建审查任务 / 追加新版本弹窗 -->
    <el-dialog
      v-model="createDialogVisible"
      :title="createMode === 'append' ? '向已有合同追加新修订版本' : '新建合同风险审查任务'"
      width="610px"
      destroy-on-close
    >
      <div class="dialog-body">
        <!-- T80 顶部切换：新建合同主任务 vs 追加新版本 -->
        <div class="create-mode-bar">
          <el-radio-group v-model="createMode" size="small">
            <el-radio-button value="new">新建合同主任务（支持批量）</el-radio-button>
            <el-radio-button value="append">追加为已有合同的新版本</el-radio-button>
          </el-radio-group>
        </div>

        <!-- 追加模式：选择目标主任务与版本标签 -->
        <div v-if="createMode === 'append'" class="field-block biz-meta-box">
          <div class="field-label">目标合同主任务（新文件将自动递增为下一版本）</div>
          <el-select
            v-model="appendProjectId"
            filterable
            clearable
            :loading="loadingAppendProjects"
            placeholder="请选择要追加版本的合同主任务…"
            style="width: 100%"
          >
            <el-option
              v-for="p in appendProjectOptions"
              :key="p.id"
              :value="p.id"
              :label="`${p.title}${p.customer_name ? ` · ${p.customer_name}` : ''}（当前 ${p.version_count} 版）`"
            />
          </el-select>
          <div class="biz-grid-2">
            <el-input
              v-model="uploadVersionLabel"
              size="small"
              clearable
              placeholder="版本标签（可选，如 V2 · 客户回传，留空自动递增）"
            />
            <el-input
              v-model="uploadVersionNote"
              size="small"
              clearable
              placeholder="本轮修订说明（可选，如违约金/付款周期调整）"
            />
          </div>
        </div>

        <div class="field-block">
          <div class="field-label">
            1. 上传待审合同文件（支持 .docx / .pdf / .txt / .md / .png / .jpg）
          </div>
          <el-upload
            drag
            :multiple="createMode === 'new'"
            :limit="createMode === 'append' ? 1 : undefined"
            :auto-upload="false"
            :file-list="selectedFiles"
            accept=".docx,.pdf,.txt,.md,.png,.jpg,.jpeg"
            :on-change="handleFileChange"
            :on-remove="handleFileRemove"
          >
            <div class="upload-inner">
              <el-icon class="upload-icon"><UploadFilled /></el-icon>
              <div class="upload-title">
                将合同文件拖到此处，或 <em>点击选择文件</em>
              </div>
              <div class="upload-tip">
                <template v-if="createMode === 'append'">
                  追加版本模式单次上传 1 份新修订稿，自动继承原合同业务归属与立场
                </template>
                <template v-else>
                  支持扫描件 PDF 与图片离线 OCR 识别 · 批量上传多份将逐份各自建独立合同主任务
                </template>
              </div>
            </div>
          </el-upload>
        </div>

        <!-- 新建模式：选填业务归属（绝不阻塞批量快捷上传） -->
        <div v-if="createMode === 'new'" class="field-block biz-meta-box">
          <div class="biz-box-hd">
            <span class="field-label" style="margin: 0">
              业务归属登记（全部选填，可直接跳过批量提交）
            </span>
            <el-button
              v-if="suggestedCounterpartyName"
              size="small"
              type="success"
              plain
              @click="applyCounterpartySuggestion"
            >
              一键预填对方主体「{{ suggestedCounterpartyName }}」
            </el-button>
          </div>
          <div class="biz-grid-2">
            <el-input
              v-if="selectedFiles.length <= 1"
              v-model="uploadProjectTitle"
              size="small"
              clearable
              placeholder="合同主任务名称（留空默认取文件名）"
            />
            <el-input
              v-model="uploadCustomerName"
              size="small"
              clearable
              placeholder="客户名称（选填，便于按客户检索）"
            />
            <el-input
              v-model="uploadSalesOwner"
              size="small"
              clearable
              placeholder="对应销售 / 对接人（选填）"
            />
            <el-input
              v-model="uploadSignerName"
              size="small"
              clearable
              placeholder="签约对方主体 / 签署人（选填）"
            />
          </div>
          <div v-if="selectedFiles.length > 1" class="ss-hint">
            当前已选 {{ selectedFiles.length }} 份合同，提交时将按各自文件名分别创建 {{ selectedFiles.length }} 个独立主任务（V1）。
          </div>
        </div>

        <div class="field-block">
          <div class="field-label">2. 选择审查引擎模式</div>
          <el-radio-group v-model="uploadMode" class="mode-radio-group">
            <el-radio value="rules" border>
              <b>纯规则引擎模式</b> — 确定性红线规则校验，零模型调用，秒级生成报告
            </el-radio>
            <el-radio value="llm" border>
              <b>规则 + AI 深度语义审查</b> — 含跨条款关联推理与原文逐字溯源（约数十秒）
            </el-radio>
          </el-radio-group>
        </div>

        <div class="field-block">
          <div class="field-label">3. 选择我方审查立场与业务场景（用于精准判别风险方向与防错配）</div>
          <div class="stance-scene-box">
            <div class="ss-row">
              <span class="ss-lbl">合同称谓：</span>
              <el-radio-group v-model="uploadOurSide" size="small">
                <el-radio-button value="">沿用部门/自动匹配</el-radio-button>
                <el-radio-button value="甲方">我是甲方</el-radio-button>
                <el-radio-button value="乙方">我是乙方</el-radio-button>
                <el-radio-button value="居间">我是居间方</el-radio-button>
              </el-radio-group>
            </div>
            <div class="ss-row">
              <span class="ss-lbl">业务身份：</span>
              <el-select
                v-model="uploadBusinessRole"
                size="small"
                filterable
                allow-create
                default-first-option
                clearable
                placeholder="可选：如服务方/采购方/出租方/承包人"
                style="flex: 1; max-width: 340px"
              >
                <el-option
                  v-for="opt in BUSINESS_ROLE_OPTIONS"
                  :key="opt.value"
                  :value="opt.value"
                  :label="opt.label"
                />
              </el-select>
            </div>
            <div class="ss-row ss-desc-row">
              <span class="ss-lbl">口语描述：</span>
              <el-input
                v-model="uploadStanceInput"
                size="small"
                clearable
                placeholder="可选：如「我是MaaS平台方，卖算力的」或「我是出租方/中汽股份」"
                style="flex: 1"
                @input="resetStanceResolution"
              />
              <el-button
                size="small"
                type="primary"
                plain
                :loading="resolvingStance"
                @click="handleResolveStance"
              >
                识别并回显
              </el-button>
            </div>
            <div v-if="selectedFiles.length > 1" class="ss-hint">
              批量提示：当前共选 {{ selectedFiles.length }} 份合同，口语识别将基于首份文件「{{ selectedFiles[0]?.name }}」研判；若多份合同甲乙方角色相反，请选「沿用部门/自动匹配」（按公司名逐份识别）或分批上传。
            </div>
            <div
              v-if="stanceResolution"
              class="stance-echo-banner"
              :class="{
                confirmed: stanceConfirmed,
                unresolved: !stanceResolution.resolved,
              }"
            >
              <template v-if="stanceResolution.resolved">
                <div class="echo-main">
                  <span v-if="stanceConfirmed" class="echo-badge ok">已确认</span>
                  <span v-else class="echo-badge pending">待确认</span>
                  <span class="echo-text">
                    已识别：我方={{ stanceResolution.our_party_role }}
                    <template v-if="stanceResolution.company_name">
                      · {{ stanceResolution.company_name }}
                    </template>
                    <template v-if="stanceResolution.role_desc">
                      （{{ stanceResolution.role_desc }}）
                    </template>
                  </span>
                  <span class="echo-basis">依据：{{ stanceResolution.basis_note }}</span>
                </div>
                <div class="echo-actions">
                  <el-button
                    v-if="!stanceConfirmed"
                    size="small"
                    type="success"
                    @click="confirmStanceResolution"
                  >
                    确认采用
                  </el-button>
                  <el-button size="small" @click="dismissStanceResolution">
                    {{ stanceConfirmed ? '修改 / 重选' : '回退手选' }}
                  </el-button>
                </div>
              </template>
              <template v-else>
                <div class="echo-main">
                  <span class="echo-badge warn">未唯一识别</span>
                  <span class="echo-text">{{ stanceResolution.basis_note }}</span>
                </div>
              </template>
            </div>
            <div class="ss-row">
              <span class="ss-lbl">合同场景：</span>
              <el-select v-model="uploadBusinessScene" size="small" style="flex: 1; max-width: 340px">
                <el-option
                  v-for="opt in BUSINESS_SCENE_OPTIONS"
                  :key="opt.value"
                  :value="opt.value"
                  :label="opt.label"
                />
              </el-select>
            </div>
            <div class="ss-hint">
              {{ BUSINESS_SCENE_OPTIONS.find((o) => o.value === uploadBusinessScene)?.hint }}
            </div>
          </div>
        </div>

        <div class="tenant-notice">
          任务将归属至当前部门：<b>{{ authStore.tenantName }}</b>，自动应用该部门专属红线阈值与误报抑制记忆。
        </div>
      </div>

      <template #footer>
        <el-button @click="createDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submitNewTasks">
          {{
            createMode === 'append'
              ? '上传新修订版并入队审查'
              : `立即提交并入队审查 (${selectedFiles.length} 份)`
          }}
        </el-button>
      </template>
    </el-dialog>

    <!-- T80 编辑主任务业务归属与闭环状态弹窗 -->
    <el-dialog
      v-model="editProjectDialogVisible"
      title="编辑合同主任务归属与状态"
      width="520px"
      destroy-on-close
    >
      <div class="edit-proj-form">
        <div class="epf-row">
          <span class="epf-lbl">主任务名称：</span>
          <el-input v-model="editProjectTitle" size="default" clearable />
        </div>
        <div class="epf-row">
          <span class="epf-lbl">客户名称：</span>
          <el-input v-model="editCustomerName" size="default" clearable placeholder="选填" />
        </div>
        <div class="epf-row">
          <span class="epf-lbl">销售/对接人：</span>
          <el-input v-model="editSalesOwner" size="default" clearable placeholder="选填" />
        </div>
        <div class="epf-row">
          <span class="epf-lbl">签约对方主体：</span>
          <el-input v-model="editSignerName" size="default" clearable placeholder="选填" />
        </div>
        <div class="epf-row">
          <span class="epf-lbl">业务闭环状态：</span>
          <el-radio-group v-model="editBizStatus" size="small">
            <el-radio-button value="in_review">审核进行中</el-radio-button>
            <el-radio-button value="completed">已完成</el-radio-button>
            <el-radio-button value="voided">已作废</el-radio-button>
          </el-radio-group>
        </div>
        <div class="epf-row">
          <span class="epf-lbl">补充备注：</span>
          <el-input
            v-model="editProjectRemark"
            type="textarea"
            :rows="2"
            placeholder="选填：如谈判关键进展或特殊约定"
          />
        </div>
      </div>
      <template #footer>
        <el-button @click="editProjectDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="savingProjectMeta" @click="submitEditProjectMeta">
          保存修改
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
  min-width: 0;
}

.main-title {
  font-weight: 700;
  color: var(--navy);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sub-filename {
  font-size: 11.5px;
  color: var(--mut);
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 2px;
  min-width: 0;
}

.filename-text {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.fmt-badge {
  font-size: 10px;
  font-weight: 800;
  padding: 0 6px;
  border-radius: 4px;
  font-family: Consolas, monospace;
  line-height: 1.5;
  flex-shrink: 0;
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
  white-space: nowrap;
}

.mode-tag.llm {
  background: var(--blue-soft);
  color: var(--blue);
}

.mode-tag.rules {
  background: #f1f5f9;
  color: #475569;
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
  flex-wrap: nowrap;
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
  white-space: nowrap;
}

/* T59 操作列：单行横向紧凑排布，消除纵向挤压与溢出 */
.op-cell {
  display: flex;
  flex-direction: row;
  align-items: center;
  gap: 10px;
  flex-wrap: nowrap;
  white-space: nowrap;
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
  color: var(--blue);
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
  white-space: normal;
  line-height: 1.5;
}

.tenant-notice {
  background: var(--blue-soft);
  border: 1px solid #bfdbfe;
  color: #1e40af;
  padding: 9px 12px;
  border-radius: 8px;
  font-size: 12px;
}

.mode-stance-cell {
  display: flex;
  flex-direction: column;
  gap: 3px;
  align-items: flex-start;
}

.stance-sub-tag {
  font-size: 11px;
  color: var(--mut);
  white-space: nowrap;
}

.dept-inline-tag {
  font-size: 10.5px;
  line-height: 1.5;
  padding: 1px 6px;
  border-radius: 99px;
  background: #f1f5f9;
  color: var(--mut);
  border: 1px solid var(--line);
  white-space: nowrap;
}

.stance-scene-box {
  display: flex;
  flex-direction: column;
  gap: 8px;
  background: #f8fafc;
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 10px 12px;
}

.ss-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.ss-lbl {
  font-size: 12px;
  font-weight: 700;
  color: var(--txt-sec);
  white-space: nowrap;
}

.ss-hint {
  font-size: 11.5px;
  color: var(--mut);
  line-height: 1.4;
}

.ss-desc-row {
  align-items: center;
}

.stance-echo-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding: 8px 10px;
  border-radius: 6px;
  border: 1px solid #93c5fd;
  background: #eff6ff;
  font-size: 12px;
}

.stance-echo-banner.confirmed {
  border-color: #86efac;
  background: #f0fdf4;
}

.stance-echo-banner.unresolved {
  border-color: #fcd34d;
  background: #fffbeb;
}

.echo-main {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  flex: 1;
}

.echo-badge {
  display: inline-block;
  padding: 1px 7px;
  border-radius: 4px;
  font-size: 11px;
  font-weight: 700;
}

.echo-badge.pending {
  background: #dbeafe;
  color: #1d4ed8;
}

.echo-badge.ok {
  background: #dcfce7;
  color: #15803d;
}

.echo-badge.warn {
  background: #fef3c7;
  color: #b45309;
}

.echo-text {
  font-weight: 700;
  color: var(--navy);
}

.echo-basis {
  color: var(--mut);
  font-size: 11px;
}

.echo-actions {
  display: flex;
  gap: 6px;
  flex-shrink: 0;
}

/* T80 主任务聚合视图与版本时间轴样式 */
.proj-title-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.ptc-top {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.clickable-title {
  cursor: pointer;
}

.clickable-title:hover {
  color: var(--blue);
  text-decoration: underline;
}

.ptc-chips {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
}

.biz-chip {
  font-size: 11px;
  color: var(--txt-sec);
  background: #f1f5f9;
  padding: 1px 6px;
  border-radius: 4px;
}

.biz-chip-empty {
  font-size: 11px;
  color: var(--mut);
  cursor: pointer;
  padding: 1px 5px;
  border-radius: 4px;
  border: 1px dashed #cbd5e1;
}

.biz-chip-empty:hover {
  color: var(--blue);
  border-color: var(--blue);
}

.final-star-pill {
  display: inline-flex;
  align-items: center;
  padding: 1px 7px;
  border-radius: 999px;
  background: #fef3c7;
  border: 1px solid #f59e0b;
  color: #b45309;
  font-size: 11px;
  font-weight: 800;
  white-space: nowrap;
}

.ver-mini-pill {
  display: inline-flex;
  align-items: center;
  padding: 0 6px;
  border-radius: 4px;
  background: #e0f2fe;
  color: #0369a1;
  font-size: 11px;
  font-weight: 700;
}

.ver-stat-line {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.ver-count-pill {
  font-size: 11.5px;
  font-weight: 700;
  color: var(--navy);
}

.ver-sub-time {
  font-size: 11px;
  color: var(--mut);
  margin-top: 2px;
}

.risk-col-box {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.risk-src-sub {
  font-size: 10.5px;
  color: var(--mut);
}

.proj-expand-box {
  padding: 12px 18px;
  background: #f8fafc;
  border-radius: 8px;
}

.peb-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 12px;
  padding-bottom: 10px;
  border-bottom: 1px dashed #cbd5e1;
}

.peb-left {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.peb-heading {
  font-size: 13px;
  font-weight: 800;
  color: var(--navy);
}

.peb-remark {
  font-size: 12px;
  color: var(--txt-sec);
  background: #ffffff;
  border: 1px solid var(--line);
  padding: 2px 8px;
  border-radius: 4px;
}

.peb-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.peb-vs {
  font-size: 12px;
  font-weight: 700;
  color: var(--mut);
}

.peb-empty {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 12px 14px;
  background: #ffffff;
  border: 1px dashed #cbd5e1;
  border-radius: 6px;
  font-size: 12.5px;
  color: var(--txt-sec);
}

.peb-empty-ops {
  display: flex;
  gap: 8px;
}

.proj-timeline {
  padding-left: 6px;
  margin-top: 4px;
}

.ver-row-card {
  background: #ffffff;
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 8px 12px;
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.ver-row-card.isFinal {
  border-color: #f59e0b;
  background: #fffbeb;
}

.vrc-main {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.vrc-ver-badge {
  font-size: 12px;
  font-weight: 800;
  color: #0369a1;
  background: #e0f2fe;
  padding: 1px 8px;
  border-radius: 4px;
}

.vrc-fname {
  font-size: 12.5px;
  color: var(--navy);
  font-weight: 600;
  max-width: 280px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.vrc-risks {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.vrc-time {
  margin-left: auto;
  font-size: 11.5px;
  color: var(--mut);
}

.vrc-note {
  font-size: 12px;
  color: var(--txt-sec);
}

.vrc-ops {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.create-mode-bar {
  display: flex;
  justify-content: center;
  margin-bottom: 4px;
}

.biz-meta-box {
  background: #f8fafc;
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.biz-box-hd {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.biz-grid-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.edit-proj-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.epf-row {
  display: flex;
  align-items: center;
  gap: 10px;
}

.epf-lbl {
  min-width: 92px;
  font-size: 12.5px;
  font-weight: 700;
  color: var(--txt-sec);
  text-align: right;
}
</style>

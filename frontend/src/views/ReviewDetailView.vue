<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { projectsApi, reportsApi, sharesApi, tasksApi } from '@/api'
import { post } from '@/api/http'
import type { UploadFile } from 'element-plus'
import type {
  FindingOut,
  ProjectBizStatus,
  ProjectOut,
  ShareCreateOut,
  ShareListItemOut,
  TaskMode,
  TaskOut,
  TaskStatus,
  TaskSummaryOut,
} from '@/api/types'
import { useAppStore } from '@/stores/app'
import { useAuthStore } from '@/stores/auth'
import { useTaskNotificationsStore } from '@/stores/taskNotifications'
import { copyText, formatShareMessageText } from '@/utils/clipboard'
import { formatBusinessSceneLabel } from '@/utils/domainClassifier'

import FlowStepper from '@/components/FlowStepper.vue'
import ClauseViewer from '@/components/ClauseViewer.vue'
import RiskCard, { type RiskShareTriggerPayload } from '@/components/RiskCard.vue'
import QaDrawer from '@/components/QaDrawer.vue'

const route = useRoute()
const router = useRouter()
const appStore = useAppStore()
const authStore = useAuthStore()
const notificationStore = useTaskNotificationsStore()

const routeIdRaw = computed<string>(() => String(route.params.id || '').trim())
const taskId = computed<number>(() => {
  const n = Number(routeIdRaw.value)
  return Number.isInteger(n) && n > 0 ? n : 0
})

const loading = ref<boolean>(true)
const notFound = ref<boolean>(false)
const notFoundDetail = ref<string>('')

const task = ref<TaskOut | null>(null)
const findings = ref<FindingOut[]>([])
const selectedClauseNo = ref<string | null>(null)
const activeDomainFilter = ref<string>('')

// T58 审查详情合同快速切换：仅展示已完成任务，复用既有详情加载 watch
const switchableTasks = ref<TaskOut[]>([])
const switchingTasksLoading = ref<boolean>(false)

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
// T75 审查中主动中断
const canceling = ref<boolean>(false)
// T76 已完成任务重新审查（基于原文件新建任务）
const rechecking = ref<boolean>(false)

// T80 合同主任务多版本迭代与最终版标记状态
const currentProject = ref<ProjectOut | null>(null)
const updatingFinalVersion = ref<boolean>(false)
const updatingBizStatus = ref<boolean>(false)
const compareOtherTaskId = ref<number | undefined>(undefined)
const uploadVersionDialogVisible = ref<boolean>(false)
const uploadVersionFile = ref<File | null>(null)
const uploadVersionFileName = ref<string>('')
const uploadVersionMode = ref<TaskMode>('rules')
const uploadVersionLabel = ref<string>('')
const uploadVersionNote = ref<string>('')
const uploadingVersion = ref<boolean>(false)

const siblingVersions = computed<TaskSummaryOut[]>(() => {
  if (!currentProject.value || !task.value) return []
  return (currentProject.value.versions || []).filter((v) => v.id !== task.value?.id)
})

const isCurrentTaskFinal = computed<boolean>(() => {
  if (!task.value) return false
  if (currentProject.value) {
    return currentProject.value.final_task_id === task.value.id
  }
  return Boolean(task.value.is_final)
})

function getProjectBizStatusMeta(status?: ProjectBizStatus): {
  label: string
  type: 'primary' | 'success' | 'info'
} {
  if (status === 'completed') return { label: '已完成', type: 'success' }
  if (status === 'voided') return { label: '已作废', type: 'info' }
  return { label: '审核进行中', type: 'primary' }
}

async function loadCurrentProject(projectId?: number | null): Promise<void> {
  if (!projectId) {
    currentProject.value = null
    compareOtherTaskId.value = undefined
    return
  }
  try {
    const proj = await projectsApi.detail(projectId)
    currentProject.value = proj
    const others = (proj.versions || []).filter((v) => v.id !== task.value?.id)
    if (others.length > 0) {
      if (!compareOtherTaskId.value || !others.some((v) => v.id === compareOtherTaskId.value)) {
        compareOtherTaskId.value = others[others.length - 1].id
      }
    } else {
      compareOtherTaskId.value = undefined
    }
  } catch {
    currentProject.value = null
  }
}

async function handleToggleFinalVersion(): Promise<void> {
  if (!currentProject.value || !task.value) return
  const nextTaskId = isCurrentTaskFinal.value ? null : task.value.id
  updatingFinalVersion.value = true
  try {
    const updated = await projectsApi.setFinalVersion(currentProject.value.id, nextTaskId)
    currentProject.value = updated
    task.value = { ...task.value, is_final: updated.final_task_id === task.value.id }
    ElMessage.success(
      nextTaskId ? '已将当前版本标记为「★ 最终生效版」' : '已取消最终生效版本标记',
    )
  } catch (err: unknown) {
    const detail =
      (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
      (err instanceof Error ? err.message : '更新最终生效版本失败')
    ElMessage.error(detail)
  } finally {
    updatingFinalVersion.value = false
  }
}

async function handleSwitchProjectBizStatus(nextStatus: ProjectBizStatus): Promise<void> {
  if (!currentProject.value) return
  updatingBizStatus.value = true
  try {
    const updated = await projectsApi.update(currentProject.value.id, { biz_status: nextStatus })
    currentProject.value = updated
    ElMessage.success(
      nextStatus === 'completed'
        ? '主任务已标记为「审核已完成」'
        : nextStatus === 'voided'
          ? '主任务已标记为「已作废」'
          : '主任务已重新开启为「审核进行中」',
    )
  } catch (err: unknown) {
    const detail =
      (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
      (err instanceof Error ? err.message : '更新主任务状态失败')
    ElMessage.error(detail)
  } finally {
    updatingBizStatus.value = false
  }
}

function openUploadVersionDialog(): void {
  uploadVersionFile.value = null
  uploadVersionFileName.value = ''
  uploadVersionMode.value = task.value?.mode || 'rules'
  uploadVersionLabel.value = ''
  uploadVersionNote.value = ''
  uploadVersionDialogVisible.value = true
}

function handleVersionFilePick(uploadFile: UploadFile): void {
  if (uploadFile.raw) {
    uploadVersionFile.value = uploadFile.raw
    uploadVersionFileName.value = uploadFile.name
  }
}

async function submitUploadNewVersion(): Promise<void> {
  if (!currentProject.value) return
  if (!uploadVersionFile.value) {
    ElMessage.warning('请先选择要上传的新修订版合同文件')
    return
  }
  const fd = new FormData()
  fd.append('file', uploadVersionFile.value, uploadVersionFileName.value || uploadVersionFile.value.name)
  fd.append('mode', uploadVersionMode.value)
  if (uploadVersionLabel.value.trim()) {
    fd.append('version_label', uploadVersionLabel.value.trim())
  }
  if (uploadVersionNote.value.trim()) {
    fd.append('version_note', uploadVersionNote.value.trim())
  }
  uploadingVersion.value = true
  try {
    const created = await projectsApi.uploadVersion(currentProject.value.id, fd)
    notificationStore.registerTrackedTask({ taskId: created.id, title: created.title })
    uploadVersionDialogVisible.value = false
    ElMessage.success(`已上传新版本「${created.version_label || `V${created.version_no}`}」并入队审查`)
    await router.push(`/tasks/${created.id}`)
  } catch (err: unknown) {
    const detail =
      (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
      (err instanceof Error ? err.message : '上传新修订版本失败')
    ElMessage.error(detail)
  } finally {
    uploadingVersion.value = false
  }
}

function handleJumpProjectDiff(): void {
  if (!currentProject.value || !task.value || !compareOtherTaskId.value) return
  const curVer = currentProject.value.versions.find((v) => v.id === task.value?.id)
  const otherVer = currentProject.value.versions.find((v) => v.id === compareOtherTaskId.value)
  let baseId = task.value.id
  let targetId = compareOtherTaskId.value
  if (curVer && otherVer && otherVer.version_no < curVer.version_no) {
    baseId = otherVer.id
    targetId = curVer.id
  }
  router.push({
    path: '/diff',
    query: {
      base_task_id: String(baseId),
      target_task_id: String(targetId),
    },
  })
}

// T55 风险卡片 AI 一键重写示范条款状态
const rewriteDialogVisible = ref<boolean>(false)
const rewritingLoading = ref<boolean>(false)
const rewriteClauseNo = ref<string>('')
const rewriteRuleName = ref<string>('')
const rewriteOriginalText = ref<string>('')
const rewriteResultText = ref<string>('')
const rewriteExplanation = ref<string>('')

// T78 分享风险清单给销售/售前弹窗状态
type ShareScopeMode = 'filtered' | 'high_medium' | 'selected'
const shareDialogVisible = ref<boolean>(false)
const shareScopeMode = ref<ShareScopeMode>('filtered')
const shareTriggerData = ref<RiskShareTriggerPayload>({
  filteredFindings: [],
  selectedFindings: [],
  filterDescription: '全部有效风险',
  isUnfilteredAll: true,
})
const shareExpiresHours = ref<number>(168)
const shareAccessCode = ref<string>('')
const shareCreating = ref<boolean>(false)
const shareCreatedResult = ref<ShareCreateOut | null>(null)
const shareCreatedAccessCode = ref<string>('')
const shareListLoading = ref<boolean>(false)
const taskShares = ref<ShareListItemOut[]>([])
const revokingShareId = ref<number | null>(null)

const activeNonSuppressedFindings = computed<FindingOut[]>(() =>
  findings.value.filter((f) => f.status !== 'suppressed'),
)

const highMedActiveFindings = computed<FindingOut[]>(() =>
  activeNonSuppressedFindings.value.filter((f) => f.severity === 'high' || f.severity === 'medium'),
)

const shareEffectiveFindings = computed<FindingOut[]>(() => {
  if (shareScopeMode.value === 'selected') {
    return shareTriggerData.value.selectedFindings
  }
  if (shareScopeMode.value === 'high_medium') {
    return highMedActiveFindings.value
  }
  return shareTriggerData.value.filteredFindings
})

const shareEffectiveScopeLabel = computed<string>(() => {
  if (shareScopeMode.value === 'selected') {
    return `手动勾选 (${shareTriggerData.value.selectedFindings.length} 项)`
  }
  if (shareScopeMode.value === 'high_medium') {
    return '仅高 + 中危风险'
  }
  return shareTriggerData.value.filterDescription || '全部有效风险'
})

const sharePreviewText = computed<string>(() => {
  const t = task.value
  const ourSide = t?.our_side || t?.stance_parsed?.our_party_role || ''
  return formatShareMessageText({
    title: t?.title || t?.file_name || '待审合同',
    ourSide,
    scopeLabel: shareEffectiveScopeLabel.value,
    findings: shareEffectiveFindings.value,
  })
})

function buildFullShareUrl(sharePath: string): string {
  if (typeof window === 'undefined') return sharePath
  return `${window.location.origin}${sharePath}`
}

async function loadTaskShares(): Promise<void> {
  if (!task.value) return
  shareListLoading.value = true
  try {
    taskShares.value = await sharesApi.listByTask(task.value.id)
  } catch {
    taskShares.value = []
  } finally {
    shareListLoading.value = false
  }
}

function handleOpenShareDialog(payload: RiskShareTriggerPayload): void {
  shareTriggerData.value = payload
  shareScopeMode.value = payload.selectedFindings.length > 0 ? 'selected' : 'filtered'
  shareCreatedResult.value = null
  shareCreatedAccessCode.value = ''
  shareAccessCode.value = ''
  shareExpiresHours.value = 168
  shareDialogVisible.value = true
  void loadTaskShares()
}

async function handleCopyShareMessage(): Promise<void> {
  const ok = await copyText(sharePreviewText.value)
  if (ok) {
    ElMessage.success('已复制沟通话术到剪贴板，可直接粘贴发微信/企微')
  } else {
    ElMessage.warning('自动复制受限，请手动选中文本框内容复制')
  }
}

async function handleCreateShareLink(): Promise<void> {
  if (!task.value || shareCreating.value) return
  if (shareEffectiveFindings.value.length === 0) {
    ElMessage.warning('当前所选范围暂无有效风险条目，无法生成分享链接')
    return
  }
  const cleanCode = shareAccessCode.value.trim()
  if (cleanCode && (cleanCode.length < 4 || cleanCode.length > 32)) {
    ElMessage.warning('提取码长度须为 4~32 位字符（或留空免密访问）')
    return
  }

  const isFullUnfiltered =
    shareScopeMode.value === 'filtered' && shareTriggerData.value.isUnfilteredAll

  shareCreating.value = true
  try {
    const res = await sharesApi.create(task.value.id, {
      finding_ids: isFullUnfiltered
        ? undefined
        : shareEffectiveFindings.value.map((f) => f.id),
      domain_filter: isFullUnfiltered ? undefined : shareEffectiveScopeLabel.value.slice(0, 128),
      expires_hours: shareExpiresHours.value,
      access_code: cleanCode || undefined,
    })
    shareCreatedResult.value = res
    shareCreatedAccessCode.value = cleanCode
    ElMessage.success('免登录只读分享短链已生成')
    void loadTaskShares()
  } catch (err: unknown) {
    const detail =
      (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
      (err instanceof Error ? err.message : '生成分享链接失败')
    ElMessage.error(String(detail))
  } finally {
    shareCreating.value = false
  }
}

async function handleCopyShareUrl(sharePath: string, accessCode?: string): Promise<void> {
  const fullUrl = buildFullShareUrl(sharePath)
  const text = accessCode ? `${fullUrl}\n提取码：${accessCode}` : fullUrl
  const ok = await copyText(text)
  if (ok) {
    ElMessage.success(accessCode ? '已复制分享链接与提取码' : '已复制分享链接')
  } else {
    ElMessage.warning('自动复制受限，请手动复制链接')
  }
}

async function handleRevokeShare(shareId: number): Promise<void> {
  if (revokingShareId.value !== null) return
  revokingShareId.value = shareId
  try {
    await sharesApi.revoke(shareId)
    taskShares.value = taskShares.value.filter((s) => s.id !== shareId)
    if (shareCreatedResult.value?.id === shareId) {
      shareCreatedResult.value = null
      shareCreatedAccessCode.value = ''
    }
    ElMessage.success('已撤销该分享链接，外部访问将立即失效')
  } catch (err: unknown) {
    const detail =
      (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
      '撤销失败'
    ElMessage.error(String(detail))
  } finally {
    revokingShareId.value = null
  }
}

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
    if (routeIdRaw.value === 'latest' || !taskId.value) {
      const latestRes = await tasksApi.list({
        page: 1,
        page_size: 1,
        tenant_id: authStore.isAdmin ? undefined : authStore.tenantId,
      })
      if (latestRes.items && latestRes.items.length > 0) {
        await router.replace(`/tasks/${latestRes.items[0].id}`)
        return
      }
      task.value = null
      findings.value = []
      notFound.value = true
      notFoundDetail.value = '当前暂无审查任务，请先前往审查任务中心上传合同并启动审查'
      return
    }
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
      // T75：直接进入详情页也纳入全局通知跟踪（离开页面后完成仍有提醒）
      notificationStore.registerTrackedTask({
        taskId: res.task.id,
        title: res.task.title,
        status: res.task.status,
      })
    } else {
      findings.value = res.findings || []
    }
    await loadCurrentProject(res.task.project_id)
  } catch (err: unknown) {
    const axiosErr = err as {
      response?: { status?: number; data?: { detail?: string } }
      message?: string
    }
    if (axiosErr?.response?.status === 404) {
      if (appStore.currentTaskContext?.taskId === taskId.value) {
        appStore.setCurrentTaskContext(null)
      }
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

async function loadSwitchableTasks(): Promise<void> {
  if (switchingTasksLoading.value) return
  switchingTasksLoading.value = true
  try {
    const res = await tasksApi.list({
      status: 'done',
      page: 1,
      page_size: 20,
      tenant_id: authStore.isAdmin ? undefined : authStore.tenantId,
    })
    switchableTasks.value = res.items || []
    if (task.value && !switchableTasks.value.some(item => item.id === task.value?.id)) {
      switchableTasks.value = [task.value, ...switchableTasks.value]
    }
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    ElMessage.error(axiosErr?.response?.data?.detail || axiosErr?.message || '加载可切换合同失败')
  } finally {
    switchingTasksLoading.value = false
  }
}

function handleSwitchTask(newTaskId: number): void {
  if (!newTaskId || newTaskId === taskId.value) return
  router.replace(`/tasks/${newTaskId}`)
}

function formatStanceBadge(t: TaskOut): string {
  const role = t.our_side || t.stance_parsed?.our_party_role || ''
  if (!role) return ''
  const comp = t.stance_parsed?.company_name ? ` · ${t.stance_parsed.company_name}` : ''
  const rdesc = t.stance_parsed?.role_desc ? `（${t.stance_parsed.role_desc}）` : ''
  return `我方：${role}${comp}${rdesc}`
}

function formatTaskTime(value?: string | null): string {
  if (!value) return '-'
  const parsed = new Date(value)
  if (Number.isNaN(parsed.getTime())) return value.slice(5, 16).replace('T', ' ')
  const mm = String(parsed.getMonth() + 1).padStart(2, '0')
  const dd = String(parsed.getDate()).padStart(2, '0')
  const hh = String(parsed.getHours()).padStart(2, '0')
  const mi = String(parsed.getMinutes()).padStart(2, '0')
  return `${mm}-${dd} ${hh}:${mi}`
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

// 点击风险卡片上的「追问此条款」：自动打开抽屉并发送针对该条款的法务问题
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

// T55 点击风险卡片上的「生成修订条文」：组装 clause_text + our_side 调 /api/qa/rewrite-clause
async function handleRewriteClause(payload: {
  clause_no: string
  rule_name: string
  suggestion: string
  quote: string
}): Promise<void> {
  if (rewritingLoading.value || !task.value) {
    if (rewritingLoading.value) {
      ElMessage.warning('生成中，约 10~20 秒，请勿重复点击')
    }
    return
  }
  const rawTask = task.value as TaskOut & {
    our_side?: string
    clauses?: Array<{ clause_no?: string; no?: string; text?: string }>
  }
  const targetClauseNo = (payload.clause_no || selectedClauseNo.value || '首部').trim()
  const matchedClause = rawTask.clauses?.find(
    (c) => (c.clause_no || c.no || '').trim() === targetClauseNo,
  )
  const clauseText =
    (matchedClause?.text || '').trim() ||
    (payload.quote || '').trim() ||
    findings.value
      .filter((f) => (f.clause_no || '首部').trim() === targetClauseNo && f.quote)
      .map((f) => (f.quote || '').trim())
      .join('；') ||
    `【${targetClauseNo}】${payload.suggestion}`

  rewriteClauseNo.value = targetClauseNo
  rewriteRuleName.value = payload.rule_name
  rewriteOriginalText.value = clauseText
  rewriteResultText.value = ''
  rewriteExplanation.value = ''
  rewritingLoading.value = true
  rewriteDialogVisible.value = true
  ElMessage.info('生成中，约 10~20 秒')

  const reqBody: Record<string, unknown> = {
    clause_no: targetClauseNo,
    rule_name: payload.rule_name,
    suggestion: payload.suggestion,
    clause_text: clauseText,
    task_id: task.value.id,
  }
  if (rawTask.our_side && String(rawTask.our_side).trim()) {
    reqBody.our_side = String(rawTask.our_side).trim()
  }

  try {
    const res = await post<{ rewritten_clause: string; explanation: string }>(
      '/qa/rewrite-clause',
      reqBody,
    )
    rewriteResultText.value = res.rewritten_clause || ''
    rewriteExplanation.value = res.explanation || ''
  } catch (err: unknown) {
    rewriteDialogVisible.value = false
    const detail =
      (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
      (err instanceof Error ? err.message : '生成修订条文失败，请稍后重试')
    ElMessage.error(String(detail))
  } finally {
    rewritingLoading.value = false
  }
}

async function handleCopyRewrittenClause(): Promise<void> {
  const text = rewriteResultText.value
  if (!text) return
  try {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      await navigator.clipboard.writeText(text)
    } else {
      throw new Error('Clipboard API unavailable')
    }
    ElMessage.success('已复制修订条文到剪贴板，可直接粘贴替换')
  } catch {
    try {
      const ta = document.createElement('textarea')
      ta.value = text
      ta.style.position = 'fixed'
      ta.style.opacity = '0'
      document.body.appendChild(ta)
      ta.focus()
      ta.select()
      document.execCommand('copy')
      document.body.removeChild(ta)
      ElMessage.success('已复制修订条文到剪贴板，可直接粘贴替换')
    } catch {
      ElMessage.error('复制失败，请手动选中文本复制')
    }
  }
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
    const dom = activeDomainFilter.value.trim()
    const fn = await reportsApi.downloadCsv(task.value.id, task.value.file_name, {
      ...(dom ? { domain: dom } : {}),
      include_stance: true,
    })
    ElMessage.success(
      dom ? `已按「${dom}」维度导出 CSV 明细：${fn}` : `已导出 CSV 风险明细：${fn}`,
    )
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '导出 CSV 明细失败')
  } finally {
    downloadingCsv.value = false
  }
}

function handleDomainFilterChange(domainsCsv: string): void {
  activeDomainFilter.value = domainsCsv || ''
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

/** T75：中断当前审查任务（协作式取消，半程结果不落库）。 */
async function handleCancelFromDetail(): Promise<void> {
  if (!task.value) return
  try {
    await ElMessageBox.confirm(
      `确定中断任务 #${task.value.id}「${task.value.title}」吗？中断后半程风险不会写入报告，可在任务中心重新扫描或删除。`,
      '中断审查任务',
      { confirmButtonText: '确认中断', cancelButtonText: '继续审查', type: 'warning' },
    )
  } catch {
    return
  }
  canceling.value = true
  try {
    await tasksApi.cancel(task.value.id)
    notificationStore.untrackTask(task.value.id)
    ElMessage.success('任务已中断')
    await loadTaskDetail(false)
    // 强制重挂载 FlowStepper，以 failed('用户中断') 终态渲染
    flowKey.value++
  } catch (err: unknown) {
    const detail =
      (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
      (err instanceof Error ? err.message : '中断任务失败')
    ElMessage.error(detail)
  } finally {
    canceling.value = false
  }
}

/** v2.0.39（方案 A）：针对当前版本原地重审，覆盖原有结果、不跳版本号并刷新实时进度流。 */
async function handleRecheckFromDetail(): Promise<void> {
  if (!task.value) return
  try {
    await ElMessageBox.confirm(
      '将按当前规则/模型原地重审本版本并覆盖原有结果，版本号不变；如存在按勾选风险生成的分享链接将同步失效',
      '重新审查',
      { confirmButtonText: '开始原地重审', cancelButtonText: '取消', type: 'warning' },
    )
  } catch {
    return
  }
  rechecking.value = true
  try {
    const updated = await tasksApi.recheck(task.value.id)
    notificationStore.registerTrackedTask({
      taskId: updated.id,
      title: updated.title,
      status: 'pending',
    })
    ElMessage.success('已启动当前版本原地重审，正在实时更新进度')
    await loadTaskDetail(false)
    flowKey.value++
  } catch (err: unknown) {
    const detail =
      (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
      (err instanceof Error ? err.message : '原地重审发起失败')
    ElMessage.error(detail)
  } finally {
    rechecking.value = false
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
    const deletedId = task.value.id
    await tasksApi.remove(deletedId)
    if (appStore.currentTaskContext?.taskId === deletedId) {
      appStore.setCurrentTaskContext(null)
    }
    ElMessage.success(`记录 #${deletedId} 已删除`)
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
    loadSwitchableTasks()
  },
)

onMounted(() => {
  loadTaskDetail(true)
  loadSwitchableTasks()
})
</script>

<template>
  <div class="page-container">
    <!-- 404 任务不存在 / 空列表友好页面 -->
    <div v-if="notFound" class="cra-card not-found-box">
      <el-empty :description="notFoundDetail || '未找到对应的审查任务'">
        <div style="display: flex; gap: 10px; justify-content: center; flex-wrap: wrap">
          <el-button type="primary" @click="router.push('/tasks')">
            ← 前往审查任务中心
          </el-button>
          <el-button
            v-if="switchableTasks.length > 0"
            plain
            @click="router.replace(`/tasks/${switchableTasks[0].id}`)"
          >
            打开最近已完成合同（#{{ switchableTasks[0].id }}）
          </el-button>
        </div>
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
              {{ task.mode === 'llm' ? '规则 + AI 语义双引擎' : '纯确定性规则引擎' }}
            </span>
            <span v-if="task.version_label" class="ver-pill">
              {{ task.version_label }}
            </span>
            <span v-if="isCurrentTaskFinal" class="final-pill">
              ★ 最终生效版
            </span>
            <span v-if="task.contract_type" class="type-pill">
              {{ task.contract_type }}
            </span>
            <span v-if="task.our_side || task.stance_parsed?.our_party_role" class="type-pill">
              {{ formatStanceBadge(task) }}
            </span>
            <span v-if="task.business_scene && task.business_scene !== 'general'" class="type-pill">
              场景：{{ formatBusinessSceneLabel(task.business_scene) }}
            </span>
          </div>

          <h1 class="detail-title">{{ task.title || task.file_name }}</h1>
          <div class="sub">
            任务 ID: <code>#{{ task.id }}</code> · 原始文件：{{ task.file_name }} ·
            {{ task.pages || '-' }} 页 / {{ task.chars || '-' }} 字符 · 耗时
            {{ task.elapsed_sec != null ? `${task.elapsed_sec}s` : '-' }} · 成本 ¥{{
              Number(task.cost || 0).toFixed(4)
            }}<template v-if="task.stance_parsed?.basis_note">
              · 立场依据：{{ task.stance_parsed.basis_note }}
            </template>
          </div>

          <div class="switch-contract-bar">
            <span class="switch-label">切换合同：</span>
            <el-select
              :model-value="task.id"
              class="switch-select"
              :loading="switchingTasksLoading"
              filterable
              placeholder="选择要复核的已完成合同"
              @change="handleSwitchTask"
            >
              <el-option
                v-for="item in switchableTasks"
                :key="item.id"
                :value="item.id"
                :label="`#${item.id} ${item.title || item.file_name}`"
              >
                <div class="switch-option">
                  <span class="switch-option-title">
                    #{{ item.id }} {{ item.title || item.file_name }}
                  </span>
                  <span class="switch-option-meta">
                    {{ item.contract_type ? `${item.contract_type} · ` : '' }}{{ item.high_count }}高/{{ item.medium_count }}中/{{ item.low_count }}低 ·
                    {{ formatTaskTime(item.created_at) }}
                  </span>
                </div>
              </el-option>
            </el-select>
          </div>
        </div>

        <div class="action-btn-group">
          <el-button
            v-if="isRunningOrPending"
            type="danger"
            :loading="canceling"
            @click="handleCancelFromDetail"
          >
            中断审查
          </el-button>
          <el-button
            :loading="downloadingDocx"
            :disabled="isRunningOrPending"
            @click="handleExportDocx"
          >
            审查报告 docx
          </el-button>
          <el-button
            type="primary"
            plain
            :loading="downloadingRedline"
            :disabled="isRunningOrPending"
            @click="handleExportRedline"
          >
            Redline 批注副本
          </el-button>
          <el-button
            :loading="downloadingCsv"
            :disabled="isRunningOrPending"
            @click="handleExportCsv"
          >
            {{ activeDomainFilter ? '导出筛选 CSV' : 'CSV 明细' }}
          </el-button>
          <el-button
            type="warning"
            plain
            :disabled="isRunningOrPending"
            @click="router.push({ path: '/diff', query: { base_task_id: String(task.id) } })"
          >
            比对修订稿
          </el-button>
          <el-button
            v-if="task.status === 'done'"
            type="warning"
            plain
            :loading="rechecking"
            @click="handleRecheckFromDetail"
          >
            重新审查
          </el-button>

          <!-- E1 右上常驻主按钮：针对本合同追问 AI 法务 -->
          <el-button
            type="primary"
            class="qa-cta-btn"
            @click="qaDrawerVisible = true"
          >
            针对本合同追问法务
          </el-button>
        </div>
      </div>

      <!-- T80 合同主任务多版本胶囊切换条与闭环操作 -->
      <div v-if="currentProject" class="cra-card project-version-bar">
        <div class="pvb-top">
          <div class="pvb-meta">
            <span class="pvb-title">合同主任务：{{ currentProject.title }}</span>
            <el-tag
              :type="getProjectBizStatusMeta(currentProject.biz_status).type"
              size="small"
              effect="light"
            >
              {{ getProjectBizStatusMeta(currentProject.biz_status).label }}
            </el-tag>
            <span v-if="currentProject.customer_name" class="pvb-chip">
              客户：{{ currentProject.customer_name }}
            </span>
            <span v-if="currentProject.sales_owner" class="pvb-chip">
              销售：{{ currentProject.sales_owner }}
            </span>
            <span v-if="currentProject.signer_name" class="pvb-chip">
              签署：{{ currentProject.signer_name }}
            </span>
          </div>

          <div class="pvb-ops">
            <el-button
              size="small"
              type="primary"
              plain
              @click="openUploadVersionDialog"
            >
              ＋ 上传新修订版
            </el-button>
            <el-button
              v-if="task.status === 'done'"
              size="small"
              :type="isCurrentTaskFinal ? 'warning' : 'success'"
              :plain="!isCurrentTaskFinal"
              :loading="updatingFinalVersion"
              @click="handleToggleFinalVersion"
            >
              {{ isCurrentTaskFinal ? '★ 取消最终版标记' : '★ 设为最终生效版' }}
            </el-button>
            <el-button
              v-if="currentProject.biz_status !== 'completed'"
              size="small"
              type="success"
              plain
              :loading="updatingBizStatus"
              @click="handleSwitchProjectBizStatus('completed')"
            >
              标记审核完成
            </el-button>
            <el-button
              v-else
              size="small"
              plain
              :loading="updatingBizStatus"
              @click="handleSwitchProjectBizStatus('in_review')"
            >
              重新开启审核
            </el-button>
          </div>
        </div>

        <div class="pvb-versions-row">
          <span class="pvb-row-lbl">版本迭代（共 {{ currentProject.version_count }} 版）：</span>
          <div class="pvb-pills">
            <button
              v-for="ver in currentProject.versions"
              :key="ver.id"
              type="button"
              class="ver-capsule"
              :class="{
                active: ver.id === task.id,
                final: ver.is_final,
              }"
              :title="`${ver.file_name}${ver.version_note ? ' · ' + ver.version_note : ''}`"
              @click="ver.id !== task.id && router.replace(`/tasks/${ver.id}`)"
            >
              <span class="vc-dot" :class="ver.status"></span>
              <span class="vc-lbl">{{ ver.version_label || `V${ver.version_no}` }}</span>
              <span v-if="ver.is_final" class="vc-star">★最终版</span>
              <span v-if="ver.status === 'done'" class="vc-risk">
                {{ ver.high_count }}高/{{ ver.medium_count }}中
              </span>
            </button>
          </div>

          <div v-if="siblingVersions.length > 0" class="pvb-diff-box">
            <el-select
              v-model="compareOtherTaskId"
              size="small"
              placeholder="选择另一版对比"
              style="width: 170px"
            >
              <el-option
                v-for="sv in siblingVersions"
                :key="sv.id"
                :value="sv.id"
                :label="`${sv.version_label || `V${sv.version_no}`}${sv.is_final ? ' ★最终版' : ''} (#${sv.id})`"
              />
            </el-select>
            <el-button
              size="small"
              type="warning"
              plain
              :disabled="!compareOtherTaskId"
              @click="handleJumpProjectDiff"
            >
              双版本直连比对
            </el-button>
          </div>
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

      <!-- T30 失败任务补救操作条（T75：区分“用户主动中断”与“执行失败”） -->
      <div v-if="task.status === 'failed'" class="cra-card failed-action-bar">
        <span v-if="task.error_msg === '用户中断'" class="failed-hint">
          该任务已由用户主动中断，半程风险结果未写入报告。可重新扫描，或删除记录后重新上传。
        </span>
        <span v-else class="failed-hint">
          该记录审查中断。可开启 <b>OCR 重新扫描</b>（扫描件/图片型 PDF 将自动逐页识别并缓存），
          或删除记录后重新上传。
        </span>
        <div class="failed-actions">
          <el-button type="warning" :loading="retrying" @click="handleRetryFromDetail">
            开启 OCR 重新扫描
          </el-button>
          <el-button type="danger" plain @click="handleDeleteFromDetail">删除记录</el-button>
        </div>
      </div>

      <!-- 审查进行中引导骨架区（done 前展示；T75 中断入口已上移至右上操作区） -->
      <div v-if="isRunningOrPending" class="cra-card running-guide-card">
        <div class="guide-hd">
          <b>审查进行中，完成后此处将实时展示合同原文批注气泡与风险明细…</b>
          <span class="guide-interrupt-hint">如需停止，可点击右上角「中断审查」</span>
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
            @rewrite-clause="handleRewriteClause"
            @domain-filter-change="handleDomainFilterChange"
            @open-share="handleOpenShareDialog"
          />
        </div>
      </div>

      <!-- E1 右侧滑出式问答抽屉 -->
      <QaDrawer
        ref="qaDrawerRef"
        v-model:visible="qaDrawerVisible"
        :task-id="task.id"
        :contract-title="task.title || task.file_name"
      />

      <!-- T55 AI 一键重写示范条款红绿对照弹窗 -->
      <el-dialog
        v-model="rewriteDialogVisible"
        title="AI 示范修订条文（红绿对照）"
        width="680px"
        :close-on-click-modal="!rewritingLoading"
      >
        <div class="rewrite-meta-bar">
          <span class="rewrite-pill">{{ rewriteClauseNo || '目标条款' }}</span>
          <span class="rewrite-rule-name">{{ rewriteRuleName }}</span>
        </div>

        <div v-if="rewritingLoading" class="rewrite-loading-box">
          <div class="rewrite-loading-tip">生成中，约 10~20 秒，请稍候…</div>
          <el-skeleton :rows="4" animated />
        </div>

        <div v-else class="rewrite-diff-container">
          <div class="diff-block diff-del">
            <div class="diff-label">− 原条款内容：</div>
            <div class="diff-content del-text">{{ rewriteOriginalText }}</div>
          </div>

          <div class="diff-block diff-ins">
            <div class="diff-label">+ 建议修订条文：</div>
            <div class="diff-content ins-text">{{ rewriteResultText }}</div>
          </div>

          <div v-if="rewriteExplanation" class="rewrite-explanation">
            <b>修订说明：</b>{{ rewriteExplanation }}
          </div>
        </div>

        <template #footer>
          <el-button :disabled="rewritingLoading" @click="rewriteDialogVisible = false">
            关闭
          </el-button>
          <el-button
            type="success"
            :loading="rewritingLoading"
            :disabled="rewritingLoading || !rewriteResultText"
            @click="handleCopyRewrittenClause"
          >
            {{ rewritingLoading ? '生成中，约 10~20 秒' : '一键复制修订条文' }}
          </el-button>
        </template>
      </el-dialog>

      <!-- T80 上传新修订版本弹窗 -->
      <el-dialog
        v-model="uploadVersionDialogVisible"
        title="上传新修订版本"
        width="520px"
        destroy-on-close
      >
        <div class="ver-upload-form">
          <div class="vuf-proj-tip">
            所属合同主任务：<b>{{ currentProject?.title }}</b>
            （新版本将自动递增为 <code>V{{ (currentProject?.version_count || 0) + 1 }}</code> 并继承当前立场与场景）
          </div>
          <el-upload
            drag
            :auto-upload="false"
            :limit="1"
            accept=".docx,.pdf,.txt,.md,.png,.jpg,.jpeg"
            :on-change="handleVersionFilePick"
          >
            <div style="padding: 10px 0">
              <div v-if="uploadVersionFileName" style="font-weight: 700; color: var(--navy)">
                已选文件：{{ uploadVersionFileName }}
              </div>
              <div v-else style="color: var(--txt-sec); font-size: 13px">
                拖拽新修订版合同到此，或 <em>点击选择单份文件</em>
              </div>
            </div>
          </el-upload>

          <div class="vuf-row">
            <span class="vuf-lbl">审查模式：</span>
            <el-radio-group v-model="uploadVersionMode" size="small">
              <el-radio-button value="rules">纯规则秒审</el-radio-button>
              <el-radio-button value="llm">规则 + AI 深度语义</el-radio-button>
            </el-radio-group>
          </div>

          <div class="vuf-row">
            <span class="vuf-lbl">版本标签：</span>
            <el-input
              v-model="uploadVersionLabel"
              size="small"
              clearable
              placeholder="可选：如 V2 · 客户回传（留空自动编号）"
            />
          </div>

          <div class="vuf-row">
            <span class="vuf-lbl">修订备注：</span>
            <el-input
              v-model="uploadVersionNote"
              size="small"
              clearable
              placeholder="可选：记录本轮主要改动点（如违约金调整/管辖让步）"
            />
          </div>
        </div>
        <template #footer>
          <el-button @click="uploadVersionDialogVisible = false">取消</el-button>
          <el-button type="primary" :loading="uploadingVersion" @click="submitUploadNewVersion">
            提交新版本并开始审查
          </el-button>
        </template>
      </el-dialog>

      <!-- T78 分享风险清单给销售/售前弹窗 -->
      <el-dialog
        v-model="shareDialogVisible"
        title="分享风险清单给销售 / 售前"
        width="740px"
      >
        <div class="share-scope-bar">
          <span class="share-sec-label">统一分享范围：</span>
          <el-radio-group v-model="shareScopeMode" size="small">
            <el-radio-button value="filtered">
              {{ shareTriggerData.isUnfilteredAll ? '全部有效' : '当前筛选' }} ({{ shareTriggerData.filteredFindings.length }})
            </el-radio-button>
            <el-radio-button value="high_medium">
              仅高 + 中危 ({{ highMedActiveFindings.length }})
            </el-radio-button>
            <el-radio-button
              value="selected"
              :disabled="shareTriggerData.selectedFindings.length === 0"
            >
              已勾选 ({{ shareTriggerData.selectedFindings.length }})
            </el-radio-button>
          </el-radio-group>
          <span class="share-scope-hint">下方「复制话术」与「只读短链」同步使用该范围</span>
        </div>

        <!-- 通道 A：聊天消息级一键复制 -->
        <div class="share-section">
          <div class="share-sec-hd">
            <b>方式一 · 复制聊天话术（直接贴微信 / 企业微信）</b>
            <el-button
              type="primary"
              size="small"
              :disabled="shareEffectiveFindings.length === 0"
              @click="handleCopyShareMessage"
            >
              一键复制发微信/企微
            </el-button>
          </div>
          <el-input
            type="textarea"
            :rows="6"
            readonly
            :model-value="sharePreviewText"
          />
        </div>

        <!-- 通道 B：免登录只读分享短链 -->
        <div class="share-section">
          <div class="share-sec-hd">
            <b>方式二 · 生成免登录只读短链（不暴露完整原合同与内部入口）</b>
          </div>

          <div class="share-link-form">
            <div class="share-form-item">
              <span class="sf-lbl">有效期：</span>
              <el-radio-group v-model="shareExpiresHours" size="small">
                <el-radio-button :value="24">24 小时</el-radio-button>
                <el-radio-button :value="168">7 天</el-radio-button>
                <el-radio-button :value="720">30 天</el-radio-button>
              </el-radio-group>
            </div>
            <div class="share-form-item">
              <span class="sf-lbl">提取码（可选）：</span>
              <el-input
                v-model="shareAccessCode"
                size="small"
                placeholder="留空免密，或设 4~12 位提取码"
                maxlength="32"
                clearable
                style="width: 210px"
              />
            </div>
            <el-button
              type="success"
              size="small"
              :loading="shareCreating"
              :disabled="shareEffectiveFindings.length === 0"
              @click="handleCreateShareLink"
            >
              生成免登录短链
            </el-button>
          </div>

          <div v-if="shareCreatedResult" class="share-created-box">
            <div class="scb-row">
              <code class="scb-url">{{ buildFullShareUrl(shareCreatedResult.share_path) }}</code>
              <span v-if="shareCreatedAccessCode" class="scb-code">
                提取码：<b>{{ shareCreatedAccessCode }}</b>
              </span>
            </div>
            <div class="scb-ops">
              <el-button
                size="small"
                type="primary"
                @click="handleCopyShareUrl(shareCreatedResult.share_path, shareCreatedAccessCode)"
              >
                {{ shareCreatedAccessCode ? '复制链接 + 提取码' : '复制链接' }}
              </el-button>
              <a
                :href="buildFullShareUrl(shareCreatedResult.share_path)"
                target="_blank"
                rel="noopener noreferrer"
                class="scb-preview-link"
              >
                新窗口打开预览
              </a>
            </div>
          </div>

          <div class="share-history-box">
            <div class="shb-title">当前合同有效分享记录</div>
            <div v-if="shareListLoading" class="shb-empty">加载中…</div>
            <div v-else-if="taskShares.length === 0" class="shb-empty">
              暂无有效分享记录
            </div>
            <div v-else class="shb-list">
              <div v-for="s in taskShares" :key="s.id" class="shb-item">
                <div class="shb-meta">
                  <span class="shb-scope">{{ s.domain_filter || '全部有效风险' }}</span>
                  <span class="shb-stat">{{ s.finding_count }} 条 · 查看 {{ s.view_count }} 次</span>
                  <span class="shb-tag">{{ s.has_access_code ? '带提取码' : '免提取码' }}</span>
                  <span class="shb-exp" :class="{ expired: s.is_expired }">
                    {{ s.is_expired ? '已过期' : `有效至 ${formatTaskTime(s.expires_at)}` }}
                  </span>
                </div>
                <div class="shb-ops">
                  <el-button
                    size="small"
                    plain
                    @click="handleCopyShareUrl(s.share_path)"
                  >
                    复制链接
                  </el-button>
                  <el-button
                    size="small"
                    type="danger"
                    plain
                    :loading="revokingShareId === s.id"
                    @click="handleRevokeShare(s.id)"
                  >
                    一键撤销
                  </el-button>
                </div>
              </div>
            </div>
          </div>
        </div>
      </el-dialog>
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
  background: var(--blue-soft);
  color: var(--blue);
}

.mode-pill.rules {
  background: #f1f5f9;
  color: #475569;
}

.type-pill {
  background: #f1f5f9;
  color: var(--txt-sec);
}

.switch-contract-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 10px;
  flex-wrap: wrap;
}

.switch-label {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--txt-sec);
  white-space: nowrap;
}

.switch-select {
  width: 420px;
  max-width: 100%;
}

.switch-option {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 4px 0;
}

.switch-option-title {
  font-size: 13px;
  font-weight: 700;
  color: var(--navy);
}

.switch-option-meta {
  font-size: 11.5px;
  color: var(--mut);
}

.action-btn-group {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.qa-cta-btn {
  font-weight: 700;
  box-shadow: 0 4px 12px rgba(37, 99, 235, 0.25);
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
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  font-size: 13.5px;
  color: var(--blue);
  margin-bottom: 16px;
}

.guide-interrupt-hint {
  font-size: 12px;
  color: var(--mut);
}

/* 主体左右分屏：左 40% / 右 60%，窄屏纵向堆叠 */
.workbench-split {
  display: grid;
  grid-template-columns: 4fr 6fr;
  gap: 16px;
  align-items: start;
}

.workbench-split .left-col,
.workbench-split .right-col {
  min-width: 0;
}

.action-btn-group :deep(.el-button + .el-button) {
  margin-left: 0 !important;
}

@media (max-width: 1024px) {
  .workbench-split {
    grid-template-columns: 1fr;
  }
}

/* T55 AI 示范修订条文红绿对照弹窗样式 */
.rewrite-meta-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
}

.rewrite-pill {
  font-size: 11.5px;
  font-weight: 700;
  color: var(--blue);
  background: var(--blue-soft);
  padding: 2px 10px;
  border-radius: 99px;
}

.rewrite-rule-name {
  font-size: 13.5px;
  font-weight: 800;
  color: var(--navy);
}

.rewrite-loading-box {
  padding: 12px 4px;
}

.rewrite-loading-tip {
  font-size: 13px;
  font-weight: 600;
  color: var(--blue);
  margin-bottom: 12px;
}

.rewrite-diff-container {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.diff-block {
  border-radius: 8px;
  padding: 10px 14px;
  line-height: 1.65;
  font-size: 13px;
}

.diff-label {
  font-size: 11.5px;
  font-weight: 800;
  margin-bottom: 4px;
}

.diff-del {
  background: #fef2f2;
  border: 1px solid #fecaca;
  color: #991b1b;
}

.diff-del .del-text {
  text-decoration: line-through;
  white-space: pre-wrap;
  word-break: break-word;
}

.diff-ins {
  background: #f0fdf4;
  border: 1px solid #bbf7d0;
  color: #166534;
}

.diff-ins .ins-text {
  font-weight: 600;
  white-space: pre-wrap;
  word-break: break-word;
}

.rewrite-explanation {
  font-size: 12.5px;
  color: var(--txt-sec);
  background: #f8fafc;
  border-left: 3px solid var(--blue);
  padding: 8px 12px;
  border-radius: 0 6px 6px 0;
  line-height: 1.55;
}

/* T78 分享弹窗样式 */
.share-scope-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding: 10px 12px;
  background: #f8fafc;
  border: 1px solid var(--line);
  border-radius: 8px;
  margin-bottom: 14px;
}

.share-sec-label {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--navy);
}

.share-scope-hint {
  font-size: 11.5px;
  color: var(--mut);
}

.share-section {
  border: 1px solid var(--line);
  border-radius: 10px;
  padding: 12px 14px;
  margin-bottom: 12px;
  background: #ffffff;
}

.share-sec-hd {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 10px;
  font-size: 13px;
  color: var(--navy);
}

.share-link-form {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.share-form-item {
  display: flex;
  align-items: center;
  gap: 6px;
}

.sf-lbl {
  font-size: 12px;
  color: var(--txt-sec);
  white-space: nowrap;
}

.share-created-box {
  margin-top: 10px;
  padding: 10px 12px;
  border-radius: 8px;
  background: #f0fdf4;
  border: 1px solid #bbf7d0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.scb-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.scb-url {
  font-size: 12px;
  color: #166534;
  word-break: break-all;
}

.scb-code {
  font-size: 12px;
  color: #166534;
  background: #dcfce7;
  padding: 2px 8px;
  border-radius: 6px;
}

.scb-ops {
  display: flex;
  align-items: center;
  gap: 12px;
}

.scb-preview-link {
  font-size: 12.5px;
  color: var(--blue);
  text-decoration: none;
  font-weight: 600;
}

.scb-preview-link:hover {
  text-decoration: underline;
}

.share-history-box {
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px dashed var(--line);
}

.shb-title {
  font-size: 12px;
  font-weight: 700;
  color: var(--txt-sec);
  margin-bottom: 6px;
}

.shb-empty {
  font-size: 12px;
  color: var(--mut);
  padding: 6px 0;
}

.shb-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 180px;
  overflow-y: auto;
}

.shb-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  padding: 7px 10px;
  border-radius: 7px;
  background: #f8fafc;
  border: 1px solid var(--line);
}

.shb-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12px;
}

.shb-scope {
  font-weight: 700;
  color: var(--navy);
}

.shb-stat,
.shb-tag,
.shb-exp {
  color: var(--txt-sec);
}

.shb-exp.expired {
  color: var(--red);
}

.shb-ops {
  display: flex;
  gap: 6px;
}

/* T80 主任务版本胶囊条与弹窗样式 */
.ver-pill {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 999px;
  background: #e0f2fe;
  color: #0369a1;
  font-size: 11.5px;
  font-weight: 700;
}

.final-pill {
  display: inline-flex;
  align-items: center;
  padding: 2px 9px;
  border-radius: 999px;
  background: #fef3c7;
  border: 1px solid #f59e0b;
  color: #b45309;
  font-size: 11.5px;
  font-weight: 800;
}

.project-version-bar {
  padding: 12px 16px;
  margin-bottom: 14px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  background: #f8fafc;
  border: 1px solid #dbeafe;
}

.pvb-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.pvb-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.pvb-title {
  font-weight: 800;
  font-size: 13.5px;
  color: var(--navy);
}

.pvb-chip {
  font-size: 11.5px;
  color: var(--txt-sec);
  background: #ffffff;
  border: 1px solid var(--line);
  padding: 1px 8px;
  border-radius: 4px;
}

.pvb-ops {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.pvb-versions-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding-top: 8px;
  border-top: 1px dashed #cbd5e1;
}

.pvb-row-lbl {
  font-size: 12px;
  font-weight: 700;
  color: var(--txt-sec);
  white-space: nowrap;
}

.pvb-pills {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  flex: 1;
}

.ver-capsule {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 10px;
  border-radius: 999px;
  border: 1px solid #cbd5e1;
  background: #ffffff;
  color: var(--navy);
  font-size: 12px;
  cursor: pointer;
  transition: all 0.15s ease;
}

.ver-capsule:hover {
  border-color: var(--blue);
  background: #eff6ff;
}

.ver-capsule.active {
  border-color: var(--blue);
  background: var(--blue);
  color: #ffffff;
  font-weight: 700;
}

.ver-capsule.final:not(.active) {
  border-color: #f59e0b;
  background: #fffbeb;
}

.vc-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #94a3b8;
}

.vc-dot.done {
  background: #22c55e;
}

.vc-dot.running,
.vc-dot.pending {
  background: #3b82f6;
}

.vc-dot.failed {
  background: #ef4444;
}

.vc-star {
  font-size: 11px;
  font-weight: 800;
  color: #b45309;
  background: #fef3c7;
  padding: 0 5px;
  border-radius: 4px;
}

.vc-risk {
  font-size: 11px;
  opacity: 0.85;
}

.pvb-diff-box {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-left: auto;
}

.ver-upload-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.vuf-proj-tip {
  font-size: 12.5px;
  color: var(--txt-sec);
  background: #eff6ff;
  border: 1px solid #bfdbfe;
  padding: 8px 12px;
  border-radius: 6px;
}

.vuf-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.vuf-lbl {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--txt-sec);
  white-space: nowrap;
  min-width: 68px;
}
</style>

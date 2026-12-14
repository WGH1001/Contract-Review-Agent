<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus/es/components/message/index'
import 'element-plus/es/components/message/style/css'
import { ElMessageBox } from 'element-plus/es/components/message-box/index'
import 'element-plus/es/components/message-box/style/css'

import { diffApi, tasksApi } from '@/api'
import { post } from '@/api/http'
import type {
  ClauseDiffItem,
  ContractDiffResponse,
  DiffAssessResultItem,
  DiffRecordSummaryOut,
  RiskDeltaItemOut,
  TaskOut,
} from '@/api/types'
import { useAppStore } from '@/stores/app'
import { useAuthStore } from '@/stores/auth'

const route = useRoute()
const appStore = useAppStore()
const authStore = useAuthStore()

// ---------------------------------------------------------------------------
// 双源输入状态（V1 基准稿 vs V2 修订稿）
// ---------------------------------------------------------------------------
type SourceMode = 'task' | 'upload'

const baseMode = ref<SourceMode>('task')
const targetMode = ref<SourceMode>('upload')

const baseTaskId = ref<number | undefined>(undefined)
const targetTaskId = ref<number | undefined>(undefined)
const baseLockedFromQuery = ref(false)
const targetLockedFromQuery = ref(false)

const baseFile = ref<File | null>(null)
const targetFile = ref<File | null>(null)

const runRuleCheck = ref(true)
const contractTypeHint = ref('')
const ourSideHint = ref('甲方（审查发起方）')

const historyTasks = ref<TaskOut[]>([])
const loadingTasks = ref(false)
const comparing = ref(false)

// ---------------------------------------------------------------------------
// 比对结果与过滤状态
// ---------------------------------------------------------------------------
const diffResult = ref<ContractDiffResponse | null>(null)

type FilterKey =
  | 'all_changed'
  | 'critical'
  | 'modified'
  | 'added'
  | 'deleted'
  | 'renumbered'
  | 'unchanged'

const activeFilter = ref<FilterKey>('all_changed')
const showRenumberedInAll = ref(false)
const showUnchangedInAll = ref(false)
const showInlineDelInV2 = ref(true)
const showRiskDeltaPanel = ref(false)
const activeRiskTab = ref<'new' | 'persisted' | 'resolved'>('new')

// ---------------------------------------------------------------------------
// AI 变更利弊评估状态（单条 & 批量）
// ---------------------------------------------------------------------------
const assessMap = ref<Record<number, DiffAssessResultItem>>({})
const assessingIds = ref<Record<number, boolean>>({})
const batchAssessing = ref(false)

// ---------------------------------------------------------------------------
// 重写回击弹窗状态（复用 T55 /api/qa/rewrite-clause）
// ---------------------------------------------------------------------------
const rewriteDialogVisible = ref(false)
const rewriteLoading = ref(false)
const rewriteTargetItem = ref<ClauseDiffItem | null>(null)
const rewriteCustomSuggestion = ref('')
const rewrittenClause = ref('')
const rewriteExplanation = ref('')

// ---------------------------------------------------------------------------
// 加载历史任务列表 & 识别 ?base_task_id=&target_task_id= 参数（T80 双版本直通）
// ---------------------------------------------------------------------------
function formatHistoryTaskLabel(t: TaskOut): string {
  const ver = t.version_label ? ` [${t.version_label}]` : ''
  const finalTag = t.is_final ? ' ★最终版' : ''
  const cust = t.customer_name ? ` · ${t.customer_name}` : ''
  const typeTag = t.contract_type ? ` (${t.contract_type})` : ''
  return `#${t.id} ${t.title || t.file_name}${ver}${finalTag}${cust}${typeTag}`
}

async function ensureQueryTasksInHistory() {
  const neededIds = [baseTaskId.value, targetTaskId.value].filter(
    (id): id is number => typeof id === 'number' && id > 0,
  )
  for (const id of neededIds) {
    if (historyTasks.value.some((item) => item.id === id)) continue
    try {
      const detail = await tasksApi.detail(id)
      if (detail?.task && !historyTasks.value.some((item) => item.id === detail.task.id)) {
        historyTasks.value = [detail.task, ...historyTasks.value]
      }
    } catch {
      // 单条兜底失败时静默忽略，不阻塞主比对页
    }
  }
}

async function fetchHistoryTasks() {
  loadingTasks.value = true
  try {
    const res = await tasksApi.list({
      tenant_id: authStore.isAdmin ? undefined : authStore.tenantId,
      page: 1,
      page_size: 100,
    })
    historyTasks.value = res.items || []
    await ensureQueryTasksInHistory()
  } catch {
    // 静默兜底
  } finally {
    loadingTasks.value = false
  }
}

function applyRouteQueryTask() {
  const rawBase = route.query.base_task_id
  if (rawBase) {
    const parsed = Number(rawBase)
    if (!Number.isNaN(parsed) && parsed > 0) {
      baseMode.value = 'task'
      baseTaskId.value = parsed
      baseLockedFromQuery.value = true
    }
  }
  const rawTarget = route.query.target_task_id
  if (rawTarget) {
    const parsedTarget = Number(rawTarget)
    if (!Number.isNaN(parsedTarget) && parsedTarget > 0) {
      targetMode.value = 'task'
      targetTaskId.value = parsedTarget
      targetLockedFromQuery.value = true
    }
  }
}

onMounted(async () => {
  applyRouteQueryTask()
  await fetchHistoryTasks()
})

watch(
  () => [route.query.base_task_id, route.query.target_task_id],
  async () => {
    applyRouteQueryTask()
    await ensureQueryTasksInHistory()
  },
)

function handleBaseFileChange(uploadFile: { raw?: File }) {
  if (uploadFile.raw) {
    baseFile.value = uploadFile.raw
  }
}

function handleTargetFileChange(uploadFile: { raw?: File }) {
  if (uploadFile.raw) {
    targetFile.value = uploadFile.raw
  }
}

// ---------------------------------------------------------------------------
// 执行双版本确定性比对（POST /api/diff/compare）
// ---------------------------------------------------------------------------
async function handleCompare() {
  if (baseMode.value === 'task' && !baseTaskId.value) {
    ElMessage.warning('请选择 V1 基准稿对应的历史审查任务')
    return
  }
  if (baseMode.value === 'upload' && !baseFile.value) {
    ElMessage.warning('请上传 V1 基准稿合同文件')
    return
  }
  if (targetMode.value === 'task' && !targetTaskId.value) {
    ElMessage.warning('请选择 V2 修订稿对应的历史审查任务')
    return
  }
  if (targetMode.value === 'upload' && !targetFile.value) {
    ElMessage.warning('请上传 V2 对方修订稿合同文件')
    return
  }

  const fd = new FormData()
  if (baseMode.value === 'task' && baseTaskId.value) {
    fd.append('base_task_id', String(baseTaskId.value))
  } else if (baseFile.value) {
    fd.append('base_file', baseFile.value)
  }

  if (targetMode.value === 'task' && targetTaskId.value) {
    fd.append('target_task_id', String(targetTaskId.value))
  } else if (targetFile.value) {
    fd.append('target_file', targetFile.value)
  }
  fd.append('run_rule_check', String(runRuleCheck.value))

  comparing.value = true
  assessMap.value = {}
  currentRecordId.value = null
  try {
    const res = await diffApi.compare(fd)
    diffResult.value = res
    currentRecordId.value = res.record_id ?? null
    activeFilter.value = 'all_changed'
    void fetchDiffHistory()
    ElMessage.success(
      `比对完成：检出修改 ${res.summary.modified_count} 处、暗改预警 ${res.summary.critical_change_count} 处、仅顺延 ${res.summary.renumbered_count} 处`,
    )
  } catch (err: unknown) {
    const msg = err instanceof Error ? err.message : '双版本合同比对失败'
    ElMessage.error(msg)
  } finally {
    comparing.value = false
  }
}

// ---------------------------------------------------------------------------
// T83 双版本比对历史记录留存与回看
// ---------------------------------------------------------------------------
const currentRecordId = ref<number | null>(null)
const historyDrawerVisible = ref(false)
const historyLoading = ref(false)
const historyKeyword = ref('')
const historyRecords = ref<DiffRecordSummaryOut[]>([])
const historyTotal = ref(0)
const historyOpeningId = ref<number | null>(null)
const historyDeletingId = ref<number | null>(null)

async function fetchDiffHistory(): Promise<void> {
  if (!authStore.isAuthenticated) return
  historyLoading.value = true
  try {
    const res = await diffApi.listRecords({
      page: 1,
      page_size: 50,
      keyword: historyKeyword.value.trim() || undefined,
    })
    historyRecords.value = res.items || []
    historyTotal.value = res.total || 0
  } catch {
    // 历史拉取失败不阻塞主比对流程
  } finally {
    historyLoading.value = false
  }
}

function openHistoryDrawer(): void {
  historyDrawerVisible.value = true
  void fetchDiffHistory()
}

async function handleOpenHistoryRecord(rec: DiffRecordSummaryOut): Promise<void> {
  historyOpeningId.value = rec.id
  try {
    const detail = await diffApi.getRecord(rec.id)
    diffResult.value = detail.result
    currentRecordId.value = detail.id
    const nextAssess: Record<number, DiffAssessResultItem> = {}
    for (const a of detail.assessments || []) {
      nextAssess[a.item_id] = a
    }
    assessMap.value = nextAssess
    activeFilter.value = 'all_changed'
    historyDrawerVisible.value = false
    ElMessage.success(
      detail.assessments?.length
        ? `已还原比对记录 #${detail.id}（含 ${detail.assessments.length} 条已保存 AI 评估）`
        : `已还原比对记录 #${detail.id}`,
    )
  } catch (err: unknown) {
    const msg = err instanceof Error ? err.message : '加载比对历史详情失败'
    ElMessage.error(msg)
  } finally {
    historyOpeningId.value = null
  }
}

async function handleDeleteHistoryRecord(rec: DiffRecordSummaryOut): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确定删除比对历史记录 #${rec.id}「${rec.title}」吗？删除后无法恢复。`,
      '删除比对历史',
      { confirmButtonText: '确认删除', cancelButtonText: '取消', type: 'warning' },
    )
  } catch {
    return
  }
  historyDeletingId.value = rec.id
  try {
    await diffApi.deleteRecord(rec.id)
    if (currentRecordId.value === rec.id) {
      currentRecordId.value = null
    }
    ElMessage.success(`已删除比对历史记录 #${rec.id}`)
    await fetchDiffHistory()
  } catch (err: unknown) {
    const msg = err instanceof Error ? err.message : '删除比对历史失败'
    ElMessage.error(msg)
  } finally {
    historyDeletingId.value = null
  }
}

onMounted(() => {
  void fetchDiffHistory()
})

// ---------------------------------------------------------------------------
// 过滤胶囊与统计计算
// ---------------------------------------------------------------------------
const summary = computed(() => diffResult.value?.summary || null)
const riskDelta = computed(() => diffResult.value?.risk_delta || null)

const totalChangedCount = computed(() => {
  if (!summary.value) return 0
  return (
    summary.value.modified_count +
    summary.value.added_count +
    summary.value.deleted_count
  )
})

const filteredItems = computed<ClauseDiffItem[]>(() => {
  const all = diffResult.value?.items || []
  if (!all.length) return []

  return all.filter((item) => {
    // 首部块作为一等公民：只要不是纯折叠态下的未改项，始终优先呈现；
    // 即便在 all_changed 视图下，若首部发生任何变更也正常展示。
    switch (activeFilter.value) {
      case 'critical':
        return item.is_critical_change
      case 'modified':
        return (
          item.diff_type === 'modified' ||
          item.diff_type === 'split' ||
          item.diff_type === 'merged'
        )
      case 'added':
        return item.diff_type === 'added'
      case 'deleted':
        return item.diff_type === 'deleted'
      case 'renumbered':
        return item.diff_type === 'renumbered'
      case 'unchanged':
        return item.diff_type === 'unchanged'
      case 'all_changed':
      default: {
        if (item.v1_clause_no === '首部' || item.v2_clause_no === '首部') {
          // 首部一等公民：UI 不折叠首部行
          return true
        }
        if (item.diff_type === 'renumbered') {
          return showRenumberedInAll.value
        }
        if (item.diff_type === 'unchanged') {
          return showUnchangedInAll.value
        }
        return true
      }
    }
  })
})

function focusCriticalFilter() {
  if (!diffResult.value) return
  activeFilter.value = 'critical'
  const el = document.getElementById('diff-workbench-list')
  if (el) {
    el.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }
}

function openRiskDeltaWithTab(tab: 'new' | 'persisted' | 'resolved') {
  activeRiskTab.value = tab
  showRiskDeltaPanel.value = true
}

const currentRiskDeltaList = computed<RiskDeltaItemOut[]>(() => {
  if (!riskDelta.value) return []
  if (activeRiskTab.value === 'new') return riskDelta.value.new || []
  if (activeRiskTab.value === 'persisted') return riskDelta.value.persisted || []
  return riskDelta.value.resolved || []
})

// ---------------------------------------------------------------------------
// 徽标与样式辅助
// ---------------------------------------------------------------------------
function diffTypeLabel(dtype: string): string {
  switch (dtype) {
    case 'modified':
      return '内容修改'
    case 'split':
      return '一拆多'
    case 'merged':
      return '多合一'
    case 'added':
      return '新增条款'
    case 'deleted':
      return '删除条款'
    case 'renumbered':
      return '仅条款号顺延'
    case 'unchanged':
      return '未改动'
    default:
      return dtype
  }
}

function ratingLabel(rating: string): string {
  if (rating === 'favorable') return '对我方有利'
  if (rating === 'trap') return '暗改/不利陷阱'
  return '中性调整'
}

function ratingTagType(rating: string): 'success' | 'danger' | 'info' {
  if (rating === 'favorable') return 'success'
  if (rating === 'trap') return 'danger'
  return 'info'
}

function isChangedRow(item: ClauseDiffItem): boolean {
  return (
    item.diff_type === 'modified' ||
    item.diff_type === 'split' ||
    item.diff_type === 'merged' ||
    item.diff_type === 'added' ||
    item.diff_type === 'deleted'
  )
}

// ---------------------------------------------------------------------------
// AI 变更利弊评估（单条 & 批量 <=15 条）
// ---------------------------------------------------------------------------
async function handleAssessSingle(item: ClauseDiffItem) {
  assessingIds.value[item.item_id] = true
  try {
    const res = await diffApi.assess({
      changed_items: [
        {
          item_id: item.item_id,
          diff_type: item.diff_type,
          v1_clause_no: item.v1_clause_no,
          v2_clause_no: item.v2_clause_no,
          v1_text: item.v1_text,
          v2_text: item.v2_text,
          critical_tags: item.critical_tags,
        },
      ],
      contract_type: contractTypeHint.value || undefined,
      our_side: ourSideHint.value || undefined,
      record_id: currentRecordId.value ?? undefined,
    })
    for (const a of res.assessments) {
      assessMap.value[a.item_id] = a
    }
    const firstAssess = res.assessments[0]
    if (firstAssess && !assessMap.value[item.item_id]) {
      assessMap.value[item.item_id] = firstAssess
    }
    if (currentRecordId.value != null) {
      void fetchDiffHistory()
    }
    ElMessage.success('AI 变更利弊评估完成')
  } catch (err: unknown) {
    const msg = err instanceof Error ? err.message : 'AI 评估请求失败'
    ElMessage.error(msg)
  } finally {
    assessingIds.value[item.item_id] = false
  }
}

async function handleBatchAssess() {
  if (!diffResult.value) return
  const candidates = diffResult.value.items
    .filter((i) => isChangedRow(i))
    .sort((a, b) => Number(b.is_critical_change) - Number(a.is_critical_change))
    .slice(0, 15)

  if (!candidates.length) {
    ElMessage.info('当前两份合同无实质变更条款，无需 AI 评估')
    return
  }

  batchAssessing.value = true
  try {
    const res = await diffApi.assess({
      changed_items: candidates.map((item) => ({
        item_id: item.item_id,
        diff_type: item.diff_type,
        v1_clause_no: item.v1_clause_no,
        v2_clause_no: item.v2_clause_no,
        v1_text: item.v1_text,
        v2_text: item.v2_text,
        critical_tags: item.critical_tags,
      })),
      contract_type: contractTypeHint.value || undefined,
      our_side: ourSideHint.value || undefined,
      record_id: currentRecordId.value ?? undefined,
    })
    for (const a of res.assessments) {
      assessMap.value[a.item_id] = a
    }
    if (currentRecordId.value != null) {
      void fetchDiffHistory()
    }
    ElMessage.success(`已完成 ${res.assessments.length} 处变更条款的 AI 利弊评估`)
  } catch (err: unknown) {
    const msg = err instanceof Error ? err.message : '批量 AI 评估失败'
    ElMessage.error(msg)
  } finally {
    batchAssessing.value = false
  }
}

// ---------------------------------------------------------------------------
// 重写回击（复用 T55 /api/qa/rewrite-clause）
// ---------------------------------------------------------------------------
function openRewriteModal(item: ClauseDiffItem) {
  rewriteTargetItem.value = item
  const existingAssess = assessMap.value[item.item_id]
  if (existingAssess?.counter_proposal) {
    rewriteCustomSuggestion.value = existingAssess.counter_proposal
  } else if (item.critical_tags.length > 0) {
    rewriteCustomSuggestion.value = `针对对方在【${item.critical_tags.join('、')}】上的改动，请恢复对我方有利的对等口径并消除暗改风险`
  } else {
    rewriteCustomSuggestion.value = '请基于 V1 基准稿精神，重写为权责对等、表述严密的示范回击条款'
  }
  rewrittenClause.value = ''
  rewriteExplanation.value = ''
  rewriteDialogVisible.value = true
  void executeRewriteClause()
}

async function executeRewriteClause() {
  const item = rewriteTargetItem.value
  if (!item) return
  const sourceText = (item.v2_text || item.v1_text || '').trim()
  if (!sourceText) {
    ElMessage.warning('当前条款无可用正文')
    return
  }

  rewriteLoading.value = true
  try {
    const clauseNo = item.v2_clause_no || item.v1_clause_no || '变更条款'
    const ruleName = item.critical_tags.length
      ? `防暗改回击（${item.critical_tags.join('/')}）`
      : '双版本谈判回击修订'
    const res = await post<{ rewritten_clause: string; explanation: string }>(
      '/qa/rewrite-clause',
      {
      clause_no: clauseNo,
      rule_name: ruleName,
      suggestion: rewriteCustomSuggestion.value.trim() || '请修改为保护我方权益的严谨条文',
      clause_text: sourceText.slice(0, 8000),
      our_side: ourSideHint.value || '甲方',
      task_id: baseMode.value === 'task' ? baseTaskId.value : undefined,
    })
    rewrittenClause.value = res.rewritten_clause
    rewriteExplanation.value = res.explanation
  } catch (err: unknown) {
    const msg = err instanceof Error ? err.message : '生成回击修订条文失败'
    ElMessage.error(msg)
  } finally {
    rewriteLoading.value = false
  }
}

async function copyText(text: string, label = '文本') {
  if (!text) return
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text)
    } else {
      const ta = document.createElement('textarea')
      ta.value = text
      ta.style.position = 'fixed'
      ta.style.left = '-9999px'
      document.body.appendChild(ta)
      ta.select()
      document.execCommand('copy')
      document.body.removeChild(ta)
    }
    ElMessage.success(`${label}已复制到剪贴板`)
  } catch {
    ElMessage.error('复制失败，请手动选中复制')
  }
}

// ---------------------------------------------------------------------------
// 前端本地 Blob 导出差异 CSV（零后端端点，含 UTF-8 BOM 与防公式注入）
// ---------------------------------------------------------------------------
function sanitizeCsvCell(val: string | number | null | undefined): string {
  const str = String(val ?? '')
  const guarded = /^[=+\-@]/.test(str) ? `\t${str}` : str
  const escaped = guarded.replace(/"/g, '""')
  return `"${escaped}"`
}

function handleExportCsv() {
  if (!diffResult.value) return
  const headers = [
    '序号',
    '变更类型',
    '是否暗改预警',
    '暗改雷达标签',
    'V1条款号',
    'V2条款号',
    '相似度',
    'V1基准原文',
    'V2修订原文',
    'AI利弊评级',
    'AI利弊分析',
    'AI回击建议',
  ]
  const rows: string[] = [headers.map(sanitizeCsvCell).join(',')]

  for (const item of diffResult.value.items) {
    const ai = assessMap.value[item.item_id]
    const row = [
      item.item_id,
      diffTypeLabel(item.diff_type),
      item.is_critical_change ? '是' : '否',
      item.critical_tags.join(' | '),
      item.v1_clause_no || '-',
      item.v2_clause_no || '-',
      `${(item.similarity * 100).toFixed(1)}%`,
      item.v1_text,
      item.v2_text,
      ai ? ratingLabel(ai.rating) : '-',
      ai?.analysis || '-',
      ai?.counter_proposal || '-',
    ]
    rows.push(row.map(sanitizeCsvCell).join(','))
  }

  const csvContent = '\uFEFF' + rows.join('\r\n')
  const blob = new Blob([csvContent], { type: 'text/csv;charset=utf-8;' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  const ts = new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')
  link.href = url
  link.download = `合同双版本比对报告_${ts}.csv`
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  URL.revokeObjectURL(url)
  ElMessage.success('差异比对 CSV 已导出（Excel 可直接打开）')
}
</script>

<template>
  <div class="diff-page">
    <!-- 顶部标题栏 -->
    <div class="page-header">
      <div>
        <h2 class="page-title">双版本合同比对审查与谈判防暗改工作台</h2>
        <p class="page-subtitle">
          四阶段确定性条款对齐（自动消解增删条款导致的全文编号顺延） · 5 类关键要素暗改检测 ·
          红线风险增量消长对比
        </p>
      </div>
      <div class="page-header-actions">
        <el-tag v-if="currentRecordId !== null" type="info" effect="plain">
          当前历史记录 #{{ currentRecordId }}
        </el-tag>
        <el-button plain @click="openHistoryDrawer">
          比对历史<span v-if="historyTotal > 0">（{{ historyTotal }}）</span>
        </el-button>
      </div>
    </div>

    <!-- 双源配置面板 -->
    <div class="source-card">
      <div class="source-grid">
        <!-- 左侧：V1 基准稿 -->
        <div class="source-box base-box">
          <div class="source-box-header">
            <span class="version-badge v1-badge">V1 基准稿（我方底稿 / 上一轮版本）</span>
            <el-radio-group v-model="baseMode" :disabled="baseLockedFromQuery">
              <el-radio-button value="task">历史审查任务</el-radio-button>
              <el-radio-button value="upload">上传本地文件</el-radio-button>
            </el-radio-group>
          </div>

          <div v-if="baseMode === 'task'" class="source-body">
            <div class="task-select-row">
              <el-select
                v-model="baseTaskId"
                placeholder="选择已审查的 V1 基准合同任务..."
                filterable
                clearable
                :loading="loadingTasks"
                :disabled="baseLockedFromQuery"
                style="width: 100%"
              >
                <el-option
                  v-for="t in historyTasks"
                  :key="t.id"
                  :label="formatHistoryTaskLabel(t)"
                  :value="t.id"
                />
              </el-select>
              <el-button
                v-if="baseLockedFromQuery"
                size="small"
                @click="baseLockedFromQuery = false"
              >
                解锁切换
              </el-button>
            </div>
            <div v-if="baseLockedFromQuery" class="lock-hint">
              已从审查详情页自动锁定基准任务 #{{ baseTaskId }}，如需更换可点击「解锁切换」
            </div>
          </div>

          <div v-else class="source-body">
            <el-upload
              drag
              action="#"
              :auto-upload="false"
              :show-file-list="false"
              accept=".docx,.pdf,.txt,.md,.png,.jpg,.jpeg"
              :on-change="handleBaseFileChange"
            >
              <div class="upload-inner">
                <div v-if="baseFile" class="upload-picked">
                  已选基准稿：<strong>{{ baseFile.name }}</strong>
                  <span>({{ (baseFile.size / 1024).toFixed(1) }} KB)</span>
                </div>
                <div v-else class="upload-placeholder">
                  拖拽或点击上传 V1 基准稿（支持 .docx / .pdf / .txt / .md / 扫描件及图片自动 OCR，≤10MB）
                </div>
              </div>
            </el-upload>
          </div>
        </div>

        <!-- 中间 VS 箭头 -->
        <div class="vs-divider">
          <div class="vs-circle">VS</div>
        </div>

        <!-- 右侧：V2 修订稿 -->
        <div class="source-box target-box">
          <div class="source-box-header">
            <span class="version-badge v2-badge">V2 修订稿（对方返回稿 / 最新谈判稿）</span>
            <el-radio-group v-model="targetMode" :disabled="targetLockedFromQuery">
              <el-radio-button value="upload">上传本地文件</el-radio-button>
              <el-radio-button value="task">历史审查任务</el-radio-button>
            </el-radio-group>
          </div>

          <div v-if="targetMode === 'upload'" class="source-body">
            <el-upload
              drag
              action="#"
              :auto-upload="false"
              :show-file-list="false"
              accept=".docx,.pdf,.txt,.md,.png,.jpg,.jpeg"
              :on-change="handleTargetFileChange"
            >
              <div class="upload-inner">
                <div v-if="targetFile" class="upload-picked">
                  已选修订稿：<strong>{{ targetFile.name }}</strong>
                  <span>({{ (targetFile.size / 1024).toFixed(1) }} KB)</span>
                </div>
                <div v-else class="upload-placeholder">
                  拖拽或点击上传 V2 对方修订稿（抹除修订痕迹的 Word / 盖章扫描 PDF / 手机拍照图均可比对）
                </div>
              </div>
            </el-upload>
          </div>

          <div v-else class="source-body">
            <div style="display: flex; gap: 8px; align-items: center">
              <el-select
                v-model="targetTaskId"
                placeholder="选择已上传的 V2 修订稿任务..."
                filterable
                clearable
                :loading="loadingTasks"
                :disabled="targetLockedFromQuery"
                style="width: 100%"
              >
                <el-option
                  v-for="t in historyTasks"
                  :key="t.id"
                  :label="formatHistoryTaskLabel(t)"
                  :value="t.id"
                />
              </el-select>
              <el-button
                v-if="targetLockedFromQuery"
                size="small"
                @click="targetLockedFromQuery = false"
              >
                解锁切换
              </el-button>
            </div>
            <div v-if="targetLockedFromQuery" class="lock-hint">
              已从合同主任务自动锁定对比版本 #{{ targetTaskId }}，如需更换可点击「解锁切换」
            </div>
          </div>
        </div>
      </div>

      <!-- 底部控制栏 -->
      <div class="source-footer">
        <div class="footer-options">
          <label class="opt-item">
            <span>增量红线规则复审：</span>
            <el-switch v-model="runRuleCheck" />
          </label>
          <div class="opt-item">
            <span>我方立场：</span>
            <el-input
              v-model="ourSideHint"
              placeholder="如：甲方 / 采购方"
              size="small"
              style="width: 160px"
            />
          </div>
          <div class="opt-item">
            <span>合同类型（供 AI 评估参考）：</span>
            <el-input
              v-model="contractTypeHint"
              placeholder="如：采购合同 / 技术服务"
              size="small"
              style="width: 160px"
            />
          </div>
        </div>

        <el-button
          type="primary"
          :loading="comparing"
          @click="handleCompare"
        >
          立即启动双版本比对
        </el-button>
      </div>
    </div>

    <!-- 比对结果工作区 -->
    <template v-if="diffResult && summary">
      <!-- 顶部 4 指标卡 -->
      <div class="metrics-grid">
        <!-- 指标卡 1：整体重合度 -->
        <div class="metric-card">
          <div class="metric-label">整体文本重合度</div>
          <div class="metric-value primary-val">
            {{ (summary.overall_similarity * 100).toFixed(1) }}%
          </div>
          <div class="metric-sub">
            V1 共 {{ summary.total_v1_clauses }} 条 · V2 共 {{ summary.total_v2_clauses }} 条 ·
            未改 {{ summary.unchanged_count }} / 仅顺延 {{ summary.renumbered_count }}
          </div>
        </div>

        <!-- 指标卡 2：暗改预警数（点击过滤定位） -->
        <div
          class="metric-card clickable-card"
          :class="{ 'danger-card': summary.critical_change_count > 0 }"
          @click="focusCriticalFilter"
        >
          <div class="metric-label">
            关键要素暗改预警
            <span class="click-hint">点击过滤定位 →</span>
          </div>
          <div
            class="metric-value"
            :class="summary.critical_change_count > 0 ? 'danger-val' : 'safe-val'"
          >
            {{ summary.critical_change_count }} <span class="unit">处</span>
          </div>
          <div class="metric-sub">
            覆盖金额比例 · 管辖争议 · 主体反转 · 否定语气 · 期限口径
          </div>
        </div>

        <!-- 指标卡 3：红线风险消长三态 -->
        <div class="metric-card">
          <div class="metric-label">
            红线规则风险消长（V1 → V2）
            <span
              v-if="riskDelta"
              class="click-hint"
              @click="showRiskDeltaPanel = !showRiskDeltaPanel"
            >
              {{ showRiskDeltaPanel ? '收起明细 ▲' : '查看明细 ▼' }}
            </span>
          </div>
          <div v-if="riskDelta" class="delta-badges">
            <div class="delta-pill resolved" @click="openRiskDeltaWithTab('resolved')">
              <span class="delta-num">{{ riskDelta.resolved_count }}</span>
              <span class="delta-txt">已消除</span>
            </div>
            <div class="delta-pill persisted" @click="openRiskDeltaWithTab('persisted')">
              <span class="delta-num">{{ riskDelta.persisted_count }}</span>
              <span class="delta-txt">仍存续</span>
            </div>
            <div class="delta-pill new-risk" @click="openRiskDeltaWithTab('new')">
              <span class="delta-num">{{ riskDelta.new_count }}</span>
              <span class="delta-txt">新引入</span>
            </div>
          </div>
          <div v-else class="metric-sub">本次比对未启用红线规则复审</div>
        </div>

        <!-- 指标卡 4：操作区 -->
        <div class="metric-card action-card">
          <div class="metric-label">谈判辅助与报告导出</div>
          <div class="action-buttons">
            <el-button
              type="warning"
              plain
              size="small"
              :loading="batchAssessing"
              @click="handleBatchAssess"
            >
              AI 评估全部变更（≤15条）
            </el-button>
            <el-button type="default" size="small" @click="handleExportCsv">
              导出差异 CSV
            </el-button>
          </div>
          <div class="metric-sub">
            确定性对齐零模型消耗 · AI 评估仅在点击时按需调用
          </div>
        </div>
      </div>

      <!-- 红线风险消长三态展开面板 -->
      <div v-if="riskDelta && showRiskDeltaPanel" class="risk-delta-drawer">
        <div class="risk-delta-header">
          <div class="rd-tabs">
            <button
              class="rd-tab"
              :class="{ active: activeRiskTab === 'new' }"
              @click="activeRiskTab = 'new'"
            >
              V2 新引入风险 ({{ riskDelta.new_count }})
            </button>
            <button
              class="rd-tab"
              :class="{ active: activeRiskTab === 'persisted' }"
              @click="activeRiskTab = 'persisted'"
            >
              跨轮次仍存续风险 ({{ riskDelta.persisted_count }})
            </button>
            <button
              class="rd-tab"
              :class="{ active: activeRiskTab === 'resolved' }"
              @click="activeRiskTab = 'resolved'"
            >
              V2 已消除风险 ({{ riskDelta.resolved_count }})
            </button>
          </div>
          <el-button size="small" text @click="showRiskDeltaPanel = false">关闭</el-button>
        </div>

        <div v-if="currentRiskDeltaList.length === 0" class="rd-empty">
          当前分类下暂无规则风险记录
        </div>
        <div v-else class="rd-list">
          <div v-for="(rf, idx) in currentRiskDeltaList" :key="idx" class="rd-item">
            <el-tag
              size="small"
              :type="rf.risk_level === 'high' ? 'danger' : rf.risk_level === 'medium' ? 'warning' : 'info'"
            >
              {{ rf.risk_level.toUpperCase() }}
            </el-tag>
            <span class="rd-rule-name">[{{ rf.rule_id }}] {{ rf.rule_name }}</span>
            <span class="rd-clause-loc">
              <template v-if="rf.v1_clause_no && rf.v2_clause_no">
                {{ rf.v1_clause_no }} → {{ rf.v2_clause_no }}
              </template>
              <template v-else>
                {{ rf.v2_clause_no || rf.v1_clause_no || '全篇' }}
              </template>
            </span>
            <span class="rd-reason">{{ rf.reason }}</span>
          </div>
        </div>
      </div>

      <!-- 过滤胶囊工具栏 -->
      <div id="diff-workbench-list" class="filter-bar">
        <div class="filter-pills">
          <button
            class="pill-btn"
            :class="{ active: activeFilter === 'all_changed' }"
            @click="activeFilter = 'all_changed'"
          >
            全部变更 ({{ totalChangedCount }})
          </button>
          <button
            class="pill-btn pill-critical"
            :class="{ active: activeFilter === 'critical' }"
            @click="activeFilter = 'critical'"
          >
            暗改 ({{ summary.critical_change_count }})
          </button>
          <button
            class="pill-btn"
            :class="{ active: activeFilter === 'modified' }"
            @click="activeFilter = 'modified'"
          >
            修改 ({{ summary.modified_count }})
          </button>
          <button
            class="pill-btn"
            :class="{ active: activeFilter === 'added' }"
            @click="activeFilter = 'added'"
          >
            新增 ({{ summary.added_count }})
          </button>
          <button
            class="pill-btn"
            :class="{ active: activeFilter === 'deleted' }"
            @click="activeFilter = 'deleted'"
          >
            删除 ({{ summary.deleted_count }})
          </button>
          <button
            class="pill-btn pill-muted"
            :class="{ active: activeFilter === 'renumbered' }"
            @click="activeFilter = 'renumbered'"
          >
            仅顺延 ({{ summary.renumbered_count }} · 默认折叠)
          </button>
          <button
            class="pill-btn pill-muted"
            :class="{ active: activeFilter === 'unchanged' }"
            @click="activeFilter = 'unchanged'"
          >
            未改 ({{ summary.unchanged_count }} · 默认折叠)
          </button>
        </div>

        <div class="filter-toggles">
          <template v-if="activeFilter === 'all_changed'">
            <label class="mini-toggle">
              <input v-model="showRenumberedInAll" type="checkbox" />
              <span>展开仅顺延 ({{ summary.renumbered_count }})</span>
            </label>
            <label class="mini-toggle">
              <input v-model="showUnchangedInAll" type="checkbox" />
              <span>展开未改 ({{ summary.unchanged_count }})</span>
            </label>
          </template>
          <label class="mini-toggle">
            <input v-model="showInlineDelInV2" type="checkbox" />
            <span>右侧合并显示红绿删除线</span>
          </label>
        </div>
      </div>

      <!-- 双栏对照表头 -->
      <div class="diff-columns-header">
        <div class="col-head">
          V1 基准稿：<strong>{{ diffResult.base_label }}</strong>
        </div>
        <div class="col-head">
          V2 修订稿：<strong>{{ diffResult.target_label }}</strong>
        </div>
      </div>

      <!-- 双栏对照列表 -->
      <div v-if="filteredItems.length === 0" class="empty-diff-box">
        <el-empty description="当前过滤条件下无匹配条款（可点击上方胶囊切换查看「仅顺延」或「未改」条款）" />
      </div>

      <div v-else class="diff-list">
        <div
          v-for="item in filteredItems"
          :key="item.item_id"
          class="diff-row-card"
          :class="{
            'is-critical': item.is_critical_change,
            'is-renumbered': item.diff_type === 'renumbered',
            'is-added': item.diff_type === 'added',
            'is-deleted': item.diff_type === 'deleted',
          }"
        >
          <!-- 行顶部元信息与操作栏 -->
          <div class="diff-row-toolbar">
            <div class="row-badges">
              <span class="type-badge" :class="`dtype-${item.diff_type}`">
                {{ diffTypeLabel(item.diff_type) }}
              </span>

              <span v-if="item.v1_clause_no === '首部' || item.v2_clause_no === '首部'" class="header-clause-badge">
                合同首部（主体/金额核心区）
              </span>

              <span v-if="item.diff_type === 'renumbered'" class="renumber-hint-badge">
                仅条款号顺延（{{ item.v1_clause_no }} → {{ item.v2_clause_no }}），正文一字未改
              </span>

              <template v-if="item.is_critical_change">
                <span class="critical-alert-badge">暗改预警</span>
                <span
                  v-for="tag in item.critical_tags"
                  :key="tag"
                  class="critical-tag-pill"
                >
                  {{ tag }}
                </span>
              </template>

              <span
                v-if="item.diff_type === 'modified' || item.diff_type === 'split' || item.diff_type === 'merged'"
                class="sim-badge"
              >
                重合度 {{ (item.similarity * 100).toFixed(0) }}%
              </span>
            </div>

            <!-- 变更行专属操作：AI 评估 & 重写回击 -->
            <div v-if="isChangedRow(item)" class="row-actions">
              <el-button
                size="small"
                type="warning"
                plain
                :loading="Boolean(assessingIds[item.item_id])"
                @click="handleAssessSingle(item)"
              >
                AI 评估
              </el-button>
              <el-button
                size="small"
                type="primary"
                plain
                @click="openRewriteModal(item)"
              >
                重写回击
              </el-button>
            </div>
          </div>

          <!-- 左右双栏正文对照 -->
          <div class="diff-side-by-side">
            <!-- 左栏：V1 基准稿 -->
            <div class="diff-pane pane-v1">
              <div class="pane-clause-no">
                <span v-if="item.v1_clause_no" class="cno-tag">{{ item.v1_clause_no }}</span>
                <span v-else class="cno-empty">（V1 无对应条款）</span>
                <span v-if="item.v1_title" class="ctitle">{{ item.v1_title }}</span>
              </div>

              <div v-if="!item.v1_text" class="pane-placeholder">
                — 本条为 V2 新增条款 —
              </div>
              <div v-else class="pane-text">
                <template
                  v-if="item.diff_type === 'modified' || item.diff_type === 'split' || item.diff_type === 'merged'"
                >
                  <template v-for="(op, idx) in item.diff_ops" :key="idx">
                    <del v-if="op.op === 'delete'" class="diff-del">{{ op.text }}</del>
                    <span v-else-if="op.op === 'equal'">{{ op.text }}</span>
                  </template>
                </template>
                <template v-else-if="item.diff_type === 'deleted'">
                  <del class="diff-del">{{ item.v1_text }}</del>
                </template>
                <template v-else>
                  {{ item.v1_text }}
                </template>
              </div>
            </div>

            <!-- 右栏：V2 修订稿 -->
            <div class="diff-pane pane-v2">
              <div class="pane-clause-no">
                <span v-if="item.v2_clause_no" class="cno-tag v2-cno">{{ item.v2_clause_no }}</span>
                <span v-else class="cno-empty">（已在 V2 中删除）</span>
                <span v-if="item.v2_title" class="ctitle">{{ item.v2_title }}</span>
              </div>

              <div v-if="!item.v2_text" class="pane-placeholder deleted-placeholder">
                — 该条款已在 V2 修订稿中被整体删除 —
              </div>
              <div v-else class="pane-text">
                <template
                  v-if="item.diff_type === 'modified' || item.diff_type === 'split' || item.diff_type === 'merged'"
                >
                  <template v-for="(op, idx) in item.diff_ops" :key="idx">
                    <del v-if="op.op === 'delete' && showInlineDelInV2" class="diff-del">{{ op.text }}</del>
                    <ins v-else-if="op.op === 'insert'" class="diff-ins">{{ op.text }}</ins>
                    <span v-else-if="op.op === 'equal'">{{ op.text }}</span>
                  </template>
                </template>
                <template v-else-if="item.diff_type === 'added'">
                  <ins class="diff-ins">{{ item.v2_text }}</ins>
                </template>
                <template v-else>
                  {{ item.v2_text }}
                </template>
              </div>
            </div>
          </div>

          <!-- 单条 AI 评估结果展示条 -->
          <div v-if="assessMap[item.item_id]" class="ai-assess-banner">
            <div class="assess-top">
              <el-tag :type="ratingTagType(assessMap[item.item_id]?.rating || 'neutral')" size="small" effect="dark">
                {{ ratingLabel(assessMap[item.item_id]?.rating || 'neutral') }}
              </el-tag>
              <span class="assess-analysis">
                <strong>AI 利弊剖析：</strong>{{ assessMap[item.item_id]?.analysis }}
              </span>
            </div>
            <div v-if="assessMap[item.item_id]?.counter_proposal" class="assess-counter">
              <span><strong>谈判回击建议：</strong>{{ assessMap[item.item_id]?.counter_proposal }}</span>
              <el-button
                size="small"
                text
                type="primary"
                @click="copyText(assessMap[item.item_id]?.counter_proposal || '', '谈判回击建议')"
              >
                复制话术
              </el-button>
            </div>
          </div>
        </div>
      </div>
    </template>

    <!-- 重写回击示范条款弹窗（复用 T55 /api/qa/rewrite-clause） -->
    <el-dialog
      v-model="rewriteDialogVisible"
      title="生成谈判回击示范条款"
      width="680px"
      destroy-on-close
    >
      <div v-if="rewriteTargetItem" class="rewrite-modal-body">
        <div class="rewrite-field">
          <div class="field-label">我方回击修改要求（可微调后重新生成）：</div>
          <div class="suggestion-input-row">
            <el-input
              v-model="rewriteCustomSuggestion"
              type="textarea"
              :rows="2"
              placeholder="输入针对对方修订稿的回改方向..."
            />
            <el-button
              type="primary"
              plain
              :loading="rewriteLoading"
              @click="executeRewriteClause"
            >
              重新生成
            </el-button>
          </div>
        </div>

        <div class="rewrite-compare-box">
          <div class="rc-block rc-old">
            <div class="rc-block-title">对方 V2 修订稿 / 原条款：</div>
            <div class="rc-old-text">
              {{ rewriteTargetItem.v2_text || rewriteTargetItem.v1_text }}
            </div>
          </div>

          <div class="rc-block rc-new">
            <div class="rc-block-title">AI 生成的我方回击修订条文：</div>
            <el-skeleton v-if="rewriteLoading" :rows="4" animated />
            <template v-else-if="rewrittenClause">
              <div class="rc-new-text">{{ rewrittenClause }}</div>
              <div v-if="rewriteExplanation" class="rc-explanation">
                <strong>修订要点：</strong>{{ rewriteExplanation }}
              </div>
            </template>
            <div v-else class="rc-empty">点击上方「重新生成」获取示范条文</div>
          </div>
        </div>
      </div>

      <template #footer>
        <el-button @click="rewriteDialogVisible = false">关闭</el-button>
        <el-button
          type="primary"
          :disabled="!rewrittenClause"
          @click="copyText(rewrittenClause, '回击示范条款')"
        >
          一键复制回击条款
        </el-button>
      </template>
    </el-dialog>

    <!-- T83：双版本比对历史抽屉 -->
    <el-drawer
      v-model="historyDrawerVisible"
      title="双版本比对历史记录"
      size="460px"
      append-to-body
    >
      <div class="diff-history-toolbar">
        <el-input
          v-model="historyKeyword"
          placeholder="搜索合同标题或文件名..."
          clearable
          @keyup.enter="fetchDiffHistory"
          @clear="fetchDiffHistory"
        />
        <el-button :loading="historyLoading" @click="fetchDiffHistory">查询</el-button>
      </div>

      <div v-loading="historyLoading" class="diff-history-list">
        <div v-if="!historyLoading && !historyRecords.length" class="diff-history-empty">
          暂无历史比对记录，完成一次双版本比对后将自动留档。
        </div>

        <div
          v-for="rec in historyRecords"
          :key="rec.id"
          class="diff-history-card"
          :class="{ 'is-current': currentRecordId === rec.id }"
        >
          <div class="dh-card-top">
            <span class="dh-card-title">#{{ rec.id }} {{ rec.title }}</span>
            <el-tag
              v-if="rec.assessed_count > 0"
              type="success"
              size="small"
              effect="light"
            >
              已评估 {{ rec.assessed_count }} 处
            </el-tag>
            <el-tag v-else type="info" size="small" effect="plain">
              仅确定性比对
            </el-tag>
          </div>
          <div class="dh-card-meta">
            <span>相似度 {{ (rec.overall_similarity * 100).toFixed(1) }}%</span>
            <span>修改 {{ rec.modified_count }}</span>
            <span>暗改 {{ rec.critical_change_count }}</span>
            <span>顺延 {{ rec.renumbered_count }}</span>
            <span v-if="rec.assess_cost != null && rec.assess_cost > 0">
              AI 费用 ¥{{ rec.assess_cost.toFixed(4) }}
            </span>
          </div>
          <div class="dh-card-sub">
            <span>{{ rec.creator_name || '未知用户' }}</span>
            <span>{{ rec.updated_at || rec.created_at || '' }}</span>
          </div>
          <div class="dh-card-actions">
            <el-button
              type="primary"
              size="small"
              :loading="historyOpeningId === rec.id"
              @click="handleOpenHistoryRecord(rec)"
            >
              回看
            </el-button>
            <el-button
              type="danger"
              plain
              size="small"
              :loading="historyDeletingId === rec.id"
              @click="handleDeleteHistoryRecord(rec)"
            >
              删除
            </el-button>
          </div>
        </div>
      </div>
    </el-drawer>
  </div>
</template>

<style scoped>
.diff-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.page-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
}

.page-header-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-shrink: 0;
}

.diff-history-toolbar {
  display: flex;
  gap: 8px;
  margin-bottom: 14px;
}

.diff-history-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-height: 120px;
}

.diff-history-empty {
  padding: 28px 16px;
  text-align: center;
  font-size: 13px;
  color: #94a3b8;
  background: #f8fafc;
  border-radius: 8px;
  border: 1px dashed #cbd5e1;
}

.diff-history-card {
  padding: 12px 14px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #ffffff;
  display: flex;
  flex-direction: column;
  gap: 8px;
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}

.diff-history-card:hover,
.diff-history-card.is-current {
  border-color: #60a5fa;
  box-shadow: 0 2px 8px rgba(37, 99, 235, 0.08);
}

.dh-card-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.dh-card-title {
  font-size: 13.5px;
  font-weight: 600;
  color: #1e293b;
  line-height: 1.4;
  word-break: break-all;
}

.dh-card-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 12px;
  color: #475569;
}

.dh-card-sub {
  display: flex;
  justify-content: space-between;
  font-size: 11.5px;
  color: #94a3b8;
}

.dh-card-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

.page-title {
  margin: 0;
  font-size: 20px;
  font-weight: 700;
  color: #1e293b;
}

.page-subtitle {
  margin: 4px 0 0;
  font-size: 13px;
  color: #64748b;
}

/* 双源选择卡片 */
.source-card {
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  padding: 18px;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.04);
}

.source-grid {
  display: grid;
  grid-template-columns: 1fr 48px 1fr;
  gap: 12px;
  align-items: stretch;
}

@media (max-width: 960px) {
  .source-grid {
    grid-template-columns: 1fr;
  }
  .vs-divider {
    display: none;
  }
}

.source-box {
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  padding: 14px;
  background: #f8fafc;
}

.source-box-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
}

.version-badge {
  font-size: 13px;
  font-weight: 700;
  padding: 4px 10px;
  border-radius: 6px;
}

.v1-badge {
  background: #e0f2fe;
  color: #0369a1;
}

.v2-badge {
  background: #fef3c7;
  color: #b45309;
}

.task-select-row {
  display: flex;
  gap: 8px;
  align-items: center;
}

.lock-hint {
  margin-top: 8px;
  font-size: 12px;
  color: #0284c7;
}

.upload-inner {
  padding: 10px 6px;
  text-align: center;
}

.upload-icon {
  font-size: 24px;
  margin-bottom: 4px;
}

.upload-picked {
  font-size: 13px;
  color: #0f172a;
}

.upload-placeholder {
  font-size: 12px;
  color: #64748b;
  line-height: 1.5;
}

.vs-divider {
  display: flex;
  align-items: center;
  justify-content: center;
}

.vs-circle {
  width: 36px;
  height: 36px;
  border-radius: 50%;
  background: #f1f5f9;
  border: 1px solid #cbd5e1;
  color: #475569;
  font-size: 12px;
  font-weight: 800;
  display: flex;
  align-items: center;
  justify-content: center;
}

.source-footer {
  margin-top: 14px;
  padding-top: 14px;
  border-top: 1px dashed #e2e8f0;
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}

.footer-options {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 16px;
  font-size: 13px;
  color: #475569;
}

.opt-item {
  display: flex;
  align-items: center;
  gap: 6px;
}

/* 顶部 4 指标卡 */
.metrics-grid {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 14px;
}

@media (max-width: 1100px) {
  .metrics-grid {
    grid-template-columns: repeat(2, 1fr);
  }
}

.metric-card {
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 6px;
}

.clickable-card {
  cursor: pointer;
  transition: transform 0.15s ease, box-shadow 0.15s ease;
}

.clickable-card:hover {
  transform: translateY(-2px);
  box-shadow: 0 4px 12px rgba(220, 38, 38, 0.12);
}

.danger-card {
  border-color: #fecaca;
  background: linear-gradient(180deg, #fff5f5 0%, #ffffff 100%);
}

.metric-label {
  font-size: 12px;
  font-weight: 600;
  color: #64748b;
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.click-hint {
  font-size: 11px;
  color: #2563eb;
  cursor: pointer;
}

.metric-value {
  font-size: 26px;
  font-weight: 800;
  line-height: 1.2;
}

.primary-val {
  color: #0f172a;
}

.danger-val {
  color: #dc2626;
}

.safe-val {
  color: #16a34a;
}

.unit {
  font-size: 13px;
  font-weight: 500;
}

.metric-sub {
  font-size: 11px;
  color: #64748b;
}

/* 红线风险三态胶囊 */
.delta-badges {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 6px;
  margin: 2px 0;
}

.delta-pill {
  border-radius: 8px;
  padding: 6px 4px;
  text-align: center;
  cursor: pointer;
  border: 1px solid transparent;
}

.delta-pill.resolved {
  background: #f0fdf4;
  border-color: #bbf7d0;
  color: #15803d;
}

.delta-pill.persisted {
  background: #fffbeb;
  border-color: #fde68a;
  color: #b45309;
}

.delta-pill.new-risk {
  background: #fef2f2;
  border-color: #fecaca;
  color: #b91c1c;
}

.delta-num {
  display: block;
  font-size: 16px;
  font-weight: 800;
}

.delta-txt {
  font-size: 11px;
}

.action-buttons {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin: 4px 0;
}

.action-buttons :deep(.el-button + .el-button) {
  margin-left: 0 !important;
}

/* 风险消长展开面板 */
.risk-delta-drawer {
  background: #ffffff;
  border: 1px solid #cbd5e1;
  border-radius: 10px;
  padding: 12px 16px;
}

.risk-delta-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  border-bottom: 1px solid #e2e8f0;
  padding-bottom: 8px;
  margin-bottom: 10px;
}

.rd-tabs {
  display: flex;
  gap: 8px;
}

.rd-tab {
  border: 1px solid #e2e8f0;
  background: #f8fafc;
  border-radius: 6px;
  padding: 5px 12px;
  font-size: 12px;
  cursor: pointer;
}

.rd-tab.active {
  background: #1e293b;
  color: #ffffff;
  border-color: #1e293b;
}

.rd-empty {
  font-size: 12px;
  color: #94a3b8;
  padding: 8px 0;
}

.rd-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 220px;
  overflow-y: auto;
}

.rd-item {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  padding: 6px 8px;
  background: #f8fafc;
  border-radius: 6px;
}

.rd-rule-name {
  font-weight: 700;
  color: #1e293b;
}

.rd-clause-loc {
  color: #0369a1;
  font-weight: 600;
}

.rd-reason {
  color: #475569;
  flex: 1;
}

/* 过滤胶囊栏 */
.filter-bar {
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  padding: 10px 14px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.filter-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.pill-btn {
  border: 1px solid #cbd5e1;
  background: #f8fafc;
  color: #334155;
  border-radius: 999px;
  padding: 5px 13px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: all 0.15s;
}

.pill-btn:hover {
  border-color: #94a3b8;
}

.pill-btn.active {
  background: #1e293b;
  color: #ffffff;
  border-color: #1e293b;
}

.pill-btn.pill-critical {
  border-color: #fca5a5;
  color: #b91c1c;
  background: #fef2f2;
}

.pill-btn.pill-critical.active {
  background: #dc2626;
  color: #ffffff;
  border-color: #dc2626;
}

.pill-btn.pill-muted {
  color: #64748b;
  border-style: dashed;
}

.filter-toggles {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 14px;
}

.mini-toggle {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  color: #475569;
  cursor: pointer;
}

/* 双栏对照头部 */
.diff-columns-header {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
  padding: 8px 14px;
  background: #f1f5f9;
  border-radius: 8px;
  font-size: 13px;
  color: #334155;
}

/* 条款对照卡片 */
.diff-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.diff-row-card {
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  overflow: hidden;
}

.diff-row-card.is-critical {
  border: 1.5px solid #f87171;
  box-shadow: 0 2px 8px rgba(239, 68, 68, 0.08);
}

.diff-row-card.is-renumbered {
  border-color: #e2e8f0;
  background: #fcfcfd;
}

.diff-row-toolbar {
  padding: 8px 14px;
  background: #f8fafc;
  border-bottom: 1px solid #f1f5f9;
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.is-critical .diff-row-toolbar {
  background: #fef2f2;
  border-bottom-color: #fee2e2;
}

.row-badges {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.type-badge {
  font-size: 11px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 4px;
}

.dtype-modified,
.dtype-split,
.dtype-merged {
  background: #dbeafe;
  color: #1d4ed8;
}

.dtype-added {
  background: #dcfce7;
  color: #15803d;
}

.dtype-deleted {
  background: #fee2e2;
  color: #b91c1c;
}

.dtype-renumbered,
.dtype-unchanged {
  background: #e2e8f0;
  color: #475569;
}

.header-clause-badge {
  font-size: 11px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 4px;
  background: #ede9fe;
  color: #6d28d9;
}

.renumber-hint-badge {
  font-size: 11px;
  color: #64748b;
  background: #f1f5f9;
  padding: 2px 8px;
  border-radius: 4px;
}

.critical-alert-badge {
  font-size: 11px;
  font-weight: 800;
  padding: 2px 8px;
  border-radius: 4px;
  background: #dc2626;
  color: #ffffff;
}

.critical-tag-pill {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
  background: #fee2e2;
  color: #991b1b;
  border: 1px solid #fca5a5;
}

.sim-badge {
  font-size: 11px;
  color: #64748b;
}

.row-actions {
  display: flex;
  align-items: center;
  gap: 6px;
}

.row-actions :deep(.el-button + .el-button) {
  margin-left: 0 !important;
}

/* 左右双栏 */
.diff-side-by-side {
  display: grid;
  grid-template-columns: 1fr 1fr;
  divide-x: 1px solid #f1f5f9;
}

@media (max-width: 900px) {
  .diff-side-by-side {
    grid-template-columns: 1fr;
  }
}

.diff-pane {
  padding: 12px 14px;
  min-width: 0;
}

.pane-v1 {
  border-right: 1px solid #f1f5f9;
}

.pane-clause-no {
  margin-bottom: 6px;
  display: flex;
  align-items: center;
  gap: 6px;
}

.cno-tag {
  font-size: 12px;
  font-weight: 700;
  color: #0369a1;
  background: #e0f2fe;
  padding: 1px 7px;
  border-radius: 4px;
}

.cno-tag.v2-cno {
  color: #b45309;
  background: #fef3c7;
}

.cno-empty {
  font-size: 12px;
  color: #94a3b8;
  font-style: italic;
}

.ctitle {
  font-size: 12px;
  font-weight: 600;
  color: #334155;
}

.pane-placeholder {
  font-size: 12px;
  color: #94a3b8;
  font-style: italic;
  padding: 12px 0;
}

.deleted-placeholder {
  color: #ef4444;
}

.pane-text {
  font-size: 13.5px;
  line-height: 1.75;
  color: #1e293b;
  white-space: pre-wrap;
  word-break: break-word;
}

/* 红绿 <del> 与 <ins> 样式 */
.diff-del {
  background-color: #fee2e2;
  color: #991b1b;
  text-decoration: line-through;
  padding: 1px 2px;
  border-radius: 3px;
}

.diff-ins {
  background-color: #dcfce7;
  color: #166534;
  text-decoration: none;
  font-weight: 600;
  padding: 1px 2px;
  border-radius: 3px;
  border-bottom: 1.5px solid #22c55e;
}

/* 单行 AI 评估横幅 */
.ai-assess-banner {
  border-top: 1px dashed #cbd5e1;
  background: #f8fafc;
  padding: 10px 14px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12.5px;
}

.assess-top {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.assess-analysis {
  color: #1e293b;
}

.assess-counter {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  color: #0369a1;
  background: #f0f9ff;
  padding: 6px 10px;
  border-radius: 6px;
}

/* 重写回击弹窗 */
.rewrite-modal-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.field-label {
  font-size: 12px;
  font-weight: 600;
  color: #475569;
  margin-bottom: 6px;
}

.suggestion-input-row {
  display: flex;
  gap: 8px;
  align-items: stretch;
}

.rewrite-compare-box {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.rc-block {
  padding: 12px;
  border-radius: 8px;
  font-size: 13px;
  line-height: 1.65;
}

.rc-block-title {
  font-size: 12px;
  font-weight: 700;
  margin-bottom: 6px;
}

.rc-old {
  background: #fef2f2;
  border: 1px solid #fecaca;
}

.rc-old-text {
  color: #991b1b;
  text-decoration: line-through;
  white-space: pre-wrap;
}

.rc-new {
  background: #f0fdf4;
  border: 1px solid #bbf7d0;
}

.rc-new-text {
  color: #166534;
  font-weight: 600;
  white-space: pre-wrap;
}

.rc-explanation {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed #86efac;
  font-size: 12px;
  color: #15803d;
}
</style>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { knowledgeApi } from '@/api'
import { downloadBlob } from '@/api/download'
import type {
  LawSyncResult,
  StatuteItem,
  StatuteParseCandidateItem,
  StatuteSortBy,
  StatuteSortOrder,
  StatuteVerifyResult,
  StatuteVerifyStatus,
  TemplateMetaItem,
  TemplateUploadResponse,
} from '@/api/types'
import { useAuthStore } from '@/stores/auth'

interface SmartCandidateRow extends StatuteParseCandidateItem {
  selected: boolean
  showDiffs: boolean
}

const router = useRouter()
const authStore = useAuthStore()

// 顶部模式切换：statutes（法规条文库）| templates（我方标准合同模板）
const activeTab = ref<'statutes' | 'templates'>('statutes')
// 窄屏（<1360px）隐藏更新时间列，保证法条表格完整显示
const isNarrow = ref<boolean>(typeof window !== 'undefined' && window.innerWidth < 1360)

// ── 1. 法规条文库状态 ─────────────────────────────────────────────
const loadingStatutes = ref<boolean>(false)
const keywordFilter = ref<string>('')
const lawFilter = ref<string>('')
const statutesList = ref<StatuteItem[]>([])
const availableLaws = ref<string[]>([])
const statutesMeta = ref<{ count?: number; updated_at?: string; source?: string }>({})
const currentPage = ref<number>(1)
const pageSize = ref<number>(15)
const statuteSortBy = ref<StatuteSortBy>('created_at')
const statuteSortOrder = ref<StatuteSortOrder>('desc')

// ── 章节/范围筛选（纯前端客户端过滤，不动后端与底表数据） ──────────────
// 默认「合同审查常用」：民法典仅放行合同审查高相关区间
//（总则编 133~204 = 民事法律行为/代理/诉讼时效 + 物权编 386~457 = 担保物权分编 + 合同编 463~988），
// 司法解释与专项法规整体放行；切「全部条文」即回全量 1788 条，查验能力不受损。
const scopeFilter = ref<string>('common')

const scopeOptions = [
  { label: '合同审查常用（合同编 + 司法解释 + 物权/总则重点）', value: 'common' },
  { label: '民法典 · 合同编（第463~988条）', value: 'mfd_contract' },
  { label: '民法典 · 总则编（第1~204条）', value: 'mfd_zongze' },
  { label: '民法典 · 物权编（第205~462条）', value: 'mfd_wuquan' },
  { label: '民法典 · 侵权责任编（第1164~1260条）', value: 'mfd_qinquan' },
  { label: '民法典 · 人格权/婚姻/继承编（第989~1163条）', value: 'mfd_renge' },
  {
    label: '专项单行法规（招投标/政府采购/支付条例/反不正当竞争/著作权/劳动合同）',
    value: 'special',
  },
  { label: '全部条文（全量底表）', value: 'all' },
]

const MFD_LAW_NAME = '《中华人民共和国民法典》'
const SCOPE_RANGES: Record<string, Array<[number, number]>> = {
  common: [
    [133, 204],
    [386, 457],
    [463, 988],
  ],
  mfd_contract: [[463, 988]],
  mfd_zongze: [[1, 204]],
  mfd_wuquan: [[205, 462]],
  mfd_qinquan: [[1164, 1260]],
  mfd_renge: [[989, 1163]],
}

// 中文条文号 -> 阿拉伯数字（支持 一/十/两/零/百/千 组合，如 第五百八十五条 -> 585）
function cnArticleToNumber(article: string): number | null {
  const matched = /^第([一二三四五六七八九十百千零两]+)条/.exec((article || '').trim())
  if (!matched) return null
  const digitMap: Record<string, number> = {
    零: 0, 一: 1, 两: 2, 二: 2, 三: 3, 四: 4, 五: 5, 六: 6, 七: 7, 八: 8, 九: 9,
  }
  let section = 0
  let digit = 0
  for (const ch of matched[1]) {
    if (ch in digitMap) {
      digit = digitMap[ch]
    } else if (ch === '十') {
      section += (digit || 1) * 10
      digit = 0
    } else if (ch === '百') {
      section += (digit || 1) * 100
      digit = 0
    } else if (ch === '千') {
      section += (digit || 1) * 1000
      digit = 0
    }
  }
  return section + digit
}

const scopedStatutes = computed<StatuteItem[]>(() => {
  // 专项单行法规视图：6 部单行法（民法典与最高法司法解释之外的全部白名单法规）
  if (scopeFilter.value === 'special') {
    return statutesList.value.filter(
      (item) => item.law !== MFD_LAW_NAME && !item.law.startsWith('最高人民法院'),
    )
  }
  const ranges = SCOPE_RANGES[scopeFilter.value]
  if (!ranges) return statutesList.value
  // 五个分编视图只看民法典本身；仅「常用」视图放行司法解释与专项法规
  const mfdOnly = scopeFilter.value !== 'common'
  return statutesList.value.filter((item) => {
    if (item.law !== MFD_LAW_NAME) return !mfdOnly
    const num = cnArticleToNumber(item.article)
    if (num === null) return true
    return ranges.some(([lo, hi]) => num >= lo && num <= hi)
  })
})

function handleScopeChange(): void {
  currentPage.value = 1
}

const statuteSortOptions = [
  { label: '添加时间', value: 'created_at' },
  { label: '修改时间', value: 'updated_at' },
  { label: '法规名称', value: 'law' },
  { label: '主旨简称', value: 'title' },
]

const pagedStatutes = computed<StatuteItem[]>(() => {
  const start = (currentPage.value - 1) * pageSize.value
  return scopedStatutes.value.slice(start, start + pageSize.value)
})

// 新增/编辑单条法条弹窗状态
const statuteDialogVisible = ref<boolean>(false)
const isEditingStatute = ref<boolean>(false)
const savingStatute = ref<boolean>(false)
const verifyingSingle = ref<boolean>(false)
const manualVerifyResult = ref<StatuteVerifyResult | null>(null)
const targetLawOrig = ref<string>('')
const targetArticleOrig = ref<string>('')
const keywordsInputStr = ref<string>('')
const statuteForm = ref<StatuteItem>({
  law: '《中华人民共和国民法典》',
  article: '',
  title: '',
  keywords: [],
  content: '',
})

// JSON 批量导入弹窗状态
const importDialogVisible = ref<boolean>(false)
const importingBatch = ref<boolean>(false)
const importMode = ref<'append' | 'replace'>('append')
const importJsonText = ref<string>('')
const fileInputRef = ref<HTMLInputElement | null>(null)

// ── T63 AI 辅助智能导入与真伪核验弹窗状态 ─────────────────────────
const smartImportDialogVisible = ref<boolean>(false)
const smartLawHint = ref<string>('《中华人民共和国民法典》')
const smartRawText = ref<string>('')
const parsingSmart = ref<boolean>(false)
const confirmingSmartImport = ref<boolean>(false)
const smartCandidates = ref<SmartCandidateRow[]>([])

// ── T64 法条库一键同步（白名单权威库）与离线底表升级状态 ──────────
const syncingLaws = ref<boolean>(false)
const syncDialogVisible = ref<boolean>(false)
const lastSyncRecord = ref<LawSyncResult | null>(null)
const exportingSyncPkg = ref<boolean>(false)
const importingSyncPkg = ref<boolean>(false)
const syncOfflineLawName = ref<string>('')
const syncPkgFileInputRef = ref<HTMLInputElement | null>(null)

const VERIFY_STATUS_META: Record<
  StatuteVerifyStatus,
  { label: string; colorClass: string }
> = {
  verified: { label: '已核验真品', colorClass: 'v-verified' },
  tampered: { label: '内容疑似篡改', colorClass: 'v-tampered' },
  mismatched_article: { label: '条文号错配', colorClass: 'v-mismatched' },
  not_found: { label: '底表无此条', colorClass: 'v-notfound' },
  unverifiable: { label: '未核验', colorClass: 'v-unverifiable' },
}

function isCandidateSelectable(row: SmartCandidateRow): boolean {
  if (row.conflict) return false
  if (!row.format_valid) return false
  if (row.verify_status === 'tampered' || row.verify_status === 'mismatched_article') {
    return false
  }
  return true
}

const selectableCandidatesCount = computed<number>(() => {
  return smartCandidates.value.filter((c) => isCandidateSelectable(c)).length
})

const selectedSmartCandidates = computed<SmartCandidateRow[]>(() => {
  return smartCandidates.value.filter((c) => c.selected && isCandidateSelectable(c))
})

const isAllSelectableChecked = computed<boolean>(() => {
  const selectable = smartCandidates.value.filter((c) => isCandidateSelectable(c))
  if (selectable.length === 0) return false
  return selectable.every((c) => c.selected)
})

function toggleAllSmartCandidates(e: Event): void {
  const checked = (e.target as HTMLInputElement).checked
  for (const row of smartCandidates.value) {
    if (isCandidateSelectable(row)) {
      row.selected = checked
    } else {
      row.selected = false
    }
  }
}

function getVerifyBadgeLabel(status: StatuteVerifyStatus): string {
  return VERIFY_STATUS_META[status]?.label || status
}

function getVerifyBadgeClass(status: StatuteVerifyStatus): string {
  return VERIFY_STATUS_META[status]?.colorClass || 'v-unverifiable'
}

// ── 2. 标准合同模板在线维护与 T52 自定义上传状态 ─────────────────
const loadingTemplates = ref<boolean>(false)
const savingTemplate = ref<boolean>(false)
const templatesMetaList = ref<TemplateMetaItem[]>([])
const selectedTemplateKey = ref<string>('采购')
const templateFilename = ref<string>('标准采购合同.md')
const templateUpdatedAt = ref<string | null>(null)
const templateContent = ref<string>('')
const templateOrigSnapshot = ref<string>('')

// T52/T68 上传新模板弹窗状态（支持多文件批量上传）
const uploadTplDialogVisible = ref<boolean>(false)
const uploadingTemplate = ref<boolean>(false)
const uploadTplType = ref<string>('')
const uploadSelectedFiles = ref<File[]>([])
const uploadResultList = ref<TemplateUploadResponse[]>([])

const isTemplateDirty = computed<boolean>(() => {
  return templateContent.value !== templateOrigSnapshot.value
})

const currentTemplateMeta = computed<TemplateMetaItem | undefined>(() => {
  return templatesMetaList.value.find((item) => item.type === selectedTemplateKey.value)
})

const parsedTemplateClauses = computed<Array<{ title: string; body: string }>>(() => {
  const raw = (templateContent.value || '').trim()
  if (!raw) return []
  const lines = raw.split(/\r?\n/)
  const blocks: Array<{ title: string; body: string }>[] = []
  const resultBlocks: Array<{ title: string; body: string }> = []
  void blocks
  let currentTitle = '模板首部说明'
  let currentLines: string[] = []

  for (const line of lines) {
    const trimmed = line.trim()
    if (/^(?:#+\s*)?第[零一二三四五六七八九十百千万0-9]+[条章节]/.test(trimmed)) {
      if (currentLines.length > 0) {
        resultBlocks.push({ title: currentTitle, body: currentLines.join('\n').trim() })
      }
      currentTitle = trimmed.replace(/^#+\s*/, '')
      currentLines = []
    } else {
      currentLines.push(line)
    }
  }
  if (currentLines.length > 0) {
    resultBlocks.push({ title: currentTitle, body: currentLines.join('\n').trim() })
  }
  return resultBlocks
})

// ── 法规条文 CRUD 与导入方法 ──────────────────────────────────────
async function fetchStatutes(): Promise<void> {
  if (!authStore.isAdmin) return
  loadingStatutes.value = true
  try {
    const res = await knowledgeApi.listStatutes({
      keyword: keywordFilter.value.trim() || undefined,
      law: lawFilter.value.trim() || undefined,
      sort_by: statuteSortBy.value,
      order: statuteSortOrder.value,
    })
    statutesList.value = res.items || []
    availableLaws.value = res.available_laws || []
    statutesMeta.value = res.meta || {}
    currentPage.value = 1
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    ElMessage.error(axiosErr?.response?.data?.detail || axiosErr?.message || '加载法规库列表失败')
  } finally {
    loadingStatutes.value = false
  }
}

async function fetchLastSyncRecord(): Promise<void> {
  if (!authStore.isAdmin) return
  try {
    const res = await knowledgeApi.getLastSync()
    lastSyncRecord.value = res
  } catch {
    // 静默忽略首次加载异常
  }
}

function handleSearchStatutes(): void {
  currentPage.value = 1
  fetchStatutes()
}

function handleStatuteSortChange(): void {
  currentPage.value = 1
  fetchStatutes()
}

function toggleStatuteSortOrder(): void {
  statuteSortOrder.value =
    statuteSortOrder.value === 'desc' ? 'asc' : 'desc'
  handleStatuteSortChange()
}

function handleMoreCommand(cmd: string): void {
  if (cmd === 'add-single') {
    openAddStatuteDialog()
    return
  }
  if (cmd === 'batch-json') {
    openBatchImportDialog()
  }
}

// ── T64 一键同步与离线底表升级方法 ────────────────────────────────
async function handleOneClickSync(): Promise<void> {
  if (syncingLaws.value) return
  syncingLaws.value = true
  try {
    const res = await knowledgeApi.syncLaws()
    lastSyncRecord.value = res
    syncDialogVisible.value = true
    await fetchStatutes()
    if (res.status === 'ok') {
      ElMessage.success(res.message || '权威法条库一键同步完成')
    } else if (res.status === 'partial') {
      ElMessage.warning(res.message || '部分权威法规同步成功，请查看更新清单详情')
    } else {
      ElMessage.warning(res.message || '在线同步未获取到数据，可使用下方离线底表包或官方文档导入')
    }
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    ElMessage.error(
      axiosErr?.response?.data?.detail || axiosErr?.message || '法条库一键同步请求失败',
    )
    syncDialogVisible.value = true
  } finally {
    syncingLaws.value = false
  }
}

function openSyncResultDialog(): void {
  syncDialogVisible.value = true
  void fetchLastSyncRecord()
}

async function handleExportSyncPackage(): Promise<void> {
  if (exportingSyncPkg.value) return
  exportingSyncPkg.value = true
  try {
    const pkg = await knowledgeApi.exportSyncPackage()
    const blob = new Blob([JSON.stringify(pkg, null, 2)], {
      type: 'application/json;charset=utf-8',
    })
    const dateTag = (pkg.exported_at || '').slice(0, 10).replace(/-/g, '') || 'latest'
    downloadBlob(blob, `official-laws-package-${dateTag}.json`)
    ElMessage.success(
      `已导出官方底表离线包（共 ${pkg.total_laws} 部法规、${pkg.total_articles} 条法条）`,
    )
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    ElMessage.error(axiosErr?.response?.data?.detail || axiosErr?.message || '导出离线底表包失败')
  } finally {
    exportingSyncPkg.value = false
  }
}

function triggerSyncPkgFileSelect(): void {
  syncPkgFileInputRef.value?.click()
}

async function handleSyncPkgFileChange(e: Event): Promise<void> {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  input.value = ''

  const fd = new FormData()
  fd.append('file', file)
  if (syncOfflineLawName.value.trim()) {
    fd.append('law', syncOfflineLawName.value.trim())
  }

  importingSyncPkg.value = true
  try {
    const res = await knowledgeApi.importSyncPackage(fd)
    lastSyncRecord.value = res
    await fetchStatutes()
    ElMessage.success(
      `离线升级完成：新增 ${res.added_count} 条、修订更新 ${res.updated_count} 条（底表与法规库已同步刷新）`,
    )
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    ElMessage.error(
      axiosErr?.response?.data?.detail || axiosErr?.message || '导入离线底表包或官方文档失败',
    )
  } finally {
    importingSyncPkg.value = false
  }
}

function openAddStatuteDialog(): void {
  isEditingStatute.value = false
  manualVerifyResult.value = null
  targetLawOrig.value = ''
  targetArticleOrig.value = ''
  keywordsInputStr.value = ''
  statuteForm.value = {
    law: '《中华人民共和国民法典》',
    article: '',
    title: '',
    keywords: [],
    content: '',
  }
  statuteDialogVisible.value = true
}

function openEditStatuteDialog(row: StatuteItem): void {
  isEditingStatute.value = true
  manualVerifyResult.value = null
  targetLawOrig.value = row.law
  targetArticleOrig.value = row.article
  keywordsInputStr.value = (row.keywords || []).join('，')
  statuteForm.value = {
    law: row.law,
    article: row.article,
    title: row.title,
    keywords: [...(row.keywords || [])],
    content: row.content,
  }
  statuteDialogVisible.value = true
}

async function handleManualPreVerify(): Promise<StatuteVerifyResult | null> {
  const law = statuteForm.value.law.trim()
  const article = statuteForm.value.article.trim()
  const content = statuteForm.value.content.trim()
  if (!law || !article || !content) {
    ElMessage.warning('请先填写法规名称、条文编号与法条全文后再执行真伪核验')
    return null
  }
  verifyingSingle.value = true
  try {
    const vRes = await knowledgeApi.verifyStatute({ law, article, content })
    manualVerifyResult.value = vRes
    return vRes
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    ElMessage.error(axiosErr?.response?.data?.detail || axiosErr?.message || '真伪校验请求失败')
    return null
  } finally {
    verifyingSingle.value = false
  }
}

async function handleSaveStatute(): Promise<void> {
  if (savingStatute.value) return
  const law = statuteForm.value.law.trim()
  const article = statuteForm.value.article.trim()
  const title = statuteForm.value.title.trim()
  const content = statuteForm.value.content.trim()

  if (!law || !article || !title || !content) {
    ElMessage.warning('请完整填写法规名称、条文号、主旨简称与条文正文')
    return
  }

  const parsedKeywords = keywordsInputStr.value
    .split(/[,，;；\s]+/)
    .map((s) => s.trim())
    .filter((s) => s.length > 0)

  savingStatute.value = true
  try {
    if (isEditingStatute.value) {
      const res = await knowledgeApi.updateStatute({
        law,
        article,
        target_law: targetLawOrig.value,
        target_article: targetArticleOrig.value,
        title,
        keywords: parsedKeywords,
        content,
      })
      ElMessage.success(res.message || '法条已更新并热刷新 BM25 索引')
    } else {
      // T63 改动 4：手动单条添加保存前调用 statute_verifier 同款校验
      const vRes = await knowledgeApi.verifyStatute({ law, article, content })
      manualVerifyResult.value = vRes
      if (vRes.conflict) {
        ElMessage.error(`保存被阻断：库内已存在 ${law} ${article}（conflict）`)
        return
      }
      if (!vRes.format_valid) {
        ElMessage.error(`格式校验未通过：${vRes.format_errors.join('；')}`)
        return
      }
      if (vRes.verify_status === 'tampered' || vRes.verify_status === 'mismatched_article') {
        ElMessage.error(`真伪校验未通过（${getVerifyBadgeLabel(vRes.verify_status)}）：${vRes.verify_message}`)
        return
      }

      const res = await knowledgeApi.addStatute({
        law,
        article,
        title,
        keywords: parsedKeywords,
        content,
      })
      if (vRes.verify_status === 'unverifiable') {
        ElMessage.warning(res.message || '法条已入库（提示：该法规不在官方底表中，状态为未核验）')
      } else {
        ElMessage.success(res.message || '新法条已通过真伪校验并入库')
      }
    }
    statuteDialogVisible.value = false
    await fetchStatutes()
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    ElMessage.error(axiosErr?.response?.data?.detail || axiosErr?.message || '保存法条失败')
  } finally {
    savingStatute.value = false
  }
}

async function handleDeleteStatute(row: StatuteItem): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确定要从知识库中删除「${row.law} ${row.article}（${row.title}）」吗？删除前系统将自动备份旧版文件。`,
      '删除法条确认',
      {
        confirmButtonText: '确认删除',
        cancelButtonText: '取消',
        type: 'warning',
      },
    )
    const res = await knowledgeApi.deleteStatute(row.law, row.article)
    ElMessage.success(res.message || '已删除法条并刷新检索索引')
    await fetchStatutes()
  } catch (err: unknown) {
    if (err === 'cancel' || err === 'close') return
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    if (axiosErr?.response?.data?.detail || axiosErr?.message) {
      ElMessage.error(axiosErr?.response?.data?.detail || axiosErr?.message || '删除法条失败')
    }
  }
}

// ── T63 AI 智能导入弹窗方法 ────────────────────────────────────────
function openSmartImportDialog(): void {
  smartLawHint.value = '《中华人民共和国民法典》'
  smartRawText.value = ''
  smartCandidates.value = []
  smartImportDialogVisible.value = true
}

function fillSampleSmartText(): void {
  smartLawHint.value = '《中华人民共和国民法典》'
  smartRawText.value =
    '《中华人民共和国民法典》\n' +
    '第五百八十六条 当事人可以约定一方向对方给付定金作为债权的担保。定金合同自实际交付定金时成立。定金的数额由当事人约定；但是，不得超过主合同标的额的百分之二十，超过部分不产生定金的效力。实际交付的定金数额多于或者少于约定数额的，视为变更约定的定金数额。\n\n' +
    '《中华人民共和国招标投标法》\n' +
    '第四十六条 招标人和中标人应当自中标通知书发出之日起三十日内，按照招标文件和中标人的投标文件订立书面合同。招标人和中标人不得再行订立背离合同实质性内容的其他协议。'
}

async function handleParseSmartStatutes(): Promise<void> {
  if (parsingSmart.value) return
  const raw = smartRawText.value.trim()
  if (!raw) {
    ElMessage.warning('请先粘贴需要解析的法条文本（支持单条、多条或整章粘贴）')
    return
  }

  parsingSmart.value = true
  try {
    const res = await knowledgeApi.parse({
      raw_text: raw,
      law_hint: smartLawHint.value.trim() || undefined,
    })
    const list = res.items || res.candidates || []
    smartCandidates.value = list.map((item) => {
      const selectable =
        !item.conflict &&
        item.format_valid &&
        item.verify_status !== 'tampered' &&
        item.verify_status !== 'mismatched_article'
      const autoCheck =
        selectable &&
        (item.verify_status === 'verified' || item.verify_status === 'unverifiable')
      return {
        ...item,
        selected: autoCheck,
        showDiffs:
          item.verify_status === 'tampered' || item.verify_status === 'mismatched_article',
      }
    })
    if (smartCandidates.value.length === 0) {
      ElMessage.warning('未从粘贴文本中拆解出有效法条，请检查文本内容')
    } else {
      ElMessage.success(
        `AI 拆解完成：共识别 ${smartCandidates.value.length} 条候选法条，已完成官方底表真伪比对`,
      )
    }
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    ElMessage.error(
      axiosErr?.response?.data?.detail || axiosErr?.message || 'AI 智能解析法条失败',
    )
  } finally {
    parsingSmart.value = false
  }
}

async function handleConfirmSmartImport(): Promise<void> {
  if (confirmingSmartImport.value) return
  const chosen = selectedSmartCandidates.value
  if (chosen.length === 0) {
    ElMessage.warning('请至少勾选 1 条通过校验且未冲突的候选法条')
    return
  }

  const articlesToImport: StatuteItem[] = chosen.map((c) => ({
    law: c.law,
    article: c.article,
    title: c.title,
    keywords: c.keywords || [],
    content: c.content,
  }))

  confirmingSmartImport.value = true
  try {
    const res = await knowledgeApi.batchImportStatutes({
      mode: 'append',
      articles: articlesToImport,
    })
    ElMessage.success(
      `成功确认入库 ${res.imported_count} 条法条，当前法规库共 ${res.total_count} 条（BM25 检索索引已实时刷新）`,
    )
    smartImportDialogVisible.value = false
    await fetchStatutes()
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    ElMessage.error(axiosErr?.response?.data?.detail || axiosErr?.message || '批量确认入库失败')
  } finally {
    confirmingSmartImport.value = false
  }
}

function openBatchImportDialog(): void {
  importMode.value = 'append'
  importJsonText.value = ''
  importDialogVisible.value = true
}

function triggerJsonFileSelect(): void {
  fileInputRef.value?.click()
}

function handleJsonFileChange(e: Event): void {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  const reader = new FileReader()
  reader.onload = () => {
    importJsonText.value = String(reader.result || '')
    ElMessage.info(`已读取文件「${file.name}」，请核对后点击确认导入`)
  }
  reader.readAsText(file, 'utf-8')
  input.value = ''
}

function fillSampleImportJson(): void {
  const sample: StatuteItem[] = [
    {
      law: '《中华人民共和国招标投标法》',
      article: '第四十六条',
      title: '按招标文件订立书面合同',
      keywords: ['招标投标', '中标通知书', '三十日', '阴阳合同'],
      content:
        '招标人和中标人应当自中标通知书发出之日起三十日内，按照招标文件和中标人的投标文件订立书面合同。招标人和中标人不得再行订立背离合同实质性内容的其他协议。',
    },
  ]
  importJsonText.value = JSON.stringify(sample, null, 2)
}

async function handleConfirmBatchImport(): Promise<void> {
  if (importingBatch.value) return
  const raw = importJsonText.value.trim()
  if (!raw) {
    ElMessage.warning('请粘贴或选择要导入的法条 JSON 内容')
    return
  }

  let parsedArticles: StatuteItem[] = []
  try {
    const parsed = JSON.parse(raw) as unknown
    if (Array.isArray(parsed)) {
      parsedArticles = parsed as StatuteItem[]
    } else if (
      parsed &&
      typeof parsed === 'object' &&
      Array.isArray((parsed as { articles?: unknown }).articles)
    ) {
      parsedArticles = (parsed as { articles: StatuteItem[] }).articles
    } else {
      throw new Error('JSON 须为条文数组 [...] 或包含 articles 数组的对象 {"articles": [...]}')
    }
  } catch (err: unknown) {
    const msg = err instanceof Error ? err.message : 'JSON 语法错误'
    ElMessage.error(`JSON 解析失败：${msg}`)
    return
  }

  if (parsedArticles.length === 0) {
    ElMessage.warning('解析出的法条列表为空')
    return
  }

  importingBatch.value = true
  try {
    const res = await knowledgeApi.batchImportStatutes({
      mode: importMode.value,
      articles: parsedArticles,
    })
    ElMessage.success(
      `成功导入 ${res.imported_count} 条法条，当前知识库共 ${res.total_count} 条（BM25 索引已实时重建）`,
    )
    importDialogVisible.value = false
    await fetchStatutes()
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    ElMessage.error(axiosErr?.response?.data?.detail || axiosErr?.message || '批量导入法条失败')
  } finally {
    importingBatch.value = false
  }
}

// ── 标准合同模板维护与 T52 自定义上传/删除方法 ────────────────────
async function fetchTemplatesListAndDetail(targetKey?: string): Promise<void> {
  if (!authStore.isAdmin) return
  loadingTemplates.value = true
  try {
    const listRes = await knowledgeApi.listTemplates()
    templatesMetaList.value = listRes.items || []
    const availableKeys = templatesMetaList.value.map((t) => t.type)
    let keyToLoad = targetKey || selectedTemplateKey.value || '采购'
    if (availableKeys.length > 0 && !availableKeys.includes(keyToLoad)) {
      keyToLoad = availableKeys[0]
    }
    selectedTemplateKey.value = keyToLoad

    const detail = await knowledgeApi.getTemplateDetail(keyToLoad)
    templateFilename.value = detail.filename
    templateUpdatedAt.value = detail.updated_at
    templateContent.value = detail.content
    templateOrigSnapshot.value = detail.content
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    ElMessage.error(axiosErr?.response?.data?.detail || axiosErr?.message || '读取标准合同模板失败')
  } finally {
    loadingTemplates.value = false
  }
}

async function handleSelectTemplateChange(newKey: string): Promise<void> {
  if (newKey === selectedTemplateKey.value) return
  if (isTemplateDirty.value) {
    try {
      await ElMessageBox.confirm(
        '当前模板有尚未保存的修改，切换模板将丢弃未保存内容，是否继续？',
        '未保存修改提醒',
        {
          confirmButtonText: '放弃修改并切换',
          cancelButtonText: '留在本模板',
          type: 'warning',
        },
      )
    } catch {
      return
    }
  }
  await fetchTemplatesListAndDetail(newKey)
}

async function handleSaveTemplate(): Promise<void> {
  if (savingTemplate.value) return
  const clean = templateContent.value.trim()
  if (!clean) {
    ElMessage.warning('模板 Markdown 内容不能为空')
    return
  }
  savingTemplate.value = true
  try {
    const res = await knowledgeApi.updateTemplate(selectedTemplateKey.value, templateContent.value)
    templateOrigSnapshot.value = templateContent.value
    ElMessage.success(res.message || '标准合同模板已保存并自动备份')
    await fetchTemplatesListAndDetail(selectedTemplateKey.value)
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    ElMessage.error(axiosErr?.response?.data?.detail || axiosErr?.message || '保存标准模板失败')
  } finally {
    savingTemplate.value = false
  }
}

function openUploadTemplateDialog(): void {
  uploadTplType.value = ''
  uploadSelectedFiles.value = []
  uploadResultList.value = []
  uploadTplDialogVisible.value = true
}

/** 从文件名推断模板业务类型：剥「标准」前缀与结尾的 合同/协议/范本/模板，并清洗为合法类型字符 */
function deriveTemplateTypeFromName(name: string): string {
  const stem = name.replace(/\.[^.]+$/, '').trim()
  const cleaned = stem
    .replace(/^标准/, '')
    .replace(/(?:合同|协议|范本|模板)+$/, '')
    .replace(/[^\u4e00-\u9fa5A-Za-z0-9-]+/g, '-')
    .replace(/-{2,}/g, '-')
    .replace(/^-+|-+$/g, '')
    .trim()
  if (!cleaned || /^-+$/.test(cleaned)) return ''
  return cleaned.slice(0, 32)
}

function handleUploadFileSelect(
  uploadFile: { raw?: File; name?: string },
  fileList?: Array<{ raw?: File; name?: string }>,
): void {
  if (fileList) {
    uploadSelectedFiles.value = fileList.map((f) => f.raw).filter((f): f is File => !!f)
  } else if (uploadFile.raw) {
    uploadSelectedFiles.value = [...uploadSelectedFiles.value, uploadFile.raw]
  }
  // 仅单文件时自动回填类型名（多文件逐份按文件名推断）
  if (!uploadTplType.value.trim() && uploadSelectedFiles.value.length === 1 && uploadFile.name) {
    const derived = deriveTemplateTypeFromName(uploadFile.name)
    if (derived) {
      uploadTplType.value = derived
    }
  }
}

function handleUploadFileRemove(
  _uploadFile: { raw?: File; name?: string },
  fileList?: Array<{ raw?: File; name?: string }>,
): void {
  if (fileList) {
    uploadSelectedFiles.value = fileList.map((f) => f.raw).filter((f): f is File => !!f)
  }
}

async function handleConfirmUploadTemplate(): Promise<void> {
  if (uploadingTemplate.value) return
  const manualType = uploadTplType.value.trim()
  if (uploadSelectedFiles.value.length === 0) {
    ElMessage.warning('请选择要上传的合同范本文件（.docx / .pdf / .md / .txt，可按住 Ctrl 多选）')
    return
  }
  if (uploadSelectedFiles.value.length === 1 && !manualType) {
    ElMessage.warning('请输入合同模板类型名称（如：租赁、技术开发、劳务外包）')
    return
  }

  uploadingTemplate.value = true
  uploadResultList.value = []
  const errors: string[] = []
  let lastOkType = ''
  try {
    for (const f of uploadSelectedFiles.value) {
      // 单文件优先用用户输入的类型；多文件逐份从文件名推断（推断失败回退用户输入）
      const rawType =
        uploadSelectedFiles.value.length === 1 && manualType
          ? manualType
          : deriveTemplateTypeFromName(f.name) || manualType
      if (!rawType) {
        errors.push(`${f.name}：未能从文件名推断模板类型，请单独上传并在类型框手动填写`)
        continue
      }
      const fd = new FormData()
      fd.append('type', rawType)
      fd.append('file', f)
      try {
        const res = await knowledgeApi.uploadTemplate(fd)
        uploadResultList.value.push(res)
        lastOkType = res.type
      } catch (err: unknown) {
        const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
        errors.push(`${f.name}：${axiosErr?.response?.data?.detail || axiosErr?.message || '上传并解析模板失败'}`)
      }
    }
    if (uploadResultList.value.length > 0) {
      ElMessage.success(
        `成功上传 ${uploadResultList.value.length} 份模板${errors.length ? `，另有 ${errors.length} 份失败` : ''}`,
      )
      await fetchTemplatesListAndDetail(lastOkType)
    }
    if (errors.length && uploadResultList.value.length === 0) {
      ElMessage.error(errors[0])
    } else if (errors.length) {
      ElMessage.warning(errors.join('；'))
    }
  } finally {
    uploadingTemplate.value = false
  }
}

async function handleDeleteCustomTemplate(tpl: TemplateMetaItem): Promise<void> {
  if (tpl.is_builtin) {
    ElMessage.warning('系统内置标准模板受保护不可删除')
    return
  }
  try {
    await ElMessageBox.confirm(
      `确定要删除自定义标准模板「${tpl.name}（类型：${tpl.type}）」吗？删除前系统将自动备份至 backup/ 目录。`,
      '删除自定义模板确认',
      {
        confirmButtonText: '确认删除',
        cancelButtonText: '取消',
        type: 'warning',
      },
    )
    const res = await knowledgeApi.deleteTemplate(tpl.type)
    ElMessage.success(res.message || `已删除自定义模板「${tpl.type}」`)
    const nextKey = selectedTemplateKey.value === tpl.type ? '采购' : selectedTemplateKey.value
    await fetchTemplatesListAndDetail(nextKey)
  } catch (err: unknown) {
    if (err === 'cancel' || err === 'close') return
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    if (axiosErr?.response?.data?.detail || axiosErr?.message) {
      ElMessage.error(axiosErr?.response?.data?.detail || axiosErr?.message || '删除自定义模板失败')
    }
  }
}

async function handleRenameCustomTemplate(tpl: TemplateMetaItem): Promise<void> {
  if (tpl.is_builtin) {
    ElMessage.warning('系统内置标准模板受保护不可改名')
    return
  }
  try {
    const { value } = await ElMessageBox.prompt(
      '将修改模板的业务类型名称（审查时按该类型自动匹配标准模板），模板文件将同步重命名。',
      `重命名模板「${tpl.name}」`,
      {
        confirmButtonText: '确认改名',
        cancelButtonText: '取消',
        inputValue: tpl.type,
        inputPattern: /^[\u4e00-\u9fa5A-Za-z0-9-]{1,32}$/,
        inputErrorMessage: '仅限中英文/数字/连字符，长度 1-32 字符',
      },
    )
    if (!value || value.trim() === tpl.type) return
    const res = await knowledgeApi.renameTemplate(tpl.type, value.trim())
    ElMessage.success(res.message || '模板改名成功')
    await fetchTemplatesListAndDetail(res.new_type)
  } catch (err: unknown) {
    if (err === 'cancel' || err === 'close') return
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    ElMessage.error(axiosErr?.response?.data?.detail || axiosErr?.message || '模板改名失败')
  }
}

function handleTabSwitch(tab: 'statutes' | 'templates'): void {
  activeTab.value = tab
  if (tab === 'templates' && templatesMetaList.value.length === 0) {
    fetchTemplatesListAndDetail('采购')
  }
}

function syncViewport(): void {
  isNarrow.value = typeof window !== 'undefined' && window.innerWidth < 1360
}

onMounted(() => {
  syncViewport()
  window.addEventListener('resize', syncViewport)
  if (authStore.isAdmin) {
    fetchStatutes()
    void fetchLastSyncRecord()
  }
})

onUnmounted(() => {
  window.removeEventListener('resize', syncViewport)
})
</script>

<template>
  <div class="page-container knowledge-page">
    <!-- 顶部标题与双资产切换导航 -->
    <div class="page-hd">
      <div>
        <h1>法规条文与标准合同模板知识库</h1>
        <div class="sub">
          在线维护法规条文库与我方标准合同模板 · 保存即自动备份并实时同步检索索引
        </div>
      </div>

      <div v-if="authStore.isAdmin" class="hd-controls">
        <el-radio-group
          :model-value="activeTab"
          size="default"
          @change="(val: string | number | boolean | undefined) => handleTabSwitch(val as 'statutes' | 'templates')"
        >
          <el-radio-button value="statutes">
            法规条文库 ({{ statutesList.length || statutesMeta.count || 65 }} 条)
          </el-radio-button>
          <el-radio-button value="templates">
            我方标准合同模板 ({{ templatesMetaList.length || 3 }} 套)
          </el-radio-button>
        </el-radio-group>
      </div>
    </div>

    <!-- 权限守卫：非 admin 渲染 403 无权限页（对齐 AuditLogView 模式） -->
    <div v-if="!authStore.isAdmin" class="cra-card forbidden-card">
      <el-result
        icon="error"
        title="403 权限不足"
        sub-title="法规与标准模板知识库热管理仅限系统管理员（admin）操作。当前账号为法务专员，无权修改底层法务知识库。"
      >
        <template #extra>
          <el-button type="primary" @click="router.push('/dashboard')">
            返回工作台大盘
          </el-button>
        </template>
      </el-result>
    </div>

    <!-- Admin 专属工作区 -->
    <template v-else>
      <!-- ══════════════ Tab 1：法规条文库管理 ══════════════ -->
      <template v-if="activeTab === 'statutes'">
        <!-- T64 顶栏重构：删除冗余刷新按钮；右侧操作区严格 3 个视觉元素（一键同步 + AI 智能导入 + 更多 ▾） -->
        <div class="cra-card filter-toolbar">
          <el-input
            v-model="keywordFilter"
            placeholder="检索条文号、主旨、关键词或正文（如：第五百八十五条 / 违约金）…"
            clearable
            style="flex: 1; min-width: 220px; max-width: 340px"
            @clear="handleSearchStatutes"
            @keyup.enter="handleSearchStatutes"
          />

          <el-select
            v-model="lawFilter"
            placeholder="全部法律法规"
            clearable
            style="width: 220px"
            @change="handleSearchStatutes"
          >
            <el-option
              v-for="lawName in availableLaws"
              :key="lawName"
              :label="lawName"
              :value="lawName"
            />
          </el-select>

          <el-select
            v-model="scopeFilter"
            style="width: 250px"
            @change="handleScopeChange"
          >
            <el-option
              v-for="opt in scopeOptions"
              :key="opt.value"
              :label="opt.label"
              :value="opt.value"
            />
          </el-select>

          <el-select
            v-model="statuteSortBy"
            style="width: 140px"
            @change="handleStatuteSortChange"
          >
            <el-option
              v-for="opt in statuteSortOptions"
              :key="opt.value"
              :label="opt.label"
              :value="opt.value"
            />
          </el-select>

          <el-button @click="toggleStatuteSortOrder">
            {{ statuteSortOrder === 'desc' ? '↓ 降序' : '↑ 升序' }}
          </el-button>

          <el-button type="primary" :loading="loadingStatutes" @click="handleSearchStatutes">
            检索条文
          </el-button>

          <div class="toolbar-right">
            <el-button
              type="primary"
              :loading="syncingLaws"
              @click="handleOneClickSync"
            >
              一键同步
            </el-button>
            <el-button type="success" plain @click="openSmartImportDialog">
              AI 智能导入
            </el-button>
            <el-dropdown trigger="click" @command="handleMoreCommand">
              <el-button>
                更多 ▾
              </el-button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item command="add-single">
                    ＋ 新增单条法条
                  </el-dropdown-item>
                  <el-dropdown-item command="batch-json">
                    JSON 批量导入
                  </el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
          </div>
        </div>

        <div class="cra-card table-card">
          <div class="meta-strip">
            <span>
              当前匹配条文：<b>{{ statutesList.length }}</b> 条
              <template v-if="scopeFilter !== 'all'">
                · 本视图命中：<b>{{ scopedStatutes.length }}</b> 条
              </template>
              <template v-if="statutesMeta.updated_at">
                · 最近更新：<code>{{ statutesMeta.updated_at }}</code>
              </template>
              <template v-if="lastSyncRecord && lastSyncRecord.synced_at">
                · 上次同步：<code>{{ lastSyncRecord.synced_at }}</code>
                （新增 {{ lastSyncRecord.added_count }} / 更新 {{ lastSyncRecord.updated_count }}）
              </template>
            </span>
            <div class="meta-right-actions">
              <el-button size="small" link type="primary" @click="openSyncResultDialog">
                同步清单与离线包升级
              </el-button>
              <span class="meta-tip">
                新增或修改后的法条将立即同步至检索索引
              </span>
            </div>
          </div>

          <el-table v-loading="loadingStatutes" :data="pagedStatutes" stripe style="width: 100%">
            <el-table-column prop="law" label="所属法律法规" width="160" show-overflow-tooltip>
              <template #default="{ row }">
                <span class="law-title">{{ row.law }}</span>
              </template>
            </el-table-column>

            <!-- T60 小修 1：条文号列 white-space: nowrap 防止“第五百六十六条”折行；168px 预留 9 字条文号避免假省略号 -->
            <el-table-column prop="article" label="条文号" width="125">
              <template #default="{ row }">
                <code class="article-code statute-article-no">{{ row.article }}</code>
              </template>
            </el-table-column>

            <el-table-column prop="title" label="条文主旨" width="145" show-overflow-tooltip>
              <template #default="{ row }">
                <b>{{ row.title }}</b>
              </template>
            </el-table-column>

            <el-table-column v-if="!isNarrow" label="更新时间" width="115">
              <template #default="{ row }">
                <div class="statute-time-cell" :title="`添加：${row.created_at || '—'}\n修改：${row.updated_at || '—'}`">
                  <span>{{ row.updated_at || row.created_at || '—' }}</span>
                </div>
              </template>
            </el-table-column>

            <!-- T60 小修 2：关键词 +N 徽标加 el-tooltip 悬停显示被折叠的全部关键词 -->
            <el-table-column label="检索关键词" width="150">
              <template #default="{ row }">
                <div class="kw-tags-wrap">
                  <span v-for="kw in (row.keywords || []).slice(0, 3)" :key="kw" class="kw-pill">
                    {{ kw }}
                  </span>
                  <el-tooltip
                    v-if="(row.keywords || []).length > 3"
                    :content="(row.keywords || []).slice(3).join('、')"
                    placement="top"
                  >
                    <span class="kw-pill kw-more kw-more-tag">
                      +{{ (row.keywords || []).length - 3 }}
                    </span>
                  </el-tooltip>
                </div>
              </template>
            </el-table-column>

            <el-table-column prop="content" label="法条正文原文" min-width="240">
              <template #default="{ row }">
                <!-- EP tooltip 替代原生 title：悬浮完整正文可滚动、可选中复制 -->
                <el-tooltip
                  placement="top"
                  :show-after="250"
                  popper-class="statute-content-popper"
                >
                  <template #content>
                    <div class="statute-content-full">{{ row.content }}</div>
                  </template>
                  <div class="statute-content-cell">{{ row.content }}</div>
                </el-tooltip>
              </template>
            </el-table-column>

            <el-table-column label="操作" width="95" fixed="right">
              <template #default="{ row }">
                <div class="statute-op-cell">
                  <el-button size="small" link type="primary" @click="openEditStatuteDialog(row)">
                    编辑
                  </el-button>
                  <el-button size="small" link type="danger" @click="handleDeleteStatute(row)">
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
              :page-sizes="[10, 15, 30, 50]"
              :total="scopedStatutes.length"
              layout="total, sizes, prev, pager, next"
            />
          </div>
        </div>
      </template>

      <!-- ══════════════ Tab 2：标准合同模板在线维护与 T52 自定义上传 ══════════════ -->
      <template v-else>
        <div class="cra-card tpl-Directory-card">
          <div class="filter-toolbar tpl-top-bar">
            <span class="tpl-label">我方标准合同模板库（共 {{ templatesMetaList.length }} 套）：</span>

            <span class="tpl-meta-info" v-if="templateFilename">
              当前文件：<code>data/knowledge/templates/{{ templateFilename }}</code>
              <template v-if="templateUpdatedAt"> · 更新于 {{ templateUpdatedAt }}</template>
            </span>

            <div class="toolbar-right">
              <el-button type="primary" plain @click="openUploadTemplateDialog">
                上传合同范本 (.docx/.pdf/.md/.txt)
              </el-button>
              <el-button
                v-if="currentTemplateMeta && !currentTemplateMeta.is_builtin"
                plain
                @click="handleRenameCustomTemplate(currentTemplateMeta)"
              >
                重命名当前模板
              </el-button>
              <el-button
                v-if="currentTemplateMeta && !currentTemplateMeta.is_builtin"
                type="danger"
                plain
                @click="handleDeleteCustomTemplate(currentTemplateMeta)"
              >
                删除当前自定义模板
              </el-button>
              <el-button
                :disabled="!isTemplateDirty || loadingTemplates"
                @click="templateContent = templateOrigSnapshot"
              >
                放弃未保存修改
              </el-button>
              <el-button
                type="primary"
                :loading="savingTemplate"
                :disabled="loadingTemplates"
                @click="handleSaveTemplate"
              >
                保存并备份标准模板
              </el-button>
            </div>
          </div>

          <!-- T52 动态模板列表 -->
          <div class="tpl-cards-strip">
            <div
              v-for="tpl in templatesMetaList"
              :key="tpl.type"
              class="tpl-item-chip"
              :class="{ active: tpl.type === selectedTemplateKey }"
              @click="handleSelectTemplateChange(tpl.type)"
            >
              <span class="tpl-chip-badge" :class="tpl.is_builtin ? 'builtin' : 'custom'">
                {{ tpl.is_builtin ? '内置' : '自定义' }}
              </span>
              <span class="tpl-chip-name">{{ tpl.name }}</span>
              <code class="tpl-chip-type">{{ tpl.type }}</code>
              <el-button
                v-if="!tpl.is_builtin"
                size="small"
                link
                type="primary"
                class="tpl-chip-del"
                @click.stop="handleRenameCustomTemplate(tpl)"
              >
                改名
              </el-button>
              <el-button
                v-if="!tpl.is_builtin"
                size="small"
                link
                type="danger"
                class="tpl-chip-del"
                @click.stop="handleDeleteCustomTemplate(tpl)"
              >
                删除
              </el-button>
            </div>
          </div>
        </div>

        <div class="tpl-editor-grid" v-loading="loadingTemplates">
          <!-- 左栏：Markdown 源码在线编辑 -->
          <div class="cra-card tpl-col">
            <div class="sec-hd">
              <h2>模板 Markdown 源码编辑（按 `# 第X条 标题` 分块）</h2>
              <span v-if="isTemplateDirty" class="dirty-pill">● 未保存修改</span>
            </div>
            <textarea
              v-model="templateContent"
              class="tpl-textarea"
              placeholder="请输入我方标准合同模板 Markdown 内容（以 # 第一条 ... 分隔条款，供模板比对工具自动调用）"
            ></textarea>
          </div>

          <!-- 右栏：切分条款结构实时预览 -->
          <div class="cra-card tpl-col">
            <div class="sec-hd">
              <h2>条款级切分实时预览（共 {{ parsedTemplateClauses.length }} 块）</h2>
            </div>
            <div class="tpl-preview-box">
              <div
                v-for="(blk, idx) in parsedTemplateClauses"
                :key="idx"
                class="tpl-clause-card"
              >
                <div class="tpl-clause-title">{{ blk.title }}</div>
                <div class="tpl-clause-body">{{ blk.body }}</div>
              </div>
              <el-empty v-if="parsedTemplateClauses.length === 0" description="暂无模板内容" />
            </div>
          </div>
        </div>
      </template>

      <!-- T64 一键同步更新清单与离线底表包升级弹窗 -->
      <el-dialog
        v-model="syncDialogVisible"
        title="权威法条库同步清单与离线底表升级"
        width="820px"
      >
        <div class="dialog-form">
          <el-alert
            title="同步设计基线：法源范围由人工白名单（config/law_whitelist.yaml）锁定，条文切分采用确定性正则（0 Token、零幻觉），同步结果同时更新 statutes.json 与 official/ 官方底表。"
            type="info"
            show-icon
            :closable="false"
          />

          <!-- 本次/上次同步摘要卡片 -->
          <div v-if="lastSyncRecord && lastSyncRecord.has_record" class="sync-summary-box">
            <div class="sync-stat-header">
              <span
                class="verify-status-tag"
                :class="
                  lastSyncRecord.status === 'ok'
                    ? 'v-verified'
                    : lastSyncRecord.status === 'partial'
                      ? 'v-notfound'
                      : 'v-tampered'
                "
              >
                {{
                  lastSyncRecord.status === 'ok'
                    ? '同步成功'
                    : lastSyncRecord.status === 'partial'
                      ? '部分同步'
                      : '在线抓取受阻'
                }}
              </span>
              <span class="sync-mode-pill">
                通道：{{ lastSyncRecord.mode === 'offline_package' ? '离线包/官方文档导入' : '白名单在线同步' }}
              </span>
              <span class="sync-time-txt" v-if="lastSyncRecord.synced_at">
                时间：<code>{{ lastSyncRecord.synced_at }}</code>
              </span>
            </div>

            <div class="sync-metrics-row">
              <div class="sync-metric-card added">
                <div class="sm-num">+{{ lastSyncRecord.added_count }}</div>
                <div class="sm-lbl">新增入库法条</div>
              </div>
              <div class="sync-metric-card updated">
                <div class="sm-num">{{ lastSyncRecord.updated_count }}</div>
                <div class="sm-lbl">修订更新法条</div>
              </div>
              <div class="sync-metric-card unchanged">
                <div class="sm-num">{{ lastSyncRecord.unchanged_count }}</div>
                <div class="sm-lbl">核验无变化</div>
              </div>
              <div class="sync-metric-card total">
                <div class="sm-num">{{ lastSyncRecord.total_count }}</div>
                <div class="sm-lbl">当前库内总条数</div>
              </div>
            </div>

            <div class="sync-msg-bar">{{ lastSyncRecord.message }}</div>

            <!-- 失败原因明细（绝不静默） -->
            <div
              v-if="lastSyncRecord.failed_laws && lastSyncRecord.failed_laws.length > 0"
              class="sync-failed-box"
            >
              <div class="sf-title">
                未完成在线抓取的法规（共 {{ lastSyncRecord.failed_laws.length }} 部）：
              </div>
              <div
                v-for="(fItem, fIdx) in lastSyncRecord.failed_laws"
                :key="fIdx"
                class="sf-row"
              >
                <b>{{ fItem.law }}：</b><span>{{ fItem.error }}</span>
              </div>
            </div>

            <!-- 新增条文清单 -->
            <div
              v-if="lastSyncRecord.added_items && lastSyncRecord.added_items.length > 0"
              class="sync-detail-block"
            >
              <div class="sdb-title">
                本次新增入库条文（前 {{ Math.min(20, lastSyncRecord.added_items.length) }} / {{ lastSyncRecord.added_items.length }} 条）：
              </div>
              <div class="sdb-scroll">
                <div
                  v-for="(aItem, aIdx) in lastSyncRecord.added_items.slice(0, 20)"
                  :key="aIdx"
                  class="sdb-item"
                >
                  <span class="law-title">{{ aItem.law }}</span>
                  <code class="article-code">{{ aItem.article }}</code>
                  <b>{{ aItem.title }}</b>
                  <div class="sdb-content">{{ aItem.content }}</div>
                </div>
              </div>
            </div>

            <!-- 修订条文前后痕迹清单 -->
            <div
              v-if="lastSyncRecord.updated_items && lastSyncRecord.updated_items.length > 0"
              class="sync-detail-block"
            >
              <div class="sdb-title">
                本次修订更新条文痕迹（共 {{ lastSyncRecord.updated_items.length }} 条）：
              </div>
              <div class="sdb-scroll">
                <div
                  v-for="(uItem, uIdx) in lastSyncRecord.updated_items.slice(0, 20)"
                  :key="uIdx"
                  class="sdb-item"
                >
                  <div>
                    <span class="law-title">{{ uItem.law }}</span>
                    <code class="article-code" style="margin-left: 6px">{{ uItem.article }}</code>
                    <b style="margin-left: 6px">{{ uItem.title }}</b>
                  </div>
                  <div class="diff-inp-line" style="margin-top: 4px">
                    <b>修订前：</b>{{ uItem.old_content }}
                  </div>
                  <div class="diff-off-line" style="margin-top: 4px">
                    <b>修订后（官方底表）：</b>{{ uItem.new_content }}
                  </div>
                </div>
              </div>
            </div>
          </div>

          <el-empty v-else description="暂无历史同步记录，可点击上方「一键同步」或使用下方离线底表包升级" :image-size="60" />

          <!-- 离线底表包导出与官方 docx/PDF/JSON 导入升级区 -->
          <div class="offline-upgrade-box">
            <div class="ou-hd">
              <div>
                <div class="ou-title">内网离线升级通道（官方底表包导出 / 官方 docx·PDF·JSON 导入）</div>
                <div class="ou-sub">
                  当部署在内网隔离环境或上游网站改版时，可直接导入官方公布的法律 .docx / .pdf / .txt 原件或导出的离线底表 .json 包，自动切条并同步更新底表与法规库。
                </div>
              </div>
            </div>

            <div class="ou-controls">
              <el-input
                v-model="syncOfflineLawName"
                placeholder="导入单个 docx/PDF 时可指定法规名（如：《中华人民共和国招标投标法》，留空自动识别）"
                style="flex: 1; min-width: 240px"
                clearable
              />
              <input
                ref="syncPkgFileInputRef"
                type="file"
                accept=".json,.docx,.pdf,.txt,.md"
                style="display: none"
                @change="handleSyncPkgFileChange"
              />
              <el-button
                type="primary"
                plain
                :loading="importingSyncPkg"
                @click="triggerSyncPkgFileSelect"
              >
                导入离线包 / 官方文档 (.json/.docx/.pdf)
              </el-button>
              <el-button
                :loading="exportingSyncPkg"
                @click="handleExportSyncPackage"
              >
                导出当前官方底表包 (.json)
              </el-button>
            </div>
          </div>
        </div>

        <template #footer>
          <div class="dialog-footer-between">
            <el-button
              type="primary"
              plain
              :loading="syncingLaws"
              @click="handleOneClickSync"
            >
              重新执行在线同步
            </el-button>
            <el-button type="primary" @click="syncDialogVisible = false">
              关闭
            </el-button>
          </div>
        </template>
      </el-dialog>

      <!-- 新增/编辑单条法条弹窗（T63 集成保存前真伪与格式核验） -->
      <el-dialog
        v-model="statuteDialogVisible"
        :title="isEditingStatute ? '编辑修订法规条文' : '新增法规或司法解释条文'"
        width="640px"
      >
        <div class="dialog-form">
          <div class="form-row2">
            <div class="field-item">
              <label class="field-label">1. 法律法规名称（含书名号）</label>
              <el-input
                v-model="statuteForm.law"
                placeholder="如：《中华人民共和国民法典》"
              />
            </div>
            <div class="field-item">
              <label class="field-label">2. 条文编号（中文数字第X条）</label>
              <el-input
                v-model="statuteForm.article"
                placeholder="如：第五百八十五条"
              />
            </div>
          </div>

          <div class="field-item">
            <label class="field-label">3. 条文主旨简称</label>
            <el-input
              v-model="statuteForm.title"
              placeholder="如：违约金约定与过高调减"
            />
          </div>

          <div class="field-item">
            <label class="field-label">4. 检索扩展关键词（多个词用逗号分隔）</label>
            <el-input
              v-model="keywordsInputStr"
              placeholder="如：违约金，请求调减，过分高于造成的损失，百分之三十"
            />
          </div>

          <div class="field-item">
            <label class="field-label">5. 法条全文（不少于 10 字，禁含省略号）</label>
            <el-input
              v-model="statuteForm.content"
              type="textarea"
              :rows="4"
              placeholder="请输入权威法条原文全文…"
            />
          </div>

          <!-- T63 单条真伪核验结果反馈框 -->
          <div
            v-if="manualVerifyResult"
            class="manual-verify-box"
            :class="getVerifyBadgeClass(manualVerifyResult.verify_status)"
          >
            <div class="mv-header">
              <span class="verify-status-tag" :class="getVerifyBadgeClass(manualVerifyResult.verify_status)">
                {{ getVerifyBadgeLabel(manualVerifyResult.verify_status) }}
              </span>
              <span v-if="manualVerifyResult.conflict" class="conflict-tag">库内已存在 (conflict)</span>
              <span class="mv-msg">{{ manualVerifyResult.verify_message }}</span>
            </div>
            <div v-if="!manualVerifyResult.format_valid" class="mv-errors">
              <div v-for="(fErr, eIdx) in manualVerifyResult.format_errors" :key="eIdx">
                • {{ fErr }}
              </div>
            </div>
            <div
              v-if="manualVerifyResult.diffs && manualVerifyResult.diffs.length > 0"
              class="diff-detail-list"
            >
              <div
                v-for="(dItem, dIdx) in manualVerifyResult.diffs"
                :key="dIdx"
                class="diff-detail-row"
              >
                <span class="diff-bullet">差异 {{ dIdx + 1 }}：</span>
                <span>{{ dItem.detail }}</span>
              </div>
            </div>
          </div>
        </div>

        <template #footer>
          <div class="dialog-footer-between">
            <el-button
              v-if="!isEditingStatute"
              :loading="verifyingSingle"
              @click="handleManualPreVerify"
            >
              真伪预检
            </el-button>
            <span v-else></span>
            <div class="footer-btn-right">
              <el-button @click="statuteDialogVisible = false">取消</el-button>
              <el-button type="primary" :loading="savingStatute" @click="handleSaveStatute">
                保存并刷新检索索引
              </el-button>
            </div>
          </div>
        </template>
      </el-dialog>

      <!-- T63 AI 智能导入与真伪校验弹窗 -->
      <el-dialog
        v-model="smartImportDialogVisible"
        title="AI 辅助智能导入法条（自动拆解 + 官方底表真伪核验）"
        width="960px"
        :close-on-click-modal="false"
      >
        <div
          class="dialog-form"
          v-loading="parsingSmart"
          element-loading-text="正在调用大模型拆解法条并与官方底表逐字比对真伪…"
        >
          <el-alert
            title="粘贴整条、多条或整节法律法规原文 -> 点击「AI 解析并核验真伪」 -> 预览核验标签与差异详情 -> 勾选确认入库（绝不静默直写）。"
            type="info"
            show-icon
            :closable="false"
          />

          <div class="smart-top-row">
            <div class="smart-law-hint">
              <label class="field-label">默认所属法规提示（可选，原文未注明法典名时采用）</label>
              <el-input
                v-model="smartLawHint"
                placeholder="如：《中华人民共和国民法典》"
              />
            </div>
            <div class="smart-top-actions">
              <el-button size="small" @click="fillSampleSmartText">
                填入测试法条文本
              </el-button>
              <el-button
                type="primary"
                :loading="parsingSmart"
                @click="handleParseSmartStatutes"
              >
                AI 解析并核验真伪
              </el-button>
            </div>
          </div>

          <div class="field-item">
            <label class="field-label">粘贴法规条文原文（支持整章/多条混合粘贴）</label>
            <el-input
              v-model="smartRawText"
              type="textarea"
              :rows="5"
              placeholder="请直接粘贴法条文本，例如：第五百八十六条 当事人可以约定一方向对方给付定金作为债权的担保……"
            />
          </div>

          <!-- 解析后的候选表格 -->
          <div v-if="smartCandidates.length > 0" class="smart-candidates-section">
            <div class="smart-candidates-hd">
              <div class="sc-left">
                <label class="select-all-label">
                  <input
                    type="checkbox"
                    :checked="isAllSelectableChecked"
                    :disabled="selectableCandidatesCount === 0"
                    @change="toggleAllSmartCandidates"
                  />
                  <span>全选可导入项</span>
                </label>
                <span class="sc-summary">
                  共解析 <b>{{ smartCandidates.length }}</b> 条 · 已勾选
                  <b>{{ selectedSmartCandidates.length }}</b> 条可入库
                </span>
              </div>
              <div class="sc-legend">
                <span class="verify-status-tag v-verified">verified 绿：底表核验一致</span>
                <span class="verify-status-tag v-tampered">tampered/mismatched 红：篡改或错号</span>
                <span class="verify-status-tag v-notfound">not_found 橙：底表无此条</span>
                <span class="verify-status-tag v-unverifiable">unverifiable 灰：未核验法规</span>
              </div>
            </div>

            <el-table :data="smartCandidates" border stripe style="width: 100%" max-height="360">
              <el-table-column label="选择" width="58" align="center">
                <template #default="{ row }">
                  <input
                    type="checkbox"
                    v-model="row.selected"
                    :disabled="!isCandidateSelectable(row)"
                    class="candidate-checkbox"
                  />
                </template>
              </el-table-column>

              <el-table-column label="法规与条文号" width="210">
                <template #default="{ row }">
                  <div class="cand-law-cell">
                    <div class="law-title">{{ row.law }}</div>
                    <code class="article-code statute-article-no">{{ row.article }}</code>
                  </div>
                </template>
              </el-table-column>

              <el-table-column prop="title" label="主旨与关键词" width="175">
                <template #default="{ row }">
                  <div class="cand-title-cell">
                    <b>{{ row.title }}</b>
                    <div class="kw-tags-wrap" style="margin-top: 4px">
                      <span
                        v-for="kw in (row.keywords || []).slice(0, 3)"
                        :key="kw"
                        class="kw-pill"
                      >
                        {{ kw }}
                      </span>
                    </div>
                  </div>
                </template>
              </el-table-column>

              <el-table-column label="真伪核验状态与差异" width="240">
                <template #default="{ row }">
                  <div class="cand-verify-cell">
                    <div class="cv-badges">
                      <span
                        class="verify-status-tag"
                        :class="getVerifyBadgeClass(row.verify_status)"
                      >
                        {{ getVerifyBadgeLabel(row.verify_status) }}
                      </span>
                      <span v-if="row.conflict" class="conflict-tag">
                        已存在 (禁选)
                      </span>
                      <span v-if="!row.format_valid" class="conflict-tag">
                        格式不合规
                      </span>
                    </div>
                    <div class="cv-message">{{ row.verify_message }}</div>
                    <div v-if="!row.format_valid" class="mv-errors">
                      <div v-for="(fe, fIdx) in row.format_errors" :key="fIdx">
                        • {{ fe }}
                      </div>
                    </div>
                    <div
                      v-if="
                        (row.verify_status === 'tampered' ||
                          row.verify_status === 'mismatched_article') &&
                        row.diffs &&
                        row.diffs.length > 0
                      "
                      class="cv-diff-toggle"
                    >
                      <el-button
                        size="small"
                        link
                        type="danger"
                        @click="row.showDiffs = !row.showDiffs"
                      >
                        {{
                          row.showDiffs
                            ? '收起差异片段 ▲'
                            : `展开差异片段 (${row.diffs.length}处) ▼`
                        }}
                      </el-button>
                    </div>
                  </div>
                </template>
              </el-table-column>

              <el-table-column label="拆解正文与官方对照" min-width="250">
                <template #default="{ row }">
                  <div class="cand-content-wrap">
                    <div class="cand-content-text">{{ row.content }}</div>
                    <div
                      v-if="row.showDiffs && row.diffs && row.diffs.length > 0"
                      class="diff-detail-list"
                    >
                      <div
                        v-for="(dItem, dIdx) in row.diffs"
                        :key="dIdx"
                        class="diff-detail-row"
                      >
                        <div class="diff-line-title">
                          差异 {{ dIdx + 1 }}：{{ dItem.detail }}
                        </div>
                        <div v-if="dItem.official" class="diff-off-line">
                          <b>官方底表：</b>{{ dItem.official }}
                        </div>
                        <div v-if="dItem.input" class="diff-inp-line">
                          <b>当前输入：</b>{{ dItem.input }}
                        </div>
                      </div>
                    </div>
                  </div>
                </template>
              </el-table-column>
            </el-table>
          </div>
        </div>

        <template #footer>
          <el-button @click="smartImportDialogVisible = false">取消</el-button>
          <el-button
            type="primary"
            :loading="confirmingSmartImport"
            :disabled="selectedSmartCandidates.length === 0"
            @click="handleConfirmSmartImport"
          >
            确认入库选中项 ({{ selectedSmartCandidates.length }})
          </el-button>
        </template>
      </el-dialog>

      <!-- JSON 法条包一键导入弹窗 -->
      <el-dialog
        v-model="importDialogVisible"
        title="批量导入 JSON 法条包"
        width="660px"
      >
        <div class="dialog-form">
          <div class="field-item">
            <label class="field-label">1. 导入合并策略</label>
            <div class="import-actions-row">
              <el-radio-group v-model="importMode">
                <el-radio-button value="append">
                  增量追加 / 同名覆盖（推荐）
                </el-radio-button>
                <el-radio-button value="replace">
                  全量替换整个法规库
                </el-radio-button>
              </el-radio-group>

              <div class="file-btn-group">
                <input
                  ref="fileInputRef"
                  type="file"
                  accept=".json,application/json"
                  style="display: none"
                  @change="handleJsonFileChange"
                />
                <el-button size="small" @click="triggerJsonFileSelect">
                  选择本地 .json 文件
                </el-button>
                <el-button size="small" type="primary" plain @click="fillSampleImportJson">
                  填入示例法条 JSON
                </el-button>
              </div>
            </div>
          </div>

          <div class="field-item">
            <label class="field-label">
              2. 法条 JSON 内容（支持数组 <code>[{"law":..., "article":..., "title":..., "keywords":[...], "content":...}]</code>）
            </label>
            <el-input
              v-model="importJsonText"
              type="textarea"
              :rows="10"
              placeholder="请粘贴 JSON 数组，或点击上方「选择本地 .json 文件」/「填入示例法条 JSON」…"
            />
          </div>
        </div>

        <template #footer>
          <el-button @click="importDialogVisible = false">取消</el-button>
          <el-button
            type="primary"
            :loading="importingBatch"
            @click="handleConfirmBatchImport"
          >
            确认导入并重建索引
          </el-button>
        </template>
      </el-dialog>

      <!-- T52 上传标准合同模板弹窗 -->
      <el-dialog
        v-model="uploadTplDialogVisible"
        title="上传合同范本并转换为标准模板"
        width="620px"
      >
        <div
          class="dialog-form"
          v-loading="uploadingTemplate"
          element-loading-text="正在解析文档并切分条款（PDF/扫描件解析可能较慢，请耐心等待）…"
        >
          <el-alert
            title="支持上传 .docx / .pdf / .md / .txt 格式（≤5MB），系统将自动提取文本、按『# 第X条』切分生成标准模板。注：PDF/扫描件解析可能较慢。"
            type="info"
            show-icon
            :closable="false"
          />

          <div class="field-item">
            <label class="field-label">
              1. 模板业务类型名称（仅限中英文/数字/连字符，≤32 字符）
            </label>
            <el-input
              v-model="uploadTplType"
              placeholder="如：租赁、技术开发、劳务外包（或填 采购/销售/NDA 覆盖更新内置模板）"
              maxlength="32"
              show-word-limit
              clearable
            />
            <div class="quick-type-row">
              <span>快捷填入：</span>
              <span class="type-preset" @click="uploadTplType = '租赁'">租赁</span>
              <span class="type-preset" @click="uploadTplType = '技术开发'">技术开发</span>
              <span class="type-preset" @click="uploadTplType = '劳务外包'">劳务外包</span>
              <span class="type-preset" @click="uploadTplType = '采购'">采购(覆盖内置)</span>
              <span class="type-preset" @click="uploadTplType = '销售'">销售(覆盖内置)</span>
            </div>
          </div>

          <div class="field-item">
            <label class="field-label">2. 选择公司标准合同范本文件（≤5MB）</label>
            <el-upload
              drag
              action="#"
              :auto-upload="false"
              multiple
              accept=".docx,.pdf,.md,.txt"
              :on-change="handleUploadFileSelect"
              :on-remove="handleUploadFileRemove"
            >
              <div class="upload-drop-inner">
                <div class="upload-main-txt">
                  将合同范本拖到此处，或 <b>点击选择文件</b>（可多选批量上传）
                </div>
                <div class="upload-sub-txt">
                  支持 .docx / .pdf / .md / .txt（≤5MB · PDF/扫描件解析可能较慢）· 多文件时按文件名自动推断类型
                </div>
              </div>
            </el-upload>
          </div>

          <!-- 上传解析成功统计反馈区（批量时逐份展示） -->
          <div v-if="uploadResultList.length" class="upload-stats-box">
            <div v-for="(st, sIdx) in uploadResultList" :key="sIdx" class="upload-stats-item">
              <div class="stats-hd">
                <b>解析入库成功：</b><code>{{ st.filename }}</code>
                （共切分 <b>{{ st.clause_count }}</b> 条款 ·
                <b>{{ st.char_count }}</b> 字）
              </div>
              <div
                v-for="(prev, pIdx) in st.preview_clauses"
                :key="pIdx"
                class="stats-prev-line"
              >
                {{ pIdx + 1 }}. {{ prev }}
              </div>
            </div>
          </div>
        </div>

        <template #footer>
          <el-button @click="uploadTplDialogVisible = false">关闭</el-button>
          <el-button
            type="primary"
            :loading="uploadingTemplate"
            @click="handleConfirmUploadTemplate"
          >
            上传并自动生成标准模板
          </el-button>
        </template>
      </el-dialog>
    </template>
  </div>
</template>

<style scoped>
.forbidden-card {
  padding: 40px 20px;
}

.filter-toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding: 14px 18px;
}

.toolbar-right {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 8px;
}

.table-card {
  padding: 12px 18px 18px;
}

.meta-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding-bottom: 10px;
  margin-bottom: 8px;
  border-bottom: 1px dashed var(--line);
  font-size: 12.5px;
  color: var(--txt-sec);
}

.meta-right-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

.meta-tip {
  font-size: 11.5px;
  color: var(--mut);
}

.law-title {
  font-weight: 700;
  color: var(--navy);
  font-size: 12.5px;
}

.article-code {
  display: inline-block;
  white-space: nowrap;
  color: var(--blue);
  background: var(--blue-soft);
  border: 1px solid #bfdbfe;
  padding: 2px 7px;
  border-radius: 6px;
  font-weight: 700;
  font-family: Consolas, monospace;
}

.statute-article-no {
  white-space: nowrap;
}

.kw-tags-wrap {
  display: flex;
  gap: 5px;
  flex-wrap: wrap;
  align-items: center;
}

.kw-pill {
  background: #f1f5f9;
  border: 1px solid var(--line);
  color: var(--txt-sec);
  font-size: 11px;
  padding: 1px 7px;
  border-radius: 99px;
  font-weight: 600;
  white-space: nowrap;
}

.kw-pill.kw-more,
.kw-more-tag {
  background: var(--blue-soft);
  color: var(--blue);
  border-color: #bfdbfe;
  cursor: pointer;
  white-space: nowrap;
}

.statute-time-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 11.5px;
  color: var(--txt-sec);
  font-family: Consolas, monospace;
  white-space: nowrap;
}

.statute-content-cell {
  font-size: 12.5px;
  line-height: 1.55;
  color: var(--txt);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.statute-op-cell {
  display: flex;
  align-items: center;
  gap: 8px;
  white-space: nowrap;
}
.statute-op-cell .el-button + .el-button {
  margin-left: 0;
}

.pagination-bar {
  margin-top: 16px;
  display: flex;
  justify-content: flex-end;
}

/* ── T64 权威同步结果清单与离线升级弹窗样式 ── */
.sync-summary-box {
  border: 1px solid var(--line);
  border-radius: 10px;
  padding: 14px 16px;
  background: #f8fafc;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.sync-stat-header {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.sync-mode-pill {
  font-size: 12px;
  font-weight: 600;
  color: var(--txt-sec);
  background: #ffffff;
  border: 1px solid var(--line);
  padding: 2px 8px;
  border-radius: 6px;
}

.sync-time-txt {
  font-size: 12px;
  color: var(--mut);
  margin-left: auto;
}

.sync-metrics-row {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 10px;
}

.sync-metric-card {
  background: #ffffff;
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 10px 12px;
  text-align: center;
}

.sync-metric-card .sm-num {
  font-size: 20px;
  font-weight: 800;
  font-family: Consolas, monospace;
}

.sync-metric-card .sm-lbl {
  font-size: 11.5px;
  color: var(--mut);
  margin-top: 2px;
}

.sync-metric-card.added .sm-num {
  color: #15803d;
}

.sync-metric-card.updated .sm-num {
  color: var(--blue);
}

.sync-metric-card.unchanged .sm-num {
  color: #475569;
}

.sync-metric-card.total .sm-num {
  color: var(--navy);
}

.sync-msg-bar {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--navy);
}

.sync-failed-box {
  background: #fff1f2;
  border: 1px solid #fecdd3;
  border-radius: 8px;
  padding: 10px 12px;
  font-size: 12px;
  color: #991b1b;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.sf-title {
  font-weight: 800;
  margin-bottom: 2px;
}

.sf-row {
  line-height: 1.5;
}

.sync-detail-block {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.sdb-title {
  font-size: 12.5px;
  font-weight: 800;
  color: var(--navy);
}

.sdb-scroll {
  max-height: 200px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-right: 4px;
}

.sdb-item {
  background: #ffffff;
  border: 1px solid var(--line);
  border-radius: 6px;
  padding: 8px 10px;
  font-size: 12px;
}

.sdb-content {
  margin-top: 4px;
  color: var(--txt-sec);
  line-height: 1.5;
}

.offline-upgrade-box {
  border: 1px dashed #93c5fd;
  background: #eff6ff;
  border-radius: 10px;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.ou-title {
  font-size: 13px;
  font-weight: 800;
  color: var(--navy);
}

.ou-sub {
  font-size: 11.5px;
  color: var(--txt-sec);
  margin-top: 2px;
}

.ou-controls {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

/* ── T63 真伪核验彩色标签与智能导入样式 ── */
.verify-status-tag {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 99px;
  font-size: 11.5px;
  font-weight: 700;
  white-space: nowrap;
}

.verify-status-tag.v-verified {
  background: #dcfce7;
  color: #15803d;
  border: 1px solid #86efac;
}

.verify-status-tag.v-tampered,
.verify-status-tag.v-mismatched {
  background: #fee2e2;
  color: #b91c1c;
  border: 1px solid #fca5a5;
}

.verify-status-tag.v-notfound {
  background: #ffedd5;
  color: #c2410c;
  border: 1px solid #fdba74;
}

.verify-status-tag.v-unverifiable {
  background: #f1f5f9;
  color: #475569;
  border: 1px solid #cbd5e1;
}

.conflict-tag {
  display: inline-block;
  padding: 2px 7px;
  border-radius: 99px;
  font-size: 11px;
  font-weight: 700;
  background: #fef2f2;
  color: #dc2626;
  border: 1px solid #fecaca;
  white-space: nowrap;
}

.smart-top-row {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.smart-law-hint {
  flex: 1;
  min-width: 240px;
}

.smart-top-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.smart-candidates-section {
  border-top: 1px solid var(--line);
  padding-top: 12px;
}

.smart-candidates-hd {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}

.sc-left {
  display: flex;
  align-items: center;
  gap: 12px;
}

.select-all-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 700;
  color: var(--navy);
  cursor: pointer;
}

.sc-summary {
  font-size: 12.5px;
  color: var(--txt-sec);
}

.sc-legend {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.candidate-checkbox {
  width: 16px;
  height: 16px;
  cursor: pointer;
}

.candidate-checkbox:disabled {
  cursor: not-allowed;
}

.cand-law-cell {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
}

.cand-verify-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.cv-badges {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
}

.cv-message {
  font-size: 11.5px;
  color: var(--txt-sec);
  line-height: 1.45;
}

.cand-content-wrap {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.cand-content-text {
  font-size: 12.5px;
  color: var(--txt);
  line-height: 1.55;
  white-space: pre-wrap;
}

.diff-detail-list {
  margin-top: 4px;
  padding: 8px 10px;
  border-radius: 6px;
  background: #fff1f2;
  border: 1px solid #fecdd3;
  font-size: 12px;
  color: #881337;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.diff-detail-row {
  line-height: 1.5;
}

.diff-line-title {
  font-weight: 700;
}

.diff-off-line {
  color: #166534;
  background: #dcfce7;
  padding: 2px 6px;
  border-radius: 4px;
  margin-top: 2px;
}

.diff-inp-line {
  color: #991b1b;
  background: #fee2e2;
  padding: 2px 6px;
  border-radius: 4px;
  margin-top: 2px;
}

.manual-verify-box {
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid var(--line);
  background: #f8fafc;
  font-size: 12.5px;
}

.mv-header {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.mv-msg {
  font-weight: 600;
  color: var(--navy);
}

.mv-errors {
  margin-top: 4px;
  font-size: 11.5px;
  color: #dc2626;
}

.dialog-footer-between {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
}

.footer-btn-right {
  display: flex;
  align-items: center;
  gap: 8px;
}

/* ── 标准模板目录卡片与编辑器双栏样式 ── */
.tpl-Directory-card {
  padding: 12px 18px;
  margin-bottom: 16px;
}

.tpl-top-bar {
  padding: 0 0 10px 0;
  border-bottom: 1px dashed var(--line);
}

.tpl-cards-strip {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding-top: 10px;
}

.tpl-item-chip {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 6px 12px;
  border-radius: 8px;
  border: 1.5px solid var(--line);
  background: #f8fafc;
  cursor: pointer;
  transition: all 0.15s;
}

.tpl-item-chip:hover {
  border-color: var(--blue);
  background: var(--blue-soft);
}

.tpl-item-chip.active {
  border-color: var(--blue);
  background: var(--blue-soft);
  box-shadow: 0 2px 8px rgba(37, 99, 235, 0.15);
}

.tpl-chip-badge {
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 4px;
}

.tpl-chip-badge.builtin {
  background: #dbeafe;
  color: #1e40af;
}

.tpl-chip-badge.custom {
  background: #f1f5f9;
  color: #334155;
}

.tpl-chip-name {
  font-size: 13px;
  font-weight: 800;
  color: var(--navy);
}

.tpl-chip-type {
  font-size: 11px;
  color: var(--mut);
  background: #ffffff;
  border: 1px solid var(--line);
  padding: 0 5px;
  border-radius: 4px;
}

.tpl-chip-del {
  margin-left: 2px;
}

.tpl-label {
  font-size: 13px;
  font-weight: 800;
  color: var(--navy);
}

.tpl-meta-info {
  font-size: 12px;
  color: var(--mut);
}

.tpl-editor-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
}

@media (max-width: 1024px) {
  .tpl-editor-grid {
    grid-template-columns: 1fr;
  }
}

.tpl-col {
  display: flex;
  flex-direction: column;
  height: calc(100vh - 280px);
  min-height: 480px;
  margin-bottom: 0;
}

.sec-hd {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-bottom: 10px;
  margin-bottom: 10px;
  border-bottom: 1px solid var(--line);
}

.sec-hd h2 {
  font-size: 14.5px;
  font-weight: 800;
  color: var(--navy);
  margin: 0;
}

.dirty-pill {
  font-size: 12px;
  font-weight: 700;
  color: var(--amber);
}

.tpl-textarea {
  flex: 1;
  width: 100%;
  resize: none;
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 12px;
  font-size: 13px;
  line-height: 1.65;
  font-family: Consolas, 'PingFang SC', 'Microsoft YaHei', monospace;
  background: #fafbfc;
  color: var(--navy);
  outline: none;
}

.tpl-textarea:focus {
  border-color: var(--blue);
  background: #ffffff;
}

.tpl-preview-box {
  flex: 1;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-right: 4px;
}

.tpl-clause-card {
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 10px 12px;
  background: #f8fafc;
}

.tpl-clause-title {
  font-weight: 800;
  font-size: 13px;
  color: var(--blue);
  margin-bottom: 4px;
}

.tpl-clause-body {
  font-size: 12.5px;
  color: var(--txt-sec);
  white-space: pre-wrap;
  line-height: 1.6;
}

/* ── 弹窗表单样式 ── */
.dialog-form {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.form-row2 {
  display: grid;
  grid-template-columns: 1.3fr 1fr;
  gap: 12px;
}

.field-label {
  display: block;
  font-weight: 800;
  font-size: 13px;
  color: var(--navy);
  margin-bottom: 6px;
}

.import-actions-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.file-btn-group {
  display: flex;
  gap: 8px;
}

.quick-type-row {
  margin-top: 6px;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  font-size: 11.5px;
  color: var(--mut);
}

.type-preset {
  background: #f1f5f9;
  border: 1px solid var(--line);
  padding: 1px 8px;
  border-radius: 99px;
  cursor: pointer;
  color: var(--txt-sec);
  font-weight: 600;
}

.type-preset:hover {
  border-color: var(--blue);
  color: var(--blue);
  background: var(--blue-soft);
}

.upload-drop-inner {
  padding: 12px 0;
}

.upload-icon {
  font-size: 28px;
  margin-bottom: 4px;
}

.upload-main-txt {
  font-size: 13.5px;
  color: var(--navy);
}

.upload-sub-txt {
  font-size: 11.5px;
  color: var(--mut);
  margin-top: 4px;
}

.upload-stats-box {
  background: #f0fdf4;
  border: 1px solid #bbf7d0;
  border-radius: 8px;
  padding: 10px 12px;
  font-size: 12px;
  color: #166534;
}

.stats-hd {
  margin-bottom: 6px;
}

.stats-prev-line {
  font-size: 11.5px;
  color: #15803d;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  line-height: 1.6;
}
</style>
<style>
/* 法条正文 tooltip（teleport 到 body，须用非 scoped 样式）：可滚动 + 可选中复制 */
.statute-content-popper {
  max-width: 520px !important;
}

.statute-content-popper .statute-content-full {
  white-space: pre-wrap;
  word-break: break-all;
  font-size: 12.5px;
  line-height: 1.7;
  max-height: 320px;
  overflow-y: auto;
  user-select: text;
  cursor: text;
}
</style>
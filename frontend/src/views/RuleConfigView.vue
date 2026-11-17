<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'

import { rulesApi } from '@/api'
import type {
  CustomKeywordLogic,
  CustomRuleItem,
  CustomRuleMode,
  RuleConfigOut,
  RuleMetaItem,
  SeverityLevel,
} from '@/api/types'
import { TENANT_OPTIONS, useAuthStore } from '@/stores/auth'

type NumericExtractTemplate = 'percent' | 'amount' | 'days' | 'custom'
type NumericOperator = 'gt' | 'lt' | 'gte' | 'lte'

const authStore = useAuthStore()

const selectedTenantId = ref<number>(authStore.tenantId)
const loading = ref<boolean>(true)
const saving = ref<boolean>(false)
const loadError = ref<string | null>(null)

// T48 / T61 架构侧硬约束上限常量
const MAX_CUSTOM_RULES = 20
const MAX_NL_CUSTOM_RULES = 10

// T61 数值阈值模式预设模板与运算符字典
const NUMERIC_TEMPLATE_OPTIONS: Array<{
  value: NumericExtractTemplate
  label: string
  unit: string
  defaultPattern: string
}> = [
  {
    value: 'percent',
    label: '百分比（如 25% / 百分之二十五）',
    unit: '%',
    defaultPattern:
      '([0-9]+(?:\\.[0-9]+)?)\\s*[%％]|百分之([零一二三四五六七八九十百千万壹贰叁肆伍陆柒捌玖拾佰仟]+)',
  },
  {
    value: 'amount',
    label: '金额（如 ¥500,000 / 50万元）',
    unit: '元',
    defaultPattern: '(?:[¥￥]\\s*)?([0-9][0-9,，]*(?:\\.[0-9]+)?)\\s*(?:万元|元|圆)?',
  },
  {
    value: 'days',
    label: '天数（如 90日 / 30个工作日 / 60天）',
    unit: '天',
    defaultPattern:
      '([0-9]+|[零一二三四五六七八九十百千万壹贰叁肆伍陆柒捌玖拾佰仟]+)\\s*(?:个)?(?:工作|自然)?(?:日|天)',
  },
  {
    value: 'custom',
    label: '自定义正则（手动输入提取表达式）',
    unit: '',
    defaultPattern: '',
  },
]

const NUMERIC_OPERATOR_OPTIONS: Array<{
  value: NumericOperator
  label: string
  symbol: string
}> = [
  { value: 'gt', label: '大于 (>)', symbol: '>' },
  { value: 'lt', label: '小于 (<)', symbol: '<' },
  { value: 'gte', label: '不小于 (>=)', symbol: '>=' },
  { value: 'lte', label: '不大于 (<=)', symbol: '<=' },
]

const OPERATOR_SYMBOL_MAP: Record<NumericOperator, string> = {
  gt: '>',
  lt: '<',
  gte: '>=',
  lte: '<=',
}

const TEMPLATE_UNIT_MAP: Record<NumericExtractTemplate, string> = {
  percent: '%',
  amount: '元',
  days: '天',
  custom: '',
}

// 行业参考默认基准（对齐 config/rules.yaml meta 段）
const BENCHMARK_DEFAULTS = {
  penalty_max_pct: 20,
  deposit_max_pct: 20,
  payment_max_days: 60,
  overdue_max_wanfen: 5,
  our_side: '乙方',
  our_company: '',
  our_city: '北京市',
}

const form = ref<RuleConfigOut>({
  tenant_id: authStore.tenantId,
  penalty_max_pct: 20,
  deposit_max_pct: 20,
  payment_max_days: 60,
  overdue_max_wanfen: 5,
  our_side: '乙方',
  our_company: '',
  our_city: '北京市',
  disabled_rule_ids: [],
  custom_rules: [],
  updated_at: null,
})

const availableRules = ref<RuleMetaItem[]>([])
const originalSnapshot = ref<string>('')

// ── T48 / T61 自定义红线规则新增/编辑弹窗状态 ────────────────────────
const dialogVisible = ref<boolean>(false)
const editingIndex = ref<number | null>(null)
const draftKeywordsInput = ref<string>('')
const draftRule = ref<CustomRuleItem>({
  id: '',
  name: '',
  mode: 'keyword',
  severity: 'high',
  category: '部门自定义红线',
  enabled: true,
  logic: 'contains_any',
  keywords: [],
  instruction: '',
  extract_template: 'percent',
  extract_pattern: '',
  operator: 'gt',
  threshold: 20,
  unit: '%',
  message: '',
  suggestion: '建议按本部门自定义红线标准修订该条款',
  legal_basis: '部门自定义风控红线',
})

const SEVERITY_LABEL: Record<SeverityLevel, string> = {
  high: '高危红线',
  medium: '中危风险',
  low: '低危完备性',
}

const selectedTenantName = computed<string>(() => {
  const found = TENANT_OPTIONS.find((t) => t.id === selectedTenantId.value)
  return found ? found.label : `部门 #${selectedTenantId.value}`
})

function buildSnapshot(cfg: RuleConfigOut): string {
  return JSON.stringify({
    penalty_max_pct: Number(cfg.penalty_max_pct),
    deposit_max_pct: Number(cfg.deposit_max_pct),
    payment_max_days: Number(cfg.payment_max_days),
    overdue_max_wanfen: Number(cfg.overdue_max_wanfen),
    our_side: (cfg.our_side || '').trim(),
    our_company: (cfg.our_company || '').trim(),
    our_city: (cfg.our_city || '').trim(),
    disabled_rule_ids: [...(cfg.disabled_rule_ids || [])].sort(),
    custom_rules: (cfg.custom_rules || []).map((r) => ({
      id: r.id,
      name: r.name,
      mode: r.mode,
      severity: r.severity,
      enabled: Boolean(r.enabled),
      logic: r.logic || 'contains_any',
      keywords: [...(r.keywords || [])],
      instruction: (r.instruction || '').trim(),
      extract_template: r.extract_template || 'percent',
      extract_pattern: (r.extract_pattern || '').trim(),
      operator: r.operator || 'gt',
      threshold: Number(r.threshold || 0),
      unit: (r.unit || '').trim(),
      message: (r.message || '').trim(),
      suggestion: (r.suggestion || '').trim(),
      legal_basis: (r.legal_basis || '').trim(),
    })),
  })
}

const isDirty = computed<boolean>(() => {
  if (!originalSnapshot.value) return false
  return buildSnapshot(form.value) !== originalSnapshot.value
})

const totalRulesCount = computed<number>(() => availableRules.value.length || 15)
const enabledRulesCount = computed<number>(() => {
  const disabledSet = new Set(form.value.disabled_rule_ids || [])
  return availableRules.value.filter((r) => !disabledSet.has(r.id)).length
})

const customRulesList = computed<CustomRuleItem[]>(() => form.value.custom_rules || [])
const nlCustomRulesCount = computed<number>(
  () => customRulesList.value.filter((r) => r.mode === 'nl').length,
)

// 按 category 分组渲染 15 条规则
const groupedRules = computed<Array<{ category: string; rules: RuleMetaItem[] }>>(() => {
  const groups = new Map<string, RuleMetaItem[]>()
  for (const r of availableRules.value) {
    const cat = r.category || '通用风控规则'
    if (!groups.has(cat)) {
      groups.set(cat, [])
    }
    groups.get(cat)!.push(r)
  }
  return Array.from(groups.entries()).map(([category, rules]) => ({ category, rules }))
})

function getBenchmarkCompare(
  currentVal: number,
  benchmarkVal: number,
): { text: string; cls: 'strict' | 'equal' | 'loose' } {
  if (currentVal < benchmarkVal) {
    return { text: '严于行业基准', cls: 'strict' }
  }
  if (currentVal > benchmarkVal) {
    return { text: '宽于行业基准', cls: 'loose' }
  }
  return { text: '与行业基准一致', cls: 'equal' }
}

function isRuleEnabled(ruleId: string): boolean {
  return !(form.value.disabled_rule_ids || []).includes(ruleId)
}

function toggleRuleEnabled(ruleId: string, enabled: boolean): void {
  if (!authStore.isAdmin) return
  const set = new Set(form.value.disabled_rule_ids || [])
  if (enabled) {
    set.delete(ruleId)
  } else {
    set.add(ruleId)
  }
  form.value.disabled_rule_ids = Array.from(set)
}

function handleExtractTemplateChange(tpl: NumericExtractTemplate): void {
  draftRule.value.extract_template = tpl
  draftRule.value.unit = TEMPLATE_UNIT_MAP[tpl] ?? ''
  if (tpl !== 'custom') {
    const preset = NUMERIC_TEMPLATE_OPTIONS.find((item) => item.value === tpl)
    draftRule.value.extract_pattern = preset ? preset.defaultPattern : ''
  } else {
    draftRule.value.extract_pattern = ''
  }
}

function getModeBadgeLabel(mode: CustomRuleMode): string {
  if (mode === 'nl') return '模式 B · AI 语义红线'
  if (mode === 'numeric') return '模式 C · 数值阈值'
  return '模式 A · 确定性关键词'
}

function getOperatorSymbol(op?: string): string {
  return OPERATOR_SYMBOL_MAP[(op as NumericOperator) || 'gt'] || '>'
}

// ── T48 / T61 自定义红线规则增删改查逻辑 ────────────────────────────
function openAddCustomRuleModal(defaultMode: CustomRuleMode = 'keyword'): void {
  if (!authStore.isAdmin) return
  if (customRulesList.value.length >= MAX_CUSTOM_RULES) {
    ElMessage.warning(`每个部门最多可配置 ${MAX_CUSTOM_RULES} 条自定义红线规则`)
    return
  }
  if (defaultMode === 'nl' && nlCustomRulesCount.value >= MAX_NL_CUSTOM_RULES) {
    ElMessage.warning(`自然语言语义红线（模式 B）最多可配置 ${MAX_NL_CUSTOM_RULES} 条`)
    return
  }
  editingIndex.value = null
  draftKeywordsInput.value = ''
  const defaultPctPattern =
    NUMERIC_TEMPLATE_OPTIONS.find((item) => item.value === 'percent')?.defaultPattern || ''
  draftRule.value = {
    id: `custom_${Date.now().toString(36)}`,
    name: '',
    mode: defaultMode,
    severity: 'high',
    category: '部门自定义红线',
    enabled: true,
    logic: 'contains_any',
    keywords: [],
    instruction: '',
    extract_template: 'percent',
    extract_pattern: defaultMode === 'numeric' ? defaultPctPattern : '',
    operator: 'gt',
    threshold: 20,
    unit: '%',
    message: '',
    suggestion: '建议按本部门自定义红线标准修订该条款',
    legal_basis: '部门自定义风控红线',
  }
  dialogVisible.value = true
}

function openEditCustomRuleModal(idx: number): void {
  if (!authStore.isAdmin) return
  const target = customRulesList.value[idx]
  if (!target) return
  editingIndex.value = idx
  draftKeywordsInput.value = (target.keywords || []).join('，')
  const tpl = (target.extract_template || 'percent') as NumericExtractTemplate
  const fallbackUnit = TEMPLATE_UNIT_MAP[tpl] ?? ''
  const presetPattern =
    NUMERIC_TEMPLATE_OPTIONS.find((item) => item.value === tpl)?.defaultPattern || ''
  draftRule.value = {
    id: target.id,
    name: target.name,
    mode: target.mode,
    severity: target.severity,
    category: target.category || '部门自定义红线',
    enabled: Boolean(target.enabled),
    logic: (target.logic || 'contains_any') as CustomKeywordLogic,
    keywords: [...(target.keywords || [])],
    instruction: target.instruction || '',
    extract_template: tpl,
    extract_pattern: target.extract_pattern || presetPattern,
    operator: (target.operator || 'gt') as NumericOperator,
    threshold: Number(target.threshold ?? 20),
    unit: target.unit !== undefined && target.unit !== null && target.unit !== '' ? target.unit : fallbackUnit,
    message: target.message || '',
    suggestion: target.suggestion || '建议按本部门自定义红线标准修订该条款',
    legal_basis: target.legal_basis || '部门自定义风控红线',
  }
  dialogVisible.value = true
}

function handleConfirmCustomRuleDialog(): void {
  const cleanName = (draftRule.value.name || '').trim()
  if (!cleanName) {
    ElMessage.warning('请填写自定义规则名称')
    return
  }

  const parsedKeywords = draftKeywordsInput.value
    .split(/[,，;；\n]+/)
    .map((s) => s.trim())
    .filter((s) => s.length > 0)

  const cleanInstruction = (draftRule.value.instruction || '').trim()
  const tpl = (draftRule.value.extract_template || 'percent') as NumericExtractTemplate
  const op = (draftRule.value.operator || 'gt') as NumericOperator
  const thresholdNum = Number(draftRule.value.threshold ?? 0)
  const presetObj = NUMERIC_TEMPLATE_OPTIONS.find((item) => item.value === tpl)
  const cleanPattern =
    (draftRule.value.extract_pattern || '').trim() ||
    (tpl !== 'custom' ? presetObj?.defaultPattern || '' : '')
  const cleanUnit =
    (draftRule.value.unit || '').trim() || (TEMPLATE_UNIT_MAP[tpl] ?? '')

  if (draftRule.value.mode === 'keyword' && parsedKeywords.length === 0) {
    ElMessage.warning('模式 A（关键词/必备项）请至少输入 1 个关键词')
    return
  }
  if (draftRule.value.mode === 'nl' && !cleanInstruction) {
    ElMessage.warning('模式 B（AI 自然语言语义红线）请输入审查指令描述')
    return
  }
  if (draftRule.value.mode === 'numeric') {
    if (parsedKeywords.length === 0) {
      ElMessage.warning('数值阈值模式请至少输入 1 个锚点关键词（用于定位相关条款，如：违约金）')
      return
    }
    if (!Number.isFinite(thresholdNum) || thresholdNum <= 0) {
      ElMessage.warning('数值阈值模式的阈值必须大于 0')
      return
    }
    if (tpl === 'custom' && !cleanPattern) {
      ElMessage.warning('自定义正则模式下请填写数值提取正则表达式')
      return
    }
    if (cleanPattern.length > 200) {
      ElMessage.warning('数值提取正则表达式长度不能超过 200 字符')
      return
    }
  }

  // 检查模式 B 10 条上限
  const currentList = [...customRulesList.value]
  const otherNlCount = currentList.filter(
    (r, idx) => idx !== editingIndex.value && r.mode === 'nl',
  ).length
  if (draftRule.value.mode === 'nl' && otherNlCount >= MAX_NL_CUSTOM_RULES) {
    ElMessage.warning(`自然语言语义红线（模式 B）不能超过 ${MAX_NL_CUSTOM_RULES} 条上限`)
    return
  }

  let defaultMsg = `违反部门自定义语义红线【${cleanName}】`
  if (draftRule.value.mode === 'keyword') {
    defaultMsg = `检出部门自定义红线【${cleanName}】风险`
  } else if (draftRule.value.mode === 'numeric') {
    defaultMsg = `检出部门自定义数值红线【${cleanName}】风险`
  }

  const normalizedItem: CustomRuleItem = {
    id: (draftRule.value.id || `custom_${Date.now().toString(36)}`).trim(),
    name: cleanName,
    mode: draftRule.value.mode,
    severity: draftRule.value.severity,
    category: '部门自定义红线',
    enabled: Boolean(draftRule.value.enabled),
    logic: draftRule.value.logic || 'contains_any',
    keywords: draftRule.value.mode === 'nl' ? [] : parsedKeywords,
    instruction: draftRule.value.mode === 'nl' ? cleanInstruction : '',
    extract_template: draftRule.value.mode === 'numeric' ? tpl : 'percent',
    extract_pattern: draftRule.value.mode === 'numeric' ? cleanPattern : '',
    operator: draftRule.value.mode === 'numeric' ? op : 'gt',
    threshold: draftRule.value.mode === 'numeric' ? thresholdNum : 0,
    unit: draftRule.value.mode === 'numeric' ? cleanUnit : '',
    message: (draftRule.value.message || '').trim() || defaultMsg,
    suggestion:
      (draftRule.value.suggestion || '').trim() || '建议按本部门自定义红线标准修订该条款',
    legal_basis: (draftRule.value.legal_basis || '').trim() || '部门自定义风控红线',
  }

  if (editingIndex.value === null) {
    currentList.push(normalizedItem)
  } else {
    currentList.splice(editingIndex.value, 1, normalizedItem)
  }
  form.value.custom_rules = currentList
  dialogVisible.value = false
  ElMessage.success('已更新列表，请点击右上角「保存红线配置」持久化生效')
}

function removeCustomRule(idx: number): void {
  if (!authStore.isAdmin) return
  const next = [...customRulesList.value]
  next.splice(idx, 1)
  form.value.custom_rules = next
}

async function fetchRulesConfig(tid: number): Promise<void> {
  loading.value = true
  loadError.value = null
  try {
    const res = await rulesApi.getRules(tid)
    form.value = {
      tenant_id: res.config.tenant_id,
      penalty_max_pct: Number(res.config.penalty_max_pct),
      deposit_max_pct: Number(res.config.deposit_max_pct),
      payment_max_days: Number(res.config.payment_max_days),
      overdue_max_wanfen: Number(res.config.overdue_max_wanfen),
      our_side: res.config.our_side || '乙方',
      our_company: res.config.our_company || '',
      our_city: res.config.our_city || '北京市',
      disabled_rule_ids: [...(res.config.disabled_rule_ids || [])],
      custom_rules: (res.config.custom_rules || []).map((r) => ({ ...r })),
      updated_at: res.config.updated_at,
    }
    availableRules.value = res.available_rules || []
    originalSnapshot.value = buildSnapshot(form.value)
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    const detail =
      axiosErr?.response?.data?.detail ||
      axiosErr?.message ||
      '读取部门红线规则配置失败，请检查 config/rules.yaml 是否完好'
    loadError.value = String(detail)
    ElMessage.error(loadError.value)
  } finally {
    loading.value = false
  }
}

async function handleTenantChange(nextTenantId: number): Promise<void> {
  if (nextTenantId === selectedTenantId.value) return
  if (isDirty.value && authStore.isAdmin) {
    try {
      await ElMessageBox.confirm(
        '当前部门的红线配置有未保存的修改，切换部门将丢失未保存更改，是否继续切换？',
        '未保存修改提示',
        {
          confirmButtonText: '放弃修改并切换',
          cancelButtonText: '留在本页',
          type: 'warning',
        },
      )
    } catch {
      return
    }
  }
  selectedTenantId.value = nextTenantId
  authStore.setTenant(nextTenantId)
  await fetchRulesConfig(nextTenantId)
}

function handleRestoreDefaults(): void {
  if (!authStore.isAdmin) return
  form.value.penalty_max_pct = BENCHMARK_DEFAULTS.penalty_max_pct
  form.value.deposit_max_pct = BENCHMARK_DEFAULTS.deposit_max_pct
  form.value.payment_max_days = BENCHMARK_DEFAULTS.payment_max_days
  form.value.overdue_max_wanfen = BENCHMARK_DEFAULTS.overdue_max_wanfen
  form.value.our_side = BENCHMARK_DEFAULTS.our_side
  form.value.our_company = BENCHMARK_DEFAULTS.our_company
  form.value.our_city = BENCHMARK_DEFAULTS.our_city
  form.value.disabled_rule_ids = []
  ElMessage.info('已恢复为行业参考基准默认值，请点击「保存红线配置」持久化生效')
}

async function handleSaveConfig(): Promise<void> {
  if (!authStore.isAdmin || saving.value) return
  saving.value = true
  try {
    const payload: RuleConfigOut = {
      tenant_id: selectedTenantId.value,
      penalty_max_pct: Number(form.value.penalty_max_pct),
      deposit_max_pct: Number(form.value.deposit_max_pct),
      payment_max_days: Number(form.value.payment_max_days),
      overdue_max_wanfen: Number(form.value.overdue_max_wanfen),
      our_side: (form.value.our_side || '乙方').trim(),
      our_company: (form.value.our_company || '').trim(),
      our_city: (form.value.our_city || '北京市').trim(),
      disabled_rule_ids: [...(form.value.disabled_rule_ids || [])],
      custom_rules: (form.value.custom_rules || []).map((r) => ({ ...r })),
    }
    const res = await rulesApi.updateRules(payload)
    form.value = {
      ...res.config,
      our_company: res.config.our_company || '',
      disabled_rule_ids: [...(res.config.disabled_rule_ids || [])],
      custom_rules: (res.config.custom_rules || []).map((r) => ({ ...r })),
    }
    availableRules.value = res.available_rules || []
    originalSnapshot.value = buildSnapshot(form.value)
    ElMessage.success('红线配置已保存生效，并已自动留痕至安全审计日志（action=update_rules）')
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    const detail = axiosErr?.response?.data?.detail || axiosErr?.message || '保存红线规则配置失败'
    ElMessage.error(String(detail))
  } finally {
    saving.value = false
  }
}

// 监听顶栏部门下拉切换
watch(
  () => authStore.tenantId,
  (newTid) => {
    if (newTid !== selectedTenantId.value) {
      selectedTenantId.value = newTid
      fetchRulesConfig(newTid)
    }
  },
)

// 未保存离开页面路由拦截
onBeforeRouteLeave(async () => {
  if (isDirty.value && authStore.isAdmin) {
    try {
      await ElMessageBox.confirm(
        '您对当前部门红线规则的修改尚未保存，离开页面将丢失更改，是否确认离开？',
        '未保存修改提醒',
        {
          confirmButtonText: '确认离开',
          cancelButtonText: '留下保存',
          type: 'warning',
        },
      )
      return true
    } catch {
      return false
    }
  }
  return true
})

onMounted(() => {
  selectedTenantId.value = authStore.tenantId
  fetchRulesConfig(selectedTenantId.value)
})
</script>

<template>
  <div class="page-container">
    <!-- 顶部标题与部门选择 + 保存操作区 -->
    <div class="page-hd">
      <div>
        <h1>部门级红线规则配置</h1>
        <div class="sub">
          多租户独立红线阈值与规则动态启停 · 保存后立即对该部门后续审查任务生效并写入审计日志
        </div>
      </div>

      <div class="hd-controls">
        <div class="dept-picker">
          <span class="picker-label">配置目标部门：</span>
          <el-select
            :model-value="selectedTenantId"
            style="width: 220px"
            @change="handleTenantChange"
          >
            <el-option
              v-for="item in TENANT_OPTIONS"
              :key="item.id"
              :label="item.label"
              :value="item.id"
            />
          </el-select>
        </div>

        <template v-if="authStore.isAdmin">
          <el-button :disabled="loading || saving" @click="handleRestoreDefaults">
            恢复默认基准
          </el-button>
          <el-button
            type="primary"
            :loading="saving"
            :disabled="loading"
            @click="handleSaveConfig"
          >
            保存红线配置
          </el-button>
        </template>
      </div>
    </div>

    <!-- 法务专员只读权限提示横幅 -->
    <div v-if="!authStore.isAdmin" class="readonly-banner">
      <span><b>只读模式提示：</b>红线配置修改仅限系统管理员（admin），当前为只读视图。</span>
    </div>

    <!-- 未保存变更提示条 -->
    <div v-else-if="isDirty" class="dirty-banner">
      <span>当前部门（{{ selectedTenantName }}）存在未保存的红线修改，请点击右上角「保存红线配置」生效。</span>
    </div>

    <!-- 后端配置加载错误横幅 -->
    <div v-if="loadError" class="cra-card error-card">
      <div class="err-msg"><b>配置加载失败：</b>{{ loadError }}</div>
      <el-button type="primary" size="small" @click="fetchRulesConfig(selectedTenantId)">
        重试加载
      </el-button>
    </div>

    <!-- 加载骨架屏 -->
    <div v-else-if="loading" class="cra-card">
      <el-skeleton :rows="10" animated />
    </div>

    <template v-else>
      <!-- 上半区：左 4 项量化阈值滑块 + 右我方主体与管辖城市配置 -->
      <div class="config-grid2">
        <!-- 1. 四阈值滑块卡片（旗舰版 .rrow 版式） -->
        <div class="cra-card">
          <div class="sec-hd">
            <h2>商务与法务量化红线阈值（4 项核心指标）</h2>
            <span class="meta-time" v-if="form.updated_at">
              最近更新：{{ form.updated_at.slice(0, 19).replace('T', ' ') }}
            </span>
          </div>

          <!-- 滑块 1：违约金上限 penalty_max_pct (5~100%, step 5) -->
          <div class="rrow">
            <div class="rrow-left">
              <div class="rn">1. 违约金比例上限</div>
              <div class="rd">
                《民法典》第585条 · 行业参考基准：<b>20%</b>
                <span
                  class="bench-tag"
                  :class="getBenchmarkCompare(form.penalty_max_pct, 20).cls"
                >
                  {{ getBenchmarkCompare(form.penalty_max_pct, 20).text }}
                </span>
              </div>
            </div>
            <div class="rrow-slider">
              <el-slider
                v-model="form.penalty_max_pct"
                :min="5"
                :max="100"
                :step="5"
                :disabled="!authStore.isAdmin"
              />
            </div>
            <div class="rv">{{ form.penalty_max_pct }}%</div>
          </div>

          <!-- 滑块 2：定金上限 deposit_max_pct (5~50%, step 5) -->
          <div class="rrow">
            <div class="rrow-left">
              <div class="rn">2. 定金比例上限</div>
              <div class="rd">
                《民法典》第586条法定上限 · 行业参考基准：<b>20%</b>
                <span
                  class="bench-tag"
                  :class="getBenchmarkCompare(form.deposit_max_pct, 20).cls"
                >
                  {{ getBenchmarkCompare(form.deposit_max_pct, 20).text }}
                </span>
              </div>
            </div>
            <div class="rrow-slider">
              <el-slider
                v-model="form.deposit_max_pct"
                :min="5"
                :max="50"
                :step="5"
                :disabled="!authStore.isAdmin"
              />
            </div>
            <div class="rv">{{ form.deposit_max_pct }}%</div>
          </div>

          <!-- 滑块 3：最长账期 payment_max_days (0~180 天, step 5) -->
          <div class="rrow">
            <div class="rrow-left">
              <div class="rn">3. 最长付款账期上限</div>
              <div class="rd">
                防范资金占用成本 · 行业参考基准：<b>60 天</b>
                <span
                  class="bench-tag"
                  :class="getBenchmarkCompare(form.payment_max_days, 60).cls"
                >
                  {{ getBenchmarkCompare(form.payment_max_days, 60).text }}
                </span>
              </div>
            </div>
            <div class="rrow-slider">
              <el-slider
                v-model="form.payment_max_days"
                :min="0"
                :max="180"
                :step="5"
                :disabled="!authStore.isAdmin"
              />
            </div>
            <div class="rv">{{ form.payment_max_days }} 天</div>
          </div>

          <!-- 滑块 4：逾期利率上限 overdue_max_wanfen (1~20 万分之, step 0.5) -->
          <div class="rrow no-border">
            <div class="rrow-left">
              <div class="rn">4. 逾期日利率上限</div>
              <div class="rd">
                日万分之五 ≈ 年化18.25% · 行业参考基准：<b>万分之 5</b>
                <span
                  class="bench-tag"
                  :class="getBenchmarkCompare(form.overdue_max_wanfen, 5).cls"
                >
                  {{ getBenchmarkCompare(form.overdue_max_wanfen, 5).text }}
                </span>
              </div>
            </div>
            <div class="rrow-slider">
              <el-slider
                v-model="form.overdue_max_wanfen"
                :min="1"
                :max="20"
                :step="0.5"
                :disabled="!authStore.isAdmin"
              />
            </div>
            <div class="rv">万分之 {{ form.overdue_max_wanfen }}</div>
          </div>
        </div>

        <!-- 2. 我方主体立场与所在管辖城市配置 -->
        <div class="cra-card">
          <div class="sec-hd">
            <h2>我方合同主体立场与管辖地配置</h2>
          </div>

          <div class="party-form">
            <div class="field-item">
              <label class="field-label">我方默认合同主体</label>
              <div class="field-desc">
                用于知识产权归属、单方解除权与权利义务对等性判定（如：乙方 / 甲方 / 我方为采购方（甲方））
              </div>
              <el-input
                v-model="form.our_side"
                placeholder="请输入我方主体身份，如：乙方 或 我方为采购方（甲方）"
                :disabled="!authStore.isAdmin"
              />
              <div v-if="authStore.isAdmin" class="quick-presets">
                <span>快捷填入：</span>
                <span class="preset-chip" @click="form.our_side = '乙方'">乙方</span>
                <span class="preset-chip" @click="form.our_side = '甲方'">甲方</span>
                <span class="preset-chip" @click="form.our_side = '居间'">居间</span>
                <span class="preset-chip" @click="form.our_side = '我方为采购方（甲方）'">
                  我方为采购方（甲方）
                </span>
                <span class="preset-chip" @click="form.our_side = '我方为服务提供方（乙方）'">
                  我方为服务提供方（乙方）
                </span>
              </div>
            </div>

            <div class="field-item">
              <label class="field-label">我方公司名称（T70-A 自动识别立场）</label>
              <div class="field-desc">
                可选配置本公司完整名称或核心字号（如：北京并行科技股份有限公司）。发起审查时将与合同首部甲乙双方确定性比对（0 Token），自动定准我方立场。
              </div>
              <el-input
                v-model="form.our_company"
                placeholder="例如：北京并行科技股份有限公司（留空则按单次立场或部门默认）"
                :disabled="!authStore.isAdmin"
                clearable
              />
            </div>

            <div class="field-item">
              <label class="field-label">我方所在管辖城市</label>
              <div class="field-desc">
                用于「管辖法院在我方所在地之外」红线规则判定（当合同约定诉讼地非本城市时触发高危预警）
              </div>
              <el-input
                v-model="form.our_city"
                placeholder="请输入我方所在城市，如：北京市"
                :disabled="!authStore.isAdmin"
              />
              <div v-if="authStore.isAdmin" class="quick-presets">
                <span>快捷填入：</span>
                <span class="preset-chip" @click="form.our_city = '北京市'">北京市</span>
                <span class="preset-chip" @click="form.our_city = '上海市'">上海市</span>
                <span class="preset-chip" @click="form.our_city = '深圳市'">深圳市</span>
                <span class="preset-chip" @click="form.our_city = '杭州市'">杭州市</span>
              </div>
            </div>

            <div class="summary-stat-box">
              <div>
                <b>当前部门：</b>{{ selectedTenantName }}
              </div>
              <div>
                <b>规则启用统计：</b>当前启用
                <span class="count-highlight">{{ enabledRulesCount }} / {{ totalRulesCount }}</span>
                条确定性红线规则（已禁用 {{ (form.disabled_rule_ids || []).length }} 条）
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- 中部卡片（T48 / T61）：部门自定义红线规则引擎 -->
      <div class="cra-card custom-rules-card">
        <div class="sec-hd">
          <div>
            <h2>部门专属多模自定义红线规则</h2>
            <div class="custom-sub-desc">
              支持 <b>模式 A（确定性关键词/必备项）</b>、<b>模式 C（数值阈值确定性比对）</b> 与
              <b>模式 B（AI 自然语言语义红线 · 原文逐字溯源）</b>
            </div>
          </div>

          <div class="custom-hd-right">
            <span class="enabled-counter-badge">
              已配 {{ customRulesList.length }}/{{ MAX_CUSTOM_RULES }} 条（语义红线
              {{ nlCustomRulesCount }}/{{ MAX_NL_CUSTOM_RULES }} 条）
            </span>
            <template v-if="authStore.isAdmin">
              <el-button
                size="small"
                type="primary"
                plain
                :disabled="customRulesList.length >= MAX_CUSTOM_RULES"
                @click="openAddCustomRuleModal('keyword')"
              >
                ＋ 新增关键词规则
              </el-button>
              <el-button
                size="small"
                type="primary"
                plain
                :disabled="customRulesList.length >= MAX_CUSTOM_RULES"
                @click="openAddCustomRuleModal('numeric')"
              >
                ＋ 新增数值阈值规则
              </el-button>
              <el-button
                size="small"
                type="primary"
                :disabled="
                  customRulesList.length >= MAX_CUSTOM_RULES ||
                  nlCustomRulesCount >= MAX_NL_CUSTOM_RULES
                "
                @click="openAddCustomRuleModal('nl')"
              >
                ＋ 新增 AI 语义红线
              </el-button>
            </template>
          </div>
        </div>

        <el-empty
          v-if="customRulesList.length === 0"
          description="当前部门暂未添加自定义红线规则（可点击右上角按钮添加关键词、数值阈值或自然语言 AI 审查规则）"
          :image-size="72"
        />

        <div v-else class="custom-rules-list">
          <div
            v-for="(cRule, idx) in customRulesList"
            :key="cRule.id"
            class="custom-rule-item"
            :class="{ 'is-disabled': !cRule.enabled }"
          >
            <div class="cr-main">
              <div class="cr-top-row">
                <span class="cr-mode-badge" :class="cRule.mode">
                  {{ getModeBadgeLabel(cRule.mode) }}
                </span>
                <span class="tag-pill" :class="cRule.severity">
                  {{ SEVERITY_LABEL[cRule.severity] || cRule.severity }}
                </span>
                <span class="cr-name">{{ cRule.name }}</span>
                <code class="rule-id-code">{{ cRule.id }}</code>
              </div>

              <div class="cr-detail-row">
                <template v-if="cRule.mode === 'keyword'">
                  <span class="cr-logic-tag">
                    {{
                      cRule.logic === 'missing_all'
                        ? '全文缺失以下关键词时报警：'
                        : '包含以下任一敏感词时报警：'
                    }}
                  </span>
                  <span
                    v-for="kw in cRule.keywords || []"
                    :key="kw"
                    class="cr-kw-pill"
                  >
                    {{ kw }}
                  </span>
                </template>
                <template v-else-if="cRule.mode === 'numeric'">
                  <span class="cr-logic-tag">锚点词：</span>
                  <span
                    v-for="kw in cRule.keywords || []"
                    :key="kw"
                    class="cr-kw-pill"
                  >
                    {{ kw }}
                  </span>
                  <span class="cr-logic-tag">触发条件：</span>
                  <span class="cr-inst-text">
                    提取数值 {{ getOperatorSymbol(cRule.operator) }} {{ cRule.threshold
                    }}{{ cRule.unit || '' }}
                  </span>
                </template>
                <template v-else>
                  <span class="cr-logic-tag">AI 审查指令：</span>
                  <span class="cr-inst-text">“{{ cRule.instruction }}”</span>
                </template>
              </div>

              <div class="cr-meta-row">
                <span><b>修改建议：</b>{{ cRule.suggestion || '按部门红线修订' }}</span>
                <span><b>依据：</b>{{ cRule.legal_basis || '部门自定义风控红线' }}</span>
              </div>
            </div>

            <div class="cr-actions">
              <el-switch
                v-model="cRule.enabled"
                :disabled="!authStore.isAdmin"
                active-text="启用"
                inactive-text="停用"
                inline-prompt
              />
              <template v-if="authStore.isAdmin">
                <el-button size="small" link type="primary" @click="openEditCustomRuleModal(idx)">
                  编辑
                </el-button>
                <el-button size="small" link type="danger" @click="removeCustomRule(idx)">
                  删除
                </el-button>
              </template>
            </div>
          </div>
        </div>
      </div>

      <!-- 下半区：15 条确定性红线规则按 category 分组独立开关 -->
      <div class="cra-card">
        <div class="sec-hd">
          <h2>15 条确定性红线规则独立启停开关（按业务类别分组）</h2>
          <span class="enabled-counter-badge">
            当前启用 {{ enabledRulesCount }} / {{ totalRulesCount }} 条
          </span>
        </div>

        <el-empty v-if="groupedRules.length === 0" description="未加载到可用规则列表" />

        <div v-else class="category-groups-grid">
          <div
            v-for="group in groupedRules"
            :key="group.category"
            class="category-group-box"
          >
            <div class="cat-group-hd">
              <span class="cat-dot"></span>
              <span class="cat-name">{{ group.category }}</span>
              <span class="cat-cnt">（{{ group.rules.length }} 条）</span>
            </div>

            <div
              v-for="rule in group.rules"
              :key="rule.id"
              class="rule-switch-row"
              :class="{ 'is-disabled': !isRuleEnabled(rule.id) }"
            >
              <div class="rule-info">
                <span class="rule-name">{{ rule.name }}</span>
                <span class="tag-pill" :class="rule.severity">
                  {{ SEVERITY_LABEL[rule.severity] || rule.severity }}
                </span>
                <code class="rule-id-code">{{ rule.id }}</code>
              </div>

              <el-switch
                :model-value="isRuleEnabled(rule.id)"
                :disabled="!authStore.isAdmin"
                active-text="启用"
                inactive-text="停用"
                inline-prompt
                @change="(val: string | number | boolean) => toggleRuleEnabled(rule.id, Boolean(val))"
              />
            </div>
          </div>
        </div>

        <div class="rules-footer-bar">
          <span>
            底部汇总：<b>当前启用 {{ enabledRulesCount }}/{{ totalRulesCount }} 条内置规则</b>
            · <b>自定义规则 {{ customRulesList.length }}/{{ MAX_CUSTOM_RULES }} 条</b>
            <template v-if="form.disabled_rule_ids.length > 0">
              （已停用规则 ID：<code>{{ form.disabled_rule_ids.join(', ') }}</code>）
            </template>
          </span>

          <el-button
            v-if="authStore.isAdmin"
            type="primary"
            :loading="saving"
            @click="handleSaveConfig"
          >
            保存红线配置
          </el-button>
        </div>
      </div>

      <!-- T48 / T61 新增/编辑自定义红线规则弹窗 -->
      <el-dialog
        v-model="dialogVisible"
        :title="editingIndex === null ? '新增部门自定义红线规则' : '编辑部门自定义红线规则'"
        width="620px"
      >
        <div class="party-form">
          <div class="field-item">
            <label class="field-label">1. 规则执行模式</label>
            <div class="field-desc">
              关键词与数值阈值模式在确定性规则引擎执行（0 Token）；AI 语义红线动态注入大模型并强制原文逐字溯源校验
            </div>
            <el-radio-group v-model="draftRule.mode">
              <el-radio-button value="keyword">关键词 / 必备项</el-radio-button>
              <el-radio-button value="numeric">数值阈值</el-radio-button>
              <el-radio-button value="nl">AI 自然语言语义红线</el-radio-button>
            </el-radio-group>
          </div>

          <div class="field-item">
            <label class="field-label">2. 规则名称与风险等级</label>
            <div class="dialog-row2">
              <el-input
                v-model="draftRule.name"
                :placeholder="
                  draftRule.mode === 'numeric'
                    ? '例如：违约金比例超过 20% 预警'
                    : '例如：严禁单方无限期免责 / 必备源代码交付条款'
                "
              />
              <el-select v-model="draftRule.severity" style="width: 150px">
                <el-option label="高危红线" value="high" />
                <el-option label="中危风险" value="medium" />
                <el-option label="低危完备" value="low" />
              </el-select>
            </div>
          </div>

          <!-- 模式 A（keyword）专属配置 -->
          <template v-if="draftRule.mode === 'keyword'">
            <div class="field-item">
              <label class="field-label">3. 关键词触发逻辑</label>
              <el-radio-group v-model="draftRule.logic">
                <el-radio-button value="contains_any">包含任一敏感词即触发</el-radio-button>
                <el-radio-button value="missing_all">全文缺失关键词时触发</el-radio-button>
              </el-radio-group>
            </div>

            <div class="field-item">
              <label class="field-label">4. 关键词列表（多个词用逗号分隔，大小写无关）</label>
              <el-input
                v-model="draftKeywordsInput"
                placeholder="例如：概不退还，放弃追索权，最终解释权归对方"
              />
            </div>
          </template>

          <!-- 模式 C（numeric）专属配置 -->
          <template v-else-if="draftRule.mode === 'numeric'">
            <div class="field-item">
              <label class="field-label">3. 锚点关键词（用于定位相关合同条款，多个词用逗号分隔）</label>
              <div class="field-desc">
                仅在包含任一锚点关键词的条款文本内提取数值进行比较（示例：违约金比例超过 20% 预警，锚点填“违约金”）
              </div>
              <el-input
                v-model="draftKeywordsInput"
                placeholder="例如：违约金，赔偿金，质保金，付款期限"
              />
            </div>

            <div class="field-item">
              <label class="field-label">4. 数值提取模板</label>
              <el-select
                :model-value="draftRule.extract_template || 'percent'"
                style="width: 100%"
                @change="handleExtractTemplateChange"
              >
                <el-option
                  v-for="tpl in NUMERIC_TEMPLATE_OPTIONS"
                  :key="tpl.value"
                  :label="tpl.label"
                  :value="tpl.value"
                />
              </el-select>
            </div>

            <div v-if="draftRule.extract_template === 'custom'" class="field-item">
              <label class="field-label">4.1 自定义提取正则表达式（限长 200 字符）</label>
              <el-input
                v-model="draftRule.extract_pattern"
                placeholder="例如：([0-9]+(?:\.[0-9]+)?)\s*[%％]"
                maxlength="200"
              />
            </div>

            <div class="field-item">
              <label class="field-label">5. 比较运算符、阈值与展示单位</label>
              <div class="numeric-threshold-row">
                <el-select v-model="draftRule.operator" style="width: 170px">
                  <el-option
                    v-for="op in NUMERIC_OPERATOR_OPTIONS"
                    :key="op.value"
                    :label="op.label"
                    :value="op.value"
                  />
                </el-select>
                <el-input
                  v-model.number="draftRule.threshold"
                  type="number"
                  placeholder="阈值（如 20）"
                  style="width: 180px"
                />
                <el-input
                  v-model="draftRule.unit"
                  placeholder="单位（%/元/天）"
                  style="width: 120px"
                  maxlength="16"
                />
              </div>
            </div>
          </template>

          <!-- 模式 B（nl）专属配置 -->
          <template v-else>
            <div class="field-item">
              <label class="field-label">3. 自然语言审查指令（1~2 句人话描述）</label>
              <div class="field-desc">
                直接用大白话告诉 AI 法务需要拦截什么风险，系统会自动定位合同原句并校验
              </div>
              <el-input
                v-model="draftRule.instruction"
                type="textarea"
                :rows="3"
                placeholder="例如：若软件开发合同未明确约定源代码及技术文档归买方（甲方）所有，一律判为高危风险。"
              />
            </div>
          </template>

          <div class="field-item">
            <label class="field-label">修改建议与合规依据（选填）</label>
            <div class="dialog-row2">
              <el-input
                v-model="draftRule.suggestion"
                placeholder="修改建议，如：建议将违约金比例下调至 20% 以内"
              />
              <el-input
                v-model="draftRule.legal_basis"
                placeholder="法规或内控依据，如：《民法典》第585条 / 部门风控指引"
              />
            </div>
          </div>
        </div>

        <template #footer>
          <el-button @click="dialogVisible = false">取消</el-button>
          <el-button type="primary" @click="handleConfirmCustomRuleDialog">
            确认加入列表
          </el-button>
        </template>
      </el-dialog>
    </template>
  </div>
</template>

<style scoped>
.hd-controls {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.dept-picker {
  display: flex;
  align-items: center;
  gap: 6px;
}

.picker-label {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--navy);
}

.readonly-banner {
  background: var(--amber-soft);
  border: 1px solid #fde68a;
  border-left: 4px solid var(--amber);
  color: #92400e;
  padding: 10px 16px;
  border-radius: 8px;
  margin-bottom: 16px;
  font-size: 13px;
}

.dirty-banner {
  background: var(--blue-soft);
  border: 1px solid #bfdbfe;
  border-left: 4px solid var(--blue);
  color: #1e40af;
  padding: 10px 16px;
  border-radius: 8px;
  margin-bottom: 16px;
  font-size: 13px;
  font-weight: 600;
}

.error-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  background: var(--red-soft);
  border-color: #fecaca;
  color: var(--red);
}

.config-grid2 {
  display: grid;
  grid-template-columns: 1.25fr 1fr;
  gap: 16px;
  margin-bottom: 16px;
}

@media (max-width: 1024px) {
  .config-grid2 {
    grid-template-columns: 1fr;
  }
}

.config-grid2 .cra-card {
  margin-bottom: 0;
}

.sec-hd {
  display: flex;
  align-items: center;
  justify-content: space-between;
  border-bottom: 1px solid var(--line);
  padding-bottom: 10px;
  margin-bottom: 12px;
  gap: 8px;
  flex-wrap: wrap;
}

.sec-hd h2 {
  font-size: 15px;
  font-weight: 800;
  color: var(--navy);
  margin: 0;
}

.meta-time {
  font-size: 11.5px;
  color: var(--mut);
  font-family: Consolas, monospace;
}

/* 旗舰版 .rrow 行版式还原 */
.rrow {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 14px 0;
  border-bottom: 1px dashed var(--line);
}

.rrow.no-border {
  border-bottom: none;
  padding-bottom: 4px;
}

.rrow-left {
  width: 245px;
  flex-shrink: 0;
}

.rn {
  font-weight: 800;
  font-size: 13.5px;
  color: var(--navy);
}

.rd {
  font-size: 11.5px;
  color: var(--mut);
  margin-top: 3px;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.bench-tag {
  font-size: 10.5px;
  padding: 1px 7px;
  border-radius: 99px;
  font-weight: 700;
}

.bench-tag.strict {
  background: var(--red-soft);
  color: var(--red);
}

.bench-tag.equal {
  background: var(--green-soft);
  color: var(--green);
}

.bench-tag.loose {
  background: var(--amber-soft);
  color: var(--amber);
}

.rrow-slider {
  flex: 1;
  min-width: 120px;
}

.rv {
  width: 96px;
  font-weight: 800;
  color: var(--blue);
  font-size: 14px;
  text-align: right;
  font-family: Consolas, monospace;
  flex-shrink: 0;
}

.party-form {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.field-label {
  display: block;
  font-weight: 800;
  font-size: 13.5px;
  color: var(--navy);
}

.field-desc {
  font-size: 11.5px;
  color: var(--mut);
  margin: 3px 0 8px;
}

.quick-presets {
  margin-top: 7px;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  font-size: 11.5px;
  color: var(--mut);
}

.preset-chip {
  background: #f1f5f9;
  border: 1px solid var(--line);
  padding: 2px 9px;
  border-radius: 99px;
  cursor: pointer;
  color: var(--txt-sec);
  font-weight: 600;
  transition: 0.15s;
}

.preset-chip:hover {
  border-color: var(--blue);
  color: var(--blue);
  background: var(--blue-soft);
}

.summary-stat-box {
  margin-top: 4px;
  background: #f8fafc;
  border: 1px solid var(--line);
  border-radius: 9px;
  padding: 12px 14px;
  font-size: 12.5px;
  line-height: 1.7;
  color: var(--txt-sec);
}

.count-highlight {
  color: var(--blue);
  font-weight: 800;
  font-size: 14px;
}

.enabled-counter-badge {
  background: var(--blue-soft);
  color: var(--blue);
  border: 1px solid #bfdbfe;
  padding: 3px 12px;
  border-radius: 99px;
  font-size: 12px;
  font-weight: 800;
}

/* ── T48 / T61 自定义红线规则列表样式 ── */
.custom-rules-card {
  margin-bottom: 16px;
}

.custom-sub-desc {
  font-size: 11.5px;
  color: var(--mut);
  margin-top: 3px;
}

.custom-hd-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.custom-rules-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.custom-rule-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  padding: 12px 14px;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: #fafbfc;
  transition: opacity 0.15s;
}

.custom-rule-item.is-disabled {
  opacity: 0.55;
}

.cr-main {
  display: flex;
  flex-direction: column;
  gap: 6px;
  flex: 1;
  min-width: 0;
}

.cr-top-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.cr-mode-badge {
  font-size: 11px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 6px;
}

.cr-mode-badge.keyword {
  background: #eff6ff;
  color: #1d4ed8;
  border: 1px solid #bfdbfe;
}

.cr-mode-badge.numeric {
  background: #f0fdf4;
  color: #15803d;
  border: 1px solid #bbf7d0;
}

.cr-mode-badge.nl {
  background: var(--blue-soft);
  color: var(--blue);
  border: 1px solid #bfdbfe;
}

.cr-name {
  font-weight: 800;
  font-size: 13.5px;
  color: var(--navy);
}

.cr-detail-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  font-size: 12.5px;
  color: var(--txt-sec);
}

.cr-logic-tag {
  font-weight: 700;
  color: var(--mut);
  font-size: 12px;
}

.cr-kw-pill {
  background: #ffffff;
  border: 1px solid #cbd5e1;
  padding: 1px 8px;
  border-radius: 99px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--navy);
}

.cr-inst-text {
  color: #1e40af;
  background: #eff6ff;
  padding: 2px 8px;
  border-radius: 6px;
  font-size: 12px;
}

.cr-meta-row {
  display: flex;
  gap: 16px;
  flex-wrap: wrap;
  font-size: 11.5px;
  color: var(--mut);
}

.cr-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.dialog-row2 {
  display: flex;
  gap: 10px;
  align-items: center;
}

.numeric-threshold-row {
  display: flex;
  gap: 10px;
  align-items: center;
  flex-wrap: wrap;
}

.category-groups-grid {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 14px;
}

@media (max-width: 960px) {
  .category-groups-grid {
    grid-template-columns: 1fr;
  }
}

.category-group-box {
  border: 1px solid var(--line);
  border-radius: 10px;
  padding: 12px 14px;
  background: #fafbfc;
}

.cat-group-hd {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 8px;
  padding-bottom: 6px;
  border-bottom: 1px solid var(--line);
}

.cat-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--blue);
}

.cat-name {
  font-weight: 800;
  font-size: 13px;
  color: var(--navy);
}

.cat-cnt {
  font-size: 11.5px;
  color: var(--mut);
}

.rule-switch-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 6px;
  border-bottom: 1px dashed var(--line);
  gap: 10px;
  transition: opacity 0.15s;
}

.rule-switch-row:last-child {
  border-bottom: none;
}

.rule-switch-row.is-disabled {
  opacity: 0.55;
}

.rule-info {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
}

.rule-name {
  font-weight: 700;
  font-size: 13px;
  color: var(--navy);
}

.rule-id-code {
  font-size: 11px;
  color: var(--mut);
  background: #ffffff;
  border: 1px solid var(--line);
  padding: 1px 6px;
  border-radius: 4px;
  font-family: Consolas, monospace;
}

.rules-footer-bar {
  margin-top: 16px;
  padding-top: 12px;
  border-top: 1px solid var(--line);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  font-size: 13px;
  color: var(--txt-sec);
}
</style>
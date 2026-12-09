<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { findingsApi } from '@/api'
import type { FeedbackAction, FindingOut, ReviewDomain, SeverityLevel } from '@/api/types'
import {
  DOMAIN_BADGE_CLASS,
  REVIEW_DOMAINS,
  resolveFindingDomain,
} from '@/utils/domainClassifier'

export interface RiskShareTriggerPayload {
  filteredFindings: FindingOut[]
  selectedFindings: FindingOut[]
  filterDescription: string
  isUnfilteredAll: boolean
}

const props = defineProps<{
  taskId: number
  findings: FindingOut[]
  selectedClauseNo?: string | null
}>()

const emit = defineEmits<{
  (e: 'finding-updated', updated: FindingOut): void
  (e: 'select-clause', clauseNo: string | null): void
  (e: 'ask-clause', payload: { clauseNo: string; ruleName: string; message: string }): void
  (
    e: 'rewrite-clause',
    payload: { clause_no: string; rule_name: string; suggestion: string; quote: string },
  ): void
  (e: 'domain-filter-change', domainsCsv: string): void
  (e: 'open-share', payload: RiskShareTriggerPayload): void
}>()

const activeTab = ref<'all' | 'high' | 'medium' | 'low' | 'suppressed'>('all')
const selectedDomains = ref<ReviewDomain[]>([])
const searchKeyword = ref<string>('')
const loadingMap = ref<Record<number, boolean>>({})
const multiSelectMode = ref<boolean>(false)
const selectedIds = ref<number[]>([])

watch(
  () => props.taskId,
  () => {
    selectedDomains.value = []
    searchKeyword.value = ''
    multiSelectMode.value = false
    selectedIds.value = []
    emit('domain-filter-change', '')
  },
)

function getFindingDomain(f: FindingOut): ReviewDomain {
  return resolveFindingDomain(f)
}

function toggleDomainFilter(dom: ReviewDomain): void {
  const idx = selectedDomains.value.indexOf(dom)
  if (idx === -1) {
    selectedDomains.value = [...selectedDomains.value, dom]
  } else {
    selectedDomains.value = selectedDomains.value.filter((d) => d !== dom)
  }
  emit('domain-filter-change', selectedDomains.value.join(','))
}

function clearDomainFilters(): void {
  selectedDomains.value = []
  searchKeyword.value = ''
  emit('domain-filter-change', '')
}

const SEVERITY_LABEL: Record<SeverityLevel, string> = {
  high: '高危',
  medium: '中危',
  low: '低危',
}

const activeFindings = computed(() => props.findings.filter((f) => f.status !== 'suppressed'))
const suppressedFindings = computed(() => props.findings.filter((f) => f.status === 'suppressed'))
const selectedIdSet = computed(() => new Set(selectedIds.value))

watch(activeFindings, (list) => {
  const valid = new Set(list.map((f) => f.id))
  if (selectedIds.value.some((id) => !valid.has(id))) {
    selectedIds.value = selectedIds.value.filter((id) => valid.has(id))
  }
})

function toggleMultiSelect(): void {
  multiSelectMode.value = !multiSelectMode.value
  if (!multiSelectMode.value) {
    selectedIds.value = []
  }
}

function toggleSelectFinding(findingId: number, checked: boolean): void {
  if (checked) {
    if (!selectedIdSet.value.has(findingId)) {
      selectedIds.value = [...selectedIds.value, findingId]
    }
  } else {
    selectedIds.value = selectedIds.value.filter((id) => id !== findingId)
  }
}

function selectAllDisplayed(): void {
  const merged = new Set(selectedIds.value)
  for (const f of displayedFindings.value) {
    if (f.status !== 'suppressed') merged.add(f.id)
  }
  selectedIds.value = Array.from(merged)
}

function handleOpenShare(): void {
  const parts: string[] = []
  if (activeTab.value === 'high') parts.push('高危红线')
  else if (activeTab.value === 'medium') parts.push('中危风险')
  else if (activeTab.value === 'low') parts.push('低危提示')
  if (props.selectedClauseNo) parts.push(`条款:${props.selectedClauseNo}`)
  if (selectedDomains.value.length > 0) parts.push(`维度:${selectedDomains.value.join('+')}`)
  if (searchKeyword.value.trim()) parts.push(`关键词:${searchKeyword.value.trim()}`)

  const isUnfilteredAll = parts.length === 0
  const filteredFindings = displayedFindings.value.filter((f) => f.status !== 'suppressed')
  const selectedFindings = activeFindings.value.filter((f) => selectedIdSet.value.has(f.id))

  emit('open-share', {
    filteredFindings,
    selectedFindings,
    filterDescription: isUnfilteredAll ? '全部有效风险' : parts.join(' / '),
    isUnfilteredAll,
  })
}

const highCount = computed(() => activeFindings.value.filter((f) => f.severity === 'high').length)
const mediumCount = computed(
  () => activeFindings.value.filter((f) => f.severity === 'medium').length,
)
const lowCount = computed(() => activeFindings.value.filter((f) => f.severity === 'low').length)

const tabScopedFindings = computed<FindingOut[]>(() => {
  return props.findings.filter((f) => {
    if (props.selectedClauseNo && (f.clause_no || '首部').trim() !== props.selectedClauseNo) {
      return false
    }
    if (activeTab.value === 'suppressed') {
      return f.status === 'suppressed'
    }
    if (f.status === 'suppressed') {
      return false
    }
    if (activeTab.value === 'all') {
      return true
    }
    return f.severity === activeTab.value
  })
})

const domainCounts = computed<Record<ReviewDomain, number>>(() => {
  const counts: Record<ReviewDomain, number> = {
    合规: 0,
    财务账: 0,
    技术条款: 0,
    '销售+客户反馈': 0,
  }
  for (const f of tabScopedFindings.value) {
    counts[getFindingDomain(f)] += 1
  }
  return counts
})

const displayedFindings = computed<FindingOut[]>(() => {
  const kw = searchKeyword.value.trim().toLowerCase()
  const hasDomainFilter = selectedDomains.value.length > 0
  return tabScopedFindings.value.filter((f) => {
    if (hasDomainFilter && !selectedDomains.value.includes(getFindingDomain(f))) {
      return false
    }
    if (kw) {
      const hay = `${f.rule_name || ''} ${f.clause_no || ''} ${f.message || ''} ${f.quote || ''}`.toLowerCase()
      if (!hay.includes(kw)) return false
    }
    return true
  })
})

function isAiFinding(ruleId: string): boolean {
  return (ruleId || '').startsWith('llm_')
}

async function handleFeedback(finding: FindingOut, action: FeedbackAction): Promise<void> {
  if (loadingMap.value[finding.id]) return
  loadingMap.value[finding.id] = true
  try {
    const updated = await findingsApi.feedback(props.taskId, finding.id, action)
    emit('finding-updated', updated)
    if (action === 'false_positive') {
      ElMessage.success(
        `已将「${finding.rule_name}」标记为误报，作用于当前部门规则记忆库，对同部门成员生效`,
      )
    } else if (action === 'confirmed') {
      ElMessage.success(
        `已人工确认「${finding.rule_name}」风险，作用于当前部门规则记忆库，对同部门成员生效`,
      )
    } else {
      ElMessage.info(
        `已将「${finding.rule_name}」恢复为有效显示状态，并同步清理当前部门记忆库对应标记`,
      )
    }
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    const detail = axiosErr?.response?.data?.detail || axiosErr?.message || '提交风险反馈失败'
    ElMessage.error(String(detail))
  } finally {
    loadingMap.value[finding.id] = false
  }
}
</script>

<template>
  <div class="risk-list-pane cra-card">
    <!-- 顶部汇总条：发现总数 + 高/中/低计数徽标 -->
    <div class="pane-hd">
      <div class="pt">
        <span>检出风险清单</span>
        <span class="total-count-text">（有效 {{ activeFindings.length }} 处）</span>
      </div>

      <div class="pane-hd-right">
        <div class="summary-badges">
          <span class="tag-pill high">{{ highCount }} 高危</span>
          <span class="tag-pill medium">{{ mediumCount }} 中危</span>
          <span class="tag-pill low">{{ lowCount }} 低危</span>
          <span class="tag-pill supp-pill">{{ suppressedFindings.length }} 已抑制</span>
        </div>

        <div v-if="activeTab !== 'suppressed' && activeFindings.length > 0" class="share-toolbar">
          <el-button
            size="small"
            plain
            :type="multiSelectMode ? 'primary' : 'default'"
            @click="toggleMultiSelect"
          >
            {{ multiSelectMode ? `退出多选 (${selectedIds.length})` : '多选' }}
          </el-button>
          <template v-if="multiSelectMode && displayedFindings.length > 0">
            <el-button size="small" link type="primary" @click="selectAllDisplayed">
              全选当前
            </el-button>
            <el-button
              v-if="selectedIds.length > 0"
              size="small"
              link
              @click="selectedIds = []"
            >
              清空
            </el-button>
          </template>
          <el-button size="small" type="primary" @click="handleOpenShare">
            分享给销售/售前{{ selectedIds.length > 0 ? ` (${selectedIds.length})` : '' }}
          </el-button>
        </div>
      </div>
    </div>

    <!-- 过滤标签栏 -->
    <div class="risk-tabs">
      <span
        class="rtab"
        :class="{ on: activeTab === 'all' }"
        @click="activeTab = 'all'"
      >
        全部有效 ({{ activeFindings.length }})
      </span>
      <span
        class="rtab"
        :class="{ on: activeTab === 'high' }"
        @click="activeTab = 'high'"
      >
        高危红线 ({{ highCount }})
      </span>
      <span
        class="rtab"
        :class="{ on: activeTab === 'medium' }"
        @click="activeTab = 'medium'"
      >
        中危风险 ({{ mediumCount }})
      </span>
      <span
        class="rtab"
        :class="{ on: activeTab === 'low' }"
        @click="activeTab = 'low'"
      >
        低危完备性 ({{ lowCount }})
      </span>
      <span
        class="rtab"
        :class="{ on: activeTab === 'suppressed' }"
        @click="activeTab = 'suppressed'"
      >
        已抑制误报 ({{ suppressedFindings.length }})
      </span>

      <el-button
        v-if="selectedClauseNo"
        size="small"
        link
        type="primary"
        style="margin-left: auto"
        @click="emit('select-clause', null)"
      >
        清除「{{ selectedClauseNo }}」过滤
      </el-button>
    </div>

    <!-- T70 四维业务分类多选筛选条 + 快速关键词检索 -->
    <div class="domain-filter-bar">
      <div class="domain-pills">
        <span class="df-lbl">业务筛选：</span>
        <span
          class="dtab"
          :class="{ on: selectedDomains.length === 0 }"
          @click="clearDomainFilters"
        >
          全部维度
        </span>
        <span
          v-for="dom in REVIEW_DOMAINS"
          :key="dom"
          class="dtab"
          :class="[{ on: selectedDomains.includes(dom) }, DOMAIN_BADGE_CLASS[dom]]"
          @click="toggleDomainFilter(dom)"
        >
          {{ dom }} ({{ domainCounts[dom] }})
        </span>
      </div>
      <el-input
        v-model="searchKeyword"
        size="small"
        clearable
        placeholder="搜规则/条款/关键字"
        class="domain-search-input"
      />
    </div>

    <!-- 风险卡片滚动列表 -->
    <div class="risk-cards-scroll">
      <el-empty
        v-if="displayedFindings.length === 0"
        :description="
          activeTab === 'suppressed'
            ? '暂无被标记为误报的风险项'
            : '当前筛选条件下无风险发现项 ✓'
        "
      />

      <div
        v-for="f in displayedFindings"
        :key="f.id"
        class="risk-card-item"
        :class="[f.severity, { 'suppressed-card': f.status === 'suppressed' }]"
      >
        <!-- 卡片头部：多选框 + 等级徽标 + 来源徽标 + 条款号标签 + 规则名 + status 徽标 -->
        <div class="rc-hd">
          <el-checkbox
            v-if="multiSelectMode && f.status !== 'suppressed'"
            :model-value="selectedIdSet.has(f.id)"
            class="rc-select-box"
            @change="(val: unknown) => toggleSelectFinding(f.id, Boolean(val))"
            @click.stop
          />
          <span class="sev-badge" :class="f.severity">
            {{ SEVERITY_LABEL[f.severity] || '风险' }}
          </span>
          <span class="src-badge" :class="isAiFinding(f.rule_id) ? 'ai' : 'rule'">
            {{ isAiFinding(f.rule_id) ? 'AI 语义' : '确定性规则' }}
          </span>
          <span class="domain-badge" :class="DOMAIN_BADGE_CLASS[getFindingDomain(f)]">
            {{ getFindingDomain(f) }}
          </span>
          <span
            class="clause-tag"
            title="点击在左侧原文定位该条款"
            @click="emit('select-clause', f.clause_no || '首部')"
          >
            {{ f.clause_no || '首部' }}
          </span>
          <span class="rule-title">{{ f.rule_name }}</span>

          <!-- Status 徽标：active 蓝 / suppressed 灰 / confirmed 绿 -->
          <span class="status-badge" :class="f.status">
            <template v-if="f.status === 'confirmed'">已确认</template>
            <template v-else-if="f.status === 'suppressed'">已抑制</template>
            <template v-else>待处理</template>
          </span>
        </div>

        <!-- 风险描述 message -->
        <div class="rc-message">{{ f.message }}</div>

        <!-- 原文摘录 quote -->
        <div v-if="f.quote" class="rc-quote">
          <b>原文摘录：</b>“{{ f.quote }}”
        </div>

        <!-- 修改建议 suggestion -->
        <div v-if="f.suggestion" class="rc-suggestion" style="display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap">
          <span><b>修改建议：</b>{{ f.suggestion }}</span>
          <el-button
            size="small"
            type="success"
            plain
            @click.stop="
              emit('rewrite-clause', {
                clause_no: f.clause_no || '首部',
                rule_name: f.rule_name,
                suggestion: f.suggestion,
                quote: f.quote || '',
              })
            "
          >
            生成修订条文
          </el-button>
        </div>

        <!-- 法律依据 legal_basis -->
        <div v-if="f.legal_basis" class="rc-basis">
          <b>法规/红线依据：</b>{{ f.legal_basis }}
        </div>

        <!-- 底部操作按钮栏（按 status 动态切换） -->
        <div class="rc-actions">
          <template v-if="f.status === 'active'">
            <el-button
              size="small"
              type="danger"
              plain
              title="作用于当前部门规则记忆库，对同部门成员生效"
              :loading="Boolean(loadingMap[f.id])"
              @click="handleFeedback(f, 'false_positive')"
            >
              标记误报
            </el-button>
            <el-button
              size="small"
              type="success"
              plain
              title="作用于当前部门规则记忆库，对同部门成员生效"
              :loading="Boolean(loadingMap[f.id])"
              @click="handleFeedback(f, 'confirmed')"
            >
              确认风险
            </el-button>
          </template>

          <template v-else>
            <el-button
              size="small"
              title="恢复有效显示并清除当前部门记忆库标记，对同部门成员生效"
              :loading="Boolean(loadingMap[f.id])"
              @click="handleFeedback(f, 'reset')"
            >
              恢复显示
            </el-button>
          </template>

          <el-button
            size="small"
            type="primary"
            plain
            style="margin-left: auto"
            @click="
              emit('ask-clause', {
                clauseNo: f.clause_no || '全篇',
                ruleName: f.rule_name,
                message: f.message,
              })
            "
          >
            追问此条款
          </el-button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.risk-list-pane {
  padding: 16px;
  margin-bottom: 0;
  display: flex;
  flex-direction: column;
}

.pane-hd {
  display: flex;
  align-items: center;
  justify-content: space-between;
  border-bottom: 1px solid var(--line);
  padding-bottom: 10px;
  margin-bottom: 10px;
  gap: 8px;
  flex-wrap: wrap;
}

.pane-hd .pt {
  font-size: 13.5px;
  font-weight: 800;
  color: var(--navy);
}

.total-count-text {
  font-size: 12px;
  font-weight: 600;
  color: var(--mut);
  margin-left: 4px;
}

.summary-badges {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.pane-hd-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  justify-content: flex-end;
}

.share-toolbar {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.share-toolbar :deep(.el-button + .el-button) {
  margin-left: 0 !important;
}

.rc-select-box {
  margin-right: 2px;
  height: auto;
}

.supp-pill {
  background: #f1f5f9;
  color: var(--mut);
}

.risk-tabs {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 12px;
  flex-wrap: wrap;
}

.rtab {
  padding: 4px 11px;
  border-radius: 99px;
  font-size: 11.5px;
  font-weight: 700;
  cursor: pointer;
  background: #f1f5f9;
  color: var(--txt-sec);
  transition: 0.15s;
}

.rtab:hover {
  background: #e2e8f0;
}

.rtab.on {
  background: var(--navy);
  color: #ffffff;
}

.domain-filter-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  margin-bottom: 12px;
  background: #f8fafc;
  border: 1px solid var(--line);
  border-radius: 8px;
  flex-wrap: wrap;
}

.domain-pills {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.df-lbl {
  font-size: 11.5px;
  font-weight: 700;
  color: var(--txt-sec);
  white-space: nowrap;
}

.dtab {
  padding: 3px 10px;
  border-radius: 99px;
  font-size: 11.5px;
  font-weight: 600;
  cursor: pointer;
  background: #ffffff;
  color: var(--txt-sec);
  border: 1px solid var(--line);
  transition: 0.15s;
}

.dtab:hover {
  border-color: var(--blue);
  color: var(--blue);
}

.dtab.on {
  background: var(--blue);
  border-color: var(--blue);
  color: #ffffff;
}

.domain-search-input {
  width: 175px;
  max-width: 100%;
}

.domain-badge {
  font-size: 10.5px;
  padding: 1px 8px;
  border-radius: 6px;
  font-weight: 700;
  border: 1px solid transparent;
}

.domain-badge.dom-compliance {
  background: #eff6ff;
  color: #1d4ed8;
  border-color: #bfdbfe;
}

.domain-badge.dom-finance {
  background: #fef3c7;
  color: #b45309;
  border-color: #fde68a;
}

.domain-badge.dom-tech {
  background: #ecfeff;
  color: #0e7490;
  border-color: #a5f3fc;
}

.domain-badge.dom-sales {
  background: #fdf2f8;
  color: #be185d;
  border-color: #fbcfe8;
}

.risk-cards-scroll {
  max-height: 640px;
  overflow-y: auto;
  padding-right: 4px;
}

.risk-card-item {
  border: 1px solid var(--line);
  border-left: 4px solid #94a3b8;
  border-radius: 10px;
  padding: 12px 14px;
  margin-bottom: 10px;
  background: #ffffff;
  transition: all 0.15s;
}

.risk-card-item:hover {
  box-shadow: var(--shadow-sm);
}

.risk-card-item.high {
  border-left-color: var(--red);
}

.risk-card-item.medium {
  border-left-color: var(--orange);
}

.risk-card-item.low {
  border-left-color: var(--amber);
}

.risk-card-item.suppressed-card {
  opacity: 0.65;
  background: #f8fafc;
  border-left-color: #cbd5e1;
}

.rc-hd {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
}

.sev-badge,
.src-badge {
  font-size: 10.5px;
  padding: 2px 8px;
  border-radius: 6px;
  color: #ffffff;
  font-weight: 700;
}

.sev-badge.high {
  background: var(--red);
}

.sev-badge.medium {
  background: var(--orange);
}

.sev-badge.low {
  background: var(--amber);
}

.src-badge.ai {
  background: #2563eb;
}

.src-badge.rule {
  background: #475569;
}

.clause-tag {
  font-size: 11px;
  color: var(--blue);
  background: var(--blue-soft);
  padding: 1px 8px;
  border-radius: 99px;
  font-weight: 700;
  cursor: pointer;
}

.clause-tag:hover {
  background: #dbeafe;
}

.rule-title {
  font-weight: 800;
  font-size: 13.5px;
  color: var(--navy);
}

.status-badge {
  margin-left: auto;
  font-size: 11px;
  padding: 2px 9px;
  border-radius: 99px;
  font-weight: 700;
}

.status-badge.active {
  background: var(--blue-soft);
  color: var(--blue);
}

.status-badge.suppressed {
  background: #f1f5f9;
  color: var(--mut);
  text-decoration: line-through;
}

.status-badge.confirmed {
  background: var(--green-soft);
  color: var(--green);
}

.rc-message {
  font-size: 12.5px;
  color: var(--txt-sec);
  margin-top: 7px;
  line-height: 1.55;
}

.rc-quote {
  font-size: 11.5px;
  color: #475569;
  background: #f8fafc;
  border-left: 3px solid #cbd5e1;
  padding: 5px 9px;
  margin-top: 6px;
  border-radius: 0 6px 6px 0;
}

.rc-suggestion {
  font-size: 12px;
  color: #166534;
  margin-top: 7px;
  background: var(--green-soft);
  border: 1px solid #bbf7d0;
  padding: 7px 10px;
  border-radius: 7px;
}

.rc-basis {
  font-size: 11.5px;
  color: var(--mut);
  margin-top: 6px;
}

.rc-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px dashed var(--line);
}

.rc-actions :deep(.el-button + .el-button) {
  margin-left: 0 !important;
}
</style>
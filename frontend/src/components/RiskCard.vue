<script setup lang="ts">
import { computed, ref } from 'vue'
import { findingsApi } from '@/api'
import type { FeedbackAction, FindingOut, SeverityLevel } from '@/api/types'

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
}>()

const activeTab = ref<'all' | 'high' | 'medium' | 'low' | 'suppressed'>('all')
const loadingMap = ref<Record<number, boolean>>({})

const SEVERITY_LABEL: Record<SeverityLevel, string> = {
  high: '高危',
  medium: '中危',
  low: '低危',
}

const activeFindings = computed(() => props.findings.filter((f) => f.status !== 'suppressed'))
const suppressedFindings = computed(() => props.findings.filter((f) => f.status === 'suppressed'))

const highCount = computed(() => activeFindings.value.filter((f) => f.severity === 'high').length)
const mediumCount = computed(
  () => activeFindings.value.filter((f) => f.severity === 'medium').length,
)
const lowCount = computed(() => activeFindings.value.filter((f) => f.severity === 'low').length)

const displayedFindings = computed<FindingOut[]>(() => {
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
      ElMessage.success(`已将「${finding.rule_name}」标记为误报并写入当前部门记忆库`)
    } else if (action === 'confirmed') {
      ElMessage.success(`已人工确认「${finding.rule_name}」风险`)
    } else {
      ElMessage.info(`已将「${finding.rule_name}」恢复为有效显示状态`)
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
        <span>🚨 检出风险清单</span>
        <span class="total-count-text">（有效 {{ activeFindings.length }} 处）</span>
      </div>

      <div class="summary-badges">
        <span class="tag-pill high">{{ highCount }} 高危</span>
        <span class="tag-pill medium">{{ mediumCount }} 中危</span>
        <span class="tag-pill low">{{ lowCount }} 低危</span>
        <span class="tag-pill supp-pill">{{ suppressedFindings.length }} 已抑制</span>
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
        <!-- 卡片头部：等级徽标 + 来源徽标 + 条款号标签 + 规则名 + status 徽标 -->
        <div class="rc-hd">
          <span class="sev-badge" :class="f.severity">
            {{ SEVERITY_LABEL[f.severity] || '风险' }}
          </span>
          <span class="src-badge" :class="isAiFinding(f.rule_id) ? 'ai' : 'rule'">
            {{ isAiFinding(f.rule_id) ? 'AI 语义' : '确定性规则' }}
          </span>
          <span
            class="clause-tag"
            title="点击在左侧原文定位该条款"
            @click="emit('select-clause', f.clause_no || '首部')"
          >
            📍 {{ f.clause_no || '首部' }}
          </span>
          <span class="rule-title">{{ f.rule_name }}</span>

          <!-- Status 徽标：active 蓝 / suppressed 灰 / confirmed 绿 -->
          <span class="status-badge" :class="f.status">
            <template v-if="f.status === 'confirmed'">✓ 已确认 (confirmed)</template>
            <template v-else-if="f.status === 'suppressed'">🚫 已抑制 (suppressed)</template>
            <template v-else>● 待处理 (active)</template>
          </span>
        </div>

        <!-- 风险描述 message -->
        <div class="rc-message">{{ f.message }}</div>

        <!-- 原文摘录 quote -->
        <div v-if="f.quote" class="rc-quote">
          🎯 <b>原文 Quote 溯源：</b>“{{ f.quote }}”
        </div>

        <!-- 修改建议 suggestion -->
        <div v-if="f.suggestion" class="rc-suggestion" style="display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap">
          <span>💡 <b>修改建议：</b>{{ f.suggestion }}</span>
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
            ✨ 生成修订条文
          </el-button>
        </div>

        <!-- 法律依据 legal_basis -->
        <div v-if="f.legal_basis" class="rc-basis">
          ⚖️ <b>法规/红线依据：</b>{{ f.legal_basis }}
        </div>

        <!-- 底部操作按钮栏（按 status 动态切换） -->
        <div class="rc-actions">
          <template v-if="f.status === 'active'">
            <el-button
              size="small"
              type="danger"
              plain
              :loading="Boolean(loadingMap[f.id])"
              @click="handleFeedback(f, 'false_positive')"
            >
              🚫 标记误报
            </el-button>
            <el-button
              size="small"
              type="success"
              plain
              :loading="Boolean(loadingMap[f.id])"
              @click="handleFeedback(f, 'confirmed')"
            >
              ✅ 确认风险
            </el-button>
          </template>

          <template v-else>
            <el-button
              size="small"
              :loading="Boolean(loadingMap[f.id])"
              @click="handleFeedback(f, 'reset')"
            >
              🔄 恢复显示 (reset)
            </el-button>
          </template>

          <el-button
            size="small"
            color="#7c3aed"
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
            💬 追问此条款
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
  background: var(--purple);
}

.src-badge.rule {
  background: #0284c7;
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
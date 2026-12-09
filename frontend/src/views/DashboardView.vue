<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { CircleCheck, DataAnalysis, Document, Warning } from '@element-plus/icons-vue'
import * as echarts from 'echarts/core'
import { BarChart, LineChart, PieChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'

import { dashboardApi, reportsApi, tasksApi } from '@/api'
import type { DashboardStats, TaskOut } from '@/api/types'
import { useAuthStore } from '@/stores/auth'
import { useAppStore } from '@/stores/app'

echarts.use([
  BarChart,
  LineChart,
  PieChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  CanvasRenderer,
])

const router = useRouter()
const authStore = useAuthStore()
const appStore = useAppStore()

// 部门过滤模式：默认跟随顶栏当前部门 ('current')，可切 'all' (全部部门汇总) 或指定部门 ID
const scopeMode = ref<'current' | 'all'>('current')
const loading = ref<boolean>(true)
const stats = ref<DashboardStats | null>(null)
const urgentTasks = ref<TaskOut[]>([])
const redlineLoadingMap = ref<Record<number, boolean>>({})

const efficiencyChartRef = ref<HTMLElement | null>(null)
const tenantChartRef = ref<HTMLElement | null>(null)
let efficiencyChart: echarts.ECharts | null = null
let tenantChart: echarts.ECharts | null = null

const effectiveTenantId = computed<number | undefined>(() => {
  return scopeMode.value === 'current' ? authStore.tenantId : undefined
})

const scopeLabel = computed<string>(() => {
  if (scopeMode.value === 'all') {
    const names = authStore.tenantsList.map((t) => t.name).join(' / ')
    return names ? `全部业务部门汇总（${names}）` : '全部业务部门汇总'
  }
  return authStore.tenantName
})

const savedHoursText = computed<string>(() => {
  const mins = stats.value?.efficiency?.saved_minutes || 0
  return (mins / 60).toFixed(1)
})

function getTenantNameById(tid: number): string {
  return authStore.getTenantName(tid)
}

async function fetchDashboardData(): Promise<void> {
  loading.value = true
  try {
    const [statsRes, tasksRes] = await Promise.all([
      dashboardApi.stats(effectiveTenantId.value),
      tasksApi.list({
        tenant_id: effectiveTenantId.value,
        status: 'done',
        page: 1,
        page_size: 50,
      }),
    ])
    stats.value = statsRes

    // 按 high_count 降序、medium_count 降序取前 8 条已完成的高优合同台账
    const sorted = [...(tasksRes.items || [])].sort((a, b) => {
      if (b.high_count !== a.high_count) return b.high_count - a.high_count
      if (b.medium_count !== a.medium_count) return b.medium_count - a.medium_count
      return b.id - a.id
    })
    urgentTasks.value = sorted.slice(0, 8)
  } catch (err: unknown) {
    const msg = err instanceof Error ? err.message : '加载工作台大盘数据失败'
    ElMessage.error(msg)
  } finally {
    loading.value = false
    await nextTick()
    renderCharts()
  }
}

function renderCharts(): void {
  if (!stats.value) return

  // 图表 1：人机提效对比柱状图（秒/页 口径直观对比）
  if (efficiencyChartRef.value) {
    if (
      !efficiencyChart ||
      efficiencyChart.isDisposed() ||
      efficiencyChart.getDom() !== efficiencyChartRef.value
    ) {
      efficiencyChart?.dispose()
      efficiencyChart = echarts.init(efficiencyChartRef.value)
    }
    const manualSecPerPage = Number(
      ((stats.value.efficiency.manual_review_min_per_page || 8.0) * 60).toFixed(1),
    )
    const agentSecPerPage = Number((stats.value.efficiency.agent_avg_sec_per_page || 0).toFixed(2))

    efficiencyChart.setOption({
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
        formatter: (params: unknown) => {
          const arr = Array.isArray(params) ? params : [params]
          const first = arr[0] as { name?: string; value?: number }
          if (!first) return ''
          const sec = Number(first.value || 0)
          const minText = (sec / 60).toFixed(2)
          return `<b>${first.name}</b><br/>单页平均耗时：<b>${sec} 秒/页</b>（约 ${minText} 分钟/页）`
        },
      },
      grid: { left: '12%', right: '8%', top: '16%', bottom: '14%' },
      xAxis: {
        type: 'category',
        data: ['人工初审基准 (8分钟/页)', '智能审查系统'],
        axisLabel: { color: '#475569', fontWeight: 600 },
      },
      yAxis: {
        type: 'value',
        name: '耗时 (秒/页)',
        nameTextStyle: { color: '#64748b' },
        splitLine: { lineStyle: { type: 'dashed', color: '#e2e8f0' } },
      },
      series: [
        {
          name: '单页耗时(秒)',
          type: 'bar',
          barWidth: '42%',
          data: [
            {
              value: manualSecPerPage,
              itemStyle: { color: '#94a3b8', borderRadius: [6, 6, 0, 0] },
            },
            {
              value: agentSecPerPage,
              itemStyle: { color: '#2563eb', borderRadius: [6, 6, 0, 0] },
            },
          ],
          label: {
            show: true,
            position: 'top',
            color: '#0f172a',
            fontWeight: 700,
            formatter: '{c} 秒/页',
          },
        },
      ],
    })
  }

  // 图表 2：跨部门多租户审查分布与风险状态分布图
  if (tenantChartRef.value) {
    if (
      !tenantChart ||
      tenantChart.isDisposed() ||
      tenantChart.getDom() !== tenantChartRef.value
    ) {
      tenantChart?.dispose()
      tenantChart = echarts.init(tenantChartRef.value)
    }
    const breakdown = stats.value.tenant_breakdown || []
    const names = breakdown.map((b) => b.name)
    const taskCounts = breakdown.map((b) => b.tasks)
    const costs = breakdown.map((b) => Number((b.cost || 0).toFixed(4)))

    tenantChart.setOption({
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
      },
      legend: {
        top: 0,
        textStyle: { color: '#475569', fontSize: 12 },
      },
      grid: { left: '10%', right: '12%', top: '20%', bottom: '14%' },
      xAxis: {
        type: 'category',
        data: names.length ? names : ['暂无部门数据'],
        axisLabel: { color: '#475569', fontWeight: 600 },
      },
      yAxis: [
        {
          type: 'value',
          name: '任务数 (份)',
          minInterval: 1,
          splitLine: { lineStyle: { type: 'dashed', color: '#e2e8f0' } },
        },
        {
          type: 'value',
          name: '成本 (¥)',
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: '审查任务数',
          type: 'bar',
          barWidth: '36%',
          data: taskCounts,
          itemStyle: { color: '#2563eb', borderRadius: [6, 6, 0, 0] },
          label: { show: true, position: 'top', fontWeight: 700 },
        },
        {
          name: '累计成本(¥)',
          type: 'line',
          yAxisIndex: 1,
          data: costs,
          smooth: true,
          itemStyle: { color: '#16a34a' },
        },
      ],
    })
  }
}

async function handleDownloadRedline(task: TaskOut): Promise<void> {
  if (redlineLoadingMap.value[task.id]) return
  redlineLoadingMap.value[task.id] = true
  try {
    const filename = await reportsApi.downloadRedline(task.id, task.file_name)
    ElMessage.success(`已生成并下载 Redline 批注合同：${filename}`)
  } catch (err: unknown) {
    const msg = err instanceof Error ? err.message : 'Redline 批注下载失败'
    ElMessage.error(msg)
  } finally {
    redlineLoadingMap.value[task.id] = false
  }
}

function goDetail(task: TaskOut): void {
  appStore.setCurrentTaskContext({
    taskId: task.id,
    title: task.title,
    fileName: task.file_name,
  })
  router.push(`/tasks/${task.id}`)
}

function handleResize(): void {
  efficiencyChart?.resize()
  tenantChart?.resize()
}

// 监听顶栏部门切换或本页范围切换，实时刷新大盘
watch(
  () => [authStore.tenantId, scopeMode.value],
  () => {
    fetchDashboardData()
  },
)

onMounted(() => {
  fetchDashboardData()
  window.addEventListener('resize', handleResize)
})

onUnmounted(() => {
  window.removeEventListener('resize', handleResize)
  efficiencyChart?.dispose()
  tenantChart?.dispose()
})
</script>

<template>
  <div class="page-container">
    <!-- 顶部标题与部门过滤栏 -->
    <div class="page-hd">
      <div>
        <h1>工作台大盘</h1>
        <div class="sub">
          数据范围：<b class="scope-highlight">{{ scopeLabel }}</b>
        </div>
      </div>

      <div class="hd-actions">
        <el-radio-group v-if="authStore.isAdmin" v-model="scopeMode" size="default">
          <el-radio-button value="current">
            当前部门 ({{ authStore.tenantName }})
          </el-radio-button>
          <el-radio-button value="all">全部部门汇总</el-radio-button>
        </el-radio-group>

        <el-button type="primary" @click="router.push('/tasks')">
          ＋ 发起新合同审查
        </el-button>
        <el-button type="primary" plain @click="router.push('/qa')">
          进入法务问答
        </el-button>
      </div>
    </div>

    <!-- 加载骨架屏 -->
    <div v-if="loading" class="cra-card">
      <el-skeleton :rows="8" animated />
    </div>

    <template v-else-if="stats">
      <!-- 四核心统计卡 -->
      <div class="stats-grid4">
        <div class="cra-card stat-card blue-accent">
          <div class="st-top">
            <span class="st-label">审查任务总数</span>
            <el-icon class="st-icon blue-txt"><Document /></el-icon>
          </div>
          <div class="st-val">
            {{ stats.total_tasks }}
            <span class="st-unit">份</span>
          </div>
          <div class="st-sub">
            排队中 {{ stats.pending_tasks }} · 进行中 {{ stats.running_tasks }} · 累计解析
            {{ stats.total_pages }} 页
          </div>
        </div>

        <div class="cra-card stat-card green-accent">
          <div class="st-top">
            <span class="st-label">已完成审查</span>
            <el-icon class="st-icon green-txt"><CircleCheck /></el-icon>
          </div>
          <div class="st-val green-txt">
            {{ stats.done_tasks }}
            <span class="st-unit">份</span>
          </div>
          <div class="st-sub">
            高危 <b class="red-txt">{{ stats.high_count }}</b> · 中危
            <b class="orange-txt">{{ stats.medium_count }}</b> · 低危 {{ stats.low_count }}
          </div>
        </div>

        <div class="cra-card stat-card red-accent">
          <div class="st-top">
            <span class="st-label">异常中断 / 失败任务</span>
            <el-icon class="st-icon red-txt"><Warning /></el-icon>
          </div>
          <div class="st-val red-txt">
            {{ stats.failed_tasks }}
            <span class="st-unit">份</span>
          </div>
          <div class="st-sub">
            有效发现 {{ stats.active_findings }} · 已确认 {{ stats.confirmed_findings }} · 误报抑制
            {{ stats.suppressed_findings }}
          </div>
        </div>

        <div class="cra-card stat-card slate-accent">
          <div class="st-top">
            <span class="st-label">累计大模型成本</span>
            <el-icon class="st-icon blue-txt"><DataAnalysis /></el-icon>
          </div>
          <div class="st-val blue-txt">
            ¥{{ stats.total_cost.toFixed(4) }}
          </div>
          <div class="st-sub">
            平均耗时 {{ stats.avg_elapsed_sec }}s/份 · 累计省时
            <b class="green-txt">{{ stats.efficiency.saved_minutes }} 分钟</b>
          </div>
        </div>
      </div>

      <!-- ECharts 双图：左人机提效对比 + 右跨部门审查分布 -->
      <div class="charts-grid2">
        <div class="cra-card chart-box">
          <div class="card-hd-row">
            <h2>人机初审提效对比（人工 8 分钟/页 vs 自动审查）</h2>
            <span class="tag-pill done">
              累计节省 {{ stats.efficiency.saved_minutes }} 分钟（约 {{ savedHoursText }} 小时）
            </span>
          </div>
          <div ref="efficiencyChartRef" class="echart-canvas"></div>
        </div>

        <div class="cra-card chart-box">
          <div class="card-hd-row">
            <h2>跨部门审查任务与成本分布</h2>
            <span class="tag-pill run">
              共 {{ stats.tenant_breakdown.length }} 个部门租户
            </span>
          </div>
          <div ref="tenantChartRef" class="echart-canvas"></div>
        </div>
      </div>

      <!-- 高优待确认合同台账（含 E4 一键 Redline 批注回写快捷按钮） -->
      <div class="cra-card">
        <div class="card-hd-row">
          <h2>高优待确认合同台账</h2>
          <el-button size="small" text type="primary" @click="router.push('/tasks')">
            查看全部任务 →
          </el-button>
        </div>

        <el-empty
          v-if="urgentTasks.length === 0"
          description="当前部门暂无已完成的审查任务台账"
        />

        <el-table v-else :data="urgentTasks" stripe style="width: 100%">
          <el-table-column prop="id" label="ID" width="60">
            <template #default="{ row }">
              <span class="mono-id">#{{ row.id }}</span>
            </template>
          </el-table-column>

          <el-table-column label="合同名称" min-width="200" show-overflow-tooltip>
            <template #default="{ row }">
              <span class="task-link" @click="goDetail(row)">{{ row.title || row.file_name }}</span>
            </template>
          </el-table-column>

          <el-table-column label="所属部门" width="90">
            <template #default="{ row }">
              <el-tag size="small" effect="plain">{{ getTenantNameById(row.tenant_id) }}</el-tag>
            </template>
          </el-table-column>

          <el-table-column label="审查模式" width="100">
            <template #default="{ row }">
              <span class="mode-badge" :class="row.mode">
                {{ row.mode === 'llm' ? '规则 + AI 语义' : '纯规则' }}
              </span>
            </template>
          </el-table-column>

          <el-table-column label="风险分布" width="160">
            <template #default="{ row }">
              <div class="risk-badges">
                <span class="tag-pill high">{{ row.high_count }} 高</span>
                <span class="tag-pill medium">{{ row.medium_count }} 中</span>
                <span class="tag-pill low">{{ row.low_count }} 低</span>
              </div>
            </template>
          </el-table-column>

          <el-table-column label="耗时" width="80">
            <template #default="{ row }">
              <span class="mono-txt">{{ row.elapsed_sec != null ? `${row.elapsed_sec}s` : '-' }}</span>
            </template>
          </el-table-column>

          <el-table-column label="状态" width="80">
            <template #default>
              <el-tag type="success" size="small">已完成</el-tag>
            </template>
          </el-table-column>

          <el-table-column label="快捷操作" width="190" fixed="right">
            <template #default="{ row }">
              <div class="op-row">
                <el-button
                  size="small"
                  type="primary"
                  plain
                  :loading="Boolean(redlineLoadingMap[row.id])"
                  @click="handleDownloadRedline(row)"
                >
                  批注回写
                </el-button>
                <el-button size="small" @click="goDetail(row)">查看详情</el-button>
              </div>
            </template>
          </el-table-column>
        </el-table>
      </div>
    </template>

    <div v-else class="cra-card">
      <el-empty description="暂无大盘统计数据" />
    </div>
  </div>
</template>

<style scoped>
.scope-highlight {
  color: var(--blue);
}

.hd-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.stats-grid4 {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 14px;
  margin-bottom: 16px;
}

@media (max-width: 1366px) {
  .stats-grid4 {
    grid-template-columns: repeat(2, 1fr);
  }
}

.stat-card {
  position: relative;
  overflow: hidden;
  padding: 18px 20px;
  margin-bottom: 0;
  border-top: 3px solid var(--blue);
}

.stat-card.blue-accent {
  border-top-color: var(--blue);
}

.stat-card.green-accent {
  border-top-color: var(--green);
}

.stat-card.red-accent {
  border-top-color: var(--red);
}

.stat-card.slate-accent {
  border-top-color: #475569;
}

.st-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.st-label {
  font-size: 12.5px;
  color: var(--mut);
  font-weight: 700;
}

.st-icon {
  font-size: 18px;
}

.st-val {
  font-size: 28px;
  font-weight: 800;
  color: var(--navy);
  margin: 8px 0 6px;
  letter-spacing: -0.5px;
}

.st-unit {
  font-size: 13px;
  font-weight: 600;
  color: var(--mut);
  margin-left: 3px;
}

.st-sub {
  font-size: 11.5px;
  color: var(--txt-sec);
  font-weight: 500;
}

.red-txt {
  color: var(--red);
}

.orange-txt {
  color: var(--orange);
}

.green-txt {
  color: var(--green);
}

.blue-txt {
  color: var(--blue);
}

.charts-grid2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
  margin-bottom: 16px;
}

@media (max-width: 1200px) {
  .charts-grid2 {
    grid-template-columns: 1fr;
  }
}

.chart-box {
  margin-bottom: 0;
}

.card-hd-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
  gap: 10px;
  flex-wrap: wrap;
}

.card-hd-row h2 {
  font-size: 15px;
  font-weight: 800;
  color: var(--navy);
  margin: 0;
}

.echart-canvas {
  width: 100%;
  height: 250px;
}

.mono-id {
  font-family: Consolas, monospace;
  color: var(--mut);
  font-weight: 600;
}

.mono-txt {
  font-family: Consolas, monospace;
  font-size: 12.5px;
  color: var(--txt-sec);
}

.task-link {
  color: var(--blue);
  font-weight: 700;
  cursor: pointer;
}

.task-link:hover {
  text-decoration: underline;
}

.mode-badge {
  display: inline-block;
  font-size: 11px;
  padding: 2px 9px;
  border-radius: 99px;
  font-weight: 700;
}

.mode-badge.llm {
  background: var(--blue-soft);
  color: var(--blue);
}

.mode-badge.rules {
  background: #f1f5f9;
  color: #475569;
}

.risk-badges {
  display: flex;
  gap: 5px;
  flex-wrap: nowrap;
}

.op-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: nowrap;
}
</style>

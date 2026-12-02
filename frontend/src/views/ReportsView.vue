<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { reportsApi, tasksApi } from '@/api'
import type { TaskOut } from '@/api/types'
import { TENANT_OPTIONS, useAuthStore } from '@/stores/auth'

const router = useRouter()
const authStore = useAuthStore()

const scopeMode = ref<'current' | 'all'>('current')
// 窄屏（<1360px）隐藏所属部门列，避免报告表格横向溢出
const isNarrow = ref<boolean>(typeof window !== 'undefined' && window.innerWidth < 1360)
const keyword = ref<string>('')
const loading = ref<boolean>(true)
const doneTasks = ref<TaskOut[]>([])

// 异步下载 loading 字典映射：{ [taskId_type]: boolean }
const actionLoadingMap = ref<Record<string, boolean>>({})
const selectedTaskIds = ref<number[]>([])
const batchFormats = ref<string[]>(['docx', 'csv', 'redline'])
const batchZipLoading = ref<boolean>(false)
const MAX_BATCH_ZIP_COUNT = 50

const filteredTasks = computed<TaskOut[]>(() => {
  const kw = keyword.value.trim().toLowerCase()
  return doneTasks.value.filter((t) => {
    if (scopeMode.value === 'current' && t.tenant_id !== authStore.tenantId) {
      return false
    }
    if (!kw) return true
    return (
      (t.title && t.title.toLowerCase().includes(kw)) ||
      (t.file_name && t.file_name.toLowerCase().includes(kw))
    )
  })
})

const totalCostSum = computed<number>(() => {
  return doneTasks.value.reduce((acc, t) => acc + Number(t.cost || 0), 0)
})

const involvedTenantsCount = computed<number>(() => {
  const set = new Set(doneTasks.value.map((t) => t.tenant_id))
  return set.size
})

function getTenantName(tid: number): string {
  const found = TENANT_OPTIONS.find((t) => t.id === tid)
  return found ? found.name : `部门#${tid}`
}

async function fetchDoneTasks(): Promise<void> {
  loading.value = true
  try {
    const res = await tasksApi.list({
      status: 'done',
      page: 1,
      page_size: 100,
    })
    doneTasks.value = res.items || []
  } catch (err: unknown) {
    const msg = err instanceof Error ? err.message : '获取已完成报告列表失败'
    ElMessage.error(msg)
  } finally {
    loading.value = false
  }
}

async function handleDownloadDocx(task: TaskOut): Promise<void> {
  const key = `${task.id}_docx`
  if (actionLoadingMap.value[key]) return
  actionLoadingMap.value[key] = true
  try {
    const fn = await reportsApi.downloadDocx(task.id, task.file_name)
    ElMessage.success(`已成功导出 Word 审查报告：${fn}`)
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '下载 Word 报告失败')
  } finally {
    actionLoadingMap.value[key] = false
  }
}

async function handleDownloadRedline(task: TaskOut): Promise<void> {
  const key = `${task.id}_redline`
  if (actionLoadingMap.value[key]) return
  actionLoadingMap.value[key] = true
  try {
    const fn = await reportsApi.downloadRedline(task.id, task.file_name)
    ElMessage.success(`已生成并导出 Redline 原合同批注副本：${fn}`)
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '导出 Redline 批注失败')
  } finally {
    actionLoadingMap.value[key] = false
  }
}

async function handleDownloadCsv(task: TaskOut): Promise<void> {
  const key = `${task.id}_csv`
  if (actionLoadingMap.value[key]) return
  actionLoadingMap.value[key] = true
  try {
    const fn = await reportsApi.downloadCsv(task.id, task.file_name)
    ElMessage.success(`已成功导出风险明细 CSV：${fn}`)
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '下载 CSV 明细失败')
  } finally {
    actionLoadingMap.value[key] = false
  }
}

function handleSelectionChange(rows: TaskOut[]): void {
  if (rows.length > MAX_BATCH_ZIP_COUNT) {
    ElMessage.warning(`单次最多支持勾选 ${MAX_BATCH_ZIP_COUNT} 份审查报告，已自动截断保留前 ${MAX_BATCH_ZIP_COUNT} 项`)
    selectedTaskIds.value = rows.slice(0, MAX_BATCH_ZIP_COUNT).map((r) => r.id)
    return
  }
  selectedTaskIds.value = rows.map((r) => r.id)
}

async function handleBatchDownloadZip(): Promise<void> {
  if (selectedTaskIds.value.length === 0 || batchZipLoading.value) return
  const chosenFormats = batchFormats.value.length > 0 ? batchFormats.value : ['docx']
  let targetIds = [...selectedTaskIds.value]
  if (targetIds.length > MAX_BATCH_ZIP_COUNT) {
    ElMessage.warning(`单次最多支持打包 ${MAX_BATCH_ZIP_COUNT} 份审查报告，已自动截断保留前 ${MAX_BATCH_ZIP_COUNT} 项`)
    targetIds = targetIds.slice(0, MAX_BATCH_ZIP_COUNT)
  }
  batchZipLoading.value = true
  try {
    const fn = await reportsApi.downloadBatchZip(targetIds, chosenFormats)
    ElMessage.success(`已成功打包下载 ${targetIds.length} 份合同报告资产：${fn}`)
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '批量打包下载审查报告失败')
  } finally {
    batchZipLoading.value = false
  }
}

function syncViewport(): void {
  isNarrow.value = typeof window !== 'undefined' && window.innerWidth < 1360
}

onMounted(() => {
  syncViewport()
  window.addEventListener('resize', syncViewport)
  fetchDoneTasks()
})

onUnmounted(() => {
  window.removeEventListener('resize', syncViewport)
})
</script>

<template>
  <div class="page-container reports-page">
    <!-- 顶部标题与统计条 -->
    <div class="page-hd">
      <div>
        <h1>报告交付中心</h1>
        <div class="sub">
          已完成审查合同的三格式资产一键交付（Word 审查报告 · Word/PDF 原合同批注副本 · CSV 明细）
        </div>
      </div>

      <div class="summary-pills-row">
        <div class="stat-pill-item">
          <span class="sp-lbl">可导出报告：</span>
          <span class="sp-val">{{ doneTasks.length }} 份</span>
        </div>
        <div class="stat-pill-item">
          <span class="sp-lbl">涉及部门：</span>
          <span class="sp-val">{{ involvedTenantsCount }} 个</span>
        </div>
        <div class="stat-pill-item">
          <span class="sp-lbl">累计大模型成本：</span>
          <span class="sp-val">¥{{ totalCostSum.toFixed(4) }}</span>
        </div>
      </div>
    </div>

    <!-- 筛选工具条 -->
    <div class="cra-card filter-toolbar">
      <el-radio-group v-model="scopeMode" size="default">
        <el-radio-button value="current">当前部门 ({{ authStore.tenantName }})</el-radio-button>
        <el-radio-button value="all">全部部门汇总</el-radio-button>
      </el-radio-group>

      <el-input
        v-model="keyword"
        placeholder="搜索合同名称或文件名过滤…"
        clearable
        style="flex: 1; min-width: 220px"
      />

      <el-select
        v-model="batchFormats"
        multiple
        collapse-tags
        collapse-tags-tooltip
        placeholder="选择打包格式"
        style="width: 210px"
      >
        <el-option label="审查报告 (.docx)" value="docx" />
        <el-option label="风险明细 (.csv)" value="csv" />
        <el-option label="批注副本 (Redline)" value="redline" />
      </el-select>

      <el-button
        type="primary"
        :disabled="selectedTaskIds.length === 0"
        :loading="batchZipLoading"
        @click="handleBatchDownloadZip"
      >
        打包下载{{ selectedTaskIds.length > 0 ? ` (${selectedTaskIds.length})` : '' }}
      </el-button>

      <el-button :loading="loading" @click="fetchDoneTasks">刷新列表</el-button>
    </div>

    <!-- 加载骨架 -->
    <div v-if="loading" class="cra-card">
      <el-skeleton :rows="6" animated />
    </div>

    <!-- 空态 -->
    <div v-else-if="filteredTasks.length === 0" class="cra-card empty-card">
      <el-empty description="当前范围内暂无已完成审查的合同报告资产">
        <el-button type="primary" @click="router.push('/tasks')">
          前往审查任务中心新建任务 →
        </el-button>
      </el-empty>
    </div>

    <!-- 批量勾选列表与报告卡片矩阵 -->
    <template v-else>
      <div class="cra-card reports-table-card">
        <el-table
          :data="filteredTasks"
          row-key="id"
          stripe
          style="width: 100%"
          @selection-change="handleSelectionChange"
        >
          <el-table-column type="selection" width="48" />

          <el-table-column prop="id" label="ID" width="60">
            <template #default="{ row }">
              <span class="mono-id">#{{ row.id }}</span>
            </template>
          </el-table-column>

          <el-table-column label="合同名称 / 源文件" min-width="240">
            <template #default="{ row }">
              <div class="rcard-title" @click="router.push(`/tasks/${row.id}`)">
                {{ row.title || row.file_name }}
              </div>
              <div class="rcard-subtitle">{{ row.file_name }}</div>
            </template>
          </el-table-column>

          <el-table-column v-if="!isNarrow" label="所属部门" width="100">
            <template #default="{ row }">
              <el-tag size="small" effect="plain">{{ getTenantName(row.tenant_id) }}</el-tag>
            </template>
          </el-table-column>

          <el-table-column label="审查模式" width="110">
            <template #default="{ row }">
              <span class="mode-badge" :class="row.mode">
                {{ row.mode === 'llm' ? '规则 + AI' : '纯规则' }}
              </span>
            </template>
          </el-table-column>

          <el-table-column label="风险分布" width="210">
            <template #default="{ row }">
              <div class="table-risks">
                <span class="tag-pill high">{{ row.high_count }} 高危</span>
                <span class="tag-pill medium">{{ row.medium_count }} 中危</span>
                <span class="tag-pill low">{{ row.low_count }} 低危</span>
              </div>
            </template>
          </el-table-column>

          <el-table-column label="单份导出" min-width="260">
            <template #default="{ row }">
              <div class="table-actions">
                <el-button
                  size="small"
                  type="primary"
                  plain
                  :loading="Boolean(actionLoadingMap[`${row.id}_docx`])"
                  @click="handleDownloadDocx(row)"
                >
                  报告(.docx)
                </el-button>
                <el-button
                  size="small"
                  type="primary"
                  plain
                  :loading="Boolean(actionLoadingMap[`${row.id}_redline`])"
                  @click="handleDownloadRedline(row)"
                >
                  批注副本
                </el-button>
                <el-button
                  size="small"
                  :loading="Boolean(actionLoadingMap[`${row.id}_csv`])"
                  @click="handleDownloadCsv(row)"
                >
                  CSV 明细
                </el-button>
              </div>
            </template>
          </el-table-column>
        </el-table>
      </div>

      <!-- 报告卡片矩阵 (Reports Grid) -->
      <div class="reports-grid">
      <div v-for="task in filteredTasks" :key="task.id" class="cra-card report-card-item">
        <div class="rcard-hd">
          <span class="mono-id">#{{ task.id }}</span>
          <el-tag size="small" effect="plain">{{ getTenantName(task.tenant_id) }}</el-tag>
          <span class="mode-badge" :class="task.mode">
            {{ task.mode === 'llm' ? '规则 + AI' : '纯规则' }}
          </span>
        </div>

        <div class="rcard-title" @click="router.push(`/tasks/${task.id}`)">
          {{ task.title || task.file_name }}
        </div>
        <div class="rcard-subtitle">{{ task.file_name }}</div>

        <div class="rcard-risks">
          <span class="tag-pill high">{{ task.high_count }} 高危</span>
          <span class="tag-pill medium">{{ task.medium_count }} 中危</span>
          <span class="tag-pill low">{{ task.low_count }} 低危</span>
          <span class="meta-cost">成本 ¥{{ Number(task.cost || 0).toFixed(4) }}</span>
        </div>

        <div class="rcard-actions">
          <el-button
            size="small"
            type="primary"
            plain
            :loading="Boolean(actionLoadingMap[`${task.id}_docx`])"
            @click="handleDownloadDocx(task)"
          >
            审查报告(.docx)
          </el-button>

          <el-button
            size="small"
            type="primary"
            plain
            :loading="Boolean(actionLoadingMap[`${task.id}_redline`])"
            @click="handleDownloadRedline(task)"
          >
            批注副本
          </el-button>

          <el-button
            size="small"
            :loading="Boolean(actionLoadingMap[`${task.id}_csv`])"
            @click="handleDownloadCsv(task)"
          >
            CSV 明细
          </el-button>
        </div>
      </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.summary-pills-row {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.stat-pill-item {
  background: #ffffff;
  border: 1px solid var(--line);
  padding: 6px 14px;
  border-radius: 8px;
  font-size: 12.5px;
  box-shadow: var(--shadow-sm);
}

.sp-lbl {
  color: var(--mut);
  font-weight: 600;
}

.sp-val {
  color: var(--navy);
  font-weight: 800;
  margin-left: 4px;
}

.filter-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  padding: 14px 18px;
}

.empty-card {
  padding: 48px 20px;
}

.reports-grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 16px;
}

@media (max-width: 1400px) {
  .reports-grid {
    grid-template-columns: repeat(2, 1fr);
  }
}

@media (max-width: 768px) {
  .reports-grid {
    grid-template-columns: 1fr;
  }
}

.report-card-item {
  margin-bottom: 0;
  display: flex;
  flex-direction: column;
  transition: transform 0.15s, box-shadow 0.15s;
}

.report-card-item:hover {
  transform: translateY(-2px);
  box-shadow: var(--shadow-md);
}

.rcard-hd {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 8px;
}

.mono-id {
  font-family: Consolas, monospace;
  color: var(--mut);
  font-weight: 700;
}

.mode-badge {
  margin-left: auto;
  font-size: 10.5px;
  padding: 1px 8px;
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

.rcard-title {
  font-weight: 800;
  font-size: 14.5px;
  color: var(--navy);
  cursor: pointer;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.rcard-title:hover {
  color: var(--blue);
}

.rcard-subtitle {
  font-size: 11.5px;
  color: var(--mut);
  margin-top: 2px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.rcard-risks {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 12px 0 14px;
  flex-wrap: wrap;
}

.meta-cost {
  margin-left: auto;
  font-size: 11.5px;
  font-family: Consolas, monospace;
  color: var(--txt-sec);
  font-weight: 600;
}

.rcard-actions {
  margin-top: auto;
  padding-top: 10px;
  border-top: 1px dashed var(--line);
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.rcard-actions :deep(.el-button) {
  flex: 1;
  margin-left: 0 !important;
}

.reports-table-card {
  padding: 10px 18px 18px;
}

.table-risks {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.table-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.table-actions :deep(.el-button) {
  margin-left: 0 !important;
}
</style>
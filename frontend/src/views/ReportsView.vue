<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import { projectsApi, reportsApi } from '@/api'
import type { ProjectBizStatus, ProjectOut, TaskSummaryOut } from '@/api/types'
import { useAuthStore } from '@/stores/auth'

const router = useRouter()
const authStore = useAuthStore()

const scopeMode = ref<'current' | 'all'>('current')
// 窄屏（<1360px）隐藏所属部门列，避免报告表格横向溢出
const isNarrow = ref<boolean>(typeof window !== 'undefined' && window.innerWidth < 1360)
const keyword = ref<string>('')
const bizStatusFilter = ref<string>('')
const loading = ref<boolean>(true)
const projects = ref<ProjectOut[]>([])

// 每个主任务当前选中的导出版本 task_id（默认最终生效版，未标定时取最新已完成版）
const selectedVersionMap = ref<Record<number, number>>({})
// 表格已勾选的主任务列表
const checkedProjects = ref<ProjectOut[]>([])

// 异步下载 loading 字典映射：{ [taskId_type]: boolean }
const actionLoadingMap = ref<Record<string, boolean>>({})
const batchFormats = ref<string[]>(['docx', 'csv', 'redline'])
const batchZipLoading = ref<boolean>(false)
const MAX_BATCH_ZIP_COUNT = 50

function getDoneVersions(proj: ProjectOut): TaskSummaryOut[] {
  return (proj.versions || []).filter((v) => v.status === 'done')
}

function getDefaultDoneVersion(proj: ProjectOut): TaskSummaryOut | null {
  if (proj.final_task && proj.final_task.status === 'done') {
    return proj.final_task
  }
  const doneVers = getDoneVersions(proj)
  return doneVers.length > 0 ? doneVers[doneVers.length - 1] : null
}

function getSelectedVersion(proj: ProjectOut): TaskSummaryOut | null {
  const doneVers = getDoneVersions(proj)
  if (doneVers.length === 0) return null
  const chosenId = selectedVersionMap.value[proj.id]
  if (chosenId) {
    const found = doneVers.find((v) => v.id === chosenId)
    if (found) return found
  }
  return getDefaultDoneVersion(proj)
}

function syncDefaultVersionSelections(list: ProjectOut[]): void {
  const nextMap: Record<number, number> = { ...selectedVersionMap.value }
  for (const proj of list) {
    const doneVers = getDoneVersions(proj)
    if (doneVers.length === 0) {
      delete nextMap[proj.id]
      continue
    }
    const existing = nextMap[proj.id]
    if (!existing || !doneVers.some((v) => v.id === existing)) {
      const def = getDefaultDoneVersion(proj)
      if (def) {
        nextMap[proj.id] = def.id
      }
    }
  }
  selectedVersionMap.value = nextMap
}

function formatVersionOptionLabel(v: TaskSummaryOut): string {
  const lbl = v.version_label || `V${v.version_no}`
  const star = v.is_final ? ' ★最终生效版' : ''
  return `${lbl}${star} · ${v.file_name}`
}

function getBizStatusMeta(status: ProjectBizStatus): {
  label: string
  type: 'primary' | 'success' | 'info'
} {
  if (status === 'completed') return { label: '已完成', type: 'success' }
  if (status === 'voided') return { label: '已作废', type: 'info' }
  return { label: '审核进行中', type: 'primary' }
}

const filteredProjects = computed<ProjectOut[]>(() => {
  const kw = keyword.value.trim().toLowerCase()
  return projects.value.filter((p) => {
    if (scopeMode.value === 'current' && p.tenant_id !== authStore.tenantId) {
      return false
    }
    if (bizStatusFilter.value && p.biz_status !== bizStatusFilter.value) {
      return false
    }
    if (!kw) return true
    const inProj =
      (p.title && p.title.toLowerCase().includes(kw)) ||
      (p.customer_name && p.customer_name.toLowerCase().includes(kw)) ||
      (p.sales_owner && p.sales_owner.toLowerCase().includes(kw)) ||
      (p.signer_name && p.signer_name.toLowerCase().includes(kw))
    if (inProj) return true
    return (p.versions || []).some(
      (v) =>
        (v.file_name && v.file_name.toLowerCase().includes(kw)) ||
        (v.version_label && v.version_label.toLowerCase().includes(kw)),
    )
  })
})

const exportableProjectCount = computed<number>(
  () => filteredProjects.value.filter((p) => getDoneVersions(p).length > 0).length,
)

const selectedTaskIds = computed<number[]>(() => {
  const ids: number[] = []
  for (const proj of checkedProjects.value) {
    const target = getSelectedVersion(proj)
    if (target) {
      ids.push(target.id)
    }
  }
  return ids
})

const totalCostSum = computed<number>(() => {
  let sum = 0
  for (const p of filteredProjects.value) {
    for (const v of p.versions || []) {
      sum += Number(v.cost || 0)
    }
  }
  return sum
})

const involvedTenantsCount = computed<number>(() => {
  const set = new Set(filteredProjects.value.map((p) => p.tenant_id))
  return set.size
})

function getTenantName(tid: number): string {
  return authStore.getTenantName(tid)
}

async function fetchProjects(): Promise<void> {
  loading.value = true
  try {
    const res = await projectsApi.list({
      tenant_id: scopeMode.value === 'current' ? authStore.tenantId : undefined,
      page: 1,
      page_size: 100,
    })
    projects.value = res.items || []
    syncDefaultVersionSelections(projects.value)
  } catch (err: unknown) {
    const msg = err instanceof Error ? err.message : '获取合同报告主任务列表失败'
    ElMessage.error(msg)
  } finally {
    loading.value = false
  }
}

function openProjectDetail(proj: ProjectOut): void {
  const target = getSelectedVersion(proj) || proj.latest_task
  if (!target) {
    ElMessage.info('该合同主任务暂无版本记录，请前往任务中心上传版本')
    return
  }
  router.push(`/tasks/${target.id}`)
}

async function handleDownloadDocx(task: TaskSummaryOut | null): Promise<void> {
  if (!task) return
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

async function handleDownloadRedline(task: TaskSummaryOut | null): Promise<void> {
  if (!task) return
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

async function handleDownloadCsv(task: TaskSummaryOut | null): Promise<void> {
  if (!task) return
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

function isRowSelectable(row: ProjectOut): boolean {
  return getSelectedVersion(row) !== null
}

function handleSelectionChange(rows: ProjectOut[]): void {
  if (rows.length > MAX_BATCH_ZIP_COUNT) {
    ElMessage.warning(
      `单次最多支持勾选 ${MAX_BATCH_ZIP_COUNT} 份合同报告，已自动截断保留前 ${MAX_BATCH_ZIP_COUNT} 项`,
    )
    checkedProjects.value = rows.slice(0, MAX_BATCH_ZIP_COUNT)
    return
  }
  checkedProjects.value = rows
}

async function handleBatchDownloadZip(): Promise<void> {
  const ids = selectedTaskIds.value
  if (ids.length === 0 || batchZipLoading.value) return
  const chosenFormats = batchFormats.value.length > 0 ? batchFormats.value : ['docx']
  let targetIds = [...ids]
  if (targetIds.length > MAX_BATCH_ZIP_COUNT) {
    ElMessage.warning(
      `单次最多支持打包 ${MAX_BATCH_ZIP_COUNT} 份审查报告，已自动截断保留前 ${MAX_BATCH_ZIP_COUNT} 项`,
    )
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

watch(
  () => [authStore.tenantId, scopeMode.value],
  () => {
    checkedProjects.value = []
    fetchProjects()
  },
)

function syncViewport(): void {
  isNarrow.value = typeof window !== 'undefined' && window.innerWidth < 1360
}

onMounted(() => {
  syncViewport()
  window.addEventListener('resize', syncViewport)
  fetchProjects()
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
          按合同主任务聚合交付（优先导出「★ 最终生效版」，未标定时默认最新已完成版，支持行内切换历史版本）
        </div>
      </div>

      <div class="summary-pills-row">
        <div class="stat-pill-item">
          <span class="sp-lbl">可导出合同：</span>
          <span class="sp-val">{{ exportableProjectCount }} / {{ filteredProjects.length }} 份</span>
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
      <el-radio-group v-if="authStore.isAdmin" v-model="scopeMode" size="default">
        <el-radio-button value="current">当前部门 ({{ authStore.tenantName }})</el-radio-button>
        <el-radio-button value="all">全部部门汇总</el-radio-button>
      </el-radio-group>

      <el-select
        v-model="bizStatusFilter"
        placeholder="全部业务状态"
        clearable
        style="width: 145px"
      >
        <el-option label="全部业务状态" value="" />
        <el-option label="审核进行中" value="in_review" />
        <el-option label="已完成" value="completed" />
        <el-option label="已作废" value="voided" />
      </el-select>

      <el-input
        v-model="keyword"
        placeholder="搜索合同名、客户、销售、签署人或文件名…"
        clearable
        style="flex: 1; min-width: 200px"
      />

      <el-select
        v-model="batchFormats"
        multiple
        collapse-tags
        collapse-tags-tooltip
        placeholder="选择打包格式"
        style="width: 200px"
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

      <el-button :loading="loading" @click="fetchProjects">刷新列表</el-button>
    </div>

    <!-- 加载骨架 -->
    <div v-if="loading" class="cra-card">
      <el-skeleton :rows="6" animated />
    </div>

    <!-- 空态 -->
    <div v-else-if="filteredProjects.length === 0" class="cra-card empty-card">
      <el-empty description="当前范围内暂无合同主任务报告资产">
        <el-button type="primary" @click="router.push('/tasks')">
          前往审查任务中心新建任务 →
        </el-button>
      </el-empty>
    </div>

    <!-- 主任务聚合报告表格与卡片矩阵 -->
    <template v-else>
      <div class="cra-card reports-table-card">
        <el-table
          :data="filteredProjects"
          row-key="id"
          stripe
          style="width: 100%"
          @selection-change="handleSelectionChange"
        >
          <el-table-column type="selection" width="44" :selectable="isRowSelectable" />

          <el-table-column label="合同主任务 / 业务归属" min-width="230">
            <template #default="{ row }">
              <div class="proj-title-row">
                <span class="rcard-title" :title="row.title" @click="openProjectDetail(row)">
                  {{ row.title }}
                </span>
                <el-tag
                  :type="getBizStatusMeta(row.biz_status).type"
                  size="small"
                  effect="light"
                >
                  {{ getBizStatusMeta(row.biz_status).label }}
                </el-tag>
              </div>
              <div class="biz-meta-row">
                <span v-if="row.customer_name" class="biz-chip">客户：{{ row.customer_name }}</span>
                <span v-if="row.sales_owner" class="biz-chip">销售：{{ row.sales_owner }}</span>
                <span v-if="row.signer_name" class="biz-chip">签署：{{ row.signer_name }}</span>
                <span v-if="!row.customer_name && !row.sales_owner && !row.signer_name" class="biz-chip muted">
                  共 {{ row.version_count }} 版
                </span>
              </div>
            </template>
          </el-table-column>

          <el-table-column v-if="!isNarrow" label="所属部门" width="96">
            <template #default="{ row }">
              <el-tag size="small" effect="plain">{{ getTenantName(row.tenant_id) }}</el-tag>
            </template>
          </el-table-column>

          <el-table-column label="导出版本（默认最终/最新完成版）" min-width="220">
            <template #default="{ row }">
              <div v-if="getDoneVersions(row).length > 0" class="ver-select-cell">
                <div class="ver-select-top">
                  <el-select
                    v-model="selectedVersionMap[row.id]"
                    size="small"
                    style="flex: 1; min-width: 160px"
                  >
                    <el-option
                      v-for="ver in getDoneVersions(row)"
                      :key="ver.id"
                      :value="ver.id"
                      :label="formatVersionOptionLabel(ver)"
                    />
                  </el-select>
                </div>
                <div class="ver-select-sub">
                  <span v-if="getSelectedVersion(row)?.is_final" class="final-star-badge">
                    ★ 最终生效版
                  </span>
                  <span v-else class="latest-hint-badge">
                    已完成版（共 {{ getDoneVersions(row).length }}/{{ row.version_count }} 版可导）
                  </span>
                </div>
              </div>
              <div v-else class="no-done-tip">
                <el-tag type="info" size="small" effect="plain">暂无已完成版</el-tag>
                <span class="no-done-sub">（请等待审查完成或上传版本）</span>
              </div>
            </template>
          </el-table-column>

          <el-table-column label="风险分布" width="165">
            <template #default="{ row }">
              <div v-if="getSelectedVersion(row)" class="table-risks">
                <span class="tag-pill high">{{ getSelectedVersion(row)!.high_count }}高</span>
                <span class="tag-pill medium">{{ getSelectedVersion(row)!.medium_count }}中</span>
                <span class="tag-pill low">{{ getSelectedVersion(row)!.low_count }}低</span>
              </div>
              <span v-else class="muted-dash">-</span>
            </template>
          </el-table-column>

          <el-table-column label="单份导出" min-width="235">
            <template #default="{ row }">
              <div class="table-actions">
                <el-button
                  size="small"
                  type="primary"
                  plain
                  :disabled="!getSelectedVersion(row)"
                  :loading="Boolean(getSelectedVersion(row) && actionLoadingMap[`${getSelectedVersion(row)!.id}_docx`])"
                  @click="handleDownloadDocx(getSelectedVersion(row))"
                >
                  报告(.docx)
                </el-button>
                <el-button
                  size="small"
                  type="primary"
                  plain
                  :disabled="!getSelectedVersion(row)"
                  :loading="Boolean(getSelectedVersion(row) && actionLoadingMap[`${getSelectedVersion(row)!.id}_redline`])"
                  @click="handleDownloadRedline(getSelectedVersion(row))"
                >
                  批注副本
                </el-button>
                <el-button
                  size="small"
                  :disabled="!getSelectedVersion(row)"
                  :loading="Boolean(getSelectedVersion(row) && actionLoadingMap[`${getSelectedVersion(row)!.id}_csv`])"
                  @click="handleDownloadCsv(getSelectedVersion(row))"
                >
                  CSV
                </el-button>
              </div>
            </template>
          </el-table-column>
        </el-table>
      </div>

      <!-- 报告卡片矩阵 (Reports Grid) -->
      <div class="reports-grid">
        <div v-for="proj in filteredProjects" :key="proj.id" class="cra-card report-card-item">
          <div class="rcard-hd">
            <el-tag :type="getBizStatusMeta(proj.biz_status).type" size="small" effect="light">
              {{ getBizStatusMeta(proj.biz_status).label }}
            </el-tag>
            <el-tag size="small" effect="plain">{{ getTenantName(proj.tenant_id) }}</el-tag>
            <span v-if="getSelectedVersion(proj)?.is_final" class="final-star-badge">
              ★ 最终生效版
            </span>
          </div>

          <div class="rcard-title" @click="openProjectDetail(proj)">
            {{ proj.title }}
          </div>
          <div class="rcard-subtitle">
            <template v-if="proj.customer_name || proj.sales_owner">
              {{ [proj.customer_name ? `客户:${proj.customer_name}` : '', proj.sales_owner ? `销售:${proj.sales_owner}` : ''].filter(Boolean).join(' · ') }}
            </template>
            <template v-else>
              {{ getSelectedVersion(proj)?.file_name || `共 ${proj.version_count} 个版本` }}
            </template>
          </div>

          <div v-if="getDoneVersions(proj).length > 0" class="card-ver-picker">
            <el-select v-model="selectedVersionMap[proj.id]" size="small" style="width: 100%">
              <el-option
                v-for="ver in getDoneVersions(proj)"
                :key="ver.id"
                :value="ver.id"
                :label="formatVersionOptionLabel(ver)"
              />
            </el-select>
          </div>

          <div v-if="getSelectedVersion(proj)" class="rcard-risks">
            <span class="tag-pill high">{{ getSelectedVersion(proj)!.high_count }} 高危</span>
            <span class="tag-pill medium">{{ getSelectedVersion(proj)!.medium_count }} 中危</span>
            <span class="tag-pill low">{{ getSelectedVersion(proj)!.low_count }} 低危</span>
            <span class="meta-cost">¥{{ Number(getSelectedVersion(proj)!.cost || 0).toFixed(4) }}</span>
          </div>
          <div v-else class="rcard-risks">
            <span class="no-done-sub">当前无已完成审查版本，暂不可导出</span>
          </div>

          <div class="rcard-actions">
            <el-button
              size="small"
              type="primary"
              plain
              :disabled="!getSelectedVersion(proj)"
              :loading="Boolean(getSelectedVersion(proj) && actionLoadingMap[`${getSelectedVersion(proj)!.id}_docx`])"
              @click="handleDownloadDocx(getSelectedVersion(proj))"
            >
              审查报告(.docx)
            </el-button>

            <el-button
              size="small"
              type="primary"
              plain
              :disabled="!getSelectedVersion(proj)"
              :loading="Boolean(getSelectedVersion(proj) && actionLoadingMap[`${getSelectedVersion(proj)!.id}_redline`])"
              @click="handleDownloadRedline(getSelectedVersion(proj))"
            >
              批注副本
            </el-button>

            <el-button
              size="small"
              :disabled="!getSelectedVersion(proj)"
              :loading="Boolean(getSelectedVersion(proj) && actionLoadingMap[`${getSelectedVersion(proj)!.id}_csv`])"
              @click="handleDownloadCsv(getSelectedVersion(proj))"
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
  font-family: Consolas, monospace;
}

.filter-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 18px;
  padding: 14px 18px;
}

.empty-card {
  padding: 40px 20px;
}

.reports-table-card {
  padding: 10px 16px 16px;
  margin-bottom: 18px;
}

.proj-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.biz-meta-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-top: 4px;
}

.biz-chip {
  font-size: 11px;
  color: var(--txt-sec);
  background: #f1f5f9;
  padding: 1px 6px;
  border-radius: 4px;
}

.biz-chip.muted {
  color: var(--mut);
}

.ver-select-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.ver-select-top {
  display: flex;
  align-items: center;
  gap: 6px;
}

.ver-select-sub {
  display: flex;
  align-items: center;
  gap: 6px;
}

.final-star-badge {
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

.latest-hint-badge {
  font-size: 11px;
  color: var(--mut);
}

.no-done-tip {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.no-done-sub {
  font-size: 11.5px;
  color: var(--mut);
}

.muted-dash {
  color: var(--mut);
}

.reports-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
  gap: 16px;
}

.report-card-item {
  display: flex;
  flex-direction: column;
  padding: 16px;
  transition: transform 0.15s ease, box-shadow 0.15s ease;
}

.report-card-item:hover {
  transform: translateY(-2px);
  box-shadow: var(--shadow-md);
}

.rcard-hd {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
  flex-wrap: wrap;
}

.rcard-title {
  font-weight: 800;
  font-size: 14px;
  color: var(--navy);
  cursor: pointer;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 100%;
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

.card-ver-picker {
  margin-top: 10px;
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

.table-risks {
  display: flex;
  align-items: center;
  gap: 5px;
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

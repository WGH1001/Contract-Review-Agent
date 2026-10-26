<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import { auditApi } from '@/api'
import type { AuditLogOut } from '@/api/types'
import { TENANT_OPTIONS, useAuthStore } from '@/stores/auth'

const router = useRouter()
const authStore = useAuthStore()

const userNameFilter = ref<string>('')
const actionFilter = ref<string>('')
const tenantIdFilter = ref<number | null>(null)
const dateFromFilter = ref<string>('')
const dateToFilter = ref<string>('')
const currentPage = ref<number>(1)
const pageSize = ref<number>(20)

const total = ref<number>(0)
const logs = ref<TaskQARecord[] | AuditLogOut[]>([])
const loading = ref<boolean>(false)
const exportLoading = ref<boolean>(false)

interface TaskQARecord {
  id: number
  user_name: string
  role: string
  tenant_id?: number | null
  action: string
  target?: string | null
  detail?: string | null
  created_at?: string | null
}

function getTenantName(tid?: number | null): string {
  if (tid == null) return '全局/系统'
  const found = TENANT_OPTIONS.find((t) => t.id === tid)
  return found ? found.name : `部门#${tid}`
}

function formatIsoTime(iso?: string | null): string {
  if (!iso) return '-'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) {
    return iso.slice(5, 19).replace('T', ' ')
  }
  const mm = String(d.getMonth() + 1).padStart(2, '0')
  const dd = String(d.getDate()).padStart(2, '0')
  const hh = String(d.getHours()).padStart(2, '0')
  const mi = String(d.getMinutes()).padStart(2, '0')
  const ss = String(d.getSeconds()).padStart(2, '0')
  return `${mm}-${dd} ${hh}:${mi}:${ss}`
}

async function fetchAuditLogs(): Promise<void> {
  if (!authStore.isAdmin) return
  loading.value = true
  try {
    const res = await auditApi.listLogs({
      user_name: userNameFilter.value.trim() || undefined,
      action: actionFilter.value.trim() || undefined,
      tenant_id: tenantIdFilter.value != null ? tenantIdFilter.value : undefined,
      page: currentPage.value,
      page_size: pageSize.value,
    })
    total.value = res.total
    logs.value = res.items || []
  } catch (err: unknown) {
    const axiosErr = err as { response?: { status?: number; data?: { detail?: string } }; message?: string }
    const status = axiosErr?.response?.status
    if (status === 403) {
      // 触发路由守卫拦截或显示无权限
    } else {
      const detail = axiosErr?.response?.data?.detail || axiosErr?.message || '获取安全审计日志失败'
      ElMessage.error(detail)
    }
  } finally {
    loading.value = false
  }
}

function handleSearch(): void {
  currentPage.value = 1
  fetchAuditLogs()
}

async function handleExportCsv(): Promise<void> {
  if (!authStore.isAdmin || exportLoading.value) return
  exportLoading.value = true
  try {
    const filename = await auditApi.exportCsv({
      user_name: userNameFilter.value.trim() || undefined,
      action: actionFilter.value.trim() || undefined,
      tenant_id: tenantIdFilter.value != null ? tenantIdFilter.value : undefined,
      date_from: dateFromFilter.value.trim() || undefined,
      date_to: dateToFilter.value.trim() || undefined,
    })
    ElMessage.success(`已导出安全审计日志：${filename}`)
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '导出安全审计日志 CSV 失败')
  } finally {
    exportLoading.value = false
  }
}

function handlePageChange(page: number): void {
  currentPage.value = page
  fetchAuditLogs()
}

function handleSizeChange(size: number): void {
  pageSize.value = size
  currentPage.value = 1
  fetchAuditLogs()
}

watch(
  () => tenantIdFilter.value,
  () => {
    currentPage.value = 1
    fetchAuditLogs()
  },
)

onMounted(() => {
  if (authStore.isAdmin) {
    fetchAuditLogs()
  }
})
</script>

<template>
  <div class="page-container audit-page">
    <!-- 顶部标题 -->
    <div class="page-hd">
      <div>
        <h1>🧾 安全审计合规日志 (AuditLog)</h1>
        <div class="sub">
          企业级操作留痕与安全追踪 —— FastAPI 审计中间件自动拦截全部写操作（POST/PUT/DELETE）与登录事件
        </div>
      </div>
    </div>

    <!-- 权限守卫：非 admin 渲染无权限提示页 -->
    <div v-if="!authStore.isAdmin" class="cra-card forbidden-card">
      <el-result
        icon="error"
        title="403 权限不足"
        sub-title="安全审计日志仅限系统管理员（admin）账号访问与检索。当前账号为法务专员，无权查看合规日志。"
      >
        <template #extra>
          <el-button type="primary" @click="router.push('/dashboard')">
            返回工作台大盘
          </el-button>
        </template>
      </el-result>
    </div>

    <!-- Admin 专属合规日志检索台 -->
    <template v-else>
      <!-- 筛选工具条 -->
      <div class="cra-card filter-toolbar">
        <el-input
          v-model="userNameFilter"
          placeholder="👤 过滤操作账号 (如 admin / specialist)…"
          clearable
          style="width: 220px"
          @clear="handleSearch"
          @keyup.enter="handleSearch"
        />

        <el-input
          v-model="actionFilter"
          placeholder="⚡ 过滤动作 (如 login / update_rules)…"
          clearable
          style="width: 240px"
          @clear="handleSearch"
          @keyup.enter="handleSearch"
        />

        <el-select
          v-model="tenantIdFilter"
          placeholder="全部部门租户"
          clearable
          style="width: 200px"
        >
          <el-option
            v-for="item in TENANT_OPTIONS"
            :key="item.id"
            :label="item.label"
            :value="item.id"
          />
        </el-select>

        <el-input
          v-model="dateFromFilter"
          type="date"
          placeholder="起始日期"
          clearable
          style="width: 155px"
        />

        <el-input
          v-model="dateToFilter"
          type="date"
          placeholder="结束日期"
          clearable
          style="width: 155px"
        />

        <el-button type="primary" @click="handleSearch">搜索日志</el-button>
        <el-button :loading="loading" @click="fetchAuditLogs">🔄 刷新</el-button>
        <el-button
          type="success"
          plain
          :loading="exportLoading"
          @click="handleExportCsv"
        >
          ⬇ 导出 CSV
        </el-button>
      </div>

      <!-- 日志表格卡片 -->
      <div class="cra-card table-card">
        <el-table v-loading="loading" :data="logs" stripe style="width: 100%">
          <el-table-column prop="id" label="ID" width="70">
            <template #default="{ row }">
              <span class="mono-id">#{{ row.id }}</span>
            </template>
          </el-table-column>

          <el-table-column label="时间戳 (ISO)" width="170">
            <template #default="{ row }">
              <span class="mono-time">{{ formatIsoTime(row.created_at) }}</span>
            </template>
          </el-table-column>

          <el-table-column prop="user_name" label="操作账号" width="120">
            <template #default="{ row }">
              <b>{{ row.user_name }}</b>
            </template>
          </el-table-column>

          <el-table-column label="角色" width="100">
            <template #default="{ row }">
              <el-tag :type="row.role === 'admin' ? 'danger' : 'primary'" size="small" effect="light">
                {{ row.role }}
              </el-tag>
            </template>
          </el-table-column>

          <el-table-column label="所属部门租户" width="130">
            <template #default="{ row }">
              <el-tag size="small" effect="plain">{{ getTenantName(row.tenant_id) }}</el-tag>
            </template>
          </el-table-column>

          <el-table-column label="动作 (Action)" min-width="170">
            <template #default="{ row }">
              <code class="action-code">{{ row.action }}</code>
            </template>
          </el-table-column>

          <el-table-column prop="target" label="目标对象" width="140">
            <template #default="{ row }">
              <span class="target-txt">{{ row.target || '-' }}</span>
            </template>
          </el-table-column>

          <el-table-column label="变更摘要详情 (Detail)" min-width="260">
            <template #default="{ row }">
              <span class="detail-truncated" :title="row.detail || ''">
                {{ row.detail || '-' }}
              </span>
            </template>
          </el-table-column>
        </el-table>

        <div class="pagination-bar">
          <el-pagination
            v-model:current-page="currentPage"
            v-model:page-size="pageSize"
            :page-sizes="[10, 20, 50, 100]"
            :total="total"
            layout="total, sizes, prev, pager, next"
            @current-change="handlePageChange"
            @size-change="handleSizeChange"
          />
        </div>
      </div>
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

.table-card {
  padding: 10px 18px 18px;
}

.mono-id {
  font-family: Consolas, monospace;
  color: var(--mut);
  font-weight: 700;
}

.mono-time {
  font-family: Consolas, monospace;
  font-size: 11.5px;
  color: var(--txt-sec);
}

.action-code {
  color: var(--blue);
  font-weight: 700;
  font-family: Consolas, monospace;
  background: var(--blue-soft);
  padding: 2px 6px;
  border-radius: 4px;
}

.target-txt {
  font-family: Consolas, monospace;
  font-size: 12px;
  color: var(--mut);
}

.detail-truncated {
  display: inline-block;
  max-width: 320px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12px;
  color: var(--txt-sec);
  font-family: Consolas, monospace;
}

.pagination-bar {
  margin-top: 16px;
  display: flex;
  justify-content: flex-end;
}
</style>
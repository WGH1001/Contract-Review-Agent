<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Plus, Refresh, Search, UserFilled } from '@element-plus/icons-vue'
import { authApi } from '@/api'
import type { AdminUserOut, TenantOut, UserRole } from '@/api/types'
import { getRoleLabel, useAuthStore } from '@/stores/auth'

const router = useRouter()
const authStore = useAuthStore()

// ── 错误消息提取 ────────────────────────────────────────────────────────
function extractErrorDetail(err: unknown, fallback: string): string {
  const axiosErr = err as {
    response?: { status?: number; data?: { detail?: unknown } }
    message?: string
  }
  const detail = axiosErr?.response?.data?.detail
  if (typeof detail === 'string' && detail.trim()) {
    return detail.trim()
  }
  if (Array.isArray(detail) && detail.length > 0) {
    const first = detail[0] as { msg?: string }
    if (first?.msg) return String(first.msg)
  }
  return axiosErr?.message || fallback
}

function isAuthRedirectError(err: unknown): boolean {
  const axiosErr = err as { response?: { status?: number } }
  return axiosErr?.response?.status === 401
}

function formatDateTime(iso?: string | null): string {
  if (!iso) return '—'
  const clean = iso.replace('T', ' ')
  return clean.length > 16 ? clean.slice(0, 16) : clean
}

function roleTagType(role: UserRole | string): 'danger' | 'warning' | 'info' {
  if (role === 'admin') return 'danger'
  if (role === 'dept_admin') return 'warning'
  return 'info'
}

function isSelfUser(row: AdminUserOut): boolean {
  if (authStore.user?.id != null && row.id === authStore.user.id) return true
  return Boolean(authStore.user?.username && row.username === authStore.user.username)
}

// ── 部门 / 业务线状态 ────────────────────────────────────────────────────
const tenantsLoading = ref(false)
const tenants = ref<TenantOut[]>([])

const activeTenants = computed<TenantOut[]>(() => tenants.value.filter((t) => t.is_active))

const createDeptVisible = ref(false)
const creatingDept = ref(false)
const createDeptForm = reactive({
  name: '',
  code: '',
})

const renameDeptVisible = ref(false)
const renamingDept = ref(false)
const renameDeptTarget = ref<TenantOut | null>(null)
const renameDeptForm = reactive({
  name: '',
})

// ── 员工账号状态 ────────────────────────────────────────────────────────
const usersLoading = ref(false)
const users = ref<AdminUserOut[]>([])
const filterTenantId = ref<number | undefined>(undefined)
const filterRole = ref<string>('')
const includeInactive = ref(true)
const searchKeyword = ref('')

const createUserVisible = ref(false)
const creatingUser = ref(false)
const createUserForm = reactive<{
  username: string
  display_name: string
  password: string
  role: UserRole
  tenant_id: number | undefined
}>({
  username: '',
  display_name: '',
  password: '',
  role: 'specialist',
  tenant_id: undefined,
})

const editUserVisible = ref(false)
const savingEditUser = ref(false)
const editUserTarget = ref<AdminUserOut | null>(null)
const editUserForm = reactive<{
  username: string
  display_name: string
  role: UserRole
  tenant_id: number | undefined
}>({
  username: '',
  display_name: '',
  role: 'specialist',
  tenant_id: undefined,
})

const resetPwdVisible = ref(false)
const resettingPwd = ref(false)
const resetPwdTarget = ref<AdminUserOut | null>(null)
const resetPwdValue = ref('')

// 编辑用户所属部门选项（含当前若已停用的旧部门以防下拉显示孤立数字 ID）
const editDeptOptions = computed<TenantOut[]>(() => {
  const currentTid = editUserForm.tenant_id
  return tenants.value.filter((t) => t.is_active || t.id === currentTid)
})

// ── 数据加载 ────────────────────────────────────────────────────────────
async function loadTenants(): Promise<void> {
  tenantsLoading.value = true
  try {
    tenants.value = await authApi.listTenants()
    if (!createUserForm.tenant_id && activeTenants.value.length > 0) {
      createUserForm.tenant_id = activeTenants.value[0]?.id
    }
  } catch (err: unknown) {
    if (!isAuthRedirectError(err)) {
      ElMessage.error(extractErrorDetail(err, '读取部门列表失败'))
    }
  } finally {
    tenantsLoading.value = false
  }
}

async function loadUsers(): Promise<void> {
  usersLoading.value = true
  try {
    users.value = await authApi.listUsers({
      tenant_id: filterTenantId.value,
      role: filterRole.value || undefined,
      include_inactive: includeInactive.value,
      keyword: searchKeyword.value.trim() || undefined,
    })
  } catch (err: unknown) {
    if (!isAuthRedirectError(err)) {
      ElMessage.error(extractErrorDetail(err, '读取员工账号列表失败'))
    }
  } finally {
    usersLoading.value = false
  }
}

async function loadAll(): Promise<void> {
  await Promise.all([loadTenants(), loadUsers()])
}

// ── 部门 CRUD 操作 ──────────────────────────────────────────────────────
function openCreateDeptDialog(): void {
  createDeptForm.name = ''
  createDeptForm.code = ''
  createDeptVisible.value = true
}

async function submitCreateDept(): Promise<void> {
  const name = createDeptForm.name.trim()
  const code = createDeptForm.code.trim()
  if (!name) {
    ElMessage.warning('请填写部门或业务线名称')
    return
  }
  if (code && !/^[a-zA-Z0-9_-]{1,64}$/.test(code)) {
    ElMessage.warning('部门编码仅允许 1~64 位字母、数字、下划线或短横线')
    return
  }
  creatingDept.value = true
  try {
    const created = await authApi.createTenant(code ? { name, code } : { name })
    ElMessage.success(`已新建部门「${created.name}」，并初始化默认红线配置`)
    createDeptVisible.value = false
    await Promise.all([loadAll(), authStore.fetchTenants()])
  } catch (err: unknown) {
    if (!isAuthRedirectError(err)) {
      ElMessage.error(extractErrorDetail(err, '新建部门失败'))
    }
  } finally {
    creatingDept.value = false
  }
}

function openRenameDeptDialog(row: TenantOut): void {
  renameDeptTarget.value = row
  renameDeptForm.name = row.name
  renameDeptVisible.value = true
}

async function submitRenameDept(): Promise<void> {
  const target = renameDeptTarget.value
  if (!target) return
  const nextName = renameDeptForm.name.trim()
  if (!nextName) {
    ElMessage.warning('部门名称不能为空')
    return
  }
  renamingDept.value = true
  try {
    const updated = await authApi.updateTenant(target.id, { name: nextName })
    ElMessage.success(`已将部门重命名为「${updated.name}」`)
    renameDeptVisible.value = false
    await Promise.all([loadAll(), authStore.fetchTenants(), authStore.refreshMe()])
  } catch (err: unknown) {
    if (!isAuthRedirectError(err)) {
      ElMessage.error(extractErrorDetail(err, '重命名部门失败'))
    }
  } finally {
    renamingDept.value = false
  }
}

async function handleToggleTenantActive(row: TenantOut): Promise<void> {
  const nextActive = !row.is_active
  if (!nextActive && row.id === authStore.tenantId) {
    ElMessage.warning('不能停用当前管理员自己所属的部门')
    return
  }
  const actionLabel = nextActive ? '恢复启用' : '停用'
  try {
    await ElMessageBox.confirm(
      nextActive
        ? `确定恢复启用部门「${row.name}」吗？恢复后该部门下处于启用状态的账号可重新登录。`
        : `停用部门「${row.name}」将立即使该部门下所有账号（共 ${row.user_count} 人）的旧令牌失效且无法新登录，确定继续吗？`,
      `${actionLabel}部门确认`,
      {
        confirmButtonText: `确认${actionLabel}`,
        cancelButtonText: '取消',
        type: nextActive ? 'info' : 'warning',
      },
    )
  } catch {
    return
  }

  try {
    const updated = await authApi.updateTenant(row.id, { is_active: nextActive })
    ElMessage.success(`部门「${updated.name}」已${nextActive ? '启用' : '停用'}`)
    await Promise.all([loadAll(), authStore.fetchTenants()])
  } catch (err: unknown) {
    if (!isAuthRedirectError(err)) {
      ElMessage.error(extractErrorDetail(err, `${actionLabel}部门失败`))
    }
  }
}

// ── 员工账号 CRUD 操作 ──────────────────────────────────────────────────
function openCreateUserDialog(): void {
  createUserForm.username = ''
  createUserForm.display_name = ''
  createUserForm.password = ''
  createUserForm.role = 'specialist'
  createUserForm.tenant_id = activeTenants.value[0]?.id ?? authStore.tenantId
  createUserVisible.value = true
}

async function submitCreateUser(): Promise<void> {
  const username = createUserForm.username.trim()
  if (!/^[a-zA-Z0-9_.-]{2,32}$/.test(username)) {
    ElMessage.warning('登录账号仅允许 2~32 位字母、数字、下划线、点或短横线')
    return
  }
  if (createUserForm.password.trim().length < 6) {
    ElMessage.warning('初始密码长度不能少于 6 位')
    return
  }
  if (!createUserForm.tenant_id) {
    ElMessage.warning('请选择所属部门 / 业务线')
    return
  }
  creatingUser.value = true
  try {
    const created = await authApi.createUser({
      username,
      display_name: createUserForm.display_name.trim() || username,
      password: createUserForm.password,
      role: createUserForm.role,
      tenant_id: createUserForm.tenant_id,
    })
    ElMessage.success(`已创建账号「${created.username}」（所属：${created.tenant_name}）`)
    createUserVisible.value = false
    await loadAll()
  } catch (err: unknown) {
    if (!isAuthRedirectError(err)) {
      ElMessage.error(extractErrorDetail(err, '创建账号失败'))
    }
  } finally {
    creatingUser.value = false
  }
}

function openEditUserDialog(row: AdminUserOut): void {
  editUserTarget.value = row
  editUserForm.username = row.username
  editUserForm.display_name = row.display_name || row.username
  editUserForm.role = row.role
  editUserForm.tenant_id = row.tenant_id
  editUserVisible.value = true
}

async function submitEditUser(): Promise<void> {
  const target = editUserTarget.value
  if (!target) return
  if (!editUserForm.tenant_id) {
    ElMessage.warning('请选择所属部门')
    return
  }
  const editingSelf = isSelfUser(target)
  const roleChanged = editUserForm.role !== target.role
  const tenantChanged = editUserForm.tenant_id !== target.tenant_id

  savingEditUser.value = true
  try {
    const updated = await authApi.updateUser(target.id, {
      display_name: editUserForm.display_name.trim() || target.username,
      role: editUserForm.role,
      tenant_id: editUserForm.tenant_id,
    })
    editUserVisible.value = false
    if (editingSelf && (roleChanged || tenantChanged)) {
      ElMessage.success(`账号「${updated.username}」权限或部门已调整，请重新登录以生效`)
      authStore.logout()
      void router.push('/login')
      return
    }
    ElMessage.success(
      roleChanged || tenantChanged
        ? `已更新账号「${updated.username}」，旧登录令牌已失效，需重新登录`
        : `已更新账号「${updated.username}」信息`,
    )
    await loadAll()
    if (editingSelf) {
      await authStore.refreshMe()
    }
  } catch (err: unknown) {
    if (!isAuthRedirectError(err)) {
      ElMessage.error(extractErrorDetail(err, '保存账号变更失败'))
    }
  } finally {
    savingEditUser.value = false
  }
}

function openResetPwdDialog(row: AdminUserOut): void {
  resetPwdTarget.value = row
  resetPwdValue.value = ''
  resetPwdVisible.value = true
}

async function submitResetPwd(): Promise<void> {
  const target = resetPwdTarget.value
  if (!target) return
  if (resetPwdValue.value.trim().length < 6) {
    ElMessage.warning('新密码长度不能少于 6 位')
    return
  }
  resettingPwd.value = true
  try {
    await authApi.resetUserPassword(target.id, {
      new_password: resetPwdValue.value,
    })
    resetPwdVisible.value = false
    if (isSelfUser(target)) {
      ElMessage.success(`已重置账号「${target.username}」密码，请使用新密码重新登录`)
      authStore.logout()
      void router.push('/login')
      return
    }
    ElMessage.success(`已重置账号「${target.username}」密码，并解除其登录限流锁定`)
    await loadUsers()
  } catch (err: unknown) {
    if (!isAuthRedirectError(err)) {
      ElMessage.error(extractErrorDetail(err, '重置密码失败'))
    }
  } finally {
    resettingPwd.value = false
  }
}

async function handleToggleUserActive(row: AdminUserOut): Promise<void> {
  const nextActive = !row.is_active
  if (!nextActive && isSelfUser(row)) {
    ElMessage.warning('管理员不能停用当前登录中的自己')
    return
  }
  const actionLabel = nextActive ? '启用' : '停用'
  try {
    await ElMessageBox.confirm(
      nextActive
        ? `确定恢复启用账号「${row.username}（${row.display_name}）」吗？`
        : `停用账号「${row.username}（${row.display_name}）」后，其已有登录会话将立即 401 失效且无法登录，确定停用吗？`,
      `${actionLabel}账号确认`,
      {
        confirmButtonText: `确认${actionLabel}`,
        cancelButtonText: '取消',
        type: nextActive ? 'info' : 'warning',
      },
    )
  } catch {
    return
  }

  try {
    const updated = await authApi.updateUser(row.id, { is_active: nextActive })
    ElMessage.success(`账号「${updated.username}」已${actionLabel}`)
    await loadAll()
  } catch (err: unknown) {
    if (!isAuthRedirectError(err)) {
      ElMessage.error(extractErrorDetail(err, `${actionLabel}账号失败`))
    }
  }
}

onMounted(() => {
  void loadAll()
})
</script>

<template>
  <div class="page-container">
    <div class="page-hd">
      <div>
        <h1>部门与账号管理</h1>
        <div class="sub">
          统一维护业务部门/业务线、员工账号与三角色权限（业务专员 / 部门规则管理员 / 系统管理员）
        </div>
      </div>
      <div class="hd-actions">
        <el-button :icon="Refresh" :loading="tenantsLoading || usersLoading" @click="loadAll">
          刷新台账
        </el-button>
      </div>
    </div>

    <!-- 上区：部门 / 业务线管理卡片 -->
    <div class="cra-card">
      <div class="section-hd">
        <div>
          <div class="section-title">部门 / 业务线管理</div>
          <div class="section-desc">
            新建部门将自动初始化一套默认红线配置；停用部门时系统自动拦截当前管理员所在部门及末位超管保护场景
          </div>
        </div>
        <el-button type="primary" :icon="Plus" @click="openCreateDeptDialog">
          新建部门 / 业务线
        </el-button>
      </div>

      <el-table
        v-loading="tenantsLoading"
        :data="tenants"
        border
        stripe
        size="small"
        style="width: 100%"
      >
        <el-table-column prop="id" label="ID" width="68" align="center" />
        <el-table-column label="部门 / 业务线名称" min-width="170">
          <template #default="{ row }">
            <span class="dept-name">{{ row.name }}</span>
            <el-tag
              v-if="row.id === authStore.tenantId"
              size="small"
              type="primary"
              effect="plain"
              class="inline-tag"
            >
              当前视图
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="code" label="部门编码" min-width="150" show-overflow-tooltip />
        <el-table-column prop="user_count" label="成员数" width="88" align="center" />
        <el-table-column label="状态" width="96" align="center">
          <template #default="{ row }">
            <el-tag :type="row.is_active ? 'success' : 'info'" size="small" effect="light">
              {{ row.is_active ? '启用中' : '已停用' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="最近更新" width="160">
          <template #default="{ row }">
            {{ formatDateTime(row.updated_at || row.created_at) }}
          </template>
        </el-table-column>
        <el-table-column label="操作" width="170" align="center">
          <template #default="{ row }">
            <div class="op-links">
              <el-button link type="primary" size="small" @click="openRenameDeptDialog(row)">
                重命名
              </el-button>
              <el-button
                link
                :type="row.is_active ? 'danger' : 'success'"
                size="small"
                @click="handleToggleTenantActive(row)"
              >
                {{ row.is_active ? '停用' : '启用' }}
              </el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 下区：员工账号管理卡片 -->
    <div class="cra-card">
      <div class="section-hd">
        <div>
          <div class="section-title">员工账号管理</div>
          <div class="section-desc">
            修改账号角色、所属部门、启用状态或重置密码后，目标账号旧令牌立即失效并强制重新登录
          </div>
        </div>
        <el-button type="primary" :icon="UserFilled" @click="openCreateUserDialog">
          新建员工账号
        </el-button>
      </div>

      <!-- 筛选栏 -->
      <div class="filter-bar">
        <el-select
          v-model="filterTenantId"
          clearable
          placeholder="全部部门"
          style="width: 170px"
          @change="loadUsers"
        >
          <el-option
            v-for="t in tenants"
            :key="t.id"
            :label="t.is_active ? t.name : `${t.name}（已停用）`"
            :value="t.id"
          />
        </el-select>

        <el-select
          v-model="filterRole"
          clearable
          placeholder="全部角色"
          style="width: 165px"
          @change="loadUsers"
        >
          <el-option label="业务专员" value="specialist" />
          <el-option label="部门规则管理员" value="dept_admin" />
          <el-option label="系统管理员" value="admin" />
        </el-select>

        <el-input
          v-model="searchKeyword"
          clearable
          placeholder="搜索账号 / 姓名 / 部门"
          style="width: 220px"
          @keyup.enter="loadUsers"
          @clear="loadUsers"
        />

        <el-switch
          v-model="includeInactive"
          active-text="显示已停用账号"
          @change="loadUsers"
        />

        <el-button :icon="Search" @click="loadUsers">筛选</el-button>
      </div>

      <el-table
        v-loading="usersLoading"
        :data="users"
        border
        stripe
        size="small"
        style="width: 100%"
      >
        <el-table-column prop="id" label="ID" width="60" align="center" />
        <el-table-column label="登录账号" min-width="145" show-overflow-tooltip>
          <template #default="{ row }">
            <span class="user-account">{{ row.username }}</span>
            <el-tag
              v-if="isSelfUser(row)"
              size="small"
              type="primary"
              effect="plain"
              class="inline-tag"
            >
              本人
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="display_name" label="显示姓名" min-width="120" show-overflow-tooltip />
        <el-table-column label="所属部门 / 业务线" min-width="135" show-overflow-tooltip>
          <template #default="{ row }">
            {{ row.tenant_name || authStore.getTenantName(row.tenant_id) }}
          </template>
        </el-table-column>
        <el-table-column label="角色权限" width="145" align="center">
          <template #default="{ row }">
            <el-tag :type="roleTagType(row.role)" size="small" effect="light">
              {{ getRoleLabel(row.role) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="84" align="center">
          <template #default="{ row }">
            <el-tag :type="row.is_active ? 'success' : 'info'" size="small" effect="light">
              {{ row.is_active ? '启用' : '已停用' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="最近登录" width="150">
          <template #default="{ row }">
            {{ formatDateTime(row.last_login_at) }}
          </template>
        </el-table-column>
        <el-table-column label="操作" width="210" align="center">
          <template #default="{ row }">
            <div class="op-links">
              <el-button link type="primary" size="small" @click="openEditUserDialog(row)">
                编辑
              </el-button>
              <el-button link type="warning" size="small" @click="openResetPwdDialog(row)">
                重置密码
              </el-button>
              <el-button
                link
                :type="row.is_active ? 'danger' : 'success'"
                size="small"
                @click="handleToggleUserActive(row)"
              >
                {{ row.is_active ? '停用' : '启用' }}
              </el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 新建部门弹窗 -->
    <el-dialog v-model="createDeptVisible" title="新建部门 / 业务线" width="440px" destroy-on-close>
      <el-form label-width="105px" size="default">
        <el-form-item label="部门名称" required>
          <el-input
            v-model="createDeptForm.name"
            placeholder="例如：商务部、政企业务线"
            maxlength="40"
          />
        </el-form-item>
        <el-form-item label="部门编码">
          <el-input
            v-model="createDeptForm.code"
            placeholder="选填（字母/数字/下划线，留空自动生成）"
            maxlength="64"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createDeptVisible = false">取消</el-button>
        <el-button type="primary" :loading="creatingDept" @click="submitCreateDept">
          确认创建
        </el-button>
      </template>
    </el-dialog>

    <!-- 重命名部门弹窗 -->
    <el-dialog v-model="renameDeptVisible" title="重命名部门" width="420px" destroy-on-close>
      <el-form label-width="95px" size="default">
        <el-form-item label="部门编码">
          <el-input :model-value="renameDeptTarget?.code || ''" disabled />
        </el-form-item>
        <el-form-item label="新部门名称" required>
          <el-input v-model="renameDeptForm.name" placeholder="请输入新的部门名称" maxlength="40" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="renameDeptVisible = false">取消</el-button>
        <el-button type="primary" :loading="renamingDept" @click="submitRenameDept">
          保存名称
        </el-button>
      </template>
    </el-dialog>

    <!-- 新建员工账号弹窗 -->
    <el-dialog v-model="createUserVisible" title="新建员工账号" width="480px" destroy-on-close>
      <el-form label-width="105px" size="default">
        <el-form-item label="登录账号" required>
          <el-input
            v-model="createUserForm.username"
            placeholder="2~32 位字母/数字/下划线，如 biz_user1"
            maxlength="32"
          />
        </el-form-item>
        <el-form-item label="显示姓名">
          <el-input
            v-model="createUserForm.display_name"
            placeholder="例如：商务专员1（留空则同登录账号）"
            maxlength="40"
          />
        </el-form-item>
        <el-form-item label="所属部门" required>
          <el-select v-model="createUserForm.tenant_id" style="width: 100%">
            <el-option
              v-for="t in activeTenants"
              :key="t.id"
              :label="t.name"
              :value="t.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="账号角色" required>
          <el-select v-model="createUserForm.role" style="width: 100%">
            <el-option label="业务专员（本部门审查、问答、查看规则）" value="specialist" />
            <el-option label="部门规则管理员（可维护本部门红线规则）" value="dept_admin" />
            <el-option label="系统管理员（全局部门/账号/知识库统筹）" value="admin" />
          </el-select>
        </el-form-item>
        <el-form-item label="初始密码" required>
          <el-input
            v-model="createUserForm.password"
            type="password"
            show-password
            placeholder="至少 6 位高强度初始密码"
            maxlength="64"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createUserVisible = false">取消</el-button>
        <el-button type="primary" :loading="creatingUser" @click="submitCreateUser">
          确认开通
        </el-button>
      </template>
    </el-dialog>

    <!-- 编辑员工账号弹窗 -->
    <el-dialog v-model="editUserVisible" title="编辑员工账号" width="480px" destroy-on-close>
      <el-form label-width="105px" size="default">
        <el-form-item label="登录账号">
          <el-input :model-value="editUserForm.username" disabled />
        </el-form-item>
        <el-form-item label="显示姓名">
          <el-input v-model="editUserForm.display_name" maxlength="40" />
        </el-form-item>
        <el-form-item label="所属部门" required>
          <el-select v-model="editUserForm.tenant_id" style="width: 100%">
            <el-option
              v-for="t in editDeptOptions"
              :key="t.id"
              :label="t.is_active ? t.name : `${t.name}（已停用）`"
              :value="t.id"
              :disabled="!t.is_active"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="账号角色" required>
          <el-select v-model="editUserForm.role" style="width: 100%">
            <el-option label="业务专员（本部门审查与问答）" value="specialist" />
            <el-option label="部门规则管理员（可维护本部门红线规则）" value="dept_admin" />
            <el-option label="系统管理员（全局统筹管理）" value="admin" />
          </el-select>
        </el-form-item>
      </el-form>
      <el-alert
        type="info"
        :closable="false"
        show-icon
        title="调整角色或所属部门后，该账号旧登录令牌将立即失效并需重新登录。"
      />
      <template #footer>
        <el-button @click="editUserVisible = false">取消</el-button>
        <el-button type="primary" :loading="savingEditUser" @click="submitEditUser">
          保存修改
        </el-button>
      </template>
    </el-dialog>

    <!-- 重置密码弹窗 -->
    <el-dialog v-model="resetPwdVisible" title="重置账号密码" width="440px" destroy-on-close>
      <el-form label-width="95px" size="default">
        <el-form-item label="目标账号">
          <el-input
            :model-value="
              resetPwdTarget ? `${resetPwdTarget.username}（${resetPwdTarget.display_name}）` : ''
            "
            disabled
          />
        </el-form-item>
        <el-form-item label="新密码" required>
          <el-input
            v-model="resetPwdValue"
            type="password"
            show-password
            placeholder="请输入至少 6 位新密码"
            maxlength="64"
          />
        </el-form-item>
      </el-form>
      <el-alert
        type="warning"
        :closable="false"
        show-icon
        title="重置后旧登录令牌会立即失效，并同步解除该账号的登录失败限流锁定。"
      />
      <template #footer>
        <el-button @click="resetPwdVisible = false">取消</el-button>
        <el-button type="primary" :loading="resettingPwd" @click="submitResetPwd">
          确认重置
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.section-hd {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
  margin-bottom: 14px;
}

.section-title {
  font-size: 16px;
  font-weight: 800;
  color: var(--navy);
}

.section-desc {
  font-size: 12.5px;
  color: var(--mut);
  margin-top: 2px;
}

.filter-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 14px;
}

.dept-name,
.user-account {
  font-weight: 700;
  color: var(--navy);
}

.inline-tag {
  margin-left: 6px;
  vertical-align: middle;
}

.op-links {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}
</style>

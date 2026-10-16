<script setup lang="ts">
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { TENANT_OPTIONS, useAuthStore } from '@/stores/auth'

const router = useRouter()
const route = useRoute()
const authStore = useAuthStore()

const selectedRole = ref<'specialist' | 'admin'>('specialist')
const selectedTenantId = ref<number>(3) // 默认法务部 (id=3)
const loading = ref<boolean>(false)

async function triggerLogin(username: 'specialist' | 'admin'): Promise<void> {
  if (loading.value) return
  selectedRole.value = username
  loading.value = true
  try {
    const userInfo = await authStore.login(username, selectedTenantId.value)
    ElMessage.success(
      `欢迎回来，${userInfo.display_name}（当前部门：${authStore.tenantName}）`,
    )
    const redirectPath = (route.query.redirect as string) || '/dashboard'
    if (redirectPath === '/audit' && userInfo.role !== 'admin') {
      await router.push('/dashboard')
    } else {
      await router.push(redirectPath)
    }
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    const detail =
      axiosErr?.response?.data?.detail ||
      axiosErr?.message ||
      '登录失败，请确认后端服务（port 8000）已启动'
    ElMessage.error(detail)
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div class="login-backdrop">
    <div class="login-card" v-loading="loading" element-loading-text="正在签发安全令牌并同步部门配置…">
      <div class="login-logo">⚖️</div>
      <h1>合同风险审查 Agent</h1>
      <div class="ver-pill">V2.0 企业级全栈工作台 · 混合智能体架构</div>

      <div class="sec-label">1. 选择所属业务部门（多租户记忆与红线隔离）</div>
      <el-select v-model="selectedTenantId" class="dept-select" size="large">
        <el-option
          v-for="item in TENANT_OPTIONS"
          :key="item.id"
          :label="item.label"
          :value="item.id"
        />
      </el-select>

      <div class="sec-label">2. 点击角色卡片直接登录（RBAC 权限隔离）</div>
      <div class="role-cards">
        <div
          class="role-card"
          :class="{ sel: selectedRole === 'specialist' }"
          @click="triggerLogin('specialist')"
        >
          <div class="ri">🧑‍💼</div>
          <div class="rt">法务专员 (specialist)</div>
          <div class="rd">提交审查 · Redline批注导出 · 标记误报</div>
        </div>

        <div
          class="role-card"
          :class="{ sel: selectedRole === 'admin' }"
          @click="triggerLogin('admin')"
        >
          <div class="ri">🛡️</div>
          <div class="rt">系统管理员 (admin)</div>
          <div class="rd">全部权限 + 部门红线配置 + 审计日志</div>
        </div>
      </div>

      <button class="enter-btn" :disabled="loading" @click="triggerLogin(selectedRole)">
        {{ loading ? '正在进入系统…' : `以「${selectedRole === 'admin' ? '管理员' : '法务专员'}」身份进入工作台 →` }}
      </button>

      <div class="login-hint">
        底层已接通 FastAPI 真实鉴权端点 <code>POST /api/auth/login</code> 与审计留痕
      </div>
    </div>
  </div>
</template>

<style scoped>
.login-backdrop {
  position: fixed;
  inset: 0;
  background: radial-gradient(circle at 20% 20%, #1e3a8a 0%, #0f172a 60%, #020617 100%);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 200;
  padding: 20px;
}

.login-card {
  background: rgba(255, 255, 255, 0.98);
  border-radius: 20px;
  padding: 40px 46px;
  width: 480px;
  max-width: 100%;
  box-shadow: var(--shadow-lg);
  text-align: center;
  border: 1px solid rgba(255, 255, 255, 0.2);
}

.login-logo {
  width: 64px;
  height: 64px;
  margin: 0 auto 14px;
  background: linear-gradient(135deg, #2563eb, #4f46e5);
  border-radius: 16px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 32px;
  color: #fff;
  box-shadow: 0 10px 25px rgba(37, 99, 235, 0.35);
}

.login-card h1 {
  font-size: 22px;
  color: var(--navy);
  font-weight: 800;
  letter-spacing: -0.3px;
}

.ver-pill {
  display: inline-block;
  margin: 6px 0 22px;
  background: #dbeafe;
  color: #1e40af;
  font-size: 11.5px;
  font-weight: 700;
  padding: 3px 12px;
  border-radius: 99px;
}

.sec-label {
  text-align: left;
  font-size: 12px;
  font-weight: 700;
  color: var(--mut);
  margin-bottom: 8px;
}

.dept-select {
  width: 100%;
  margin-bottom: 18px;
}

.role-cards {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
  margin-bottom: 22px;
}

.role-card {
  border: 1.5px solid var(--line);
  border-radius: 12px;
  padding: 15px 12px;
  cursor: pointer;
  transition: all 0.18s;
  text-align: left;
  background: #fff;
}

.role-card:hover {
  border-color: var(--blue);
  background: #f8fafc;
  transform: translateY(-1px);
}

.role-card.sel {
  border-color: var(--blue);
  background: var(--blue-soft);
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.14);
}

.role-card .ri {
  font-size: 24px;
  margin-bottom: 6px;
}

.role-card .rt {
  font-size: 13.5px;
  font-weight: 800;
  color: var(--navy);
}

.role-card .rd {
  font-size: 11.5px;
  color: var(--mut);
  margin-top: 4px;
  line-height: 1.45;
}

.enter-btn {
  width: 100%;
  background: linear-gradient(135deg, #2563eb, #4f46e5);
  color: #fff;
  border: none;
  border-radius: 10px;
  padding: 13px;
  font-size: 14.5px;
  font-weight: 700;
  cursor: pointer;
  transition: all 0.2s;
  box-shadow: 0 6px 18px rgba(37, 99, 235, 0.3);
}

.enter-btn:hover:not(:disabled) {
  transform: translateY(-1px);
  box-shadow: 0 8px 22px rgba(37, 99, 235, 0.4);
}

.enter-btn:disabled {
  opacity: 0.65;
  cursor: not-allowed;
}

.login-hint {
  margin-top: 16px;
  font-size: 11.5px;
  color: var(--mut);
}

.login-hint code {
  background: #f1f5f9;
  padding: 2px 6px;
  border-radius: 4px;
  color: var(--navy);
}
</style>
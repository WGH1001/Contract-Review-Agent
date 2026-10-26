<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
// ElMessage 由 AutoImport 深路径自动注入（T28 规范：禁止根 barrel 导入）
import { TENANT_OPTIONS, useAuthStore } from '@/stores/auth'
import { type DemoAccountItem, useAppStore } from '@/stores/app'

const router = useRouter()
const route = useRoute()
const authStore = useAuthStore()
const appStore = useAppStore()

// T29 生产级表单：用户名 + 密码 + 部门 + 登录按钮；演示快捷填入卡片
const username = ref<string>('')
const password = ref<string>('')
const selectedTenantId = ref<number>(3) // 默认法务部 (id=3)
const loading = ref<boolean>(false)
// T47 首次使用改密提示状态（与登录后顶部 el-alert 联动）
const showFirstUseAlert = ref<boolean>(false)

// T54：演示账号与显隐开关由后端 GET /api/config/ui 运行期下发（前端源码零明文密码）
const showDemoLogin = computed<boolean>(() => appStore.uiFlags.show_demo_login)
const demoAccounts = computed<DemoAccountItem[]>(() => appStore.uiFlags.demo_accounts || [])

function fillDemo(account: DemoAccountItem): void {
  username.value = account.username
  password.value = account.password
  ElMessage.info(`已填入「${account.title}」演示账号，点击下方按钮登录`)
}

function goToChangePassword(): void {
  router.push('/change-password')
}

async function handleLogin(): Promise<void> {
  if (loading.value) return
  if (!username.value.trim()) {
    ElMessage.warning('请输入用户名')
    return
  }
  if (!password.value) {
    ElMessage.warning('请输入密码')
    return
  }
  loading.value = true
  try {
    const userInfo = await authStore.login(
      username.value.trim(),
      selectedTenantId.value,
      password.value,
    )
    const mustChange = Boolean(
      userInfo.must_change_password ??
        (authStore as unknown as { mustChangePassword?: boolean }).mustChangePassword,
    )
    if (mustChange) {
      showFirstUseAlert.value = true
    }
    ElMessage.success(
      `欢迎回来，${userInfo.display_name}（当前部门：${authStore.tenantName}）`,
    )
    const redirectPath = (route.query.redirect as string) || '/dashboard'
    if (redirectPath === '/audit' && userInfo.role !== 'admin') {
      await router.push('/dashboard')
    } else if (redirectPath === '/roadmap' && !appStore.uiFlags.show_roadmap) {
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

onMounted(() => {
  void appStore.fetchUiConfig()
})
</script>

<template>
  <div class="login-backdrop">
    <div class="login-card" v-loading="loading" element-loading-text="正在校验账号密码并签发安全令牌…">
      <!-- T47 首次使用请设置密码提示条（el-alert warning 风格 + 去设置入口） -->
      <el-alert
        v-if="showFirstUseAlert"
        type="warning"
        show-icon
        :closable="false"
        class="first-use-alert"
      >
        <template #title>
          <div class="alert-inline">
            <span>首次使用请设置密码</span>
            <el-button type="warning" size="small" link @click="goToChangePassword">
              去设置 →
            </el-button>
          </div>
        </template>
      </el-alert>

      <div class="login-logo">⚖️</div>
      <h1>合同风险审查 Agent</h1>
      <div class="ver-pill">V2.0 企业级全栈工作台 · 混合智能体架构</div>

      <div class="sec-label">1. 登录凭证（生产级账号密码鉴权）</div>
      <el-input
        v-model="username"
        class="form-input"
        size="large"
        :placeholder="showDemoLogin ? '用户名（specialist / admin）' : '请输入用户名'"
        clearable
        @keyup.enter="handleLogin"
      />
      <el-input
        v-model="password"
        class="form-input"
        size="large"
        type="password"
        placeholder="密码"
        show-password
        @keyup.enter="handleLogin"
      />

      <div class="sec-label">2. 所属业务部门（多租户记忆与红线隔离）</div>
      <el-select v-model="selectedTenantId" class="dept-select" size="large">
        <el-option
          v-for="item in TENANT_OPTIONS"
          :key="item.id"
          :label="item.label"
          :value="item.id"
        />
      </el-select>

      <button
        class="enter-btn"
        :disabled="loading || !username || !password"
        @click="handleLogin"
      >
        {{ loading ? '正在进入系统…' : '登 录 →' }}
      </button>

      <!-- T54：仅当后端配置 show_demo_login=true 时渲染演示快捷卡片 -->
      <template v-if="showDemoLogin && demoAccounts.length > 0">
        <div class="sec-label">⚡ 演示快捷填入（点击自动填入账号密码）</div>
        <div class="role-cards">
          <div
            v-for="account in demoAccounts"
            :key="account.key"
            class="role-card"
            @click="fillDemo(account)"
          >
            <div class="ri">{{ account.icon }}</div>
            <div class="rt">{{ account.title }} ({{ account.username }} / {{ account.password }})</div>
            <div class="rd">{{ account.desc }}</div>
          </div>
        </div>
      </template>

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
  padding: 34px 46px;
  width: 520px;
  max-width: 100%;
  box-shadow: var(--shadow-lg);
  text-align: center;
  border: 1px solid rgba(255, 255, 255, 0.2);
}

.first-use-alert {
  margin-bottom: 14px;
  text-align: left;
}

.alert-inline {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.login-logo {
  width: 56px;
  height: 56px;
  margin: 0 auto 12px;
  background: linear-gradient(135deg, #2563eb, #4f46e5);
  border-radius: 14px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 28px;
  color: #fff;
  box-shadow: 0 10px 25px rgba(37, 99, 235, 0.35);
}

.login-card h1 {
  font-size: 21px;
  color: var(--navy);
  font-weight: 800;
  letter-spacing: -0.3px;
}

.ver-pill {
  display: inline-block;
  margin: 5px 0 18px;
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
  margin: 12px 0 8px;
}

.form-input {
  width: 100%;
  margin-bottom: 10px;
}

.dept-select {
  width: 100%;
  margin-bottom: 16px;
}

.role-cards {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
  margin-bottom: 16px;
}

.role-card {
  border: 1.5px solid var(--line);
  border-radius: 12px;
  padding: 12px;
  cursor: pointer;
  transition: all 0.18s;
  text-align: left;
  background: #fff;
}

.role-card:hover {
  border-color: var(--blue);
  background: var(--blue-soft);
  transform: translateY(-1px);
}

.role-card .ri {
  font-size: 20px;
  margin-bottom: 4px;
}

.role-card .rt {
  font-size: 12px;
  font-weight: 800;
  color: var(--navy);
  line-height: 1.4;
}

.role-card .rd {
  font-size: 11px;
  color: var(--mut);
  margin-top: 3px;
  line-height: 1.45;
}

.enter-btn {
  width: 100%;
  background: linear-gradient(135deg, #2563eb, #4f46e5);
  color: #fff;
  border: none;
  border-radius: 10px;
  padding: 12px;
  font-size: 14.5px;
  font-weight: 700;
  cursor: pointer;
  transition: all 0.2s;
  box-shadow: 0 6px 18px rgba(37, 99, 235, 0.3);
  margin-bottom: 4px;
}

.enter-btn:hover:not(:disabled) {
  transform: translateY(-1px);
  box-shadow: 0 8px 22px rgba(37, 99, 235, 0.4);
}

.enter-btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.login-hint {
  margin-top: 12px;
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
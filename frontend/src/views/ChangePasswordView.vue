<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
// ElMessage 由 AutoImport 深路径自动注入（T28 规范：禁止根 barrel 导入）
import http from '@/api/http'
import type { ChangePasswordRequest, ChangePasswordResponse } from '@/api/types'
import { useAuthStore } from '@/stores/auth'

const router = useRouter()
const authStore = useAuthStore()

const oldPassword = ref<string>('')
const newPassword = ref<string>('')
const confirmPassword = ref<string>('')
const submitting = ref<boolean>(false)

// 兼容读取 store 顶层 mustChangePassword 或 user.must_change_password
const isFirstTimeSetup = computed<boolean>(() => {
  const storeRef = authStore as unknown as {
    mustChangePassword?: boolean
    user?: { must_change_password?: boolean } | null
  }
  if (typeof storeRef.mustChangePassword === 'boolean') {
    return storeRef.mustChangePassword
  }
  return Boolean(storeRef.user?.must_change_password)
})

function syncStorePasswordChanged(): void {
  const storeRef = authStore as unknown as {
    mustChangePassword?: boolean
    setMustChangePassword?: (val: boolean) => void
    user?: { must_change_password?: boolean } | null
  }
  if (typeof storeRef.setMustChangePassword === 'function') {
    storeRef.setMustChangePassword(false)
  } else {
    if ('mustChangePassword' in storeRef) {
      storeRef.mustChangePassword = false
    }
    if (storeRef.user) {
      storeRef.user.must_change_password = false
    }
    try {
      const raw = localStorage.getItem('cra_auth')
      if (raw) {
        const parsed = JSON.parse(raw) as Record<string, unknown>
        parsed.mustChangePassword = false
        if (parsed.user && typeof parsed.user === 'object') {
          ;(parsed.user as Record<string, unknown>).must_change_password = false
        }
        localStorage.setItem('cra_auth', JSON.stringify(parsed))
      }
    } catch {
      // localStorage 同步静默兜底
    }
  }
}

function handleResetForm(): void {
  oldPassword.value = ''
  newPassword.value = ''
  confirmPassword.value = ''
}

async function handleSubmit(): Promise<void> {
  if (submitting.value) return

  const cleanNew = newPassword.value.trim()
  const cleanConfirm = confirmPassword.value.trim()

  if (!isFirstTimeSetup.value && !oldPassword.value) {
    ElMessage.warning('请输入当前旧密码')
    return
  }
  if (!cleanNew || cleanNew.length < 6) {
    ElMessage.warning('新密码去除首尾空白后长度不能少于 6 位')
    return
  }
  if (cleanNew !== cleanConfirm) {
    ElMessage.warning('两次输入的新密码不一致，请重新核对')
    return
  }

  submitting.value = true
  try {
    const payload: ChangePasswordRequest = {
      new_password: cleanNew,
    }
    if (!isFirstTimeSetup.value) {
      payload.old_password = oldPassword.value
    }

    await http.post<ChangePasswordResponse>('/auth/password', payload)
    syncStorePasswordChanged()
    handleResetForm()
    ElMessage.success('密码已更新')
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    const detail =
      axiosErr?.response?.data?.detail ||
      axiosErr?.message ||
      '密码更新失败，请稍后重试'
    ElMessage.error(String(detail))
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div class="page-container">
    <!-- 顶部标题栏（对齐 RuleConfigView 的 .page-hd 风格） -->
    <div class="page-hd">
      <div>
        <h1>🔑 {{ isFirstTimeSetup ? '首次登录设置安全密码' : '修改账号登录密码' }}</h1>
        <div class="sub">
          基于 <code>bcrypt</code> 生产级加盐哈希存储 · 修改操作自动写入安全审计日志（<code>action=change_password</code>）
        </div>
      </div>

      <div class="hd-controls">
        <el-button @click="router.push('/dashboard')">返回工作台大盘</el-button>
      </div>
    </div>

    <!-- 首次设置密码提示条（el-alert warning 风格） -->
    <el-alert
      v-if="isFirstTimeSetup"
      title="首次使用请设置密码：当前账号尚无独立密码哈希（处于演示兼容态），设置满 6 位新密码后即刻升级为生产级 bcrypt 强校验。"
      type="warning"
      show-icon
      :closable="false"
      class="setup-alert"
    />

    <div class="pwd-grid">
      <!-- 左侧：改密表单主卡片 -->
      <div class="cra-card pwd-form-card">
        <div class="sec-hd">
          <h2>🛡️ {{ isFirstTimeSetup ? '设置新密码' : '密码变更凭证校验' }}</h2>
          <span class="account-badge">
            当前账号：<b>{{ authStore.user?.display_name || authStore.user?.username }}</b>
            （<code>{{ authStore.user?.username }}</code>）
          </span>
        </div>

        <div class="pwd-form">
          <!-- 仅在非首次设置（must_change_password=false）时显示旧密码输入框 -->
          <div v-if="!isFirstTimeSetup" class="field-item">
            <label class="field-label">当前旧密码（old_password）</label>
            <div class="field-desc">请输入您当前正在使用的登录密码以完成身份核验</div>
            <el-input
              v-model="oldPassword"
              type="password"
              size="large"
              show-password
              clearable
              placeholder="请输入当前旧密码"
              @keyup.enter="handleSubmit"
            />
          </div>

          <!-- 新密码输入框 -->
          <div class="field-item">
            <label class="field-label">新密码（new_password）</label>
            <div class="field-desc">去除首尾空白后不少于 6 位字符，建议包含字母、数字与符号组合</div>
            <el-input
              v-model="newPassword"
              type="password"
              size="large"
              show-password
              clearable
              placeholder="请输入新密码（至少 6 位）"
              @keyup.enter="handleSubmit"
            />
          </div>

          <!-- 确认新密码输入框 -->
          <div class="field-item">
            <label class="field-label">确认新密码</label>
            <div class="field-desc">请再次输入新密码，确保两次输入完全一致</div>
            <el-input
              v-model="confirmPassword"
              type="password"
              size="large"
              show-password
              clearable
              placeholder="请再次输入新密码"
              @keyup.enter="handleSubmit"
            />
          </div>

          <div class="form-actions">
            <el-button :disabled="submitting" @click="handleResetForm">清空重填</el-button>
            <el-button
              type="primary"
              size="large"
              :loading="submitting"
              @click="handleSubmit"
            >
              💾 {{ isFirstTimeSetup ? '保存并启用新密码' : '确认修改密码' }}
            </el-button>
          </div>
        </div>
      </div>

      <!-- 右侧：安全规范说明卡片 -->
      <div class="cra-card security-info-card">
        <div class="sec-hd">
          <h2>📋 生产安全鉴权规范（T42 / T47）</h2>
        </div>

        <div class="sec-notes">
          <div class="note-item">
            <div class="note-title">1. bcrypt 不可逆加盐哈希</div>
            <div class="note-desc">
              新密码经后端 <code>bcrypt.hashpw</code> 动态加盐计算后存入关系型数据库
              <code>users.password_hash</code> 列，系统不保存任何明文密码。
            </div>
          </div>

          <div class="note-item">
            <div class="note-title">2. 首次设置与存量修改双模式</div>
            <div class="note-desc">
              首次登录尚未设置密码的账号（<code>must_change_password=true</code>）可直接设置新密码；
              已设置过密码的账号再次修改时必须验证原密码，防范会话劫持风险。
            </div>
          </div>

          <div class="note-item">
            <div class="note-title">3. 全程安全审计留痕</div>
            <div class="note-desc">
              每次密码设置或修改均自动记录至 <code>audit_logs</code> 表（动作标识：<code>change_password</code>），管理员可在【🧾 审计日志】模块随时核查。
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.hd-controls {
  display: flex;
  align-items: center;
  gap: 10px;
}

.setup-alert {
  margin-bottom: 16px;
  border-radius: 10px;
}

.pwd-grid {
  display: grid;
  grid-template-columns: 1.35fr 1fr;
  gap: 16px;
}

@media (max-width: 960px) {
  .pwd-grid {
    grid-template-columns: 1fr;
  }
}

.sec-hd {
  display: flex;
  align-items: center;
  justify-content: space-between;
  border-bottom: 1px solid var(--line);
  padding-bottom: 10px;
  margin-bottom: 16px;
  gap: 8px;
  flex-wrap: wrap;
}

.sec-hd h2 {
  font-size: 15px;
  font-weight: 800;
  color: var(--navy);
  margin: 0;
}

.account-badge {
  font-size: 12px;
  color: var(--txt-sec);
  background: #f8fafc;
  border: 1px solid var(--line);
  padding: 3px 10px;
  border-radius: 99px;
}

.pwd-form {
  display: flex;
  flex-direction: column;
  gap: 18px;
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

.form-actions {
  margin-top: 6px;
  padding-top: 14px;
  border-top: 1px dashed var(--line);
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 12px;
}

.sec-notes {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.note-item {
  background: #f8fafc;
  border: 1px solid var(--line);
  border-radius: 10px;
  padding: 12px 14px;
}

.note-title {
  font-weight: 800;
  font-size: 13px;
  color: var(--navy);
  margin-bottom: 4px;
}

.note-desc {
  font-size: 12px;
  color: var(--txt-sec);
  line-height: 1.65;
}
</style>
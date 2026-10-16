<script setup lang="ts">
import { useAuthStore } from '@/stores/auth'

const authStore = useAuthStore()
</script>

<template>
  <div class="page-container">
    <div class="page-hd">
      <div>
        <h1>🧾 安全审计日志 (AuditLogView)</h1>
        <div class="sub">管理员专属安全合规审计追踪 —— 对接 <code>GET /api/audit/logs</code></div>
      </div>
    </div>
    <div class="cra-card">
      <el-empty
        v-if="authStore.isAdmin"
        description="🧾 安全审计日志视图（Admin 已授权） —— 将于【任务卡 T28】实装（支持按用户/动作筛选与分页）"
      />
      <el-empty
        v-else
        description="🔒 权限不足：当前账号非系统管理员（admin），无法查看安全审计日志"
      />
    </div>
  </div>
</template>
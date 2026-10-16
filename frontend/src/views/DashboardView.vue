<script setup lang="ts">
import { useAuthStore } from '@/stores/auth'

const authStore = useAuthStore()
</script>

<template>
  <div class="page-container">
    <div class="page-hd">
      <div>
        <h1>🏠 工作台大盘 (DashboardView)</h1>
        <div class="sub">
          当前部门：<b>{{ authStore.tenantName }}</b>（{{ authStore.tenantCode }}） · 实时对接
          <code>GET /api/dashboard/stats</code>
        </div>
      </div>
    </div>
    <div class="cra-card">
      <el-empty description="🏠 工作台大盘视图 —— 将于【任务卡 T25】实装（四核心指标卡 + 跨部门提效 ECharts 图表）" />
    </div>
  </div>
</template>
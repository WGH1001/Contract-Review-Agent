<script setup lang="ts">
import { useAuthStore } from '@/stores/auth'

const authStore = useAuthStore()
</script>

<template>
  <div class="page-container">
    <div class="page-hd">
      <div>
        <h1>🛠 部门级红线规则配置 (RuleConfigView)</h1>
        <div class="sub">
          当前部门：<b>{{ authStore.tenantName }}</b> · 4 项量化阈值滑块 + 主体/城市设定 + 15 条规则独立启停开关
        </div>
      </div>
    </div>
    <div class="cra-card">
      <el-empty description="🛠 红线规则配置视图 —— 将于【任务卡 T27】实装（对接 GET/PUT /api/rules）" />
    </div>
  </div>
</template>
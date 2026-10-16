<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'

const route = useRoute()
const router = useRouter()
const taskId = computed(() => route.params.id || '1')
</script>

<template>
  <div class="page-container">
    <div class="page-hd">
      <div>
        <h1>🔍 审查详情与批注工作台 (ReviewDetailView · 任务 #{{ taskId }})</h1>
        <div class="sub">
          SSE 7 节点实时进度条 + 左侧合同原文 Redline 批注气泡预览 + 右侧风险卡片 + AI 法务追问抽屉
        </div>
      </div>
      <el-button @click="router.push('/tasks')">← 返回任务中心</el-button>
    </div>
    <div class="cra-card">
      <el-empty description="🔍 审查详情视图 —— 将于【任务卡 T26】实装（FlowStepper + ClauseViewer + RiskCard + QaDrawer）" />
    </div>
  </div>
</template>
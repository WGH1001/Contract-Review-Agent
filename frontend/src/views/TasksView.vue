<script setup lang="ts">
import { useRouter } from 'vue-router'

const router = useRouter()
</script>

<template>
  <div class="page-container">
    <div class="page-hd">
      <div>
        <h1>📋 审查任务中心 (TasksView)</h1>
        <div class="sub">异步任务队列管理、条件筛选与单份/批量上传 —— 对接 <code>GET/POST /api/tasks</code></div>
      </div>
      <el-button type="primary" @click="router.push('/tasks/1')">
        进入示例任务详情 (#1) →
      </el-button>
    </div>
    <div class="cra-card">
      <el-empty description="📋 审查任务中心视图 —— 将于【任务卡 T25】实装（任务台账表格 + 搜索过滤 + 新建上传弹窗）" />
    </div>
  </div>
</template>
<script setup lang="ts">
import { useRoute } from 'vue-router'

const route = useRoute()
</script>

<template>
  <div class="page-container">
    <div class="page-hd">
      <div>
        <h1>💬 受控 ReAct 法务问答中心 (QaChatView)</h1>
        <div class="sub">
          真多轮对话 + 预设高频问题 Chips + 紫色系 ReAct 思维链折叠面板 + 防幻觉引用标签
          <span v-if="route.query.taskId">（当前关联任务 ID: #{{ route.query.taskId }}）</span>
        </div>
      </div>
    </div>
    <div class="cra-card">
      <el-empty description="💬 法务问答视图 —— 将于【任务卡 T27】实装（对接 POST /api/qa/ask 与四大标准工具轨迹展示）" />
    </div>
  </div>
</template>
<script setup lang="ts">
interface TimelineNode {
  version: string
  date: string
  title: string
  status: 'done' | 'in-progress' | 'planned'
  highlights: string[]
  metrics: string
  desc: string
}

const NODES: TimelineNode[] = [
  {
    version: 'V1.0 MVP',
    date: '2026.10.12 - 10.15',
    title: '单Agent端到端工作台与盲测基线',
    status: 'done',
    highlights: [
      'Streamlit 网页交互工作台与文件上传',
      'LeNet-5 / ResNet50 图像与文本切片识别',
      '首版 15 条确定性规则引擎与盲测通过率 100%'
    ],
    metrics: '88 项单测全绿 · 盲测 0 误报',
    desc: '完成了从零到一的架构验证，证明了确定性红线与大模型结合在法务场景的落地可行性。'
  },
  {
    version: 'V2.0 W5 内核层',
    date: '2026.10.16 - 10.17',
    title: '混合智能体核心：RAG + 受控 ReAct + Redline 双引擎',
    status: 'done',
    highlights: [
      'T14 上市公司公告头尾噪音自动剥离器 (preprocessor.py)',
      'T15 本地法务 RAG：民法典 65 条 + 3 类我方标准模板 Diff 比对',
      'T16 受控 ReAct 智能体：max_steps=3 硬上限 + 四大标准工具箱',
      'T17 Redline 双引擎：Word OOXML 四件套原生批注气泡与 PDF 高亮'
    ],
    metrics: '单测从 88 飙升至 155 项全绿',
    desc: '攻克了法律大模型幻觉难题，建立了兼具工程确定性与大模型推理灵活性的内核架构。'
  },
  {
    version: 'V2.0 W6 服务层',
    date: '2026.10.18',
    title: '企业级异步服务全栈：FastAPI + 队列 + HMAC + 审计 + Docker',
    status: 'done',
    highlights: [
      'SQLAlchemy 2.0 七张核心 ORM 表（多租户与部门隔离）',
      'ThreadPool TaskWorker 异步线程池队列与 SSE 7节点实时进度流',
      'HMAC-SHA256 轻量鉴权与 FastAPI 写操作审计日志自动埋点中间件',
      'Docker & Docker-Compose 容器化编排雏形'
    ],
    metrics: '测试基线冲至 215 项全绿',
    desc: '完成了后端商业化生产改造，满足企业级安全合规留痕、多租户隔离与高性能并发吞吐。'
  },
  {
    version: 'V2.0 W7 前端攻坚',
    date: '2026.10.19',
    title: '企业级旗舰前端：Vue3 + TS + Vite + Pinia + Element Plus (9大模块)',
    status: 'done',
    highlights: [
      '旗舰版深色侧栏与蓝蓝大厂 SaaS 视觉 Token 1:1 落地',
      '登录门真连后端 /api/auth/login 与多租户部门实时切换',
      'SSE 实时进度条、Redline 原生批注气泡预览与右侧 AI 法务追问抽屉',
      '全页 ReAct 多轮问答中心与管理员安全审计合规日志台'
    ],
    metrics: 'npm run build 零错误零警告 (manualChunks 分包)',
    desc: '实现了前后端完全分离的现代化商业级产品交付形态。'
  },
  {
    version: 'V2.0.1 - 13 快速迭代',
    date: '2026.10.19 - 10.21',
    title: '真实使用驱动的 13 个版本：三档深度 / 历史会话 / 答后推荐 / 生产三升级',
    status: 'done',
    highlights: [
      '问答推理深度三档切换 + 历史会话持久化 + 答后 AI 追问推荐 (T45)',
      '生产安全：bcrypt 账号密码体系 + AUTH_SECRET 启动守卫 + 运维改密工具 (T42)',
      '数据库升级：PostgreSQL 16 生产切换与 7 表迁移对账 (T40)',
      '队列与缓存：Redis 任务队列 + 大盘 60s TTL 热点缓存 (T41)',
      '扫描件 Redline：OCR 夹心层批注打通，真实政采件 3 处高亮 (T46)'
    ],
    metrics: '测试基线冲至 288 项全绿 · 三容器编排',
    desc: '两天真实使用驱动的快速迭代：从演示原型到三容器生产级架构（PostgreSQL 16 + Redis + bcrypt）。'
  },
  {
    version: 'V2.0.14 - 21 平台化收官',
    date: '2026.10.22 - 10.26',
    title: '双模自定义红线 · 知识库与范本热管理 · 平台接入与生产安全加固',
    status: 'done',
    highlights: [
      '零代码双模自定义红线：关键词确定性触发 (0 Token) + 自然语言语义红线 + 90% 溯源防注入 (T48)',
      '知识库网页端热管理：法条 CRUD / JSON 批量导入 / 四键排序 + BM25 零停机热刷新 (T49/T51)',
      '自定义合同范本上传：支持 docx/pdf/md/txt 自动解析切分转标准模板，动态接入 diff_template (T52)',
      '平台接入适配层：HMAC SSO 免登骨架 + /api/agent/manifest 能力名片 + iframe embed 内嵌模式 (T50)',
      '生产加固与双模开关：/api/health/ready 探针 + 登录防爆破 + 演示/生产运行期 UI 开关与摘录优化 (T47/T53/T54)'
    ],
    metrics: '测试基线冲至 327 项全绿 · V2.0.21 发版',
    desc: '完成从独立应用到企业级智能体平台组件的全面演进，实现业务红线、法条与合同范本的零代码热扩展。'
  },
  {
    version: '未来规划 (W8+)',
    date: '下一阶段演进',
    title: 'MaaS 正式接入与多实例横向扩容',
    status: 'planned',
    highlights: [
      'T43 公司 MaaS 网关正式 token 接入（链路已打通，待网关透传 reasoning_effort 后切 default_env）',
      'OA / 合同管理系统标准 REST API 与 SSO 深度集成',
      '多实例横向扩容与跨实例 SSE 广播',
      '扫描件批注表格场景置信度增强与合同履约台账预警'
    ],
    metrics: '商用级高并发与离线信创适配',
    desc: '面向大型企事业单位的全国产信创私有化部署与智能化资产演进。'
  }
]
</script>

<template>
  <div class="page-container roadmap-page">
    <div class="page-hd">
      <div>
        <h1>🚀 项目演进路线图与技术架构叙事</h1>
        <div class="sub">
          从 Streamlit MVP 到 V2.0 企业级混合智能体全栈（Deterministic Workflow + Bounded ReAct Agent）的演进历程
        </div>
      </div>
    </div>

    <!-- 时间轴组件 -->
    <div class="cra-card timeline-card">
      <el-timeline style="max-width: 960px; margin: 10px auto">
        <el-timeline-item
          v-for="node in NODES"
          :key="node.version"
          :timestamp="node.date"
          :type="node.status === 'done' ? 'success' : 'primary'"
          :hollow="node.status !== 'done'"
          placement="top"
          size="large"
        >
          <div class="timeline-box" :class="node.status">
            <div class="node-hd">
              <span class="node-ver-badge" :class="node.status">{{ node.version }}</span>
              <span class="node-title">{{ node.title }}</span>
              <span class="node-metric-pill">{{ node.metrics }}</span>
            </div>

            <p class="node-desc">{{ node.desc }}</p>

            <ul class="node-highlights">
              <li v-for="(h, idx) in node.highlights" :key="idx">{{ h }}</li>
            </ul>
          </div>
        </el-timeline-item>
      </el-timeline>
    </div>

    <!-- 四层技术栈架构微卡片组 -->
    <div class="cra-card">
      <h2 style="margin-top:0;margin-bottom:14px;color:var(--navy)">🏛️ V2.0 混合智能体四层核心技术栈概览</h2>
      <div class="arch-cards-grid">
        <div class="arch-mini-card">
          <div class="am-title">⑤ 展现与交付层</div>
          <div class="am-desc">Vue 3 + Element Plus (九大业务模块 + 改密与 embed 内嵌模式) + Redline 气泡与 ReAct 思维链可视化交付。</div>
        </div>
        <div class="arch-mini-card">
          <div class="am-title">④ 企业异步服务层</div>
          <div class="am-desc">FastAPI + PostgreSQL 16 + Redis 队列与热点缓存 + SSO/bcrypt 鉴权 + SSE 推送 (7表多租户)。</div>
        </div>
        <div class="arch-mini-card">
          <div class="am-title">③ 混合智能体编排层</div>
          <div class="am-desc">主干确定性工作流状态机 + 三档推理深度受控 ReAct 循环 + 90% 原文溯源防幻觉校验。</div>
        </div>
        <div class="arch-mini-card">
          <div class="am-title">② 确定性规则与知识基座</div>
          <div class="am-desc">15条内置红线 + 双模自定义红线 + 网页端法条库/自定义合同范本热管理与 BM25 检索。</div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.timeline-card {
  padding: 28px 24px;
}

.timeline-box {
  background: #ffffff;
  border: 1px solid var(--line);
  border-radius: 12px;
  padding: 16px 20px;
  box-shadow: var(--shadow-sm);
  transition: box-shadow 0.15s;
}

.timeline-box:hover {
  box-shadow: var(--shadow-md);
}

.timeline-box.planned {
  opacity: 0.8;
  background: #f8fafc;
  border-style: dashed;
}

.node-hd {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 6px;
}

.node-ver-badge {
  font-size: 11.5px;
  font-weight: 800;
  padding: 2px 10px;
  border-radius: 99px;
  background: var(--blue-soft);
  color: var(--blue);
}

.node-ver-badge.planned {
  background: #f1f5f9;
  color: var(--mut);
}

.node-title {
  font-size: 15px;
  font-weight: 800;
  color: var(--navy);
}

.node-metric-pill {
  margin-left: auto;
  font-size: 11.5px;
  font-weight: 700;
  background: var(--green-soft);
  color: var(--green);
  padding: 2px 10px;
  border-radius: 99px;
}

.node-desc {
  font-size: 13px;
  color: var(--txt-sec);
  margin-bottom: 10px;
}

.node-highlights {
  padding-left: 18px;
  font-size: 12.5px;
  color: #334155;
  line-height: 1.65;
}

.arch-cards-grid {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 12px;
}

@media (max-width: 1024px) {
  .arch-cards-grid {
    grid-template-columns: repeat(2, 1fr);
  }
}

.arch-mini-card {
  background: #f8fafc;
  border: 1px solid var(--line);
  border-radius: 10px;
  padding: 14px;
}

.am-title {
  font-weight: 800;
  font-size: 13.5px;
  color: var(--navy);
  margin-bottom: 6px;
}

.am-desc {
  font-size: 12px;
  color: var(--txt-sec);
  line-height: 1.55;
}
</style>
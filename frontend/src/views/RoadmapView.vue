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
      '文档解析与条款结构化切分引擎',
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
      'T15 本地法务 RAG：民法典 65 条 + 标准合同模板 Diff 比对',
      'T16 受控 ReAct 智能体：有界推理循环 + 四大法务专业工具箱',
      'T17 Redline 双引擎：Word OOXML 原生批注气泡与 PDF 坐标高亮'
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
      'SQLAlchemy 2.0 核心 ORM 表（多租户与部门级数据隔离）',
      'ThreadPool TaskWorker 异步线程池队列与 SSE 7 节点实时进度流',
      'HMAC-SHA256 轻量鉴权与 FastAPI 写操作审计日志自动埋点中间件',
      'Docker & Docker-Compose 容器化编排底座'
    ],
    metrics: '测试基线冲至 215 项全绿',
    desc: '完成了后端商业化生产改造，满足企业级安全合规留痕、多租户隔离与高性能并发吞吐。'
  },
  {
    version: 'V2.0 W7 前端攻坚',
    date: '2026.10.19',
    title: '企业级旗舰前端：Vue3 + TS + Vite + Pinia + Element Plus',
    status: 'done',
    highlights: [
      '旗舰版深色侧栏与企业级 SaaS 视觉规范 1:1 落地',
      '登录门真连后端 /api/auth/login 与部门租户切换',
      'SSE 实时进度条、Redline 原生批注气泡预览与右侧 AI 法务追问抽屉',
      '全页 ReAct 多轮问答中心与管理员安全审计合规日志台'
    ],
    metrics: 'npm run build 零错误零警告 (按需深路径引入)',
    desc: '实现了前后端分离的现代化商业级产品交付形态。'
  },
  {
    version: 'V2.0.1 - 13 快速迭代',
    date: '2026.10.19 - 10.21',
    title: '真实使用驱动的 13 个版本：三档深度 / 历史会话 / 答后推荐 / 生产三升级',
    status: 'done',
    highlights: [
      '问答推理深度三档切换 + 历史会话持久化 + 答后 AI 追问推荐 (T44/T45)',
      '生产安全：bcrypt 账号密码体系 + AUTH_SECRET 启动守卫 + 运维改密工具 (T42)',
      '数据库升级：PostgreSQL 16 生产切换与数据迁移对账 (T40)',
      '队列与缓存：Redis 任务队列 + 大盘 60s TTL 热点缓存 (T41)',
      '扫描件 Redline：OCR 透明夹心层 (Sandwich PDF) 批注打通，真实政采件精准高亮 (T46)'
    ],
    metrics: '测试基线冲至 288 项全绿 · 生产底座就绪',
    desc: '真实场景驱动的快速迭代：完成 PostgreSQL 16 + Redis 7 + bcrypt + 扫描件批注核心能力闭环。'
  },
  {
    version: 'V2.0.14 - 21 平台化扩展',
    date: '2026.10.22 - 10.26',
    title: '自定义红线 · 知识库与范本热管理 · 平台接入与生产安全加固',
    status: 'done',
    highlights: [
      '零代码自定义红线：关键词确定性触发 (0 Token) + 自然语言语义红线 + 90% 溯源防注入 (T48)',
      '知识库网页端热管理：法条 CRUD / JSON 批量导入 / 四键排序 + BM25 零停机热刷新 (T49/T51)',
      '自定义合同范本上传：支持 docx/pdf/md/txt 自动解析切分转标准模板，动态接入比对 (T52)',
      '平台接入适配层：HMAC SSO 免登骨架 + /api/agent/manifest 能力名片 + iframe embed 内嵌模式 (T50)',
      '生产加固与双模开关：/api/health/ready 深度探针 + 登录防爆破 + 演示/生产运行期 UI 开关 (T47/T53/T54)'
    ],
    metrics: '测试基线冲至 327 项全绿 · V2.0.21 发版',
    desc: '实现业务红线、法律法规与标准合同范本的网页端零代码热扩展。'
  },
  {
    version: 'V2.0.22 - 29 竞赛交付封版',
    date: '2026.10.26 - 10.30',
    title: '防暗改比对雷达 · 示范重写 · 个人模型加密配置 · 三模红线 · Nginx 四容器封版',
    status: 'done',
    highlights: [
      'AI 示范条款重写与批量交付：风险卡片一键生成红绿对照示范条文 (T55) + 报告多格式 ZIP 打包与审计 CSV 导出 (T56)',
      '双版本合同比对与防暗改引擎：Stage 0-4 序列骨架对齐 + 5 类暗改雷达 + 风险消长三态 + AI 利弊评估 (T57)',
      '深度推理与生产降噪：深度档 4 工具全接力与详情页合同快切 (T58) + 全量 Emoji 清零与 SEED_DEMO_DATA 开关 (T59)',
      '用户级模型配置：6 大平台预设 + API Key 计数器流加密存储 + 两段式毫秒级连通探活与三档能力自适应 (T60)',
      '三模红线与四容器架构：新增数值阈值模式 (百分比/金额/天数正则提取比较, T61) + Nginx 80 端口统一入口四容器编排 (T62)'
    ],
    metrics: '363 项 pytest 全绿 · 四容器离线交付封版',
    desc: '打通审前定制、审中溯源、谈判防暗改、改写示范与个人模型自助接入全链路，完成 v2.0.29 竞赛级交付封版。'
  },
  {
    version: '未来规划 (W8+)',
    date: '下一阶段演进',
    title: '企业 MaaS 深度协同与集群横向扩容',
    status: 'planned',
    highlights: [
      'T43 公司 MaaS 网关正式切换（待网关透传 reasoning_effort 后一键切换 default_env）',
      'OA / ERP / 合同生命周期管理 (CLM) 标准 Webhook 与双向审批流集成',
      'Nginx 多实例负载均衡与跨节点 Redis Pub/Sub SSE 广播扩容',
      '合同履约关键节点（付款账期/质保到期/续签窗口）主动预警台账'
    ],
    metrics: '商用级高并发与全栈信创适配',
    desc: '面向大型企事业单位的私有化集群部署与合同全生命周期智能风控演进。'
  }
]
</script>

<template>
  <div class="page-container roadmap-page">
    <div class="page-hd">
      <div>
        <h1>项目演进路线图与技术架构叙事</h1>
        <div class="sub">
          从 Streamlit MVP 到 V2.0.29 企业级混合智能体全栈（Deterministic Workflow + Bounded ReAct Agent + 四容器架构）的演进历程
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
      <h2 style="margin-top:0;margin-bottom:14px;color:var(--navy)">V2.0.29 混合智能体四层核心技术栈概览</h2>
      <div class="arch-cards-grid">
        <div class="arch-mini-card">
          <div class="am-title">⑤ 展现与交付层</div>
          <div class="am-desc">Nginx 统一入口 + Vue 3 + Element Plus（十大核心模块 + 个人模型配置 + embed 内嵌模式）+ 双版本防暗改对照、Redline 批注与 ReAct 思维链可视化。</div>
        </div>
        <div class="arch-mini-card">
          <div class="am-title">④ 企业异步服务层</div>
          <div class="am-desc">FastAPI + PostgreSQL 16 + Redis 7 队列与缓存 + SSO/bcrypt 鉴权 + API Key 加密存储 + SSE 实时流（8 张核心表 · 四容器编排）。</div>
        </div>
        <div class="arch-mini-card">
          <div class="am-title">③ 混合智能体编排层</div>
          <div class="am-desc">7 节点主干确定性状态机 + 4 工具全接力受控 ReAct 循环 + Stage 0-4 条款序列骨架对齐 + 90% 原文连续逐字溯源零幻觉校验。</div>
        </div>
        <div class="arch-mini-card">
          <div class="am-title">② 确定性规则与知识基座</div>
          <div class="am-desc">15 条内置法定红线 + 三模自定义红线（关键词 / 数值阈值 / AI 语义沙盒）+ 网页端法条库与合同范本热管理及 BM25 毫秒级检索。</div>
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
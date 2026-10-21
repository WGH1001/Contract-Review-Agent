# -*- coding: utf-8 -*-
"""T46 收官：RoadmapView 真实时间线 + App 页脚基线对齐（临时脚本）。"""

# ═══ ① RoadmapView.vue：NODES 数组整体替换为真实时间线 ═══
p = 'frontend/src/views/RoadmapView.vue'
s = open(p, encoding='utf-8').read()
start = s.index('const NODES: TimelineNode[] = [')
end = s.index('\n]', start) + len('\n]')

new_nodes = '''const NODES: TimelineNode[] = [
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
    version: '未来规划 (W8+)',
    date: '2026.10.22 及以后',
    title: 'MaaS 正式接入与多实例横向扩容',
    status: 'planned',
    highlights: [
      'T43 公司 MaaS 网关正式 token 接入（链路已打通，切 default_env 即切换）',
      'OA / 合同管理系统标准 REST API 集成',
      '多实例横向扩容与跨实例 SSE 广播',
      '扫描件批注表格场景置信度增强与合同履约台账预警'
    ],
    metrics: '商用级高并发与离线信创适配',
    desc: '面向大型企事业单位的全国产信创私有化部署与智能化资产演进。'
  }
]'''
s = s[:start] + new_nodes + s[end:]

# ═══ ② 四层技术栈卡片 ④ 更新（PG/Redis 入栈） ═══
old_card = '<div class="am-desc">FastAPI + SQLAlchemy 2.0 (6表) + ThreadPool TaskWorker 异步队列与 SSE 推送。</div>'
new_card = '<div class="am-desc">FastAPI + PostgreSQL 16 + Redis 队列与热点缓存 + TaskWorker 异步队列与 SSE 推送 (7表多租户)。</div>'
assert old_card in s
s = s.replace(old_card, new_card, 1)
open(p, 'w', encoding='utf-8', newline='\n').write(s)
print('RoadmapView ✓')

# ═══ ③ App.vue 页脚：215 → 288 + 存储底座 ═══
p = 'frontend/src/App.vue'
s = open(p, encoding='utf-8').read()
old = '''        <div class="sidebar-footer">
          <div><b>内核基线：</b>215 passed 全绿</div>
          <div><b>双路 RAG：</b>民法典 65 条 + 3 模板</div>
          <div><b>Redline：</b>Word OOXML / PDF 高亮</div>
        </div>'''
new = '''        <div class="sidebar-footer">
          <div><b>内核基线：</b>288 passed 全绿</div>
          <div><b>双路 RAG：</b>民法典 65 条 + 3 模板</div>
          <div><b>Redline：</b>Word OOXML / PDF 高亮 / 扫描件夹心层</div>
          <div><b>存储底座：</b>PostgreSQL 16 + Redis</div>
        </div>'''
assert old in s
s = s.replace(old, new, 1)
open(p, 'w', encoding='utf-8', newline='\n').write(s)
print('App.vue ✓')

# ═══ ④ compose：TZ=Asia/Shanghai（网页时间错 8 小时的根因） ═══
p = 'docker-compose.yml'
s = open(p, encoding='utf-8').read()
old = "      - REDIS_URL=${REDIS_URL:-}"
assert old in s
s = s.replace(old, old + "\n      - TZ=Asia/Shanghai", 1)
open(p, 'w', encoding='utf-8', newline='\n').write(s)
print('compose TZ ✓')
PYEOF
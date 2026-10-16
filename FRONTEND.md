# W7 前端工程约定（FRONTEND.md · T24~T28 五卡定桩基准）

> 本文档是 V2.0 前端工程的接口约定等价物（对齐 HANDOVER_V2.md 第三节
> frontend/ 目录树与 W7 排期）。Gemini 实现 T24~T28 时，路由表/Pinia 契约/
> API 端点表/设计 tokens 一律以本文档为准，不得漂移。
> 视觉与交互最高对标基准：仓库根目录 `合同风险审查Agent-演示Demo-v2-旗舰版.html`
> （Gemini 旗舰版原型，含 ReAct 思维链/右侧追问抽屉/Redline 气泡预览/
> 多租户切换四能力，:root 设计变量已 1:1 提取至本文第六节）；
> `合同风险审查Agent-演示Demo-v2.html` 退为补充参照。

## 一、技术栈（锁定版本线）

| 项 | 选型 |
|---|---|
| 框架 | Vue 3.4+（Composition API + `<script setup lang="ts">`） |
| 语言 | TypeScript 5（strict） |
| 构建 | Vite 5（`@vitejs/plugin-vue`） |
| 状态 | Pinia 2（defineStore 组合式） |
| 路由 | vue-router 4（createWebHistory） |
| UI 库 | Element Plus（按需手动导入组件即可，不引 unplugin 也可） |
| 图表 | ECharts 5（大盘提效对比） |
| HTTP | axios（实例封装）+ 原生 EventSource（SSE） |
| UI 引入方式 | ★按需引入（T28 起生效）：unplugin-auto-import + unplugin-vue-components
|  | （devDeps）+ 自研深路径 resolver（官方 ElementPlusResolver 对模板组件
|  | 与 ElMessage 均从 'element-plus/es' 根 barrel 注入，tree-shake 失效致
|  | 810kB 全量入库；深路径 resolver 指向 components/<kebab>/index 并带样式
|  | 副作用，嵌套子组件经 fs 检测 + PARENT_FALLBACK 映射到父模块）。v-loading
|  | 指令在 main.ts 显式注册，ElMessage/ElMessageBox 样式在 main.ts 手动补齐 |
| Node | ≥18（本机 22） |

依赖安装：`npm install`（frontend/ 内）；代理：vite.config.ts
`server.proxy['/api'] → http://127.0.0.1:8000`（联调后端 uvicorn）。

## 二、目录结构（定桩）

```
frontend/
├── package.json / vite.config.ts / tsconfig.json / index.html
├── .env.development                # VITE_API_BASE=''（走 vite proxy）
└── src/
    ├── main.ts                     # createApp + Pinia + router + ElementPlus
    ├── App.vue                     # 布局壳：登录门 v-if / 主框架（顶栏+侧栏+router-view）
    ├── api/
    │   ├── http.ts                 # axios 实例：baseURL '/api'、请求拦截器挂
    │   │                           #   Authorization Bearer（auth store）、401 → 跳登录
    │   ├── sse.ts                  # openTaskStream(taskId, onFrame)：
    │   │                           #   EventSource(`/api/tasks/${id}/stream`)，
    │   │                           #   onmessage 解析 data: JSON → TaskProgressMessage，
    │   │                           #   done/failed 自动 close；返回 close 函数
    │   └── index.ts                # 7 组后端端点的类型化函数（见第四节 API 表）
    ├── stores/
    │   ├── auth.ts                 # token/user/tenantId/tenantName + login()/logout()
    │   │                           #   + persist localStorage('cra_auth')
    │   └── app.ts                  # 环境标识('演示')/侧栏折叠/当前任务上下文
    ├── router/index.ts             # 9 模块路由表（第三节，含登录守卫）
    ├── views/                      # 9 大模块视图（T24 建占位，T25~T28 逐个实装）
    │   ├── LoginView.vue           # 登录门（T24 实装）
    │   ├── DashboardView.vue       # 🏠 工作台大盘（T25）
    │   ├── TasksView.vue           # 📋 审查任务中心（T25）
    │   ├── ReviewDetailView.vue    # 🔍 审查详情（T26，含问答抽屉★）
    │   ├── QaChatView.vue          # 💬 法务问答（T27，★多轮对话）
    │   ├── RuleConfigView.vue      # 🛠 红线规则配置（T27）
    │   ├── ReportsView.vue         # 📑 报告中心（T28）
    │   ├── RoadmapView.vue         # 🚀 能力路线（T28 静态）
    │   └── AuditLogView.vue        # 🧾 审计日志（T28，admin）
    └── components/
        ├── FlowStepper.vue         # SSE 驱动 7 节点进度条（T26）
        ├── ClauseViewer.vue        # 左侧原文+命中标红+★Redline 气泡预览
        │                           #   （toggleRedlineView 开关控制 .show-redline
        │                           #    类，redline-bubble 挂 quote 处，T26）
        ├── RiskCard.vue            # 右侧风险卡片（T26）
        ├── QaDrawer.vue            # ★审查详情页滑出问答抽屉（T26）
        ├── QaMessageList.vue       # ★多轮消息列表+citations+思维链（T26/T27 共用）
        └── ReActSteps.vue          # ★ReAct 思维链折叠面板（T26/T27 共用）
```

## 三、路由表（定桩，含登录守卫）

| path | 视图 | 守卫 |
|---|---|---|
| /login | LoginView | 已登录 → 重定向 / |
| / | 重定向 /dashboard | 需登录 |
| /dashboard | DashboardView | 需登录 |
| /tasks | TasksView | 需登录 |
| /tasks/:id | ReviewDetailView | 需登录 |
| /qa | QaChatView | 需登录；支持 ?taskId= 带上下文进入 |
| /rules | RuleConfigView | 需登录 |
| /reports | ReportsView | 需登录 |
| /roadmap | RoadmapView | 需登录 |
| /audit | AuditLogView | 需登录 + role==='admin'（否则提示无权限页） |

登录守卫：router.beforeEach 读 auth store，无 token → /login。
任务上下文传递：详情页 → /qa?taskId=N（query），QaChatView 挂载时读取
并自动加载该合同上下文（调用 /api/tasks/:id 取 title 显示在会话头）。

## 四、后端 API 对接表（7 组路由全端点，100% 真数据零假数据）

| 功能 | 方法+端点 | 前端落点 |
|---|---|---|
| 登录 | POST /api/auth/login {username} | LoginView |
| 当前身份 | GET /api/auth/me | 路由守卫恢复会话 |
| 上传建任务 | POST /api/tasks (multipart files/mode/tenant_id) | TasksView 新建弹窗 |
| 任务列表 | GET /api/tasks?tenant_id&status&keyword&page | TasksView 表格 |
| 任务详情 | GET /api/tasks/:id | ReviewDetailView |
| SSE 进度 | GET /api/tasks/:id/stream (EventSource) | FlowStepper |
| 误报/确认 | POST /api/tasks/:id/findings/:fid/feedback (Form action) | RiskCard 按钮 |
| 大盘 | GET /api/dashboard/stats?tenant_id | DashboardView 四卡+图表 |
| 报告 docx | GET /api/reports/:id/docx | ReportsView/详情页下载 |
| Redline | GET /api/reports/:id/redline | ReportsView/详情页下载 |
| CSV | GET /api/reports/:id/csv | ReportsView |
| 法务问答 | POST /api/qa/ask {question,task_id,max_steps} | QaChatView/QaDrawer |
| 规则读 | GET /api/rules?tenant_id | RuleConfigView |
| 规则写 | PUT /api/rules | RuleConfigView 保存 |
| 审计 | GET /api/audit/logs?... | AuditLogView（admin） |

下载实现：axios responseType:'blob' + createObjectURL + a[download]
（文件名取 Content-Disposition filename*解码）。

## 五、★交互增强落点（用户核心要求 + 旗舰版原型对标，T26/T27 硬验收）

> ★ 视觉与交互的**最高对标基准已升级为**：仓库根
> `合同风险审查Agent-演示Demo-v2-旗舰版.html`（Gemini 旗舰版原型，含完整
> ReAct 思维链/右侧追问抽屉/Redline 气泡预览/多租户切换四能力）。原
> v2.html 退为补充参照。以下 E1~E4 的样式细节直接从旗舰版提取。

### E1 报告详情页问答闭环（T26 QaDrawer + QaChatView 联动）
- ReviewDetailView 右上角常驻按钮「🤖 针对本合同追问 AI 法务」→ 右侧
  滑出 QaDrawer——**旗舰版规格**：宽 500px（max-width 92vw）、白色面板
  + 右滑入场动画（slideLeft .22s）、半透明遮罩 rgba(15,23,42,.35)、
  **navy 深色头部**（#0f172a，含合同名与关闭钮）；内部复用 QaMessageList；
- 抽屉头部显示当前合同名；另提供「在新页打开」→ /qa?taskId=N；
- QaChatView 挂载时读 query.taskId 自动选中上下文并显示合同名徽标；
- 问答页头部保留旗舰版的「🛠 已挂载 ReAct 四大标准工具」能力提示条。

### E2 真多轮对话体验（QaMessageList）
- 消息数组持久于组件内（Pinia qa store 可选）：user/assistant 交替气泡；
- 预设高频法务问题 Chips（**旗舰版 qa-chip 样式**：白底圆角 99px、
  hover 蓝边蓝字浅蓝底）：违约金过高怎么调减？/ 定金上限是多少？/
  逾期利息怎么算？/ 这份合同最危险的三处是？/ 对方单方解除权合理吗？；
- 自由输入框 + Enter 发送（textarea 42px 高、focus 蓝边）；发送后
  assistant 气泡先出"思考中"加载态，/api/qa/ask 返回后替换；
- 上下文：每次请求带 task_id（抽屉/页面当前选中合同）。

### E3 ReAct 可解释性渲染（ReActSteps + 气泡附件，★旗舰版紫色系）
- 每个 assistant 气泡下方渲染：
  ① citations 标签组（**旗舰版 citation-bar**：顶部虚线分隔、cit-tag
     蓝色标签 #eff6ff 底/#1d4ed8 字/#bfdbfe 边、条款号与法条同款；
     尾部 **token-meta** 等宽小字右对齐——耗时与 cost_estimate
     '本次消耗 ¥0.00xx · N 次工具调用'）；空数组不渲染；
  ② 「查看 AI 推理过程」折叠面板（**旗舰版 react-trace**：紫色系——
     边框 #ddd6ff/容器底 #faf5ff/头部条 #ede9fe #5b21b6 粗体/展开体
     display 切换）：按 steps 渲染 Thought（文本）→ Action（**紫色徽标
     #7c3aed 白字等宽**：search_statutes=法条检索/diff_template=模板
     比对/calc_exposure=敞口计算器/query_memory=部门记忆/finish=作答）
     → Observation（白底 #e9d5ff 边圆角小字，300 字截断可展开）；
- 前端 ReActSteps.vue 复用 QaChatView 与 QaDrawer 两处（旗舰版即"主
  页面 + 侧边抽屉共用样式"）。

### E4 Redline 气泡预览 + 台账一键回写（★旗舰版新增，T26/T28 落点）
- ReviewDetailView 左栏（ClauseViewer）增加 **「👀 预览 Word Redline
  原生批注气泡」toggle 开关**（旗舰版 toggleRedlineView，默认开启）：
  开启时原文段落的 quote 命中处旁浮出 **redline-bubble**（模拟 Word
  右侧 OOXML 批注气泡：白色卡片、头部【等级风险 · 规则名】+ 关闭角标、
  正文 message/建议/依据三段、连接线指向 quote 位置），数据源 = 当前
  任务 findings（本地渲染预览，与 T17 redline 下载产物视觉一致）；
- DashboardView「高优待确认合同台账」表行加「📝 一键 Redline 批注
  回写」快捷按钮（跳详情页或直接触发 /api/reports/:id/redline 下载）；
- 大盘图：跨部门多租户审查分布 + 人机提效对比（旗舰版 SVG 版式，
  数据源 GET /api/dashboard/stats 的 tenant_breakdown + efficiency）。

## 六、设计 tokens（★以旗舰版原型 :root 变量为准，1:1 提取）

- 主色 --blue: #2563eb（hover #1d4ed8、soft #eff6ff）；深底 --navy:
  #0f172a（顶栏徽标底/抽屉头/侧栏深色系 #1e293b）；辅助 --indigo #4f46e5
  / --purple #7c3aed（ReAct 专属紫色系：soft #f3e8ff、trace 容器 #faf5ff、
  头 #ede9fe、边 #ddd6ff）；
- 背景 --bg #f1f5f9、卡片 --card #fff、线 --line #e2e8f0、
  文本 --txt #0f172a / --txt-sec #475569 / --mut #64748b；
- 风险色：high=#dc2626(soft #fef2f2) / medium=#ea580c(soft #fff7ed) /
  low=#d97706(soft #fffbeb)；成功 --green #16a34a(soft #f0fdf4)；
- 圆角 --radius 12px、三级阴影 sm/md/lg（见旗舰版 :root）、正文
  13.5px/1.55、中文字体 PingFang SC/Microsoft YaHei 栈；
- 登录门：radial-gradient 深蓝径向背景（#1e3a8a→#0f172a→#020617）+
  480px 白色 20px 圆角卡片；
- 全局组件样式细节（toggle 开关 .tg、规则行 .rrow、chat 输入区、
  toast、modal）以旗舰版对应 CSS 类为还原标准，改写为 scoped CSS。

## 七、质量验收线（每卡通用）

1. `npm run build` 零 TS 错误零警告（vite build 含 vue-tsc 检查则一并过）；
2. `npm run dev` + uvicorn 8000 联调：本卡涉及页面手动联调清单全过；
3. 组件全部 `<script setup lang="ts">`；接口数据类型与 backend/schemas.py
   对齐（手写 interface，字段名逐一对应）；
4. 无硬编码假数据（空态用 el-empty + '暂无数据'）；
5. 中文注释与界面文案；零 console.log 残留；
6. 视觉对照演示 Demo：主色/卡片/布局密度一致即可，像素级不必强求。

## 八、T24~T28 拆卡一览（每卡验收线=第 七 节 + 卡内清单）

- T24（Day 11）：脚手架 + 布局壳 + 登录门真连后端 + 路由守卫 + 9 占位视图；
- T25（Day 12）：DashboardView（四卡+提效图表）+ TasksView（表格/搜索/
  新建弹窗/队列刷新）；
- T26（Day 13）：ReviewDetailView（FlowStepper SSE + ClauseViewer +
  RiskCard + ★QaDrawer 问答抽屉）——E1/E3 主战场；
- T27（Day 14）：QaChatView（★多轮对话+E2 Chips）+ RuleConfigView
  （4 滑块+主体城市+15 Toggle）；
- T28（Day 15）：ReportsView（三格式下载）+ RoadmapView + AuditLogView
  + 全局联调收尾。

# HANDOVER_V2 · 当前交接主文档

> 本文件是项目当前唯一主交接文档：先读这里，再按任务需要读 `INTERFACE.md`、
> `FRONTEND.md` 与相关源码。V1 历史见 `HANDOVER_V1_ARCHIVE.md`；V2 发版过程、
> 旧任务卡与踩坑档案见 `HANDOVER_V2_ARCHIVE.md`。

## 1. 当前基线

- 版本：**v2.0.26**
- 后端：**348 项 pytest 全绿**（含 V1.0 的 88 项零回归）
- 前端：`vue-tsc --noEmit && vite build` 零错误零警告
- 压测：15 份合成语料 15/15；PostgreSQL + Redis 三容器实测端到端约 1.5s，吞吐约 10 任务/秒
- 运行形态：app + PostgreSQL 16 + Redis 7，Docker 三容器，单端口 8000
- 模型：默认 demo，智谱 `glm-5.3-flash` 直连；prod 配置已预留
- 验收命令：

```powershell
.venv\Scripts\python -m pytest tests/ -q
cd frontend
npm run build
```

## 2. 项目定位

企业级 AI 合同风险审查系统。用户上传合同后，系统输出：

1. 风险等级与条款定位；
2. 原文逐字摘录；
3. 修改建议与法律依据；
4. 可下载的审查报告、Redline 批注副本、CSV 明细；
5. 基于当前合同的流式法务问答。

目标用户：没有专职法务或法务资源不足的中小企业，以及企业内部采购、销售、法务部门。当前生产形态是私有化三容器部署，数据与模型出口均可按客户环境替换。

## 3. 五层架构

```text
⑤ 应用层    Vue3 + TypeScript + Element Plus + ECharts
             登录 / 工作台 / 任务中心 / 审查详情 / 问答 / 规则 /
             报告 / 知识库 / 审计 / 路线图 / 改密 / embed 模式
④ 服务层    FastAPI + Pydantic + SSE
             bcrypt 登录、HMAC token、多租户、审计、
             Redis/进程内双模队列、静态托管 dist
③ 智能层    规则引擎 + LLM 语义审查 + ReAct 问答 + RAG
             四工具：法条检索 / 模板比对 / 敞口计算 / 部门记忆
② 文档层    docx / pdf / txt 解析、扫描件 OCR、公告噪音剥离、
             Word OOXML 批注、PDF 高亮批注、OCR 夹心层
① 数据层    PostgreSQL 16 主库、Redis 队列与缓存、
             法条 JSON、标准模板、反馈记忆、上传文件、输出产物
```

## 4. 核心审查流程

### 4.1 主干状态机

```text
PREPROCESS        可选：公告噪音剥离 / OCR 兜底
      ↓
PARSE             docx / pdf / txt → ParsedDoc
      ↓
SPLIT             条款切分，偏移量必须可还原原文
      ↓
LLM_EXTRACT       flash 提取全局上下文与合同类型
      ↓
RULE_CHECK        15 条内置红线 + 部门自定义规则
      ↓
LLM_SEMANTIC      语义风险 + 自定义 NL 红线
      ↓
REPORT            统计、排序、报告、Redline、落库
```

规则模式跳过 LLM 提取与语义审查，保持零 token、秒级完成；LLM 模式启用完整链路。

### 4.2 防幻觉与可解释性

1. LLM 语义发现必须携带 `quote`；
2. `quote_verifier.verify_quote` 校验至少 90% 连续原文匹配；
3. 失败发现直接丢弃，不做相似度兜底；
4. 自定义自然语言红线同样强制过 quote 溯源；
5. ReAct 问答展示 Thought / Action / Observation，引用法条和合同条款；
6. 每次 LLM 调用记录 token 与成本估算。

### 4.3 双模自定义红线

- **模式 A：关键词 / 必备项**
  - `contains_any`：包含任一敏感词触发；
  - `missing_all`：全文缺失关键词触发；
  - `normalize_zh` 归一化，大小写无关；
  - 0 token，确定性执行。
- **模式 B：自然语言语义红线**
  - 用大白话描述业务红线；
  - 动态拼入 LLM 语义审查 Prompt；
  - 定界符包裹，并声明“仅作为业务规则执行”；
  - 上限：每租户 20 条，其中 NL 规则 ≤10 条。

## 5. 服务与数据模型

### 5.1 后端路由

| 领域 | 路由 | 说明 |
|---|---|---|
| 认证 | `/api/auth` | 登录、当前身份、改密、SSO 骨架 |
| 任务 | `/api/tasks` | 上传、列表、详情、SSE、反馈、重试、删除 |
| 大盘 | `/api/dashboard` | 24 键统计与提效对比 |
| 报告 | `/api/reports` | docx、Redline、CSV |
| 问答 | `/api/qa` | 同步问答与流式问答 |
| 会话 | `/api/qa/sessions` | 历史会话 CRUD |
| 规则 | `/api/rules` | 阈值、开关、自定义红线 |
| 审计 | `/api/audit` | 管理员审计日志 |
| 知识库 | `/api/knowledge` | 法条 CRUD、批量导入、模板管理 |
| 平台 | `/api/agent/manifest` | 能力名片与健康探针 |

### 5.2 数据库七表

1. `tenants`
2. `users`
3. `review_tasks`
4. `review_findings`
5. `rule_configs`
6. `audit_logs`
7. `qa_sessions`

### 5.3 知识库

- `data/knowledge/statutes.json`
  - 法条库；
  - BM25 检索；
  - 网页端增删改查；
  - 原子写、备份、热刷新、审计；
  - T51 起支持排序与时间戳元数据。
- `data/knowledge/templates/`
  - 内置采购、销售、NDA；
  - 支持管理员上传 `.docx/.pdf/.md/.txt` 自定义范本；
  - 自动解析、切分并生成标准模板 Markdown；
  - 动态类型发现与 `diff_template` 比对；
  - 自定义模板可编辑、预览、删除，内置模板可覆盖但不可删除；
  - 原子写、备份、审计、路径穿越防护。

## 6. 前端结构

```text
frontend/src
├── api          http、SSE、类型化 API
├── stores       auth、app
├── router       登录守卫、admin 守卫、embed / SSO 处理
├── views
│   ├── LoginView
│   ├── DashboardView
│   ├── TasksView
│   ├── ReviewDetailView
│   ├── QaChatView
│   ├── RuleConfigView
│   ├── ReportsView
│   ├── KnowledgeView
│   ├── RoadmapView
│   ├── AuditLogView
│   └── ChangePasswordView
└── components   FlowStepper、ClauseViewer、RiskCard、
                 QaDrawer、QaMessageList、ReActSteps
```

工程约束：Vue3 `<script setup lang="ts">`、Element Plus 深路径按需引入、SSE 使用 fetch/ReadableStream、构建产物由 FastAPI 托管。

## 7. 关键运行入口

```bash
# 后端
.venv/Scripts/python -m uvicorn backend.main:app --port 8000

# 前端开发
cd frontend
npm run dev

# 前端构建
cd frontend
npm run build

# 容器
docker compose up --build -d

# 迁移 SQLite 到 PostgreSQL
python scripts/migrate_sqlite_to_pg.py

# 重置密码
python scripts/reset_password.py

# 清空业务台账
python scripts/reset_ledger.py

# SSO 测试 URL
python scripts/gen_sso_url.py

# 切换演示/生产双模开关（改 .env 后执行，严禁仅 restart）
docker compose up -d --force-recreate app
```

生产环境必须：

1. 修改 specialist / admin 演示密码；
2. 设置独立 `AUTH_SECRET`；
3. 按需设置 `SSO_SECRET`；
4. 使用 PostgreSQL；
5. Redis 队列与缓存按并发需要启用；
6. 反向代理关闭 SSE 缓冲；
7. 关闭演示态：`.env` 设 `SHOW_DEMO_LOGIN=0` 与 `SHOW_ROADMAP=0` 后
   `docker compose up -d --force-recreate app`（登录页无演示卡片、
   /roadmap 拦截、bundle 零明文密码）。

## 8. 任务卡存档（T40~T58 已全部落地 · 无在途开发卡，仅余 T43 等外部条件）

### T58 · 审查详情合同快速切换与深度工具预算（✅ 已落地 2026-10-27，v2.0.26 发版，Codex 实现）

> 背景：max 档此前工具步数为 3，四大工具无法在一次回答中全部接力；审查详情页换合同必须返回任务中心，批量复核动线较长。

> 改动：① `core/react_agent.py` 深度档步数 max 3→4，low/high 保持 2/3，并同步注释；② `QaChatView.vue` 页头文案改为“工具步数随档位 ⚡2/⚖️3/🧠4”；③ `ReviewDetailView.vue` 顶部新增已完成合同快速切换下拉：非管理员按当前租户过滤，admin 可见全部门，切换后 `router.replace('/tasks/:id')` 并复用既有详情加载 watch；④ `backend/version.py` 与 `frontend/package.json` 对齐 2.0.26；⑤ 新增 `tests/test_t58_tool_budget.py` 覆盖四工具接力、档位映射、租户过滤与详情 404。

> 验收：348 项 pytest（345+3 T58）+ 前端 build 零错误。

### T57 · 双版本合同比对审查与谈判轮次防暗改引擎（✅ 已落地 2026-10-26，v2.0.25 发版；规划=Gemini，实现=Antigravity）

> 验收：**345 项 pytest 全绿**（336+9 T57）+ build 零错误 + 真实语料冒烟通过
> （插入顺延零误报洪水 / 暗改雷达命中 / 新增条款期限口径捕获）。架构侧验收
> 修正 6 处（历史最高）：diff.py 幽灵依赖 get_current_user（不存在，致 15
> 测试模块收集失败）→ get_optional_user+显式 401；前端幽灵方法
> qaApi.rewriteClause → post 助手直调；appStore.currentTenantId →
> authStore.tenantId；测试 fixture reset_worker 误传参 → TaskWorker 直构；
> Finding 字段名 risk_level/reason → severity/message（凭记忆猜字段的
> 铁律案例再+1）；登录响应键 access_token → token。

> 工作流：Gemini 出规划 → 架构侧评审补强 → Antigravity 实现 → 架构侧验收。
> 核心：新建 core/contract_diff.py 纯确定性条款对齐引擎（0 Token）+
> 5 类暗改雷达 + POST /api/diff/compare（双源输入/租户校验/临时文件
> 即用即毁）+ POST /api/diff/assess（变更条款 AI 利弊评估，flash 档）+
> ContractDiffView 前端（/diff 路由 + 态势仪表盘 + 双栏红绿对照）。
> 架构侧评审要点（实现方必须遵守）：① **Stage 0 序列级骨架对齐优先**——
> 先以条款为 token 跑序列级 opcodes 定块框架，块内再做相似度细配对，
> 严禁无位置约束的全局贪心（防模板化条款远距离误配）；② **Stage 3.5
> 跨块移位双阈值回收**（Gemini 实验实锤骨架对齐与跨位置重排存在死锁）：
> 块内配对 0.42 / 跨块仅限 delete↔insert 剩余项且 ≥0.75 或正文全等，
> 兼顾测试②跨位置重排与测试⑤防模板化误配；③ risk_delta 匹配键 =
> 规则ID + 条款对齐集合映射 dict[v1, set[v2]]（一对多兼容拆合，键建议
> 用序列索引防条款号重复，严禁直接比条款号）；④ `首部`块为一等公民
> 参与对齐与暗改雷达；⑤ 阈值为常量并测"模板化条款不误配"；⑥ 解析必须
> 走 parse_document 单一入口（获得 .ocr.txt 缓存）；⑦ 首版差异导出=
> 前端本地 CSV，docx 差异报告不做；⑧ assess 也写审计；⑨ 测试 ≥9 项
> （含模板化不误配/顺延不假阳性/首部暗改/雷达逐类断言）。已知取舍：
> 跨块移位+大幅重写（相似度 0.42~0.75 灰区）降级为"删除+新增"呈现。
> 验收：336 零回归 + 新增测试 + build 零错误 + 真实语料冒烟 + 用户实测。

### T56 · 审计日志 CSV 导出 + 报告中心批量打包 ZIP（✅ 已落地 2026-10-26，v2.0.23 发版，Antigravity 实现）

> 验收：**335 项 pytest 全绿**（331+4 T56）+ build 零错误；四条硬约束全过；
> 筛选维度实现方自选：既有 3 维 + date_from/date_to（闭区间兼容两种格式）；
> 架构侧验收修 1 处：test_t53 版本断言钉死字面量→改纯统一性断言。

> 目标：① AuditLogView 加「⬇ 导出 CSV」（带当前筛选，Excel 直开不乱码）；
> ② ReportsView 加批量勾选 + 打包下载 ZIP。
> 改动 6 文件：① backend/routers/audit.py 新增 `GET /api/audit/export.csv`
> （管理员守卫照既有；筛选以 /logs 既有 query 参数为基准，实现方可适度
> 扩展日期范围等维度，度自行把握；列与列表页字段一致；**utf-8-sig 带
> BOM** 保 Excel；公式注入防护（=+-@ 开头单元格前置制表符）；文件名
> 带时间戳）；② backend/routers/reports.py 新增
> `POST /api/reports/export-zip`（body={task_ids: list[int]}，逐个校验
> 租户归属+文件存在性，缺失跳过；数量上限 50 超限 422；zipfile 标准库
> 零新依赖，中文文件名 UTF-8 flag）；③ AuditLogView.vue 导出按钮；
> ④ ReportsView.vue 勾选列 + 打包按钮；⑤ frontend/src/api/index.ts 两个
> blob 下载方法；⑥ tests ≥4 项离线（403 非管理员/CSV 筛选与 BOM/
> ZIP 正常打包/越权或缺失 task_id 处理+数量超限 422）。
> 红线：既有端点与响应键零改动；外键从 token 解析；stdlib only（csv/
> zipfile），零新增依赖。
> 验收：331 零回归 + 新增测试 + build 零错误 + 用户实测 Excel 打开
> 中文不乱码、ZIP 解压文件完整可打开。

### T55 · 风险卡片 AI 一键重写示范条款（✅ 已落地 2026-10-26，v2.0.22 发版，Antigravity 实现）

> 验收：**331 项 pytest 全绿**（327+4 T55）+ build 零错误；五条硬约束全过；
> 架构侧验收修 1 处 TS 空值（quote 类型收窄）；version.py 漂移顺带修正（2.0.20→2.0.22）。

> 目标：审查详情页 RiskCard 新增「✨ 生成修订条文」按钮——结合原条款 +
> 修改建议 + 我方主体（`our_side` 字段，models.py:118），调 LLM 生成一段
> 可一键复制替换的完整示范条款，红绿对照展示。
> 改动 4 文件：① backend/routers/qa.py 新增 `POST /api/qa/rewrite-clause`
> （登录守卫；body={clause_no,rule_name,suggestion,clause_text,our_side?,
> task_id?}，长度防线 clause_text≤8000 字符超限 422；`get_llm_client()`
> 与问答同链路同配置，固定 system prompt 输出严格 JSON
> {rewritten_clause, explanation}，空答案自动重试一次；审计
> action='rewrite_clause'；LLM 失败 502 人话报错）；② RiskCard.vue 加
> 按钮 emit('rewrite-clause')；③ ReviewDetailView.vue 处理调用 +
> el-dialog 红绿对照（原文删除线/修订绿色）+ explanation + 一键复制
> （clipboard API 降级 execCommand），**禁止新增 npm 依赖**；
> ④ tests/test_backend_api.py 末尾追加 ≥3 项离线测试（401/正常 mock
> 解析/空答案重试或失败 502），LLM mock 照 L414 fake_llm 模式。
> 红线：既有签名与响应键零改动；外键从 token 解析；LLM 结果不落业务表。
> 验收：327 零回归 + 新增测试 + build 零错误 + 用户实测生成质量与复制。

### T54 · 上线交付清理与演示/生产双模开关（✅ 已落地 2026-10-26，v2.0.21 发版，Gemini 实现）

> 验收：**327 项 pytest 全绿**（321+6 T54）+ build 零错误；五条硬约束全过
> （响应键零改动 / force-recreate 文案写死 / 前端源码明文密码 grep 零残留 /
> 请求失败兜底全 true / 守卫顺序不变）；ClauseViewer 摘录截断修复超预期
> （三段式整句截断 + 显式省略号 + rawQuote 兜底保高亮）。以下规格原文存档：

> 背景：上公司平台前必须清理"演示态泄漏"——登录页明文账号密码卡片
> （specialist/123456、admin/admin123）与内部排期页 /roadmap。采用
> 运行期开关（非物理删码）：演示环境一键全开、生产 .env 一行全关、
> 零镜像重建切换。Codex 补两关键修正：① `docker compose restart app`
> 不会重读 .env——切换命令必须 `up -d --force-recreate app`；② 前端
> 硬编码账号即使隐藏 UI 仍留 JS bundle（DevTools 可搜明文密码）——
> 演示账号改由后端运行期下发。端点设计架构侧裁定：**合并为一个
> GET /api/config/ui**（不拆两接口、不塞 health/manifest）。

**改动文件**：

- `backend/main.py`：新增公开端点 `GET /api/config/ui`（无需登录），
  返回 `{"show_demo_login": bool, "show_roadmap": bool,
  "demo_accounts": [...]}`——前两项读环境变量
  `SHOW_DEMO_LOGIN`/`SHOW_ROADMAP`（缺省 true，保证既有测试与本地
  演示零破坏）；`demo_accounts` 仅在 show_demo_login=true 时返回
  账号卡片数据（specialist/admin），false 时返回 `[]`——生产 JS
  bundle 不再含明文密码；
- `frontend/src/components/ClauseViewer.vue`：审查详情页摘录展示
  截断观感修复——真实-01 实测发现摘录窗口尾部截在"3、诉"半句处
  （数据层已复现验证：切分边界准确，该句属于第十二条第 3 款，溯源
  与批注定位全部正确，纯 UI 瑕疵）。改为尾部截断显式加"…"省略号
  或按整句边界截断，避免观感上像切错了条款；
- `frontend/src/stores/app.ts`：appStore 新增 `uiFlags` 状态 +
  启动时拉取 `/api/config/ui`（请求失败兜底全 true，不阻塞登录）；
- `frontend/src/views/LoginView.vue`：移除硬编码 `DEMO_ACCOUNTS`，
  演示卡片改按 `show_demo_login` 渲染接口下发数据；用户名
  placeholder 动态切换（关闭时改通用文案）；
- `frontend/src/App.vue`：侧栏「🚀 能力路线与架构」菜单按
  `show_roadmap` 显隐；
- `frontend/src/router/index.ts`：守卫拦截 `/roadmap`——
  show_roadmap=false 时重定向 /dashboard；uiFlags 未加载完成时按
  默认 true 放行（本地配置接口毫秒级返回，无感知）；
- `.env.example` + `docker-compose.yml`：注入
  `SHOW_DEMO_LOGIN`/`SHOW_ROADMAP`（compose 白名单遗漏即 T50 教训）；
- 新建 `tests/test_ui_config_t54.py`。

**架构侧硬约束**：

1. 既有响应键零改动（manifest/health 不动，语义分离）；
2. 切换命令文档写死 `docker compose up -d --force-recreate app`
   （严禁写 restart——restart 不重读 .env）；
3. 演示账号数据禁止再出现于任何前端源码（bundle 泄漏面清零）；
4. 配置接口请求失败必须兜底全 true，不得阻塞登录主链路；
5. 路由守卫不改既有登录态判断顺序（仅新增 /roadmap 分支）。

**验收线**：321 零回归 + ≥5 项测试（默认 true/true；SHOW_DEMO_LOGIN=0
→ false 且 demo_accounts=[]；SHOW_ROADMAP=0 → false；未登录可访问
config/ui；开启时 demo_accounts 非空对齐既有演示账号）+ build 零错误
+ 手动四连（关开关后登录页无卡片/侧栏无路线/直访 /roadmap 被重定向/
生产 bundle 搜不到 123456 与 admin123）+ ClauseViewer 摘录尾部不再
出现半句截断观感（真实-01 详情页复查）。

**规模**：半天；**前置**：无。

### T52 · 标准合同模板自定义上传与动态类型扩展（✅ 已落地 2026-10-23，v2.0.19 发版）

> 状态：Gemini 实现 + 架构侧验收合入。验收中修正一处（normalize_contract_type
> 的 `len > 2` 剥离条件导致 `'合同'` 未归一化为空而绕过 422——改为无条件剥离，
> 空串由下游校验拒绝）；另按 Gemini 风险上报微调 `core/tools.py` 的
> diff_template 参数描述（放开类型枚举措辞，引导 LLM 对自定义模板也积极调用）。
> 315 项全绿（310 + 5 T52）+ 前端 build 零错误。以下规格原文存档：

**验收风险闭环记录**：

1. `core/tools.py` 中 `diff_template.contract_type` 描述已放开为
   “如采购 / 销售 / NDA / 租赁等，自定义类型模板同样支持比对”，避免 LLM
   因静态枚举文案而少调自定义模板比对；
2. 无“第X条”编号的纯段落范本会由 `_build_standard_template_markdown`
   自动补齐 `# 第X条` 标准头，保证后续解析与比对不失效，这是设计内兜底；
3. SSO 老用户再次登录时不覆盖本地 `role` / `tenant_id`，防止平台参数意外
   篡改本地管理员或部门归属；若未来公司平台明确要求强制同步，再按协议
   增加白名单式属性更新；
4. 前端 `applySsoToken` 只做 token 结构与 exp 的快速校验，用于毫秒级路由
   跳转；签名合法性由服务端 HMAC 强校验与后续 API 401 拦截闭环。

**目标**：管理员上传 `.docx/.pdf/.md/.txt` 公司范本，自动解析、切分条款并生成标准模板 Markdown；动态发现任意新增模板类型；自定义模板可编辑、预览、删除；内置采购、销售、NDA 三套模板可覆盖但不可删除。

**改动文件**：

- `core/rag.py`
  - 动态扫描 `data/knowledge/templates/*.md`
  - type 归一化匹配，例如“采购合同”归一为“采购”
  - 未匹配模板时沿用现有降级路径，不破坏 ReAct
- `backend/routers/knowledge.py`
  - 新增 `POST /api/knowledge/templates/upload`
  - 新增 `DELETE /api/knowledge/templates/{key}`
  - `list_templates` 改为目录动态扫描
- `frontend/src/api/types.ts`
  - `TemplateMetaItem` 增加 `is_builtin`
- `frontend/src/views/KnowledgeView.vue`
  - 上传弹窗、删除按钮、内置模板保护展示
- `tests/test_knowledge_t52.py`

**后端规格**：

1. 上传端点：
   - 管理员守卫；
   - multipart 文件 + 表单字段 `type`；
   - 文件大小上限 5MB，超限 422；
   - 写入临时文件后复用 `parser.parse_document` 提取全文；
   - 复用 `splitter.split_clauses` 切分条款；
   - 生成标准 Markdown，例如每条 `# 第X条`；
   - 原子写入 `templates/标准{type}合同.md`；
   - 写前备份；
   - 审计 `action='knowledge_update'`；
   - 返回条款数、总字数、前 3 条预览。
2. 删除端点：
   - 管理员守卫；
   - 删除前备份；
   - 内置三套返回 422；
   - 自定义模板删除后，diff 相关能力按现有逻辑降级或不再发现该模板。
3. 动态发现：
   - 扫描 `templates/*.md`；
   - type 匹配前先 strip，再剥离尾部“合同”二字；
   - 使用精确匹配，不做宽松包含匹配。

**架构约束**：

1. `type` 清洗防路径穿越：仅允许中英文、数字、连字符；长度 ≤32；禁止 `/ \ ..` 等路径字符；非法值 422；
2. 文件名只能由后端拼接，前端传入值不得直接拼路径；
3. `TEMPLATE_MAPPING` 保留为内置集合定义，不再作为目录索引；
4. 内置模板可覆盖、不可删除；
5. 上传解析在请求内同步执行，前端必须显示 loading，并提示 PDF / 扫描件可能较慢；
6. 上传不进 worker 队列；
7. 既有函数签名与响应键零改动；
8. 保留管理员守卫、原子写、备份、热刷新链路；
9. diff 遇到未匹配模板必须优雅降级，不得抛异常中断 ReAct。

**验收线**：

- 310 项当时零回归（T52 合入后当前验收线为 315 项零回归）；
- 新增 ≥4 项测试：
  - Markdown / docx 上传转换成功与统计；
  - 非法 type 路径穿越 422；
  - 内置模板删除 422、自定义模板可删；
  - type 归一化匹配与删除后 diff 降级；
- 前端 build 零错误；
- 手动上传真实 docx 范本，问答中能引用新模板。

### T53 · 生产级安全加固、平台探针与运维基础（✅ 已落地 2026-10-23，v2.0.20 发版，架构侧直做）

> 三方评审（Codex 评估 + Gemini 裁剪 + 架构侧 4 条修正）收敛为单卡，12 项规格
> 全部落地：① backend/version.py 单一版本源（终结 2.0.0/2.0.17 漂移）；
> ② /api/health/ready 就绪探针（DB SELECT 1 + Redis/in_memory + 知识库可读，
> 不查 LLM 网关，异常 503 不泄密；compose healthcheck 已切换）；
> ③ X-Request-ID（正则校验透传/UUID 生成，覆盖普通+SSE）+ 现代安全头
> （nosniff/Referrer-Policy/Permissions-Policy/FRAME_ANCESTORS 驱动 CSP）；
> ④ ENABLE_API_DOCS 显式开关（DEBUG=0 兜底）关 docs/redoc/openapi 并联动    
> manifest；⑤ PG 端口绑 127.0.0.1 + 账密 ${VAR:-默认} 变量化（initdb 陷阱
> 已注记 .env.example）；⑥ 登录防爆破（连续 5 败锁 5 分钟 429，成功清零，
> 用户不存在不计入，Redis/内存双模 + reset_login_throttle 测试隔离）；
> ⑦ AUTH_SECRET 显式默认值生产阻断强化；⑧ scripts/maintenance.py
> （纯 ASCII、--days 显式才删、孤儿文件判定、pg_dump 禁拷 pgdata）。
> 验收：**321 项 pytest 全绿**（315+6 T53）+ compose config 通过。
> 范本资产：标准服务合同.md 已单独 commit 入库（实测删除后被 backup 自动
> 兜住，从备份恢复——T52 删除保护链路顺带实测通过）。

> **当前在途**：无（T53 已落地）。仅剩 T43 等平台支持（见下）。

### T43 · 公司 MaaS 切换

**状态**：链路与正式 token 已就绪，当前阻塞为公司网关不透传 `reasoning_effort`。

**待平台支持后**：

1. 实测 low / high / max 三档；
2. 更新 `config/models.yaml`；
3. 将 `default_env` 切到 prod；
4. 跑一次 LLM 审查全链路。

在此之前维持智谱直连 demo，不切换公司网关。

## 9. 质量与性能基线

### 9.1 V1 核心实测

- 15 份盲测语料：规则召回 27/27 = 100%，误报 0；
- 真实合同盲测：人工复核有效率 94.8%，AI 语义层误报率 2.3%；
- 单份成本：约 0.0107 元，远低于 0.15 元 KPI。

### 9.2 V2 当前基线

- 后端 348 项 pytest；
- V1.0 88 项零回归；
- 15 份语料并发压测 15/15；
- 三容器端到端约 1.5s；
- OCR 扫描件真实-01 实测 1 高 2 中；
- 扫描件 Redline 实测 3 处 Highlight 命中；
- 知识库热管理手动实测：新增法条后问答立即引用；
- 模板自定义上传（T52）：上传→解析切分→生成标准模板→diff 可比对→
  内置保护/路径穿越 422 全部由测试覆盖。

## 10. 工程红线

1. 后端第一验收线：**348 项 pytest 零回归**；
2. 前端必须通过 `vue-tsc --noEmit && vite build`；
3. 既有函数签名与数据类不得修改，契约以 `INTERFACE.md` 为准；
4. 有外键或租户语义的字段不信任前端传参，服务端从 Bearer token 解析；
5. 后端测试必须用独立 SQLite tmp 库，严禁污染生产库；
6. 容器运行期间严禁宿主机直写数据库，数据操作走 API；
7. PowerShell 5.1 不支持 `&&`，命令拆行；
8. 系统代理开启时可能劫持本机请求，联调前关闭代理或设置 `NO_PROXY`；
9. 面向用户控制台的清单和脚本保持纯 ASCII；
10. bat 脚本保持 CRLF，`if` 块内 echo 文本禁裸括号；
11. 测试写文件必须 `write_text(..., newline='\n')`；
12. Element Plus 使用深路径按需引入，禁止从根 barrel 导入；
13. 知识库写操作必须保留管理员守卫、原子写、备份、热刷新、审计链路；
14. 知识库存量数据严禁在启动时全量重写，时间戳只在对应条目下一次写操作时补齐；
15. 一卡一存档、一卡一 commit；
16. 严禁删除既有注释和文档行，除非任务卡明确要求。

## 11. 版本演进摘要

| 版本 | 日期 | 内容 |
|---|---|---|
| v1.0 | 2026-10-14 | CLI、规则+语义双引擎、quote 溯源、Word 报告、Streamlit 工作台 |
| v2.0.0 | 2026-10-18 | FastAPI、Vue3、多租户、审计、Redline、ReAct、RAG、容器化 |
| v2.0.10 | 2026-10-20 | bcrypt、AUTH_SECRET、改密接口 |
| v2.0.11 | 2026-10-21 | PostgreSQL 16 |
| v2.0.12 | 2026-10-21 | Redis 队列与缓存 |
| v2.0.13 | 2026-10-21 | 扫描件 Redline |
| v2.0.14 | 2026-10-22 | 改密前端界面 |
| v2.0.15 | 2026-10-22 | 双模自定义红线 |
| v2.0.16 | 2026-10-22 | 知识库热管理 |
| v2.0.17 | 2026-10-23 | 法条排序与时间戳 |
| v2.0.18 | 2026-10-23 | SSO、manifest、embed |
| v2.0.19 | 2026-10-23 | 模板自定义上传与动态类型（T52） |
| v2.0.20 | 2026-10-23 | 生产级安全加固与运维基础（T53） |
| v2.0.21 | 2026-10-26 | 演示/生产双模开关 + 摘录截断修复（T54） |
| v2.0.22 | 2026-10-26 | 风险卡片 AI 一键重写示范条款（T55） |
| v2.0.23 | 2026-10-26 | 审计 CSV 导出 + 报告批量 ZIP（T56） |
| v2.0.24 | 2026-10-26 | 全格式上传（图片 OCR）+ ZIP 三格式多选 + 界面适配 |
| v2.0.25 | 2026-10-26 | 双版本合同比对与防暗改引擎（T57） |
| v2.0.26 | 2026-10-27 | 审查详情合同快速切换 + 深度档四工具预算（T58） |

完整过程见 `HANDOVER_V2_ARCHIVE.md` 与 `docs/RELEASE-NOTES-v2.0.md`。

## 12. 文档分工

| 文档 | 职责 |
|---|---|
| `AGENTS.md` | AI Agent 接入总纲与十条铁律 |
| `HANDOVER_V2.md` | 当前版本、架构、待办、工程红线、当前基线 |
| `INTERFACE.md` | 函数签名与数据类契约 |
| `FRONTEND.md` | 前端工程约定 |
| `HANDOVER_V1_ARCHIVE.md` | V1 历史交接、V1 实测数据、V1 架构决策 |
| `HANDOVER_V2_ARCHIVE.md` | V2 规划、发版记录、旧任务卡、踩坑档案 |
| `docs/RELEASE-NOTES-v2.0.md` | 对外发布摘要 |
| `docs/客户演示脚本.md` | 演示动线与话术 |
| `docs/冷启动口令.md` | 多 AI 协作冷启动提示词 |

## 13. 历史查询规则

- 查当前状态：本文；
- 查签名：`INTERFACE.md`；
- 查 V1 历史：`HANDOVER_V1_ARCHIVE.md`；
- 查 V2 历史：`HANDOVER_V2_ARCHIVE.md`；
- 查完整历史：Git history。

两个归档文档只追加必要勘误，不再滚动维护当前状态。

# HANDOVER · 合同风险审查系统交接主文档

> 本文件是项目**唯一活主交接文档**：先读 [AGENTS.md](AGENTS.md) 与本文档，再按任务需要读 [INTERFACE.md](INTERFACE.md)、[FRONTEND.md](FRONTEND.md)、[docs/cards/](docs/cards/) 与相关源码。
>
> 历史详情归档在 `docs/archive/`（V1 实测：`HANDOVER_V1_ARCHIVE.md`；v2.0.1~v2.0.18：`HANDOVER_V2_ARCHIVE.md`；T52~T61：`HANDOVER_V2_TASK_ARCHIVE.md`；T62~T76：`HANDOVER_V2_T62_T76_ARCHIVE.md`），完整 Git 历史查 commit 链。

---

## 1. 当前基线

- **版本**：**v2.0.40**（已入库 T79 / T77 `150f6e2` / T78 `1d4a4b3` / T80 `c64682b` / v2.0.39 `3dae38a` / T81 `3e098df`+`3b9bf9b` / T82 `540fa05` / T83 `20fb57b` / T84 `02ee942` / T85 `53c7614` / 内网模型切换 `DeepSeek-V4.1-Flash-1017` `6d8374a`；本轮补齐法务问答「停止生成 + 重新生成」并统一升版至 `2.0.40`，待确认 commit 后打包上线）
- **后端**：**420 项 pytest 核心回归基线**（V1.0 核心 81 项零回归 + V2 全栈 339 项，含 T77 新增 4 项、T78 新增 4 项、T80 新增 6 项、T82 新增 1 组综合测试、T83 新增 4 项、T84 新增 4 项、T85 新增 4 项；V1 Streamlit `app.py` 与 `tests/test_app.py` 7 项已于 v2.0.38 移除）
  - 离线环境提示：`config/models.yaml` 当前 `default_env: prod`（需 `PRIVATE_API_KEY`），本机未设该密钥时实跑为 `415 passed` + 5 项既有环境配置检查（`test_gateway.py::test_default_env` 与 `test_react_agent.py::test_react_invalid_params_raise` 4 组）。
- **前端**：`npm --prefix frontend run build`（`vue-tsc --noEmit && vite build`）**1877 模块零错误零警告**
- **知识库**：**10 部法规 1788 条**（官方底表双账：民法典全文 1260 + 三部司法解释 129 + 专项单行法 399）；flk 2026 版在线一键同步已打通并完成首轮真同步（新增 1723 / 修订 23）
- **压测**：15 份合成语料 15/15；容器化部署实测端到端约 1.5s，吞吐约 10 任务/秒
- **运行形态**：Nginx 入口（对外 80，本机多项目并存设 `APP_PORT=8079`）+ `app` + `PostgreSQL 16` + `Redis 7`，Docker 四容器
- **模型网关**：`config/models.yaml` 当前 `default_env: prod`（内网私有化预留）；`demo` 为智谱 `glm-5.3-flash` 直连；支持网页端个人 OpenAI 兼容模型配置（T60/T74）
- **验收命令**：

```powershell
.venv\Scripts\python -m pytest tests/ -q
npm --prefix frontend run build
```

---

## 2. 项目定位

企业级 AI 合同风险审查系统。用户上传合同（Word / PDF / 图片 OCR / TXT）后，系统输出：

1. 风险等级与条款定位（支持合规 / 财务账 / 技术条款 / 销售+客户反馈四维筛选，及甲方 / 乙方 / 居间立场识别注入）；
2. 原文逐字摘录（强制 `quote_verifier` 校验）；
3. 修改建议（含 AI 一键重写示范条款）与法律依据（官方底表核验）；
4. 可下载的 Word 审查报告、Word OOXML / PDF 高亮 Redline 批注副本（含扫描件 OCR 夹心层）、CSV 明细与批量 ZIP；
5. 基于当前合同的流式 ReAct 法务问答（三档推理深度 + 历史会话持久化 + 答后 AI 追问推荐）。

目标用户：没有专职法务或法务资源不足的中小企业，以及企业内部采购、销售、商务、法务部门。当前生产形态是私有化四容器部署（Nginx 入口 + app + PostgreSQL 16 + Redis 7），数据与模型出口均可按客户环境替换，并支持按部门/业务线分权维护规则库与账号台账。

---

## 3. 五层架构

```text
⑤ 应用层    Vue3 + TypeScript + Element Plus + ECharts
             登录 / 工作台大盘 / 任务中心 / 审查详情 / 双版本比对 /
             法务问答 / 红线配置 / 报告中心 / 知识库 / 审计日志 /
             部门与账号管理(/users) / 个人改密 / 能力路线 / embed 模式
④ 服务层    FastAPI + Pydantic + SSE
             bcrypt 登录、HMAC token（含 token_version 即时吊销）、
             多部门隔离与三角色 RBAC、写操作审计、Redis/进程内双模队列、
             用户级模型 Key 加密存储、静态托管 frontend/dist
③ 智能层    23 条确定性规则引擎 + 受控 LLM 语义审查 + 双通道立场识别 +
             ReAct 问答四工具（法条检索 / 模板比对 / 敞口计算 / 部门记忆）+
             双版本条款对齐比对引擎 + 溯源防幻觉校验
② 文档层    docx / pdf / 图片 / txt 解析、公告噪音剥离、离线 RapidOCR、
             Word OOXML 批注（三段式瘦身）、PDF 高亮与扫描件 OCR 夹心层批注
① 数据层    PostgreSQL 16 主库（SQLite 开发回退，11 张表含 contract_projects/report_shares/diff_records/user_model_configs）、Redis 队列与缓存、
             官方底表与 10 部法规库、标准合同模板、部门反馈记忆、uploads/outputs
```

---

## 4. 核心审查流程与防幻觉机制

### 4.1 主干状态机

```text
PREPROCESS        可选：公告噪音剥离 / OCR 兜底
      ↓
PARSE             docx / pdf / 图片 / txt → ParsedDoc
      ↓
SPLIT             条款切分，偏移量必须可还原原文
      ↓
LLM_EXTRACT       flash 提取全局上下文、合同类型与我方立场
      ↓
RULE_CHECK        23 条内置红线 + 部门自定义规则（模式 A 关键词 / 模式 C 数值阈值）
      ↓
LLM_SEMANTIC      语义风险 + 部门自定义 NL 红线（模式 B）
      ↓
REPORT            四维归口、排序、Word 报告、Redline 批注、落库
```

规则模式（`mode=rules`）跳过 LLM 提取与语义审查，保持零 Token、秒级完成；LLM 模式启用完整链路，并支持节点边界协作式中断（`ReviewCancelled`）。

### 4.2 防幻觉与可解释性

1. LLM 语义发现与自定义 NL 红线必须携带 `quote`；
2. `quote_verifier.verify_quote` 校验至少 90% 连续原文匹配，失败直接丢弃；
3. 法条真伪核验（`core/statute_verifier.py`）基于官方底表逐字比对，LLM 零裁决权；
4. ReAct 问答展示 Thought / Action / Observation，引用法条和合同条款；
5. 每次 LLM 调用记录 Token 与成本估算；个人模型 Key 配置（T60/T74）异常或缺失时静默回退全局网关。

### 4.3 三模自定义红线与部门分权（T48 / T61 / T72 / T79）

- **模式 A：关键词 / 必备项**：`contains_any` / `missing_all` + `normalize_zh`，0 Token 确定性执行；
- **模式 B：自然语言语义红线**：大白话业务描述，定界符包裹注入 LLM Prompt 并声明仅作规则执行，强制过 `quote` 溯源；
- **模式 C：数值阈值红线**：锚点定位条款 + 内置模板/防 ReDoS 正则提取数值 + 四运算符比较（0 Token）；
- **无上限与分权红线**：三模式均**不设条数上限**（AGENTS 铁律 12）；`specialist` 仅可读本部门规则，`dept_admin` 仅可维护本部门规则，`admin` 统筹全部门，跨部门读写前置拦截返回 `403` 并经独立短事务写入 `rule_scope_violation` 审计；
- **反馈记忆联动**：`core/feedback.py` 支持同部门高相似度（`>=0.95`）幂等去重、反向动作覆盖，以及任务卡片「恢复显示」（`reset`）同步清除对应 `false_positive` 记忆。

---

## 5. 服务路由与数据模型

### 5.1 后端路由（10 组）

| 领域 | 路由 | 说明 |
|---|---|---|
| 认证与治理 | `/api/auth` | 登录、SSO 骨架、当前身份 `/me`、改密（同步换发新 `token`）、部门管理 `/tenants*`、账号管理 `/users*`（`token_version` 吊销与双护栏） |
| 任务 | `/api/tasks` | 上传、列表、详情、立场预识别 `resolve-stance`、SSE 进度、协作式中断 `cancel`、完成态重审 `recheck`、反馈、重试、删除 |
| 大盘 | `/api/dashboard` | 24 键统计与人机提效对比（支持跨部门汇总，非超管锁定本部门） |
| 报告与分享 | `/api/reports` / `/api/shares` | Word 审查报告 `.docx`、Redline 批注副本、CSV 明细（支持四维与立场导出）、批量 ZIP；T78 风险清单免登录受控只读分享短链（`/api/tasks/{id}/shares`、`/api/shares/{id}/revoke`、公开 `GET /api/shares/{token}`） |
| 问答 | `/api/qa` | 同步与流式 ReAct 问答、三档推理深度、答后追问推荐 |
| 会话 | `/api/qa/sessions` | 问答历史会话持久化与 CRUD |
| 规则 | `/api/rules` | 四阈值、我方主体/企业名/城市、内置规则开关、三模自定义红线（按部门三角色分权） |
| 双版本比对 | `/api/diff` | 合同变更前后四阶段对齐、5 类暗改雷达与 AI 利弊评估 |
| 知识库 | `/api/knowledge` | 法条与模板热管理、AI 切分解析、官方底表核验、flk 在线同步、离线法条包导入导出 |
| 模型与平台 | `/api/model-config` / `/api/audit` / `/api/config/ui` / `/api/agent/manifest` / `/api/health*` | 个人模型配置（加密落库/SSRF 校验/测试连接）、审计日志与 CSV 导出、UI 双模开关、平台名片与健康就绪探针 |

### 5.2 数据库九表

1. `tenants`（含 `is_active`、`updated_at`）
2. `users`（含 `role` 枚举 `specialist | dept_admin | admin`、`is_active`、`token_version`、`last_login_at`、`created_at`、`updated_at`）
3. `review_tasks`（含 `our_side`、`business_scene`、`stance_input`、`stance_parsed`）
4. `review_findings`
5. `rule_configs`（含 `our_company`、`disabled_rule_ids`、`custom_rules`）
6. `audit_logs`
7. `qa_sessions`
8. `user_model_configs`（`api_key_cipher` 加密落库）
9. `report_shares`（T78 风险清单只读分享记录：高熵 `token`、`selected_finding_ids`、`access_code_hash`、`expires_at`、`revoked`、`view_count`）

### 5.3 知识库与数据目录

- `data/knowledge/statutes.json`：10 部法规 1788 条，BM25 检索 + 网页端增删改查 + 原子写、备份与零停机热刷新；
- `data/knowledge/official/`：官方权威底表（`core/statute_verifier.py` 校验基准）；
- `data/knowledge/templates/`：内置采购/销售/NDA + 支持 `.docx/.pdf/.md/.txt` 自定义范本上传、动态发现、改名与删除。

---

## 6. 前端结构

```text
frontend/src
├── api          http(get/post/put/patch/del)、SSE、类型化 API 契约
├── stores       auth（动态 tenantsList/三角色 helper/token_version 同步）、app、qaChat、taskNotifications
├── router       登录守卫、公开分享页（/share/:token）免登录放行、admin 守卫（/audit /knowledge /users）、embed / SSO 处理
├── utils        domainClassifier、clipboard（HTTP/HTTPS 双兼容复制与话术组装）等前端辅助模块
├── views
│   ├── LoginView              账号密码登录（免手选部门）与条件化演示快捷填入
│   ├── ShareView              免登录受控只读风险分享页（/share/:token，提取码解锁/逐条复制）
│   ├── DashboardView          工作台大盘（仅 admin 可切全企业汇总）
│   ├── TasksView              审查任务中心（立场预识别/中断/重审/1280+ 无溢出）
│   ├── ReviewDetailView       审查详情工作台（SSE/批注预览/四维筛选/追问抽屉）
│   ├── DiffView               双版本合同比对与暗改雷达
│   ├── QaChatView             独立流式法务问答（KeepAlive 会话恢复）
│   ├── RuleConfigView         红线规则配置（dept_admin 锁本部门编辑，specialist 只读）
│   ├── ReportsView            报告交付中心与批量 ZIP 导出
│   ├── KnowledgeView          法条与标准模板库热管理（admin 专属）
│   ├── UsersManageView        部门 / 业务线管理与员工账号台账（/users，admin 专属）
│   ├── AuditLogView           合规审计日志与 CSV 导出（admin 专属）
│   ├── ChangePasswordView     修改当前账号密码（同步刷新本地 Token）
│   └── RoadmapView            能力演进路线（SHOW_ROADMAP=0 时隐藏并拦截）
└── components   FlowStepper、ClauseViewer、RiskCard、QaDrawer、QaMessageList、ReActSteps
```

工程约束：Vue 3 `<script setup lang="ts">`、Element Plus 深路径按需引入（禁止根 barrel 导入，`vite.config.ts` 维护 `EL_PLUS_PARENT_FALLBACK`）、SSE 使用 `fetch/ReadableStream`、构建产物 `frontend/dist` 由 FastAPI / Nginx 托管。

---

## 7. 关键运行入口与环境变量口径

### 7.1 常用命令

```bash
# 后端直启
.venv/Scripts/python -m uvicorn backend.main:app --port 8000

# 前端开发与生产构建
cd frontend && npm run dev
cd frontend && npm run build

# 容器编排（改 .env 后必须用 --force-recreate app，严禁仅 restart）
docker compose up --build -d
docker compose up -d --force-recreate app

# 运维脚本
python scripts/provision_trial_accounts.py   # 幂等创建商务部与 2 名商务试用账号并打印一次性随机密码
python scripts/reset_password.py             # 重置用户密码并自增 token_version 吊销旧会话
python scripts/migrate_sqlite_to_pg.py       # SQLite 迁移至 PostgreSQL 16
python scripts/reset_ledger.py               # 清空业务台账
python scripts/gen_sso_url.py                # 生成 SSO 签名跳转测试 URL
python scripts/stress_test.py                # 15 份语料 HTTP 并发压测（写入 docs/delivery/压测验收报告-V2.0.md）
```

### 7.2 环境变量口径（全部保留）

| 变量名 | 说明 |
|---|---|
| `ZHIPU_API_KEY` | 智谱开放平台 API Key（`demo` 环境默认直连模型网关） |
| `PRIVATE_API_KEY` | 企业内网私有化大模型网关 API Key（`prod` 环境使用） |
| `AUTH_SECRET` | HMAC 令牌与个人模型 Key 派生密钥（生产必设，缺省仅 `DEBUG=1` 允许回退） |
| `SSO_SECRET` | 公司智能体平台 SSO 免密跳转 HMAC 密钥（未设时 `/api/auth/sso` 返回 503） |
| `DATABASE_URL` | 主库连接串（默认本地 SQLite；生产 PostgreSQL 16：`postgresql+psycopg2://...`） |
| `REDIS_URL` | Redis 任务队列与统计缓存连接串（留空则安全回退进程内 `ThreadPoolExecutor`） |
| `ENABLE_API_DOCS` | `0` 时关闭 `/docs`、`/redoc` 与 `openapi.json`（生产建议关闭） |
| `SHOW_DEMO_LOGIN` | `0` 时隐藏登录页演示快捷卡片且接口不下发演示账号密码 |
| `SHOW_ROADMAP` | `0` 时隐藏 `/roadmap` 导航入口与路由拦截 |
| `SEED_DEMO_DATA` | `0` 时禁止自动补种演示合同任务与多余演示数据 |
| `APP_PORT` | Nginx 对外端口（服务器默认 `80`，本机多项目并存防冲突设 `8079`） |
| `POSTGRES_PORT` | PostgreSQL 宿主机回环映射端口（默认 `5432`，本机防冲突设 `15431`） |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` | PostgreSQL 容器初始化账密 |
| `FRAME_ANCESTORS` | iframe 内嵌 CSP `frame-ancestors` 允许来源白名单 |

### 7.3 生产环境必查清单

1. 修改或停用默认演示账号密码（`specialist` / `admin`），使用 `provision_trial_accounts.py` 或 `/users` 分发随机强口令；
2. 配置独立强密钥 `AUTH_SECRET`（及按需配置 `SSO_SECRET`）；
3. 使用 PostgreSQL 16 主库，并按并发需要开启 `REDIS_URL`；
4. 反向代理关闭 SSE 缓冲（`proxy_buffering off` / `proxy_cache off`）；
5. 正式交付与试用环境确认 `.env` 设置 `SHOW_DEMO_LOGIN=0`、`SHOW_ROADMAP=0`、`SEED_DEMO_DATA=0`、`ENABLE_API_DOCS=0` 并 `--force-recreate app`。

---

## 8. 当前待办（T43 / T77~T80）与任务卡索引

### 8.1 当前待办与阻塞项

- **⏳ T43 · 公司 MaaS 切换（当前阻塞）**：
  - **现状**：链路与正式 Token 口径已预留，当前阻塞点为**公司网关暂未透传 `reasoning_effort` 参数**（且本机离线验证环境未注入 `PRIVATE_API_KEY`）。
  - **待平台侧支持并放开后执行**：
    1. 实测 `low` / `high` / `max` 三档推理参数与耗时表现；
    2. 核对并更新 [config/models.yaml](config/models.yaml) 内网端点与模型列表；
    3. 全链路验证 `default_env: prod`（含补齐环境变量 `PRIVATE_API_KEY`）跑通一次完整 LLM 审查与问答。
- **📋 2026-12 演示会迭代任务卡进度（保持在 `docs/cards/`）**：
  - [T77 · Word 批注底纹高亮与修订模式兼容](docs/cards/T77-Word批注底纹高亮与修订模式兼容卡.md)（已入库 `150f6e2`，待 Office/WPS 实机复验后定版）
  - [T78 · Web 风险清单一键分享给销售售前](docs/cards/T78-Web风险清单一键分享给销售售前卡.md)（已实机验收并入库 `1d4a4b3`）
  - [T80 · 合同主任务多版本迭代与最终版标记](docs/cards/T80-合同主任务多版本迭代与最终版标记卡.md)（核心功能已入库 `c64682b`；v2.0.39 `recheck` 原地重审已入库 `3dae38a`）
  - [T81 · 左侧菜单固定与浅色三色主题及模型配置入口](docs/cards/T81-左侧菜单固定与浅色三色主题及模型配置入口卡.md)（已入库 `3e098df`，补回经典深海蓝默认主题与 `<Setting />` 图标已入库 `3b9bf9b`）
  - [T82 · 法务问答多轮上下文记忆](docs/cards/T82-法务问答多轮上下文记忆卡.md)（已入库 `540fa05`，待内网 `GLM-5.2-Inner` 恢复后补跑真实连续追问复验）
  - [T83 · 双版本比对历史记录留存与回看](docs/cards/T83-双版本比对历史记录留存与回看卡.md)（已入库 `20fb57b`）
  - [T84 · 自定义模型计价](docs/cards/T84-自定义模型计价卡.md)（已入库 `02ee942`，含 11 表迁移补齐；计价口径已升级为元 / 百万 Tokens）
  - [T85 · 法务问答上传补充附件](docs/cards/T85-法务问答上传补充附件卡.md)（已入库 `53c7614`，含魔数双重校验与抽屉新对话清空补齐）

### 8.2 已落地任务卡索引（详稿均已归档，按需查阅）

| 范围 | 核心成果摘要 | 归档 / 卡位置 |
|---|---|---|
| V1.0（W1~W4） | CLI、规则+语义双引擎、`quote` 溯源、Word 报告、盲测 94.8% 有效率（V1 核心 81 项单测） | [HANDOVER_V1_ARCHIVE.md](docs/archive/HANDOVER_V1_ARCHIVE.md) |
| V2.0.0~v2.0.18（T14~T51） | FastAPI + Vue3 全栈、ReAct 四工具、Redline Word/PDF、OCR、bcrypt、PG16、Redis、自定义红线 A/B、知识库热管理、SSO/embed | [HANDOVER_V2_ARCHIVE.md](docs/archive/HANDOVER_V2_ARCHIVE.md) |
| v2.0.19~v2.0.29（T52~T61） | 自定义模板上传与动态类型、安全加固与运维工具、双模开关、AI 示范重写、审计导出/批量 ZIP、双版本比对、详情快速切换、UI 收口、个人模型配置、数值阈值红线 C | [HANDOVER_V2_TASK_ARCHIVE.md](docs/archive/HANDOVER_V2_TASK_ARCHIVE.md) |
| v2.0.29~v2.0.37（T62~T76） | Nginx 四容器入口、法条智能校验与 flk 2026 在线全量同步（10 部 1788 条）、KeepAlive 问答防丢、规则 v1.1/v1.2（23 条）、批量模板与改名、任务删前清 `qa_sessions`、四维筛选与立场/场景注入及口语识别、自定义规则全模去上限、批注三段瘦身、个人 Key 全链路透传、任务协作式中断与通知中心、表格 1280+ 防溢出与完成态重审 `recheck` | [HANDOVER_V2_T62_T76_ARCHIVE.md](docs/archive/HANDOVER_V2_T62_T76_ARCHIVE.md) |
| v2.0.38（T79 + 收口） | 部门/业务线管理、三角色分权（`specialist`/`dept_admin`/`admin`）、`token_version` 吊销、反馈同部门去重与 `reset` 联动、纯 ASCII 商务试用开通脚本 `provision_trial_accounts.py`；彻底下线 V1 Streamlit（移除 `app.py`/`test_app.py`/`CLAUDE.md` 与 `streamlit` 依赖）并完成文档结构统一 | [T79 任务卡](docs/cards/T79-部门管理与测试账号开通及业务线规则分权卡.md) |
| **v2.0.39（已入库）** | **T77 / T78 / T80 后续收口 + T81~T85**：`recheck` 原地重审（`3dae38a`）、T81 固定侧栏+四套主题（默认深海蓝）与模型配置入口（`3e098df`+`3b9bf9b`）、T82 法务问答多轮上下文记忆（`540fa05`）、T83 双版本比对历史记录留存与回看（`20fb57b`）、T84 自定义模型计价（`02ee942`） & T85 法务问答补充附件（`53c7614`） | [T80](docs/cards/T80-合同主任务多版本迭代与最终版标记卡.md) / [T81](docs/cards/T81-左侧菜单固定与浅色三色主题及模型配置入口卡.md) / [T82](docs/cards/T82-法务问答多轮上下文记忆卡.md) / [T83](docs/cards/T83-双版本比对历史记录留存与回看卡.md) / [T84](docs/cards/T84-自定义模型计价卡.md) / [T85](docs/cards/T85-法务问答上传补充附件卡.md) |
| **v2.0.40（待 commit）** | **内网模型切换 + 法务问答「停止生成 + 重新生成」**：`GLM-5.2-Inner` 下架换为 `DeepSeek-V4.1-Flash-1017`（`6d8374a`）；问答主界面与抽屉补齐同步降级可取消的「停止生成」（部分文本保留追加`（已中断生成）`、空文本置 `isError=true` 防污染记忆）与原地重置复用气泡的「重新生成」（含当场附件原文内存复用与历史元信息提示） | `backend/version.py` / `frontend/src/api/index.ts` / `QaMessageList.vue` / `QaChatView.vue` / `QaDrawer.vue` |

---

## 9. 质量与性能基线

### 9.1 V1 核心实测

- 15 份盲测语料：规则召回 27/27 = 100%，误报 0；
- 真实合同盲测：人工复核有效率 94.8%，AI 语义层误报率 2.3%（明细见 [真实合同盲测复核清单](docs/archive/真实合同盲测复核清单.md) 与 [三板斧验收报告](docs/archive/验收报告-三板斧.md)）；
- 单份变动成本：约 0.0107 元，远低于 0.15 元 KPI。

### 9.2 V2 当前基线（v2.0.40）

- 后端 **420 项 pytest 核心回归基线**（V1 核心 81 项零回归 + V2 全栈 339 项；V1 Streamlit 7 项已随下线移除；当前 `default_env: prod` 未设 `PRIVATE_API_KEY` 时离线实跑 415 passed + 5 项既有环境密钥检查）；
- 前端 `vue-tsc --noEmit && vite build` 零错误零警告（1877 模块）；
- 15 份合成语料并发压测 15/15，容器化部署端到端 ~1.5s，吞吐 ~10 任务/秒；
- OCR 扫描件 `真实-01` 实测 1 高 2 中，扫描件 Redline 实测 3 处高亮命中；
- Word 批注字符级底纹（T77）：`tests/test_redline.py` 19/19 通过（高/中/低三色 `FCE4E4`/`FFF0DB`/`FFFBE0`、高危不降级、OOXML `<w:rPr>` Schema 顺序、非三色自定义底纹保留、表格单元格与首段兜底不误染，已入库 `150f6e2`）；
- Web 风险清单分享（T78）：`tests/test_t78_report_shares.py` 4/4 通过（全量/子集、空 `[]` 拦截、跨租户 403、`REQUIRE_AUTH=1` 公开只读放行、404/410 优先于提取码、连错 5 次 429 限流、删除任务级联清理及迁移对账全覆盖，已实机验收并入库 `1d4a4b3`）；
- 合同主任务多版本与 `recheck` 原地重审（T80 + v2.0.39）：`tests/test_t80_contract_projects_versions.py` 6/6、`tests/test_routers.py` 17/17、`tests/test_worker.py` 14/14 与 `tests/test_migrate_sqlite_to_pg.py` 4/4 通过（批量逐建主任务、`project_id=""` 容错、V1/V2/V3 递增、`recheck` 当前 `task_id` 原地重审不占版本号并吊销勾选子集 `ReportShare`、共用 `file_path` 删单版本防误删含 `.ocr.json`、非末版标记最终生效版与取消、客户/销售/签署人检索、业务状态闭环流转、删主任务 422 阻断与级联/磁盘清理、存量 `project_id IS NULL` 幂等回填、`recheck`/`retry` 跨租户 403、`admin` 跨部门 `export-zip` 放行、10 表 PG 迁移含 `final_task_id` 两段回填及 `reset_ledger.py` 清库对齐）；
- 法务问答多轮上下文记忆（T82）：`tests/test_qa_stream.py` 13/13 通过（位置参数兼容、初始 `user` 头部注入不插额外 `assistant` 消息、非法 role 过滤、单条 1500 字/总 6000 字/最近 6 轮裁剪、`>1500` 字长回答不报 422）；
- 双版本比对历史留存与回看（T83）：`tests/test_t83_diff_records.py` 4/4、`tests/test_contract_diff_t57.py` + `tests/test_t74_review_diff_user_key.py` + `tests/test_migrate_sqlite_to_pg.py` 17/17 通过（已入库 `20fb57b`）；
- 自定义模型计价与构造收口（T84）：`tests/test_t84_user_model_pricing.py` 4/4、`tests/test_t60_user_model_config.py` 8/8、`tests/test_t74_review_diff_user_key.py` 4/4、`tests/test_t70_filters_stance.py` 10/10 与 `tests/test_migrate_sqlite_to_pg.py` 4/4（升级 11 表迁移含 `user_model_configs`）通过（三处统一收口并兼容 5 参旧 monkeypatch、同名合并非零单价、负数/`NaN`/`Inf`/`bool` 返 422、旧库轻量迁移幂等补列回填）；全站计价口径统一为「元 / 百万 Tokens」（`config/models.yaml` 显式 `unit: per_1m`，网关缺省按 `/ 1_000_000` 计费并兼容 `unit: per_1k` 旧口径，`unit` 读取做 `strip().lower()` 且非字典模型条目按零单价防脏配置）；
- 法务问答上传补充附件（T85）：`tests/test_t85_qa_attachments.py` 4/4 通过（`.docx`/`.txt` 提取、扩展名+文件头魔数双重校验、非白名单/伪装文件头/空文件/超 5MB/空文本返 422、单件 4000 字/最多 2 件/总 6000 字截断、`<qa_attachment_sandbox>` 逃逸清洗、`data/uploads` 与临时目录零残留、抽屉/主问答切换及新对话清空托盘、旧位置参数兼容）；
- 知识库热管理与 flk 2026 在线同步：10 部法规 1788 条 9.1 秒入库，问答实时引用；
- 部门与账号管理（T79）：`specialist` / `dept_admin` / `admin` 权限隔离、越权 403 独立短事务审计落库、`token_version` 即时吊销及 `provision_trial_accounts.py` 幂等开通全部覆盖。

---

## 10. 工程红线

1. **后端核心回归基线**：**420 项 pytest 零回归**（离线缺 `PRIVATE_API_KEY` 时 415 passed + 5 项既有环境密钥依赖）；
2. **前端构建闸门**：必须通过 `vue-tsc --noEmit && vite build`；
3. **契约锁定**：既有函数签名与数据类不得修改，契约以 [INTERFACE.md](INTERFACE.md) 为准；
4. **身份不信任前端**：有外键或租户/角色语义的字段不信任前端传参，服务端从 Bearer token 与数据库实时解析校验；
5. **测试库隔离**：后端测试必须使用独立 SQLite tmp 库（`auto_init_db=False`），严禁污染生产库 `data/enterprise.db`；
6. **容器库规范**：容器运行期间严禁宿主机直写数据库，数据操作走 API 或停库后专用脚本；
7. **终端兼容**：PowerShell 5.1 不支持 `&&`，命令使用分号或独立调用；
8. **代理防御**：系统代理开启时可能劫持本机请求，联调前关闭代理或设置 `NO_PROXY=localhost,127.0.0.1`；
9. **纯 ASCII 输出**：面向用户控制台的清单和运维脚本保持纯 ASCII（防 Windows GBK 编码异常）；
10. **bat 脚本规范**：保持 CRLF，`if (...)` 块内 `echo` 文本禁裸括号；
11. **换行规范**：测试写文本文件必须 `write_text(..., newline='\n')`；
12. **前端按需引入**：Element Plus 使用深路径按需引入，禁止从根 barrel 导入；新增嵌套子组件在 `vite.config.ts` 的 `EL_PLUS_PARENT_FALLBACK` 登记；
13. **知识库写安全**：保留管理员守卫、原子写、备份、热刷新与审计链路；存量条目严禁启动时全量重写，时间戳在下次写操作补齐；
14. **自定义红线无上限**：关键词 / 自然语言语义 / 数值阈值三模式严禁加任何条数限制；
15. **改文件前先报备清单 + 一卡一 commit**：动手修改或删除文件前先报备文件清单经用户确认后再执行；严禁未经用户明确确认自行 `git commit` 或 `git amend`；
16. **交付三件套**：验收或增改功能答复必须写明「实现原理 + 代码位置 + 领导汇报口径」，并严禁删除无关注释与文档行。

---

## 11. 版本演进摘要

| 版本 | 日期 | 内容 |
|---|---|---|
| v1.0 | 2026-10-14 | CLI、规则+语义双引擎、quote 溯源、Word 报告、V1 Streamlit 工作台（Streamlit 壳已于 v2.0.38 彻底下线） |
| v2.0.0 | 2026-10-18 | FastAPI、Vue3、多租户、审计、Redline、ReAct、RAG、容器化 |
| v2.0.10~v2.0.18 | 2026-10-20 ~ 10-23 | bcrypt 安全、PostgreSQL 16、Redis 队列与缓存、扫描件 Redline、改密页面、双模自定义红线、知识库热管理、SSO/embed |
| v2.0.19~v2.0.29 | 2026-10-23 ~ 10-30 | 自定义模板上传与改名、安全加固、双模 UI 开关、AI 重写、批量 ZIP、双版本比对、个人模型 Key 配置、数值阈值模式 C、Nginx 四容器入口（T62） |
| v2.0.30~v2.0.35 | 2026-11-01 ~ 11-17 | 法条智能核验与 flk 2026 在线同步（10 部 1788 条）、KeepAlive 问答、规则 v1.2（23 条）、四维筛选与立场/场景注入、自定义规则全模去上限 |
| v2.0.36 | 2026-12-02 | 任务协作式中断、顶栏完成通知、本地端口避让（8079/15431）、批注三段式瘦身与个人 Key 链路补全 |
| v2.0.37 | 2026-12-02 | 任务中心与全站表格 1280/1366/1536 无溢出收口、完成态重新审查 `POST /api/tasks/{id}/recheck` |
| **v2.0.38** | **2026-12-09** | **T79 / T77 / T78 / T80**：部门/业务线管理与三角色分权、`token_version` 吊销与商务试用开通脚本、`recheck`、Word 批注底纹高亮、Web 风险清单一键复制与免登录分享、合同主任务多版本迭代与最终生效版标记，彻底下线 V1 Streamlit（**407 项核心回归基线**） |
| **v2.0.39** | **2026-12-10 ~ 12-14** | `recheck` 原地重审（`3dae38a`）；**T81** 固定侧栏 + 四套主题（默认深海蓝）+ 模型配置快捷入口（`3e098df`+`3b9bf9b`）；**T82** 法务问答多轮上下文记忆（`540fa05`）；**T83** 双版本比对历史记录留存与回看（`20fb57b`）；**T84** 自定义模型计价（`02ee942`）& **T85** 法务问答补充附件（`53c7614`，**420 项 pytest**） |
| **v2.0.40** | **2026-12-14** | 内网模型切换 `DeepSeek-V4.1-Flash-1017`（`6d8374a`）+ 法务问答「停止生成 + 重新生成」+ 统一升版 `2.0.40`；全站模型计价口径由「元 / 千 Tokens」升级为「元 / 百万 Tokens」（`config/models.yaml` 标 `unit: per_1m`，网关兼容 `unit: per_1k`），待确认 commit |

---

## 12. 文档分工

| 文档 | 职责 |
|---|---|
| `AGENTS.md` | 所有 AI Agent 公共接入总纲、冷启动口令与 13 条铁律 |
| `HANDOVER.md` | 本文件：唯一当前态主交接文档（架构、基线、环境变量、待办 T43、文档索引） |
| `INTERFACE.md` | 函数签名与数据类契约（写死不改） |
| `FRONTEND.md` | 前端工程约定（Element Plus 深路径引入、Tokens、路由约定） |
| `docs/cards/` | 研发任务卡目录（已入库 T77~T85） |
| `docs/ops/` | 部署运维资料：[新服务器部署手册.md](docs/ops/新服务器部署手册.md)、[部署速查与答疑.html](docs/ops/部署速查与答疑.html) |
| `docs/delivery/` | 演示、压测与版本摘要：[客户演示脚本.md](docs/delivery/客户演示脚本.md)、[演示前准备与答问手册.md](docs/delivery/演示前准备与答问手册.md)、[压测验收报告-V2.0.md](docs/delivery/压测验收报告-V2.0.md)、[RELEASE-NOTES-v2.0.md](docs/delivery/RELEASE-NOTES-v2.0.md) |
| `docs/archive/` | 历史阶段与长篇详稿归档（V1、v2.0.1~18、T52~T61、T62~T76、三板斧/盲测清单、T28 同步、冷启动口令归档） |

## 13. 查询规则

- 新会话恢复与查当前态：`AGENTS.md` + `HANDOVER.md`（必读）+ `docs/cards/` 对应卡；
- 查函数签名与接口契约：`INTERFACE.md`（及历史参考 `docs/archive/HANDOVER_V2_ARCHIVE.md` 第四节）；
- 查历史迭代与踩坑细节：`docs/archive/` 对应年代档案或 `git log`。

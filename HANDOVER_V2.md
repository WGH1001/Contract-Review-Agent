# HANDOVER_V2 · 当前交接主文档

> 本文件是项目当前唯一主交接文档：先读这里，再按任务需要读 `INTERFACE.md`、
> `FRONTEND.md` 与相关源码。
>
> 读取规则：本文为**必读当前态**；修改 T52~T58 已落地功能前，按需读
> `HANDOVER_V2_TASK_ARCHIVE.md` 对应任务卡；查 V1 历史读
> `HANDOVER_V1_ARCHIVE.md`；查 v2.0.1~v2.0.18 过程读
> `HANDOVER_V2_ARCHIVE.md`；完整规格原文查 Git history。

## 1. 当前基线

- 版本：**v2.0.38**（T67 规则库 v1.1；T68 模板批量上传与改名；T69 任务删除外键修复；T70 四维业务筛选 + 立场/业务场景注入 + 敏感模型/付款方向/价格算术/软硬件错配规则与 WorkBuddy 误报闭环 + **T70-A** 自由描述两段式立场识别/回显确认/企业名 0-Token 匹配与居间方支持；T71~T74 体验与个人 Key 收口；**T75** 任务协作式中断 + 顶栏完成通知 + 本地端口避让；**T76** 任务中心布局收口 + 完成态重新审查 + 中断入口上移 + 全站表格溢出修复；**T79** 部门与账号管理 `/users` + 三角色分权 `specialist`/`dept_admin`/`admin` + `token_version` 即时吊销 + 商务试用开通脚本与反馈记忆联动清理，实测通过）
- 后端：全量 `.venv\Scripts\python -m pytest tests/ -q` 实测 **395 passed**（含新增 6 项 T79 用例及升级后的 `test_12`/`test_22`，其余 5 项失败均为 `config/models.yaml` 在 `1bad94e` 改为 `default_env: prod` 且本机未设 `PRIVATE_API_KEY` 导致的既有配置失败：`test_gateway.py::test_default_env` 与 `test_react_agent.py::test_react_invalid_params_raise[4 cases]`）
- 前端：`npm --prefix frontend run build`（`vue-tsc --noEmit && vite build`）**1866 模块零错误零警告**
- 知识库：**10 部法规 1788 条**（官方底表双账：民法典全文 1260 + 三部司法解释 129 + 专项单行法 399）；flk 2026 版在线一键同步已打通并完成首轮真同步（新增 1723 / 修订 23）
- 压测：15 份合成语料 15/15；容器化部署实测端到端约 1.5s，吞吐约 10 任务/秒
- 运行形态：Nginx 入口（对外 80，T62）+ app + PostgreSQL 16 + Redis 7，Docker 四容器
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

目标用户：没有专职法务或法务资源不足的中小企业，以及企业内部采购、销售、法务部门。当前生产形态是私有化四容器部署（Nginx 入口 + app + PostgreSQL 16 + Redis），数据与模型出口均可按客户环境替换。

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
RULE_CHECK        23 条内置红线 + 部门自定义规则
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
| 模型配置 | `/api/model-config` | 用户级自定义大模型：页面配 Key 加密落库、测试连接、回退默认（T60） |

### 5.2 数据库八表

1. `tenants`
2. `users`
3. `review_tasks`
4. `review_findings`
5. `rule_configs`
6. `audit_logs`
7. `qa_sessions`
8. `user_model_configs`（T60 用户级模型配置：api_key_cipher 加密落库）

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

## 8. 任务卡状态

已落地任务卡归档见 `HANDOVER_V2_TASK_ARCHIVE.md`：

- T52 模板自定义上传与动态类型
- T53 生产级安全加固
- T54 演示/生产双模开关
- T55 AI 一键重写示范条款
- T56 审计导出与批量 ZIP
- T57 双版本比对与防暗改
- T58 审查详情快速切换与深度工具预算
- T59 生产态 UI 收口与界面降噪
- T60 用户级模型页面配置（自定义大模型 + Key 加密落库）
- T61 自定义红线数值阈值模式（模式 C）+ 演示部门精简

更早任务卡见 `HANDOVER_V2_ARCHIVE.md`。

### T43 · 公司 MaaS 切换

**状态**：链路与正式 token 已就绪，当前阻塞为公司网关不透传 `reasoning_effort`。

**待平台支持后**：

1. 实测 low / high / max 三档；
2. 更新 `config/models.yaml`；
3. 将 `default_env` 切到 prod；
4. 跑一次 LLM 审查全链路。

在此之前维持智谱直连 demo，不切换公司网关。

### T62 · Nginx 入口层（赛后增强卡，2026-10-29 立卡）

**背景**：竞赛交付封版 v2.0.29 为三容器单端口 8000 直连；公司智能体应用平台支持交付物后更新，遂将部署架构升级为标准入口层（对外 80 → 反代 app:8000），补齐 HTTPS 承接位、静态缓存与访问日志能力，并与样例部署包结构（deploy/nginx/）对齐。**时点：2026-10-30 上午已落地（用户拍板提前实施；部署包与源码包均已含本卡内容）。验收：363 pytest 零回归；四容器冒烟全过（/api/health/ready 走 80、静态 index+assets、直连 8000 宿主机已拒、登录、SSE 问答流分块到达无缓冲 全过）；冒烟中修正 install.sh 探针误用 /api/version（实际路由为 /api/health(/ready)）。**

**改动清单**：

1. `docker-compose.yml`：新增 nginx 服务（image: nginx:alpine，挂载 deploy/nginx/nginx.conf 与 frontend/dist，对外 80:80）；app 容器去除对外端口映射（容器网络内 8000 保留）；
2. `deploy/nginx/nginx.conf`：适配容器化路径——现 `root /var/www/...` 为假想路径需改为挂载点实际路径；upstream 指 `app:8000`；SSE 三件套（proxy_buffering off / proxy_cache off / 300s 超时）已配好，验收时专项实测流式问答与任务进度流；
3. `install.sh`：导入第 4 个镜像 nginx-alpine；探针与访问 URL 端口随对外端口调整；
4. **端口与架构口径同步（改动面大头，逐处清单）**：3_应用文档三 docx（"三容器单端口 8000"→"四容器 nginx 入口 80"）、5_赋能资料 概要设计 / 开发计划 / 产品原型 html、会议材料流程图 html、部署包 README 与 docs/DEPLOY.md、docs/OPERATIONS.md、源码包 BUILD_INFO、打包对照文档；
5. 部署包重打：4 镜像（新增 contract-review-nginx-alpine.tar.gz）+ 更新 compose / scripts / docs；源码包同步新增 deploy/nginx/；
6. HANDOVER_V2 发版记录 / 冷启动口令口径更新。

**验收线**：363 项 pytest 零回归（纯部署层，预期零 Python 改动）+ 部署冒烟（探针走 80）+ SSE 流式问答专项实测 + `grep -rn "8000 直连"` 口径复查清零（容器内部端口除外）。

**明确不做**：不改 backend/ core/ 与前端源码；不申请 HTTPS 证书（仅预留承接位）；不做 SaaS。

**分工**：待用户裁定（架构侧直接改 vs 派发实现 AI）。

### T63 · 法条库智能导入与真伪校验（2026-11-01 立卡）

**背景**：周五（10-30）18:00 交付会反馈两条：① 自定义法条靠人工逐条填写"太慢、对人的要求太多"；② "怎么检验输入的法条是不是真实存在的"。本卡回应两条：AI 辅助导入把人的工作量从"逐条填表"降到"粘贴→扫一眼→确认"；导入时三道校验防假法条入库。**设计立场：AI 干活、人确认——不做无人确认的静默直写**（LLM 有幻觉，假法条混入审查依据比录入慢危害大一个量级；该立场即对领导"全自动"诉求的正式答复口径）。

**改动清单**：

1. `backend/routers/knowledge.py` 新增 `POST /api/knowledge/statutes/parse`（AI 解析、不入库）：入参 `raw_text`（粘贴的法条原文，可整章整部）+ 可选 `law_hint`；复用 core/llm_gateway 既有链路（client=None 参数化，支持 T60 用户配置），未配 Key 时 422 明确提示；返回结构化候选列表 `[{law, article, title, content, keywords, status}]`，`status` 由服务端查重得出（`new` / `conflict`——law+article 与库内精确匹配即 conflict）；
2. 新增校验模块 `core/statute_verifier.py`（纯函数，供 parse 端点与手动单条添加共用）——**真伪校验核心 = 与官方底表逐字内容比对，不是仅查格式**（用户 11-01 明确要求：改条文号、错别字、篡改正文必须能识别）：
   - **官方底表**：`data/knowledge/official/*.json`，schema `{"law": "《中华人民共和国民法典》", "articles": [{"article": "第五百八十六条", "content": "…原文…"}]}`；底表数据（民法典全文 + 合同编通则司法解释全文，权威公开文本整理）**由架构侧在实现期间生成提供**，实现方按 schema 写逻辑并用卡内附的小样例做测试；
   - **四类判定**（normalize 后比对，底表命中即字面级真伪）：① `(法规名, 条文号)` 精确匹配且正文与底表一致 → `verified`；② 条文号相同但正文相似度 0.85~<1.0 → `tampered`（与官方原文存在差异，difflib 定位并列出差异片段——拦错别字/篡改）；③ 正文与底表**其他**条文一致但条文号不同 → `mismatched_article`（提示"正文与底表第Y条一致，条文号疑似有误"——拦改条文号）；④ 底表中无此条文号 → `not_found`（对已收录法规即疑似虚构）；法规不在底表 → `unverifiable`（降级提示，允许入库但界面标注"未核验"）；
   - 辅助校验：查重（law+article 精确比对 statutes.json → conflict）与格式校验（条文号正则 `^第[一二三四五六七八九十百千零两]+条$`、content 非空 ≥10 字、无截断省略号）；
3. `frontend/src/views/KnowledgeView.vue` 新增"智能导入"弹窗：粘贴区 + 解析按钮 + 候选表格（勾选、conflict 行高亮并禁选）→ 确认后走既有 `POST /statutes/batch` 入库；手动单条添加表单保存前触发同款校验函数（conflict 阻断、格式错误提示）；
4. 测试：`tests/test_t63_statute_import.py`（parse 端点 mock LLM、校验函数三道全分支、batch 兼容、conflict 阻断）。

**既有资产（实现时直接复用，勿重造）**：`knowledge.py` 已有 `_atomic_write_json`（带 backup）、`_build_statute_entry`、`POST /statutes/batch` 批量导入；`statutes.json` 现有 65 条、schema 五字段 `{law, article, title, content, keywords}`，法律仅《民法典》+《合同编通则司法解释》两种；LLM 网关复用 `client=None` 参数化链路（参照 qa.py / model_config.py 用法）。

**验收线**：新增测试全绿 + 363 项 pytest 零回归 + 前端 build 零错误；实测粘贴《民法典》任一章节能切出全部条目并正确标出库内已有的 conflict 行；真伪比对专项实测：底表样例中"改条文号"与"正文含错别字"两例分别命中 `mismatched_article` 与 `tampered` 并给出差异定位；未配 Key 时 parse 端点 422 文案清晰。

**明确不做**：无人确认的全自动直写；爬取/联网同步（T64 范畴）；修改 statutes.json 既有字段结构（只允许向后兼容新增可选字段）。

**分工**：实现 AI = Gemini（用户上传文件原文 + 落盘）。**时点：2026-11-01 凌晨已落地并验收（cda7790）**——架构侧验收：新增 test_t63 全绿 + 367 pytest 零回归 + build 零错误；官方底表 data/knowledge/official/min-fa-dian.json（民法典全文 1260 条，序号连续零缺失，生成脚本 scripts/build_official_baseline_mfd.py）已生成，真底表五场景冒烟全过（真条 verified / 改条文号 mismatched_article / 错别字 tampered+差异定位 / 白名单外 unverifiable）；**意外收获：交叉验证发现库内精选 12 处笔误**（第三/九/十/六十四/六十五/六十七条、第五百一十一/五百二十六/五百六十五/五百八十三/六百二十六/六百三十四条，经人民网权威源抽查证实底表为准），库内修复列入待办。

### T64 · 法条库一键同步（白名单权威库，2026-11-01 立卡）

**背景**：同 T63 会议反馈的"一个按钮自动更新最新法条"。设计基线（与用户、Gemini 三方讨论收敛）：**法源相关性判断用人工白名单（极稳定、零幻觉），切条用确定性正则（零 Token、零幻觉），AI 全程不参与生成法条内容**。与产品离线卖点的冲突用双通道解决：联网实例一键同步、离线实例走法条包导入。**依赖 T63 的校验函数**（底表比对用），建议 T63 先行。

**改动清单**：

1. 白名单配置 `config/law_whitelist.yaml`：法规清单（法规全名、flk 检索词、启用位）；初始启用集从紧——《中华人民共和国民法典》（全文）+《合同编通则司法解释》；候选池注释备查（招投标法 / 政府采购法 / 保障中小企业款项支付条例 / 反不正当竞争法 / 著作权法 / 劳动合同法）；
2. 抓取与切条模块 `core/law_fetcher.py`：按白名单调国家法律法规数据库检索并下载法律原文；**正则切条** `^第[一二三四五六七八九十百千零两]+条`（国家立法排版国标，0 Token 确定性切分）；接口加密/改版/断网时**明确报错不静默**；title/keywords 由规则生成，不调 LLM。**⚠️ 2026-11-01 情报：flk.npc.gov.cn 已改版为纯前端 SPA，旧 /api/search 端点全部失效（返回 SPA HTML），实现时需重新探测接口**（抓包官方页面请求；受阻则降级方案 = 白名单法规的官方 docx/PDF 文件导入通道，T63 底表已有用户提供官方文件的成功先例）；
3. 同步端点：`POST /api/knowledge/sync`（admin 守卫）——抓取→切条→与库内 diff（law+article）→新增自动入库、修订覆盖并保留痕迹（source='sync' 标记 + 更新前后记录）；返回本次更新清单；`GET /api/knowledge/sync/last` 查上次同步记录；
4. 离线双通道：`GET /api/knowledge/sync/export-package`（admin，导出官方底表包）+ `POST /api/knowledge/sync/import-package`（admin，离线实例导入升级）——保证纯内网部署也能升级法条库；
5. 前端 KnowledgeView 顶栏重构（与 Gemini 冗余分析收敛后的方案，双 AI 一致）：
   - **删除独立"刷新"按钮**——代码层纯冗余：它调用的 fetchStatutes 与"检索条文"是同一函数（KnowledgeView.vue 823 行 vs 214 行），且搜索框回车/清空/下拉切换均已自动触发；后端 BM25 热刷新在增删改保存时本来就自动触发；
   - **右侧操作区严格 3 个视觉元素**：平铺「一键同步」（本卡新增）+「AI 智能导入」+「更多 ▾」下拉（内收「＋ 新增单条法条」与「JSON 批量导入」——batch 端点必须保留，本卡离线兜底复用的就是它）；不采纳"admin 权限隐藏"（整页已有 isAdmin 守卫，进来的人全是管理员，隐藏无意义）；
   - 布局理由：左侧已有搜索框/法规下拉/排序/升降序 4 控件，右侧 6 按钮平铺在 1366px 屏必然折行；
   - 更新清单弹窗 + 离线包导入入口随"一键同步"落入"更多"或平铺按实现空间定。
6. 审查链路验证（不改代码）：法条池扩大后 RAG/BM25 检索延迟实测（T49 热刷新机制已就绪），确认检索质量不劣化。

**风险与兜底**：flk 接口无 SLA、已实际改版一次——失败显式报错 + 离线包兜底是第一原则；同步量增大后 `statutes.json` 体积与 BM25 性能需实测（必要时 T65 卡再评估入库形态，本卡不动数据结构）。

**底表现状（2026-11-01，T63 交付）**：official/ 已有 4 部法规 1389 条——民法典全文 1260 条（网页文本生成 + 官方 PDF 双源交叉验证 1260/1260 全过）+ 合同编通则解释 69 条 + 总则编解释 39 条 + 物权编解释（一）21 条（均来自用户提供的官方 docx）；生成脚本 `scripts/build_official_baseline_mfd.py` / `build_baseline_from_user_docs.py`。**库内精选待修清单 16 处**（民法典 12 处笔误 + 合同编通则解释 4 处改写失真：第十/六十四/六十五/六十七条，权威源抽查证实底表为准）——修复为独立小任务，不进 T64 范围。层 4 法规（招投标法/政府采购法/中小企业款项支付条例/反不正当竞争法/著作权法/民诉法）官方文本待收集。

**验收线**：新增 pytest（真实民法典片段切条、diff 逻辑、离线包导出→导入 round-trip 一致）+ 363 项零回归 + build 零错误；实测（需外网，注意系统代理）对民法典真同步一次、更新清单正确；离线通道 round-trip 通过；**grep 确认 LLM/网关零调用**（零幻觉口径的代码级证明）。

**明确不做**：LLM 生成/改写任何法条内容；静默直写（更新清单必须落盘可查）；爬取白名单外任何内容；本卡不改 `statutes.json` 结构与审查内核。

**分工**：实现 AI = Gemini（T63 同线程续派）。**时点：2026-11-01 午间已落地并验收（8e752cb）**——架构侧验收：test_t64 全绿 + **371 pytest 零回归**（367+4）+ build 零错误；交稿修三处（链接污染 2 处、bytes 字面量含中文语法错、测试 monkeypatch 无限递归）；sync 端点零 LLM 断言成立（knowledge.py 的 LLM 引用全在 T63 parse 段）。**flk 新接口探测**：挖出新 API 路径 `/law-search/highSearch/highSearch`（搜索）与 `/law-search/download/pc`（下载）——端点存活且返回 JSON（朴素请求返回"系统异常"=请求体格式待逆向，抓包浏览器会话或深挖 JS 包），同时发现 `/law-search/index/captchaImage` 验证码端点（官方已上防爬）；受阻则走官方文件导入降级通道（已实现且测试覆盖）。

### T65 · flk 2026 版在线同步链路重写与白名单全量接入（2026-11-01 立卡即落地）

**背景**：T64 上线时 flk 旧 `/api/*` 已死、新接口请求体未逆向，一键同步的在线通道实际不可用（只能走离线导入降级）。本卡由架构侧直接实现：从前端 SPA JS 包（`assets/index-BZ9XHUiV.js`）完成逆向并全链路实测打通。

**逆向成果（三步链路，全程零 token 零验证码）**：

1. 搜索 `POST /law-search/highSearch/highSearch`，请求体 `{"dataList":[{"fieldName":"title","values":["<标题>"],"link":0,"searchType":1}],"orderByParam":{"order":"gbrq","sort":"DESC"},"pageNum":1,"pageSize":50}`——**缺 `link` 或 `orderByParam` 上游即返回"系统异常"**（此前卡壳的真因，与代理无关）；searchType 1=精确/2=模糊；返回 rows 含 bbbs 与 `<em class='highlight'>` 高亮标题；
2. 下载地址 `GET /law-search/download/pc?format=docx&bbbs=<id>&fileId=` → `data.url` 官方 docx OSS 直链（urlIn 为内网地址不可用，显式报错）；
3. `GET data.url` 下载官方 docx → python-docx 解析 → 确定性切条。

**改动清单**：

1. `core/law_fetcher.py` 重写在线链路：`build_search_request` / `build_download_request` / `parse_search_response`（高亮剥离 + 标题归一化精确匹配 + **同名多版本只取 sxx=3 现行有效**，废止/已修改显式报错）/ `parse_download_response` + `fetch_single_law` 新三步链路（保留 `http_sender` 注入点与全部显式报错风格）；
2. 白名单机制升级：`config/law_whitelist.yaml` 每条法规新增 `flk_id`（bbbs 长期固定，配置后跳过搜索直取下载）；**启用集扩至 10 部**——核心 4 部（民法典 + 三部司法解释，bbbs 逐部实测）+ 专项 6 部（招投标法/政府采购法/保障中小企业款项支付条例/反不正当竞争法/著作权法/劳动合同法，均选 sxx=3 现行版本：反不正当竞争 2025 版、支付条例 2025 版等）；
3. 切条引擎补齐 `_DIVISION_LINE_RE`：新增 附则 / 题注 / "一、二、三"编号节标题 过滤——实测修复官方 docx 中 16 处节标题被拼进条文尾部的问题（合同编通则解释 8 处 + 总则编解释 8 处）；
4. 新增 pytest 2 项（test_05 检索响应解析/sxx 过滤/书名号归一化、test_06 flk_id 透传 + 下载链路全链路 mock + 节标题过滤），零回归。

**质量闸门（入库不伤账的铁证）**：flk 官方 docx 经 `split_law_articles` 解析后与官方底表逐条全同——民法典 **1260/1260**、合同编通则解释 **69/69**、总则编解释 **39/39**、物权编解释（一）**21/21**；即同步只会精确修正 statutes.json 的 23 处笔误（T64 卡内"16 处"实为部分统计，全量重扫为 23：单字笔误 4 + 缺句缺段 15 + 通则解释整条错挂 4），不会对 official/ 底表产生任何伪更新。

**实测**：白名单 10 部法规真实抓取 **10/10 成功，共 1788 条，9.1 秒**（含民法典 1260 条全文）。

**验收**：**373 pytest 全绿**（371+2）。

**待办**：~~① 一键同步真执行 ② 镜像收编~~ → 均已完成（①新增 1723/更新 23；②13:40 重建）；push 收尾提交由用户择机执行（需开代理）。

**追加（同日午间，用户实测驱动，全部完成）**：真同步已由用户执行（新增 1723 / 更新 23，全量 1788 条入库，底表 6 部新法落盘并提交）；容器镜像已由用户重建收编（contract-review-agent-app:latest，2026-11-01 13:40）；宿主机前端构建完成（dist 含章节筛选）。`KnowledgeView.vue` 追加**章节/范围筛选**（纯前端客户端过滤，零后端/数据改动）：默认「合同审查常用」视图 = 民法典合同审查高相关区间（总则 133~204 + 担保物权 386~457 + 合同编 463~988，中文条文号确定性转换）+ 司法解释与专项法规全量；五编单独视图只看民法典本编（修复过"其他法规混入"缺陷）；「专项单行法规」聚合视图；切「全部条文」随时回 1788 全量库；顶栏总条数徽标保持全量口径，分页与"本视图命中"计数随筛选联动。

**项目阶段性封版（2026-11-01）**：本卡为封版卡。剩余事项均转入新任务——①新智能体方向调研（B 端、有真实市场卖点）；②Linux 部署学习与迁移。仓库提交链至 c989051 之后的收尾提交；push 由用户择机执行（需开代理）。

### T66 · 问答页 KeepAlive 缓存与会话恢复 + 思考中切页防丢（v2.0.31，2026-11-02 落地）

**背景**：问答页在多页切换（切合同详情/报表等）后返回时，对话记录全部丢失、重新加载；切走时正在生成的回答会被 `onUnmounted` 直接中断。本卡由另一实现会话完成主体（2026-11-02 下午），架构侧验收后发生"工作区被旧内容覆写"事故（非 git 操作，qaChat.ts 被删除），由架构侧凭验收时留存的完整 diff 全量恢复，并追加 T66b 护栏修复用户实测发现的"思考中切走切回对话丢失"缺陷。

**改动清单（4 文件改 + 1 新建）**：

1. `frontend/src/stores/qaChat.ts`（新建）：问答页状态提升至 Pinia——sessionMap（对话记录）、activeSessionIds、流中断句柄（AbortController）、上次会话指针（localStorage 只存 `{taskId, sessionId}` id 对，不存内容）；
2. `frontend/src/views/QaChatView.vue`：状态改从 store 取（`storeToRefs`）；`defineOptions({ name: 'QaChatView' })` 供 KeepAlive 精确匹配；`onUnmounted` 不再中断生成（切走流继续跑完并正常落库）；新增 `restoreLastSession()`（进页读指针拉回上次会话，四条保护：URL 指定别的合同则尊重 URL / 合同不在完成列表则跳过 / 内存已有则不重复请求 / 拉取失败清指针）与 `onActivated` 轻量刷新；
3. `frontend/src/App.vue`：主内容 `<router-view />` 包 KeepAlive，`include` 仅匹配 `QaChatView`，其余页面行为不变；
4. `frontend/src/stores/auth.ts`：`logout()` 清空问答缓存与指针（防换账号看到他人提问）；
5. **T66b 护栏**（架构侧追加）：`restoreLastSession` 恢复前检查该合同是否存在"思考中/生成中"的未答轮次——有则保留实时状态、绝不用旧持久化快照覆盖（修复用户实测：思考/工具阶段切走再切回，该轮被旧快照覆盖而"消失"）。

**行为变化（有意为之）**：流中断只发生在切合同、开新对话、删会话三个主动操作；纯切页不再中断。**已知边界**：问了但未答完时 F5 刷新/关标签页，该轮仍会丢（后端仅在拿到终帧后落库 `persistSessionFor`，增量落库属另一量级改动，本卡不做）。

**事故记录（工作区覆写，2026-11-02 15:5x）**：T66 主体验收通过后，另一实现会话在"两个方案一起做"过程中用旧内容覆写工作区（qaChat.ts 删除、三个文件回旧版，reflog 无记录=非 git 操作；当时用户浏览器里测到的是覆写前构建的 dist）。处置：架构侧凭验收 diff 逐文件恢复 + T66b 护栏 + 重新构建。**教训**：多会话并行时同一工作区只允许一个会话动文件；验收必须留存完整 diff 快照（本次即靠它恢复）。

**验收**：vue-tsc 零错误；**373 pytest 全绿**——其中 `test_statutes_json_schema_and_count` 因昨日真同步 1788 条全量数据打穿旧断言（按精选 65 条定标的关键词≥3/正文≥15 字），已重定标至全量库真实不变量（≥1700 条、关键词≥1、正文≥8 字，防截断由官方底表比对承担，`test_rag_and_diff.py`）。用户实测三场景通过：输出中切走切回正常续流、思考中切走切回保住该轮（T66b 生效）、F5 恢复上次会话。

### T67 · 规则库 v1.1 五条新红线（v2.0.32，2026-11-17 落地）

**背景**：业务会议提出新审查需求（SLA、赔偿上限、AI 模型名称核对、发票/结算、数据合规），对照既有 15 条规则逐项比对后，其中 5 项可用现有规则引擎（keyword/missing 型）零代码承载，其余（付款方向语义、价格算术核对）列为后续开发项。

**改动清单**：

1. `config/rules.yaml`：meta version v1.0→v1.1，新增 5 条规则（15→20）——
   `missing_sla`（缺 SLA/服务水平条款，服务/销售合同）·
   `liability_cap_limitation`（赔偿上限与"不含间接损失"限制，keyword）·
   `ai_model_check`（合同出现 GPT/OpenAI/Claude/Gemini/DeepSeek/文心/通义/星火/智谱/GLM-N 等模型名需核对，keyword）·
   `missing_invoice`（缺发票与结算条款）·
   `missing_data_compliance`（缺数据安全与个保条款，服务/采购/销售合同）；
2. `app.py`：两处写死文案改动态（首页"双引擎：N 条红线规则"、侧栏"规则库 {meta.version} · N 条红线"），杜绝规则数/版本号硬编码漂移；
3. 测试同步：规则数断言 15→20 共 6 处（test_smoke/test_app×2/test_backend_api/test_routers_t22×2）；样例合同新增 3 项全文级缺失触发（missing_sla/invoice/data_compliance），findings 期望 13→16、12→15 共 7 处（test_app×5/test_t18_compat×4）。

**验收**：373 pytest 全绿零回归；样例合同实测新触发 3 条均为设计预期（合同确无该三条款项），liability_cap/ai_model_check 在样例上无误报。

**遗留开发项（未做，按需立卡）**：① 付款方向语义识别（"验收后 X 日付款" vs "签订后 X 日内预付"，numeric_days 引擎增强）；② 价格算术核对（单价×数量=总价，报价沙盒逻辑，与标书方向 F2 同源可复用）。

### T68 · 模板上传体验三连修：批量上传 / 免删重传 / 自定义改名（v2.0.33，2026-11-17 落地）

**背景**：用户批量导入 MaaS 三类标准模板时实测发现三个体验缺陷：①弹窗一次只能传一份；②el-upload 限 1 个文件，再选必须先手工删掉上一次的文件记录；③上传后模板类型名不可修改（传错只能删了重传）。

**改动清单**：

1. `backend/routers/knowledge.py`：新增 `PUT /api/knowledge/templates/{template_key}/rename`（管理员守卫；内置模板 422 不可改；改为内置类型 422；同名校验与当前相同 422、与其他模板冲突 409；目标文件不存在 404；rename 成功写 rename 审计）；
2. `frontend/src/views/KnowledgeView.vue`：上传弹窗 el-upload 去掉 `:limit="1"` 改 `multiple` 支持多选/拖多份；状态 uploadSelectedFile→uploadSelectedFiles 数组；确认上传改逐份循环（单文件优先用手填类型名，多文件逐份从文件名自动推断类型——剥「标准」前缀/结尾"合同/协议/范本/模板"并清洗非法字符）；统计反馈区改逐份列表展示；模板卡片与工具栏新增「改名/重命名当前模板」入口（ElMessageBox.prompt 输入新类型名，内置模板禁用）；
3. `frontend/src/api/index.ts`：新增 `knowledgeApi.renameTemplate`；
4. 测试：`tests/test_knowledge_t52.py` 新增 `test_06_rename_custom_template_success_and_guards`（8 项断言：内置 422/改内置 422/冲突 409/非管理员 403/不存在 404/成功改名+列表刷新/同名 422/审计留痕）。

**验收**：374 pytest 全绿；vue-tsc + vite build 零错误。上传审查动作由用户自行操作（合同1/2/3 为模板、类型名用户自定）。

### T69 · 任务删除外键修复 + 演示种子开关启用（v2.0.34，2026-11-17 落地）

**背景**：用户反馈种子演示任务"测试服务合同-含风险样本（V1.0基准验证）"（任务 ID #1）删不掉。排查发现**双重根因**：
① `DELETE /api/tasks/{id}` 在任务挂有问答历史（qa_sessions.task_id 外键，T44 持久化引入）时，
PostgreSQL 下触发 ForeignKeyViolation 使删除整体 500——T44 加问答历史时漏改了 T30 的删除链路；
② 任务删除成功后，每次 app 容器重启 `seed_demo_data` 按标题幂等补种，任务"复活"。

**改动清单**：

1. `backend/routers/tasks.py`：`delete_task` 在删任务行前先 `session.query(QaSession).filter_by(task_id=...).delete()`（同一事务）；
2. `.env`：追加 `SEED_DEMO_DATA=0`（T59 正式开关，容器环境变量变更走 `up -d --force-recreate app`，restart 不生效）——重启不再补种演示任务，用户删除后即永久消失；
3. 测试：`tests/test_routers.py` 新增 `test_delete_task_cleans_qa_sessions_fk`（挂问答历史的任务删除 200 且 qa_sessions 清零）。

**验收**：375 pytest 全绿；容器重建后经 API 实测任务 #1 删除成功；数据库仍保留 采购-01/销售-01/NDA-01 三条种子任务（本次未删，用户可自行删除且不再复活）。

### T70 · 四维业务筛选 + 立场/业务场景注入 + 会议红线与误报闭环（v2.0.35，2026-11-17 落地）

**背景**：结合业务会议需求与 3 份 MaaS 合同 55 条盲测复核指出的 6 项系统缺陷（立场缺失、行业惯例基线、关键词规则无上下文、`missing_acceptance` 场景错配、缓冲句权重不足、无立场化修改建议），补齐四维筛选及立场/场景/算法闭环。

**改动清单**：

1. **四维业务归口与筛选过滤**：
   - `core/domain_classifier.py` + `frontend/src/utils/domainClassifier.ts`：定义四大业务筛选维度 `合规`、`财务账`、`技术条款`、`销售+客户反馈`，覆盖全部 23 条内置规则、自定义规则及 AI 语义风险（含关键词文本兜底）；
   - `backend/schemas.py` (`FindingOut.domain`) + `backend/routers/reports.py` (`GET /api/reports/{id}/csv` 与 `/docx`、`/redline` 可选 `?domain=...` 参数；无参数调用维持原 9 列兼容)；
   - `frontend/src/components/RiskCard.vue` + `ReviewDetailView.vue`：增加四维多选过滤标签条、关键词搜索与每张卡片维度徽标，CSV 下载按钮联动已选维度导出。
2. **立场（`our_side`）与业务场景（`business_scene`）全链路注入**：
   - `backend/models.py` (`ReviewTask.our_side`/`business_scene`) + `backend/database.py` 幂等迁移动作 + `backend/routers/tasks.py`（入参白名单 422 校验，并同步透传 `RuleConfig` 四阈值/城市/立场）+ `backend/worker.py` + `core/orchestrator.py`；
   - `core/llm_review.py` (`PROMPT_SEMANTIC`)：显式注入我方立场与业务场景，要求先检视同段缓冲让步条款、套用 MaaS/云服务行业惯例基线、按我方立场给修改建议并输出 `"domain"` 四选一字段；
   - `frontend/src/views/TasksView.vue` + `ReviewDetailView.vue`：新建审查弹窗可选我方立场（沿用部门/乙方/甲方）与业务场景（通用/软件SaaS·MaaS/硬件采购集成），列表与详情页展示当前立场与场景徽标。
3. **规则库 v1.2 升级（20→23 条）与误报修复**：
   - `config/rules.yaml` + `core/rule_engine.py`：
     - `ai_model_check` 修复 `{val}` 未格式化 Bug，区分境外敏感模型（GPT/OpenAI/Claude/Gemini 等升级 `high`）与常规国产模型（GLM/DeepSeek 等 `low` 清单核对提示）；
     - 新增 `hardware_clause_in_software`（`software_service`/MaaS 场景下反查误混入的开箱签收/货物抵达/安装调试条款，同时忽略免责泛称；`missing_acceptance` 在软件服务/MaaS Token 场景自动跳过）；
     - 新增 `payment_direction_risk`（独立识别「验收/开票后 X 日后付款（后X）」与「签约前/先款后货预付（前X）」并结合 `our_side` 判定；`payment_days_over` 同步标注方向标签）；
     - 新增 `price_arithmetic_mismatch`（报价表 `单价×数量=小计`、行项累加 `合计`、正文行内算式及分期百分比之和≠100% 确定性算术核对）；
     - 修复 `unilateral_termination`（跳过逾期/违约前置救济、代理费追回条件项及我方自享解除权）、`jurisdiction_external`（`任意一方/任一方/守约方所在地` 与 `our_side` 本方所在地不误报）、`ip_ownership`（区分平台既有 Token/商标背景 IP 与开发成果归属）。
4. **测试与版本同步**：`tests/test_t70_filters_stance.py` 新增 6 项测试，同步规则总数断言 20→23，`backend/version.py` 与 `frontend/package.json` 升至 `2.0.35`。

**验收**：`vue-tsc --noEmit && vite build` 1848 模块 9.16s 零错；全量 **381 项 pytest 全绿（0 失败 0 跳过，82.85s）**，其中 `测试服务合同-含风险样本.docx` 保持 16 条召回零回归，3 份 MaaS 实合同历史硬误报清零。

### T70-A · 我方立场双通道输入（快捷单选 + 口语化描述两段式识别回显确认）与租户企业名自动匹配

**改动清单**：

1. `core/stance_resolver.py` + `core/orchestrator.py` + `core/rule_engine.py` + `core/report.py`：
   - 新增两段式解析器 `extract_contract_parties` / `resolve_stance`：① 0-Token 确定性匹配（用户描述中命中合同首部公司名/明确角色词，或租户配置「我方公司名称 `our_company`」直接匹配合同首部）；② 未命中且存在自由描述时调用 Flash 档大模型输出 `{our_party_role, company_name, role_desc}`；无法判断或网关异常时绝不猜、静默回退 `resolved=False`；
   - 支持「甲方 / 乙方 / 居间」三类立场全链路透传（居间立场跳过买/卖方专属 IP 冲突提示），并将 `stats['stance_note']` 写入 Word 审查报告首部信息表下方；
2. `backend/models.py` / `database.py` / `schemas.py` / `worker.py` / `routers/rules.py` / `routers/tasks.py` / `routers/reports.py`：
   - 扩展 `ReviewTask.stance_input`、`ReviewTask.stance_parsed` 与 `RuleConfig.our_company`（含幂等 `ALTER TABLE` 迁移）；
   - 新增 `POST /api/tasks/resolve-stance`（读取合同前 3000 字 + 自由描述 + 租户企业名，永不阻塞发起）；`POST /api/tasks` 支持 `our_company` 无描述自动 0-Token 定立场并规范化历史长格式 `RuleConfig.our_side`；
   - Word `.docx` 与 CSV 导出（含 `stance_parsed` 任务及 `?include_stance=true`；无该参数的历史任务维持原 9 列兼容）均明确标注 `"本次审查立场：...（依据：...）"`；
3. `frontend/src/api/*` + `RuleConfigView.vue` + `TasksView.vue` + `ReviewDetailView.vue`：
   - 发起弹窗升级为「快捷单选（含居间方）+ 口语描述输入框 + [识别并回显]」，LLM/匹配结果以独立横幅回显「已识别：我方=...（依据：...）」并由用户明确点击「确认采用」或「修改/回退手选」后方才生效；规则配置页新增「我方公司名称」配置项，详情页与 CSV 导出透传立场依据；
4. `tests/test_t70_filters_stance.py`：新增 `test_07`~`test_10` 覆盖 0-Token 确定性匹配、Flash LLM 回显、居间方链路、企业名自动匹配、反角色排版/租赁总包称谓/长封面抽样、个人模型 Key 透传与 Word/CSV 标注。
5. **体验与配置联动收口**：
   - `docker-compose.yml` 补全 `- SEED_DEMO_DATA=${SEED_DEMO_DATA:-}`，彻底阻止重建容器后演示合同 #1 复活；
   - `App.vue` + `ReviewDetailView.vue` + `TasksView.vue`：左侧「审查详情与批注」改为默认跳转 `/tasks/latest` 自动打开最近一条真实任务（删除当前任务时同步清理上下文），消除删完任务 #1 后详情页空白 404 痛点；
   - 自定义红线规则引擎彻底取消条数限制：关键词（模式 A）、数值阈值（模式 C）与 AI 自然语言语义红线（模式 B）全部放开上限、全量保存并全量执行/注入（同步更新 `rules.py`/`rule_engine.py`/`llm_review.py`/`RuleConfigView.vue`/`test_custom_rules_t48.py`）；
   - `stance_resolver.py` + `orchestrator.py` + `llm_review.py` + `TasksView.vue`：解耦「合同称谓（甲方/乙方/居间）」与「业务身份（服务/采购/出租/承租/发包/承包等）」，扩充长封面首尾抽样至 8000 字并在 `POST /api/tasks/resolve-stance` 接入个人模型配置 `resolve_user_llm_client`（`backend/utils/user_llm.py`）。

### T71 · 种子开关透传 + 详情页 latest 兜底 + 自定义规则 A/C 上限放开 + 立场识别与业务身份解耦

**状态**：2026-11-17 已落地（ad2c1cd）。**要点**：`docker-compose.yml` 补全 `SEED_DEMO_DATA` 透传；`/tasks/latest` 无任务时回退最近一条真实任务；自定义规则模式 A（关键词）与模式 C（数值阈值）取消条数上限；`stance_resolver.py` 将合同称谓（甲方/乙方/居间）与业务身份（服务/采购/出租等）解耦。**验收**：全量 pytest 零回归 + 用户实测。

### T72 · 自定义红线全模取消条数上限 + AGENTS 铁律 11/12 + 模板改名

**状态**：2026-11-17 已落地（00e9714）。**要点**：NL 语义红线 10 条保护移除，关键词/数值/AI 语义三模式全量保存、注入与执行；`rules.py` / `rule_engine.py` / `llm_review.py` / `RuleConfigView.vue` 同步；AGENTS 新增铁律 11（原理+位置+领导汇报口径）与 12（禁止对自定义红线加数量上限）；模板「标准服务合同」更名「标准1合同」。**验收**：15 条 NL / 25 条关键词全量通过。

### T73 · 批注瘦身与可读性收口

**状态**：2026-11-17 已落地（3451f95）。**要点**：`core/redline.py` 的 `_format_comment_text` 改为图标 + 短标签 + 逐行短句三段式（🔴🟠🟡 等级 / ▸风险 / ▸建议 / ▸依据）；LLM 语义提示词增加批注字数纪律（message ≤60 字、suggestion ≤80 字单动作）；`config/rules.yaml` 六条长文案精简。**验收**：测试断言同步新格式，全量 pytest 零回归。

### T74 · 语义审查与双版本比对接入个人模型 Key

**状态**：2026-11-23 已落地（c5d5d73）。**要点**：`core/orchestrator.py` 的 `run_review` 新增可选注入 `client`（L76/L204，回退全局网关）；`backend/utils/user_llm.py` 新增 `resolve_user_llm_client_by_user_id`（抽 `_build` 共享逻辑）；`backend/worker.py` 会话内捕获 `creator_id`，`mode=llm` 时注入归属者客户端并静默回退；`backend/routers/diff.py` LLM 解读优先用户 Key；新增 `tests/test_t74_review_diff_user_key.py`。**验收**：全量 pytest 零回归。

### T75 · 任务协作式中断 + 顶栏完成通知 + 本地端口避让（v2.0.36，2026-12-02 落地）

**背景**：任务发起后无法中止；完成/失败没有全局提醒；本地三项目 Docker 端口冲突（本项目 8080 与 WebOperon 冲突）；中断后删除存在旧线程复活写入风险。

**改动清单**：

1. **协作式中断**：`core/orchestrator.py` 新增 `ReviewCancelled` 与 `_check_cancel`，`run_review` 末尾新增可选 `should_cancel=None`（不传时行为完全不变），在 PREPROCESS / PARSE / SPLIT / LLM_EXTRACT / RULE_CHECK / LLM_SEMANTIC / REPORT 节点边界检查；`backend/worker.py` 新增 `_cancel_flags` 令牌表与 `request_cancel / is_cancel_requested / check_cancelled`，取消后 `_on_step` 不再写 running/发帧，落库前二次校验，`_is_current_run` 防 SQLite id 复用误伤新任务；`backend/routers/tasks.py` 新增 `POST /api/tasks/{task_id}/cancel`（仅 pending/running，终态 409，清理残留 findings，广播 SSE failed 帧）；删除路由删行前兜底置取消令牌，运行中仍拒删（422）。
2. **顶栏通知中心**：新增 `frontend/src/stores/taskNotifications.ts`（Pinia：任务跟踪 + 3 秒轮询 + ElNotification + 按账号/租户隔离 localStorage 历史 + 未读徽标）；`App.vue` 顶栏铃铛与运行中脉冲；`TasksView.vue` / `ReviewDetailView.vue` 增加「中断」入口，创建 / 重试 / 进入运行中详情时自动注册跟踪；`main.ts` 补 notification 深路径样式；`api/index.ts` 新增 `tasksApi.cancel`。
3. **本地端口避让**：本地 `.env` 改为 `APP_PORT=8079`、`POSTGRES_PORT=15431`（本项目 8079/15431 → BidGuard 8000/15432 → WebOperon 8080/15433）；`docker-compose.yml` 的 PG 宿主机端口改为 `${POSTGRES_PORT:-5432}`（服务器默认行为不变）；`.env.example` 补避让说明。VMware NAT `8081 → VM:80` 与 VM 内 `APP_PORT` 需保持一致（VM 用 8079 时把转发目标改为 8079）。

**验收**：新增 `tests/test_t75_task_cancel.py` 4 项；全量 **393 项 pytest 全绿**；`vue-tsc --noEmit && vite build` 零错误；`docker compose config` 实测端口 8079/15431。

### T76 · 任务中心布局收口 + 完成态重新审查 + 中断入口上移 + 全站表格溢出修复（v2.0.37，2026-12-02 落地）

**背景**：任务中心在 1366/1536 屏下列宽合计约 1461px，右侧固定操作列被裁切；中断按钮埋在运行中骨架卡片内不明显；已完成任务没有“重新审查”入口；工作台/知识库/审计/报告页的表格与卡片矩阵也存在横向溢出。

**改动清单**：

1. **任务中心**（`TasksView.vue`）：创建时间并入“成本 / 耗时”列第二行，所属部门并入“模式 / 立场”列（全部部门模式显示），压缩列宽；窄屏（<1360px）隐藏 ID 列；操作列 210→170px；1280/1366/1536 三种宽度实测表格 `scrollWidth == clientWidth`。
2. **完成态重新审查**：`backend/routers/tasks.py` 新增 `POST /api/tasks/{task_id}/recheck`——基于原文件与当前 RuleConfig 新建任务行并重新入队，原任务与 findings 完整保留；`frontend/src/api/index.ts` 新增 `tasksApi.recheck`；任务中心与详情页对 done 任务显示“重新审查”。失败任务保留原“重新扫描/重试”链路。
3. **中断入口上移**：`ReviewDetailView.vue` 将“中断审查”从运行中骨架卡片移到右上操作区首位；骨架卡片保留文字提示。
4. **全站溢出修复**：`DashboardView.vue`、`KnowledgeView.vue`、`AuditLogView.vue`、`ReportsView.vue` 压缩表格列宽；知识库/报告在窄屏隐藏次要列；报告卡矩阵 1400px 以下改两列；审计详情文本 `max-width:100%` 省略。
5. **测试**：`tests/test_routers.py` 新增 `test_recheck_done_task_creates_new_copy`（新任务生成、原结果保留、运行中 422）。

**验收**：全量 **394 项 pytest 全绿**；`vue-tsc --noEmit && vite build` 零错误；本地 8079 实机在 1280/1366/1536 三档宽度逐页检查无横向溢出；重新审查 #105→#106 实测通过、原任务保持 done。

## 9. 质量与性能基线

### 9.1 V1 核心实测

- 15 份盲测语料：规则召回 27/27 = 100%，误报 0；
- 真实合同盲测：人工复核有效率 94.8%，AI 语义层误报率 2.3%；
- 单份成本：约 0.0107 元，远低于 0.15 元 KPI。

### 9.2 V2 当前基线

- 后端 394 项 pytest；
- V1.0 88 项零回归；
- 15 份语料并发压测 15/15；
- 容器化部署端到端约 1.5s；
- OCR 扫描件真实-01 实测 1 高 2 中；
- 扫描件 Redline 实测 3 处 Highlight 命中；
- 知识库热管理手动实测：新增法条后问答立即引用；
- 模板自定义上传（T52）：上传→解析切分→生成标准模板→diff 可比对→
  内置保护/路径穿越 422 全部由测试覆盖。

## 10. 工程红线

1. 后端第一验收线：**394 项 pytest 零回归**；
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
| v2.0.27 | 2026-10-28 | 生产态 UI 收口与界面降噪 + SEED_DEMO_DATA 开关（T59） |
| v2.0.28 | 2026-10-29 | 用户级模型页面配置：自定义大模型 + Key 加密落库 + 回退默认链路（T60） |
| v2.0.29 | 2026-10-29 | 自定义红线数值阈值模式（模式 C）+ 演示部门精简（T61） |
| v2.0.32 | 2026-11-17 | 规则库 v1.1 五条新红线：SLA/赔偿上限/AI模型核对/发票结算/数据合规（T67，15→20 条） |
| v2.0.33 | 2026-11-17 | 模板批量上传/免删重传/自定义改名（T68，+1 测试） |
| v2.0.34 | 2026-11-17 | 任务删除清理 qa_sessions 外键 + SEED_DEMO_DATA=0 种子开关（T69，375 项测试） |
| v2.0.35 | 2026-11-17 | 四维业务筛选（合规/财务账/技术条款/销售+客户反馈）+ 立场/场景注入（含双通道口语识别回显确认、租户公司名 0-Token 匹配、居间方与多角色解耦、个人 Key 透传）+ 敏感模型/付款方向/价格算术/软硬件错配升级与误报闭环 + 自定义规则全模取消条数上限 + compose 种子开关透传与详情最新任务自动跳转（T70 / T70-A，23 条规则，385 项测试） |
| v2.0.36 | 2026-12-02 | 任务协作式中断（节点边界取消、半程结果不落库、中断后删除护栏）+ 顶栏任务完成通知（跨页轮询、账号隔离历史、未读徽标）+ 本地端口避让（8079/15431，服务器默认 80/5432 不变）+ T71~T74 收口（详情 latest 兜底、自定义规则全模去上限、批注瘦身、语义审查/双版本比对个人 Key）（393 项测试） |
| v2.0.37 | 2026-12-02 | 任务中心表格布局收口（1280/1366/1536 无横向溢出）+ 完成态重新审查（新建任务、原结果保留，`POST /api/tasks/{id}/recheck`）+ 中断入口上移至详情右上 + 工作台/知识库/审计/报告全站表格溢出修复（394 项测试） |
| v2.0.38 | 2026-12-09 | T79：部门与业务线管理（`/api/auth/tenants*`、新建自动初始化 `RuleConfig`）、员工账号管理（`/users`、`specialist`/`dept_admin`/`admin` 三角色、`token_version` 踢人、自锁与末位超管双护栏）、规则按部门分权 + 403 独立短事务审计、`core/feedback.py` 同部门去重/反向覆盖与 `reset` 联动清理、纯 ASCII 商务试用账号开通脚本 `scripts/provision_trial_accounts.py`（frontend build 1866 模块 0 错误；全量 pytest 395 passed / 5 pre-existing `PRIVATE_API_KEY` fail） |

> **T62 部署层增强补记（2026-10-30 上午）**：Nginx 入口层落地——四容器编排
> （nginx:alpine 对外 80 反代 app:8000，app 移除宿主机 8000 映射实现隔离）；
> nginx.conf 迁至 deploy/nginx/（root=/usr/share/nginx/html，SSE 三件套保留并实测）；
> 对外端口 APP_PORT 变量化（默认 80，本机 80 被 Windows HTTP.sys 占用时 .env 设 8080 改道）；
> install.sh 升级 4 镜像导入与 80 口径；部署包/源码包重打（新增 contract-review-nginx-alpine.tar.gz、
> 清理 data/knowledge/backup/ 7 个历史备份）；文档口径同步 15+ 处（三 docx/赋能 md/README/HANDOVER/
> 冷启动/演示两件/打包对照）。代码与版本号零改动（纯部署层，v2.0.29 封版号不变）。
> > **v2.0.29 收尾补记（2026-10-29 下午，竞赛交付封版口径）**：T61 之后另有 4 笔收尾 commit
> 随交付镜像一并入库（均未立新卡、未 bump 版本号）：① 五家预设平台模型名与端点更新
> （glm-5.3-flash/glm-5.3、deepseek-flash/v4-pro、kimi-k3.1-pro(-highspeed)、
> qwen3.8-flash/max、DeepSeek-V4-Flash/Pro，moonshot-v1 系列官方已下线）；② /test
> 两段式轻量探活（GET /models 验鉴权+核模型名，404/405 回退 chat）；③ API Key 输入框
> text + -webkit-text-security 防浏览器保存密码旁路；④ 知识库条文号列宽修复假省略号、
> 法条正文悬浮层可复制。**批量导出标记定位验证：通过，不作为缺陷**——批注锚定
> Finding.quote（风险核心摘录），位置准确；高亮范围不覆盖整句属设计结果，对外口径
> "定位准确、高亮以核心风险摘录为准"，整句扩展列为后续低优先级体验项。

完整过程见 `HANDOVER_V2_ARCHIVE.md` 与 `docs/RELEASE-NOTES-v2.0.md`。

## 12. 文档分工

| 文档 | 职责 |
|---|---|
| `AGENTS.md` | AI Agent 接入总纲与十条铁律 |
| `HANDOVER_V2.md` | 当前版本、架构、待办、工程红线、当前基线 |
| `HANDOVER_V2_TASK_ARCHIVE.md` | 按需读：T52~T58 任务卡归档与验收摘要 |
| `INTERFACE.md` | 函数签名与数据类契约 |
| `FRONTEND.md` | 前端工程约定 |
| `HANDOVER_V1_ARCHIVE.md` | 按需读：V1 历史交接、实测数据与架构决策 |
| `HANDOVER_V2_ARCHIVE.md` | 按需读：v2.0.1~18 发版记录、旧任务卡与踩坑档案 |
| `docs/RELEASE-NOTES-v2.0.md` | 对外发布摘要 |
| `docs/客户演示脚本.md` | 演示动线与话术 |
| `docs/冷启动口令.md` | 多 AI 协作冷启动提示词 |

## 13. 历史查询规则

- 查当前状态 / 新会话恢复：本文，必读；
- 查签名：`INTERFACE.md`；
- 修改 T52~T58 已落地功能：本文 + `HANDOVER_V2_TASK_ARCHIVE.md` 对应卡 + 源码；
- 查 V1 历史：`HANDOVER_V1_ARCHIVE.md`，按需读；
- 查 v2.0.1~v2.0.18 历史与踩坑：`HANDOVER_V2_ARCHIVE.md`，按需读；
- 查完整历史：Git history。

两个归档文档只追加必要勘误，不再滚动维护当前状态。

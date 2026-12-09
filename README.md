# Contract-Review-Agent · 企业级 AI 合同风险审查系统

> 上传合同 → 规则 + AI 语义双引擎审查 → 法规引用 + Word/PDF 原生批注回写 →
> 受控 ReAct 法务问答（三档推理深度）→ 多租户隔离 + 全程审计。

**V2.0.38 · 393 项自动化测试基线（含 V1 核心 81 项零回归） · Docker 四容器部署（Nginx 入口 + app + PostgreSQL 16 + Redis）**

---

## ✨ 核心特性

| 能力 | 说明 |
|---|---|
| 🔍 **双引擎审查** | 确定性规则引擎（23 条可配置红线，零 token、可复现、秒级）+ LLM 语义审查（条款抽取 + 修改建议），每条结论必须通过原文 quote 溯源校验 |
| 🧭 **四维业务筛选与立场注入** | 合规 / 财务账 / 技术条款 / 销售+客户反馈四维过滤；甲方 / 乙方 / 居间立场与业务场景全链路注入，支持口语描述识别回显确认 |
| 🔔 **任务中断与完成通知** | 运行中/排队任务可协作式中断（半程结果不落库）；顶栏通知中心跨页跟踪完成 / 失败 / 中断，点击直达详情 |
| 🔑 **用户级模型 Key** | 页面配置个人 OpenAI 兼容模型（Key 加密落库）；语义审查、问答、立场识别与双版本比对均优先走个人 Key，失败静默回退全局网关 |
| 📝 **原生批注回写** | 审查结果一键回写：Word 原生 OOXML 批注气泡 + PDF 高亮批注副本（Redline），独立报告 docx / CSV 明细同步导出 |
| 💬 **受控 ReAct 法务问答** | 四大标准工具（法条检索 · 模板比对 · 敞口计算 · 部门记忆）+ 三层答案兜底 + 引用防幻觉校验，推理链全程可视，答后 AI 追问推荐 |
| 🗂 **问答历史会话** | 多轮对话自动持久化：历史侧栏、按合同归档、重命名、跨合同回看，切菜单/刷新/重登均不丢 |
| 🎚️ **三档推理深度** | ⚡ 极速（2 轮工具/15s）· ⚖️ 均衡（3 轮/33s）· 🧠 深度（3 轮/12000 token 预算/1500 字详尽口径），档位联动 Token 预算与工具轮次 |
| 🏢 **多部门隔离与三角色分权** | 支持网页端（`/users`）新建/停用部门与业务线（自动初始化红线配置）；`specialist`（业务专员）/ `dept_admin`（部门规则管理员）/ `admin`（系统管理员）三角色严格分权，`token_version` 即时吊销失效会话；台账、规则与误报记忆按部门硬隔离 + 全自动审计留痕 |
| 🗄 **生产级存储** | PostgreSQL 16 主库（8 表迁移已对账）+ Redis 队列与热点缓存，四容器编排一键拉起 |
| 🧠 **误报记忆（越用越准）** | 人工标记"误报/确认"沉淀为部门记忆，同类条款（规则 + 文本相似度 ≥85%）后续自动抑制 |
| 📄 **扫描件 OCR + 批注** | 图片版 PDF 自动文字识别与完整审查（实测政采扫描件 1 高 2 中），OCR 夹心层让扫描件 Redline 批注精准回写（实测 3 处高亮） |
| 🔐 **生产级安全** | bcrypt 账号密码加盐哈希（存量演示账号零破坏兼容）+ AUTH_SECRET 启动守卫 + 前端改密界面与首次改密提示 + 运维一键改密工具 |
| ⚡ **实时体验** | SSE 服务器推送：审查进度逐节点点亮、问答逐字流式输出，非模拟动画 |
| 📊 **实时大盘** | 24 项统计指标真实聚合自审查台账：任务量、风险分布、人机提效对比、部门切换联动 |
| 📚 **知识库热管理** | 管理员网页端增删改查法条与标准合同模板，支持自定义范本上传、动态模板类型与 `diff_template` 比对；保存后 BM25 检索索引零停机热刷新，全程原子写 + 自动备份 + 审计留痕 |

## 🏗 架构（五层）

```
⑤ 应用层   Vue3 + TypeScript + Element Plus 九模块前端（Vite 构建）
④ 服务层   FastAPI 异步后端 · Redis/进程内双模任务队列 · SSE 实时推送 · HMAC 鉴权 · 审计
③ 引擎层   规则引擎（23 条红线）· ReAct 循环 + 四工具 · 溯源校验 · Redline 批注 · OCR
② 网关层   llm_gateway 配置驱动：demo=智谱云端 / prod=内网私有化，一键切换
⓪ 基础层   Docker 四容器（Nginx 入口 80 + app + PostgreSQL 16 + Redis）· 挂载卷持久化 · 一键迁移脚本
① 数据层   SQLAlchemy 双驱动（生产 PostgreSQL 16 / 回退 SQLite）· 法条知识库 · 标准模板库 · 反馈记忆
```

**模型网关是业务与模型间的唯一隔断层**：换部署形态只改 `config/models.yaml`，
业务代码零改动；不支持的模型参数自动去参重试。

## 🚀 快速开始

### 方式 A · Docker（推荐，一条命令）

```bash
docker compose up --build -d
# 浏览器打开 http://127.0.0.1（Nginx 入口 80；本机 80 被占时在 .env 设 APP_PORT 改道）
```

### 方式 B · 本地开发

```bash
# ── 首次搭建（全新机器一次性执行）──
pip install -r requirements.txt
cd frontend && npm ci && npm run build && cd ..

# ── 日常迭代（已有 node_modules：改了前端源码只需重新 build，无需 npm ci）──
cd frontend && npm run build && cd ..
python -m uvicorn backend.main:app --port 8000
# 浏览器打开 http://127.0.0.1:8000
```

**演示账号**：法务专员 `specialist / 123456` · 管理员 `admin / admin123`
**API 文档**：`http://127.0.0.1:8000/docs`（OpenAPI 自动生成）

### 环境变量

| 变量 | 说明 |
|---|---|
| `ZHIPU_API_KEY` | 智谱开放平台 Key（demo 环境，问答与 LLM 审查需真实调用） |
| `PRIVATE_API_KEY` | 内网私有化模型 Key（prod 环境，预留） |
| `AUTH_SECRET` | HMAC 令牌与个人模型 Key 派生密钥（生产必设；缺省仅 DEBUG 模式可用） |
| `SSO_SECRET` | 公司智能体平台 SSO 免密登录 HMAC 密钥（未设时 `/api/auth/sso` 返回 503） |
| `DATABASE_URL` | 数据库连接串（默认 SQLite；PG：postgresql+psycopg2://cra_user:cra_pass@postgres:5432/contract_review） |
| `REDIS_URL` | Redis 连接串（四容器部署：redis://redis:6379/0；留空 = 进程内回退） |
| `ENABLE_API_DOCS` | `0` 时关闭 `/docs`、`/redoc` 与 `openapi.json`；生产建议关闭 |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` | PostgreSQL 容器账密；仅首次初始化数据卷时生效 |
| `APP_PORT` / `POSTGRES_PORT` | Nginx 对外端口（默认 80，本地多项目防冲突可设 8079）与 PG 宿主机端口（默认 5432，可设 15431） |
| `FRAME_ANCESTORS` | iframe 内嵌白名单，生成 `Content-Security-Policy: frame-ancestors` |
| `SHOW_DEMO_LOGIN` | `0` 时隐藏登录页演示账号卡片，且接口不下发演示账号 |
| `SHOW_ROADMAP` | `0` 时隐藏能力路线入口并拦截 `/roadmap` |
| `SEED_DEMO_DATA` | `0` 时禁止容器启动自动补种演示合同与多余演示任务 |

修改 `SHOW_DEMO_LOGIN`、`SHOW_ROADMAP`、`SEED_DEMO_DATA` 等运行期环境变量后，需要执行
`docker compose up -d --force-recreate app`；仅执行 `restart` 不会重读 `.env`。
首次为商务/业务试用开通独立账号时可执行：`python scripts/provision_trial_accounts.py`（幂等创建商务部与试用账号并输出随机初始密码）。

## 🧪 测试与质量

```bash
.venv\Scripts\python -m pytest tests/ -q     # 393 项核心回归基线（默认 prod 网关离线未设 PRIVATE_API_KEY 时实跑 388 passed + 5 项环境依赖）
cd frontend && npm run build                 # vue-tsc 类型检查 + 生产构建
```

- 15 份合同语料并发压测：端到端 1.526s（PostgreSQL + Redis 队列容器化实测）/ 吞吐 ~10 任务/秒
- V1.0 核心链路 81 项基线测试零回归（V1 Streamlit `app.py` 与 7 项旧界面用例已于 v2.0.38 下线移除）
- 已知边界与历史踩坑记录：见 `docs/archive/` 发版记录档案

## 📂 文档索引

| 文档 | 内容 |
|---|---|
| `AGENTS.md` | AI 协作接入指引、冷启动口令与 13 条工程铁律 |
| `HANDOVER.md` | **必读当前交接主文档**：版本、基线、五层架构、运行入口、环境变量与待办 T43 |
| `INTERFACE.md` | 核心函数签名契约（写死签名，严禁漂移） |
| `FRONTEND.md` | 前端工程约定（Element Plus 深路径按需引入等） |
| `docs/cards/` | 研发任务卡（已入库 `T79` 与规划中的 `T77`/`T78`/`T80`） |
| `docs/ops/新服务器部署手册.md` | 内网 Debian 12 裸机初始化、升级回退与部署速查 |
| `docs/delivery/客户演示脚本.md` | 约 12 分钟七动线演示动线 + 话术 + 预案 |
| `docs/delivery/演示前准备与答问手册.md` | 概念速查、高频问答、应急预案 |
| `docs/archive/` | 历史发版档案（V1、v2.0.1~18、T52~T76、盲测清单与三板斧报告） |

## 🗺 路线图（详见 HANDOVER.md 第 8 节与 docs/cards/）

- ✅ **T42** 生产安全三件套（bcrypt / AUTH_SECRET 守卫 / 改密接口与运维工具）— v2.0.10
- ✅ **T40** PostgreSQL 16 切换（迁移脚本 + 三容器编排 + 对账校验）— v2.0.11
- ✅ **T41** Redis 任务队列与热点缓存（无 Redis 自动回退进程内）— v2.0.12
- ✅ **T46** 扫描件 PDF Redline 批注（OCR 夹心层 + bbox 兜底）— v2.0.13
- ✅ **T47** 改密前端界面与首次改密提示 — v2.0.14
- ⏳ **T43** 公司 MaaS 对接（models.yaml 三行切换）— 等网关支持 `reasoning_effort` 透传（链路与 token 已就绪）
- ✅ **T48** 零代码双模自定义红线规则引擎（关键词 0 Token / 自然语言 + 溯源防注入）— v2.0.15
- ✅ **T49** 法条与模板知识库网页端热管理（BM25 零停机热刷新）— v2.0.16
- ✅ **T51** 知识库法条排序与时间戳元数据（四键×升降序）— v2.0.17
- ✅ **T50** 公司智能体平台接入适配层（SSO 骨架 / manifest / embed）— v2.0.18
- ✅ **T52** 标准合同模板自定义上传与动态类型扩展（范本解析 / 内置保护 / diff 降级）— v2.0.19
- ✅ **T53** 生产级安全加固（版本单一源 / 就绪探针 / X-Request-ID 与安全响应头 / 文档开关 / PG 回环与账密变量化 / 登录防爆破锁定 / 运维维护脚本）— v2.0.20
- ✅ **T54** 上线交付清理与演示/生产双模开关（运行期 UI 配置下发）— v2.0.21
- ✅ **T55** 风险卡片 AI 一键重写示范条款（LLM 生成修订条文）— v2.0.22
- ✅ **T56** 审计日志 CSV 导出 + 报告中心批量打包 ZIP — v2.0.23
- ✅ **T57** 双版本合同比对与防暗改引擎（条款级对齐 + 暗改雷达）— v2.0.25
- ✅ **T58** 审查详情合同快速切换 + 深度档四工具预算 — v2.0.26
- ✅ **T59** 生产态 UI 收口与界面降噪（全站清 emoji / 侧栏矢量图标 / 账号菜单收拢 / `SEED_DEMO_DATA` 空库开关）— v2.0.27
- ✅ **T60** 用户级模型页面配置（页面填 Key 即用 / HMAC-CTR 加密落库 / SSRF 校验 / 四类静默回退 / 能力位屏蔽 `reasoning_effort`）— v2.0.28
- ✅ **T61** 自定义红线数值阈值模式（锚点定位 + 百分比/金额/天数提取 + 防 ReDoS 自定义正则 + 四运算符）+ 演示部门精简 — v2.0.29
- ✅ **T62** Nginx 入口层与四容器编排（对外 80 反代 app:8000 / app 端口不对外 / SSE 三件套实测 / `APP_PORT` 变量化）— v2.0.29 部署层
- ✅ **T63** 法条库智能导入与真伪校验（AI 切分草稿 + 人工确认 / `core/statute_verifier` 官方底表四+1 类判定 verified·tampered·mismatched_article·not_found·unverifiable）— v2.0.30
- ✅ **T64** 法条库一键同步与离线双通道（白名单锁定法源 / 确定性正则切条零 Token / sync·last·export/import-package 四端点 / 全链路零 LLM）— v2.0.30
- ✅ **T65** flk 2026 版在线链路重写与白名单全量接入（SPA JS 逆向 highSearch→download/pc→官方 docx 直链 / `flk_id` 固定标识 / 同名多版本只取 sxx=3 / 10 部 1788 条）— v2.0.30
- ✅ **T66** 问答页 KeepAlive 缓存与会话恢复 + 思考中切页防丢（Pinia 状态提升 / 上次会话指针 / T66b 护栏）— v2.0.31
- ✅ **T67** 规则库 v1.1 五条新红线（SLA / 赔偿上限 / AI 模型核对 / 发票结算 / 数据合规，15→20 条）— v2.0.32
- ✅ **T68** 模板批量上传 / 免删重传 / 自定义模板改名 — v2.0.33
- ✅ **T69** 任务删除 qa_sessions 外键修复 + `SEED_DEMO_DATA` 种子开关 — v2.0.34
- ✅ **T70 / T70-A** 四维业务筛选 + 立场/业务场景注入 + 双通道口语识别回显确认 + 居间方支持 + 误报闭环（20→23 条）— v2.0.35
- ✅ **T71~T74** 详情页 latest 兜底 / 自定义规则全模取消条数上限 / 批注瘦身 / 语义审查与双版本比对接入个人模型 Key — v2.0.35
- ✅ **T75** 任务协作式中断 + 顶栏任务完成通知 + 本地端口避让（8079/15431）— v2.0.36
- ✅ **T76** 任务中心表格布局收口 + 完成态重新审查（新建任务保留原结果）+ 中断入口上移 + 全站表格溢出修复 — v2.0.37
- ✅ **T79** 部门与业务线管理（`/users`）+ 三角色分权（`specialist`/`dept_admin`/`admin`）+ `token_version` 即时吊销 + 商务试用开通脚本 + V1 Streamlit 下线与文档收口 — v2.0.38

## 🤝 协作模式

本项目采用 **AI 辅助开发**工程方法：架构/验收 AI（定桩、任务卡、回归把关）
+ 实现 AI（按任务卡编码）+ 人类工程师（需求定义、真实场景实测驱动迭代）。
改文件前先报备改动清单并经确认执行，一卡一存档（一卡一 commit）；当前状态沉淀在
`HANDOVER.md`，任务卡在 `docs/cards/`，历史档案沉淀在 `docs/archive/`。

---

*Docker 四容器（Nginx 入口）· FastAPI · PostgreSQL 16 · Redis · Vue3 · TypeScript · SQLAlchemy · ECharts · 智谱 glm-5.3-flash（可切换私有化模型）*
